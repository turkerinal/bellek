"""Donanım/GPU incelemesi (`bellek sistem`) ve tek seferlik GPU değerlendirme notu (S-111).

Tasarım:
- `bellek sistem [--json]` salt okunurdur: CPU, RAM, vault dosya sisteminde boş disk, dizüstü/pil
  (`/sys/class/power_supply`), işletim sistemi, GPU (NVIDIA `nvidia-smi` ile 5 sn zaman aşımıyla;
  yoksa `/sys/class/drm` veya `lspci` ile NVIDIA dışı kartlar), kurulu vektör durumu (`off`/`cpu`/`cuda`),
  aktif kayıt sayısı ve S-83 kıyas tablosunu bildirir. Alan başına fail-open: hiçbir hata yükseltmez.
- Oturum başında (`SessionStart`) `.index/sistem.json` önbelleği yoksa tarama AYRIK süreçte başlar
  (kanca `nvidia-smi` beklemez). Önbellek türetilmiştir ve `.index/` altında git dışıdır.
- Önbellek varsa, vektör CPU'da kuruluysa, NVIDIA GPU bulunduysa, `prefs.json` `sistem_kontrol` açıksa
  ve not henüz gösterilmediyse oturum kartına en düşük öncelikli tek kısa İngilizce satır girer;
  gösterilince `.index/sistem.json` içinde işaretlenir. `bellek sistem --yeniden` yeniden tarar ve kurar.
- Ağ kullanmaz (D2); yalnız standart kütüphane.
"""

from __future__ import annotations

import csv
import json
import os
import platform
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import audit, bakim, index, textnorm, vektor, views

CACHE_REL = ".index/sistem.json"
TETIK_REL = ".index/sistem.tetik"
SYS_ROOT = Path("/sys")
PROC_ROOT = Path("/proc")
OS_RELEASE = Path("/etc/os-release")
NVIDIA_SMI_TIMEOUT = 5.0
LSPCI_TIMEOUT = 5.0
SPAWN_DEBOUNCE_S = 600
NON_NVIDIA_NOTE = "not usable for bellek GPU vector (needs NVIDIA CUDA)"

S83_REFERENCE: dict = {
    "source": "S-83",
    "vault_records": 265,
    "hardware": "RTX 3050 Laptop, 12 cores",
    "query_ms_p50": {"cpu": 16, "cuda": 13},
    "query_ms_p95": {"cpu": 28, "cuda": 14},
    "cpu_time_ms_per_query": {"cpu": 72, "cuda": 11, "cpu_cores_busy": 4},
    "reembed_s": {"cpu": 19.0, "cuda": 4.7},
    "quality": "equal (±1 case on blind holdout v3; cosine >= 0.9995)",
    "ram_gb": {"cpu": 0.6, "cuda": 1.06},
    "vram_mb": {"cpu": 0, "cuda": 350},
    "disk_venv_gb": {"cpu": 0.23, "cuda": 2.6},
    "disk_total_gb": {"cpu": 0.44, "cuda": 2.8},
    "default": "cpu",
}

_PCI_VENDORS = {
    "0x10de": ("nvidia", "NVIDIA"),
    "0x1002": ("amd", "AMD"),
    "0x8086": ("intel", "Intel"),
    "0x1af4": ("virtio", "Virtio"),
    "0x1234": ("qemu", "QEMU"),
    "0x15ad": ("vmware", "VMware"),
    "0x1a03": ("aspeed", "ASPEED"),
}
_CARD_RE = re.compile(r"^card\d+$")
_CUDA_RE = re.compile(r"CUDA(?:\s+UMD)?\s+Version:\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_LSPCI_GPU_RE = re.compile(r"(?:VGA compatible controller|3D controller|Display controller):\s*(.+)", re.I)
_MEM_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([A-Za-z]*)\s*$")


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_ts(ts) -> datetime | None:
    try:
        return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age_s(now: str, ts) -> float:
    a, b = _parse_ts(now), _parse_ts(ts)
    if a is None or b is None:
        return float("inf")
    return (a - b).total_seconds()


def env_off() -> bool:
    return os.environ.get("BELLEK_SISTEM", "").strip() == "0"


def prefs_enabled(root: Path) -> bool:
    """`prefs.json` içindeki `sistem_kontrol` (varsayılan açık). Bozuk dosya kartı düşürmez: açık sayılır."""
    try:
        return bool(views.load_prefs(root).get("sistem_kontrol", True))
    except (OSError, ValueError):
        return True


def cache_path(root: Path) -> Path:
    return Path(root) / CACHE_REL


def _tetik_path(root: Path) -> Path:
    return Path(root) / TETIK_REL


def _launcher() -> list[str]:
    p = Path(__file__).resolve().parents[1] / "bin" / "bellek"
    if p.is_file():
        return [sys.executable, str(p)]
    return [sys.executable, "-m", "bellek"]


def _parse_mem_mb(raw: str) -> int | None:
    m = _MEM_RE.match(raw or "")
    if not m:
        return None
    val = float(m.group(1))
    unit = m.group(2).lower()
    if unit in ("", "mib", "mb", "m"):
        return int(round(val))
    if unit in ("gib", "gb", "g"):
        return int(round(val * 1024))
    if unit in ("kib", "kb", "k"):
        return int(round(val / 1024))
    return None


def _probe_os(os_release: Path | None = None) -> dict:
    out = {"system": "unknown", "release": "unknown", "machine": "unknown", "distro": "unknown"}
    try:
        sys_name = platform.system()
        if sys_name:
            out["system"] = textnorm.one_line(sys_name)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        rel = platform.release()
        if rel:
            out["release"] = textnorm.one_line(rel)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        mach = platform.machine()
        if mach:
            out["machine"] = textnorm.one_line(mach)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    if out["system"] == "Linux":
        try:
            p = os_release or OS_RELEASE
            if p.is_file():
                for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    if ln.startswith("PRETTY_NAME="):
                        val = ln.split("=", 1)[1].strip().strip('"').strip("'")
                        if val:
                            out["distro"] = textnorm.one_line(val)
                        break
        except Exception:  # noqa: BLE001 — alan başına fail-open
            pass
    return out


def _probe_cpu(proc_root: Path) -> dict:
    model: str = "unknown"
    cores: int | str = "unknown"
    try:
        c = os.cpu_count()
        if isinstance(c, int) and c > 0:
            cores = c
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        cpuinfo = proc_root / "cpuinfo"
        if cpuinfo.is_file():
            fallback = ""
            for ln in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in ln:
                    continue
                k, v = ln.split(":", 1)
                kl, vv = k.strip().lower(), textnorm.one_line(v.strip())
                if not vv:
                    continue
                if kl == "model name":
                    model = vv
                    break
                if kl in ("model", "hardware") and not fallback:
                    fallback = vv
            if model == "unknown" and fallback:
                model = fallback
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    if model == "unknown":
        try:
            p = textnorm.one_line((platform.processor() or "").strip())
            if p:
                model = p
        except Exception:  # noqa: BLE001 — alan başına fail-open
            pass
    return {"model": model, "cores": cores}


def _probe_ram(proc_root: Path) -> dict:
    out: dict = {"total_mb": "unknown", "available_mb": "unknown", "total_gb": "unknown", "available_gb": "unknown"}
    try:
        meminfo = proc_root / "meminfo"
        if meminfo.is_file():
            vals: dict[str, int] = {}
            for ln in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
                if ":" not in ln:
                    continue
                k, v = ln.split(":", 1)
                if k in ("MemTotal", "MemAvailable"):
                    parts = v.strip().split()
                    if parts and parts[0].isdigit():
                        vals[k] = int(parts[0])
            if "MemTotal" in vals:
                out["total_mb"] = vals["MemTotal"] // 1024
                out["total_gb"] = round(vals["MemTotal"] / (1024 * 1024), 1)
            if "MemAvailable" in vals:
                out["available_mb"] = vals["MemAvailable"] // 1024
                out["available_gb"] = round(vals["MemAvailable"] / (1024 * 1024), 1)
            return out
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        if hasattr(os, "sysconf"):
            pages = os.sysconf("SC_PHYS_PAGES")
            psize = os.sysconf("SC_PAGE_SIZE")
            if isinstance(pages, int) and isinstance(psize, int) and pages > 0 and psize > 0:
                total_bytes = pages * psize
                out["total_mb"] = total_bytes // (1024 * 1024)
                out["total_gb"] = round(total_bytes / (1024 ** 3), 1)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    return out


def _probe_disk(root: Path | None) -> dict:
    out: dict = {"free_gb": "unknown", "total_gb": "unknown", "free_mb": "unknown", "total_mb": "unknown"}
    try:
        target = Path(root) if root is not None else Path.cwd()
        u = shutil.disk_usage(target)
        out["free_mb"] = u.free // (1024 * 1024)
        out["total_mb"] = u.total // (1024 * 1024)
        out["free_gb"] = round(u.free / (1024 ** 3), 1)
        out["total_gb"] = round(u.total / (1024 ** 3), 1)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    return out


def _probe_laptop(sys_root: Path) -> bool | str:
    try:
        ps = sys_root / "class" / "power_supply"
        if not ps.is_dir():
            return "unknown"
        for entry in sorted(ps.iterdir()):
            scope_f = entry / "scope"
            if scope_f.is_file():
                try:
                    if scope_f.read_text(encoding="utf-8", errors="replace").strip().lower() == "device":
                        continue  # fare/klavye pili dizüstü pili değildir
                except OSError:
                    pass
            type_f = entry / "type"
            if type_f.is_file():
                try:
                    if type_f.read_text(encoding="utf-8", errors="replace").strip().lower() == "battery":
                        return True
                    continue
                except OSError:
                    pass
            if entry.name.upper().startswith("BAT"):
                return True
        return False
    except Exception:  # noqa: BLE001 — alan başına fail-open
        return "unknown"


def _probe_nvidia(which=None, run=None) -> list[dict]:
    which = which or shutil.which
    run = run or subprocess.run
    try:
        exe = which("nvidia-smi")
        if not exe:
            return []
        timeout = float(NVIDIA_SMI_TIMEOUT)
        t0 = time.monotonic()
        r = run(
            [exe, "--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, stdin=subprocess.DEVNULL,
        )
        if r.returncode != 0 or not (r.stdout or "").strip():
            return []
        gpus: list[dict] = []
        for row in csv.reader(r.stdout.splitlines()):
            if len(row) < 4:
                continue
            name = textnorm.one_line(row[0].strip())
            if not name:
                continue
            mem_total = textnorm.one_line(row[1].strip()) or "unknown"
            mem_used = textnorm.one_line(row[2].strip()) or "unknown"
            driver = textnorm.one_line(row[3].strip()) or "unknown"
            total_mb = _parse_mem_mb(mem_total)
            used_mb = _parse_mem_mb(mem_used)
            free_mb = max(0, total_mb - used_mb) if (total_mb is not None and used_mb is not None) else None
            gpus.append({
                "vendor": "nvidia",
                "name": name,
                "memory_total": mem_total,
                "memory_used": mem_used,
                "memory_total_mb": total_mb,
                "memory_used_mb": used_mb,
                "memory_free_mb": free_mb,
                "driver_version": driver,
                "cuda_version": "unknown",
                "usable_for_vector": True,
            })
        if not gpus:
            return []
        rem = timeout - (time.monotonic() - t0)
        if rem > 0.05:
            try:
                r2 = run([exe], capture_output=True, text=True, encoding="utf-8", errors="replace",
                         timeout=rem, stdin=subprocess.DEVNULL)
                if r2.returncode == 0 and r2.stdout:
                    m = _CUDA_RE.search(r2.stdout)
                    if m:
                        for g in gpus:
                            g["cuda_version"] = m.group(1)
            except Exception:  # noqa: BLE001 — CUDA sürümü isteğe bağlı alan
                pass
        return gpus
    except Exception:  # noqa: BLE001 — alan başına fail-open
        return []


def _probe_drm_gpus(sys_root: Path) -> list[dict]:
    out: list[dict] = []
    try:
        drm = sys_root / "class" / "drm"
        if not drm.is_dir():
            return []
        for entry in sorted(drm.iterdir()):
            if not _CARD_RE.match(entry.name):
                continue
            dev = entry / "device"
            if not dev.is_dir():
                continue
            vendor_hex = ""
            device_hex = ""
            driver = ""
            try:
                vendor_hex = (dev / "vendor").read_text(encoding="utf-8", errors="replace").strip().lower()
            except OSError:
                pass
            try:
                device_hex = (dev / "device").read_text(encoding="utf-8", errors="replace").strip().lower()
            except OSError:
                pass
            try:
                for ln in (dev / "uevent").read_text(encoding="utf-8", errors="replace").splitlines():
                    if ln.startswith("DRIVER="):
                        driver = textnorm.one_line(ln.split("=", 1)[1].strip())
                        break
            except OSError:
                pass
            if not vendor_hex and not driver:
                continue
            slug, label = _PCI_VENDORS.get(vendor_hex, ("other", vendor_hex or "GPU"))
            detail = ":".join(x for x in (vendor_hex, device_hex) if x)
            extra = ", ".join(x for x in (detail, f"driver {driver}" if driver else "") if x)
            name = f"{label} ({extra})" if extra else label
            out.append({
                "vendor": slug,
                "name": name,
                "usable_for_vector": False,
                "note": NON_NVIDIA_NOTE,
            })
    except Exception:  # noqa: BLE001 — alan başına fail-open
        return []
    return out


def _vendor_from_name(name: str) -> str:
    low = name.lower()
    if "nvidia" in low:
        return "nvidia"
    if "amd" in low or "ati" in low or "radeon" in low:
        return "amd"
    if "intel" in low:
        return "intel"
    return "other"


def _probe_lspci_gpus(which=None, run=None) -> list[dict]:
    which = which or shutil.which
    run = run or subprocess.run
    try:
        exe = which("lspci")
        if not exe:
            return []
        r = run([exe], capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=float(LSPCI_TIMEOUT), stdin=subprocess.DEVNULL)
        if r.returncode != 0 or not r.stdout:
            return []
        out: list[dict] = []
        for ln in r.stdout.splitlines():
            m = _LSPCI_GPU_RE.search(ln)
            if not m:
                continue
            name = textnorm.one_line(m.group(1).strip())
            if not name:
                continue
            out.append({
                "vendor": _vendor_from_name(name),
                "name": name,
                "usable_for_vector": False,
                "note": NON_NVIDIA_NOTE,
            })
        return out
    except Exception:  # noqa: BLE001 — alan başına fail-open
        return []


def _probe_gpus(sys_root: Path, which=None, run=None) -> list[dict]:
    nv = _probe_nvidia(which=which, run=run)
    if nv:
        return nv
    drm = _probe_drm_gpus(sys_root)
    if not drm or sys_root == Path("/sys"):
        pci = _probe_lspci_gpus(which=which, run=run)
        if pci:
            return pci
    return drm


def _probe_vector() -> dict:
    env_is_off = os.environ.get("BELLEK_VEKTOR", "") == "0"
    try:
        cfg = vektor.installed_config()
        if cfg is None:
            return {"state": "off", "installed": False, "device": None, "env_off": env_is_off}
        dev = vektor.device_of(cfg)
        return {"state": dev, "installed": True, "device": dev, "env_off": env_is_off}
    except Exception:  # noqa: BLE001 — alan başına fail-open
        return {"state": "unknown", "installed": False, "device": None, "env_off": env_is_off}


def _probe_active_records(root: Path | None) -> int | str:
    if root is None:
        return "unknown"
    db = Path(root) / ".index" / "index.db"
    if not db.is_file():
        return "unknown"
    conn = None
    try:
        conn = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True, timeout=5.0)
        conn.row_factory = sqlite3.Row
        state = index.validity(conn)
        docs = {r[0] for r in conn.execute("SELECT id FROM notes_meta WHERE kind = 'doc'")}
        return sum(1 for k, v in state.items() if v == "active" and k not in docs)
    except Exception:  # noqa: BLE001 — salt okunur fail-open
        return "unknown"
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


def probe(root: Path | None = None, *, now: str | None = None, sys_root: Path | None = None,
          proc_root: Path | None = None, os_release: Path | None = None,
          which=None, run=None) -> dict:
    """Donanım, GPU, vektör durumu, aktif kayıt sayısı ve S-83 kıyasını SALT OKUNUR toplar. Asla fırlatmaz."""
    ts = now or _utcnow()
    sr = SYS_ROOT if sys_root is None else Path(sys_root)
    pr = PROC_ROOT if proc_root is None else Path(proc_root)
    gpus = _probe_gpus(sr, which=which, run=run)
    nvidia_present = any(g.get("vendor") == "nvidia" and g.get("usable_for_vector") is True for g in gpus)
    return {
        "ts": ts,
        "os": _probe_os(os_release=os_release),
        "cpu": _probe_cpu(pr),
        "ram": _probe_ram(pr),
        "disk": _probe_disk(root),
        "laptop": _probe_laptop(sr),
        "gpus": gpus,
        "nvidia_present": nvidia_present,
        "vector": _probe_vector(),
        "vault": {"active_records": _probe_active_records(root)},
        "s83_reference": dict(S83_REFERENCE),
    }


def _atomic_write_json(path: Path, data: dict) -> Path:
    bakim.mkdir_private(path.parent)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def read_cache(root: Path, now: str | None = None, *, count_corrupt: bool = False) -> dict | None:
    """`.index/sistem.json` önbelleğini okur. Dosya yoksa None; bozuksa fail-open (+ istenirse sayaç)."""
    p = cache_path(root)
    try:
        raw = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as e:
        if count_corrupt and now:
            audit.count(root, now, "failopen_total", where="card:sistem", error=type(e).__name__)
        return None
    try:
        data = json.loads(raw)
    except ValueError as e:
        if count_corrupt and now:
            audit.count(root, now, "failopen_total", where="card:sistem", error=type(e).__name__)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("gpus"), list):
        if count_corrupt and now:
            audit.count(root, now, "failopen_total", where="card:sistem", error="TypeError")
        return None
    return data


def write_cache(root: Path, data: dict, *, preserve_shown: bool = False) -> Path | None:
    """`.index/sistem.json` önbelleğini atomik ve 0600 yazar. Vault silinmişse dizini yeniden yaratmaz."""
    root = Path(root)
    if not (root / ".bellek-vault").is_file():
        return None
    payload = dict(data)
    if preserve_shown:
        prev = read_cache(root)
        if isinstance(prev, dict) and prev.get("not_gosterildi") is True:
            payload["not_gosterildi"] = True
            if prev.get("not_gosterildi_ts"):
                payload["not_gosterildi_ts"] = prev["not_gosterildi_ts"]
        else:
            payload.setdefault("not_gosterildi", False)
    else:
        payload.setdefault("not_gosterildi", False)
    return _atomic_write_json(cache_path(root), payload)


def mark_shown(root: Path, now: str) -> bool:
    """Tek seferlik kart notunu gösterildi olarak işaretler. Önbellek yazılamazsa OSError yükseltir."""
    cur = read_cache(root)
    if not isinstance(cur, dict):
        return False
    cur["not_gosterildi"] = True
    cur["not_gosterildi_ts"] = now
    return write_cache(root, cur, preserve_shown=False) is not None


def refresh_cache(root: Path, now: str | None = None, *, rearm: bool = False) -> dict:
    """Donanımı tarar ve `.index/sistem.json`a yazar (`rearm=True` notu yeniden kurar)."""
    info = probe(root, now=now)
    cached = dict(info)
    cached["not_gosterildi"] = False
    cached.pop("not_gosterildi_ts", None)
    try:
        write_cache(root, cached, preserve_shown=not rearm)
        if rearm:
            _tetik_path(root).unlink(missing_ok=True)
    except OSError:
        pass
    return info


def spawn_probe(root: Path, now: str, popen=None) -> dict:
    """Kancadan ayrık, sessiz `bellek sistem --tara` başlatır; ASLA beklemez.

    Önbellek zaten varsa, `BELLEK_SISTEM=0` ise, prefs `sistem_kontrol` kapalıysa veya son
    `SPAWN_DEBOUNCE_S` içinde tetiklendiyse atlar."""
    root = Path(root)
    if env_off():
        return {"tetiklendi": False, "neden": "env_kapalı"}
    if not prefs_enabled(root):
        return {"tetiklendi": False, "neden": "kapalı"}
    if read_cache(root) is not None:
        return {"tetiklendi": False, "neden": "onbellek_var"}
    tp = _tetik_path(root)
    try:
        if tp.is_file():
            prev = json.loads(tp.read_text(encoding="utf-8"))
            if isinstance(prev, dict) and _age_s(now, prev.get("ts")) < SPAWN_DEBOUNCE_S:
                return {"tetiklendi": False, "neden": "aralık"}
    except (OSError, ValueError):
        pass
    cmd = [*_launcher(), "sistem", "--tara", "--vault", str(root)]
    try:
        p = (popen or subprocess.Popen)(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True, close_fds=True, cwd=str(root),
        )
    except (OSError, subprocess.SubprocessError):
        return {"tetiklendi": False, "neden": "başlatılamadı"}
    try:
        if (root / ".bellek-vault").is_file():
            _atomic_write_json(tp, {"ts": now, "pid": getattr(p, "pid", None)})
    except OSError:
        pass
    return {"tetiklendi": True, "pid": getattr(p, "pid", None)}


def format_card_note(gpu: dict) -> str:
    """Oturum kartı için tek seferlik kısa İngilizce GPU değerlendirme satırı."""
    name = textnorm.one_line(str(gpu.get("name") or "")).strip()[:60]
    if not name:
        label = "NVIDIA GPU"
    elif name.lower().startswith("nvidia"):
        label = name
    else:
        label = f"NVIDIA {name}"
    vram = textnorm.one_line(str(gpu.get("memory_total") or "")).strip()[:20]
    vram_part = f" ({vram})" if vram and vram.lower() not in ("unknown", "[n/a]", "[not supported]") else ""
    return (
        f"System check (once): {label}{vram_part} found, vector search runs on CPU. "
        "Run `./bellek sistem`, judge whether GPU vector search is worth it for this user "
        "(see docs/vector-search.md), recommend it only if valuable and ask before `./bellek vektor kur --gpu`."
    )


def card_note_candidate(root: Path, now: str) -> str:
    """Önbellek + kurulu CPU vektör + NVIDIA GPU + gösterilmemiş + prefs açık -> tek satır; yoksa ''."""
    if env_off() or not prefs_enabled(root):
        return ""
    cache = read_cache(root, now, count_corrupt=True)
    if cache is None or cache.get("not_gosterildi") is True:
        return ""
    try:
        cfg = vektor.installed_config()
    except Exception as e:  # noqa: BLE001 — fail-open
        audit.count(root, now, "failopen_total", where="card:sistem", error=type(e).__name__)
        return ""
    if cfg is None or vektor.device_of(cfg) != "cpu":
        return ""
    gpus = cache.get("gpus") or []
    nv = [g for g in gpus if isinstance(g, dict) and g.get("vendor") == "nvidia" and g.get("usable_for_vector") is True]
    if not nv:
        return ""
    return format_card_note(nv[0])


def render(info: dict) -> str:
    """`bellek sistem` insan çıktısı (Türkçe CLI özet; GPU uygunluk notu açıkça belirtilir)."""
    osi = info.get("os") or {}
    cpu = info.get("cpu") or {}
    ram = info.get("ram") or {}
    disk = info.get("disk") or {}
    vec = info.get("vector") or {}
    vlt = info.get("vault") or {}
    lap = info.get("laptop")
    lap_s = "evet" if lap is True else ("hayır" if lap is False else "unknown")
    distro = osi.get("distro")
    os_line = f"sistem: {osi.get('system', 'unknown')} {osi.get('release', 'unknown')} ({osi.get('machine', 'unknown')})"
    if distro and distro != "unknown":
        os_line += f" · {distro}"
    os_line += f" · dizüstü: {lap_s}"

    lines = [
        os_line,
        f"CPU: {cpu.get('model', 'unknown')} ({cpu.get('cores', 'unknown')} çekirdek)",
        f"RAM: {ram.get('available_gb', 'unknown')} GB boş / {ram.get('total_gb', 'unknown')} GB toplam",
        f"disk (vault): {disk.get('free_gb', 'unknown')} GB boş / {disk.get('total_gb', 'unknown')} GB toplam",
    ]
    gpus = info.get("gpus") or []
    if not gpus:
        lines.append("GPU: bulunamadı")
    else:
        lines.append("GPU:")
        for g in gpus:
            if g.get("usable_for_vector"):
                vram = g.get("memory_total", "unknown")
                used = g.get("memory_used", "unknown")
                free_mb = g.get("memory_free_mb")
                free_s = f", {free_mb} MiB boş" if isinstance(free_mb, int) else ""
                lines.append(
                    f"  - {g.get('name', 'NVIDIA GPU')} · VRAM {vram} ({used} kullanımda{free_s}) · "
                    f"sürücü {g.get('driver_version', 'unknown')} · CUDA {g.get('cuda_version', 'unknown')} · "
                    "bellek GPU vektör için uygun"
                )
            else:
                lines.append(f"  - {g.get('name', 'GPU')} · {g.get('note', NON_NVIDIA_NOTE)}")
    vec_state = vec.get("state", "unknown")
    vec_extra = " (BELLEK_VEKTOR=0)" if vec.get("env_off") else ""
    lines.append(f"vektör: {vec_state}{vec_extra} · aktif kayıt: {vlt.get('active_records', 'unknown')}")
    lines.append(
        "S-83 kıyas (265 kayıt, RTX 3050 Laptop): sorgu 16→13 ms, sorgu CPU zamanı 72→11 ms (CPU'da 4 çekirdek), "
        "tam yeniden gömme 19→4,7 sn, kalite aynı (±1 vaka); bedel: RAM 0,6→1,06 GB, +350 MB VRAM, "
        "disk 0,23→2,6 GB sanal ortam (toplam 0,44→2,8 GB). Varsayılan CPU'dur."
    )
    return "\n".join(lines)
