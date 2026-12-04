"""İsteğe bağlı vektör (gömme) araması — istemci tarafı (S-79). Yalnız standart kütüphane.

Model kancanın sürecinde YÜKLENMEZ: ayrı sanal ortamdaki sıcak sunucu (`bellek vektor serve`, vektor_sunucu.py)
modeli bir kez yükler ve unix soketinden hizmet verir. Bu modül ayarı okur, sunucuya sorar, sunucu yoksa onu
arka planda başlatır ve o turda `None` döner (çağıran sözcüksel aramayla devam eder: fail-open).

Ayar cihaz düzeyindedir (vault'ta değil; sanal ortam ve model makineye aittir): `~/.config/bellek/vektor.json`.
`BELLEK_VEKTOR=0` her durumda kapatır (testler, fixture, kanarya). Geçici dizindeki (/tmp...) vault'ta varsayılan
kapalıdır; yalnız `BELLEK_VEKTOR=1` açar. Sunucu geçici vault'ta `vektor_idle_tmp_s` boşta kalınca kapanır.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from . import _io

# Model: embeddinggemma-300m, ONNX q4 (S-79 kıyası: Türkçede en iyi kalite/RAM). Önekler model kartındandır.
MODEL_ID = "google/embeddinggemma-300m-q4"
MODEL_REPO = "onnx-community/embeddinggemma-300m-ONNX"
MODEL_FILE = "onnx/model_q4.onnx"
MODEL_DIM = 768
QUERY_PREFIX = "task: search result | query: "
DOC_PREFIX = "title: none | text: "
FASTEMBED_PIN = "fastembed==0.9.1"
# S-83: isteğe bağlı GPU (NVIDIA, CUDA 13). İki paket aynı `onnxruntime` klasörünü paylaşır; biri kurulurken öteki
# kaldırılır. CUDA/cuDNN kitaplıkları pip ile sanal ortama gelir (sisteme root ile paket kurulmaz).
ORT_VERSION = "1.32.0"
ORT_CPU_PIN = f"onnxruntime=={ORT_VERSION}"
ORT_GPU = "onnxruntime-gpu"
ORT_GPU_PIN = f"{ORT_GPU}[cuda,cudnn]=={ORT_VERSION}"
DEVICES = ("cpu", "cuda")
PROTOCOL = 1


def install_steps(vpy: str, device: str) -> list[list[str]]:
    """`bellek vektor kur` pip adımları (sanal ortam oluşturma ve model indirme hariç)."""
    pip = [vpy, "-m", "pip", "--disable-pip-version-check"]
    if device == "cuda":
        return [pip + ["install", "-q", FASTEMBED_PIN],
                pip + ["uninstall", "-q", "-y", "onnxruntime"],
                pip + ["install", "-q", ORT_GPU_PIN],
                # Ortak klasör: `onnxruntime` kaldırılırken silinen dosyalar GPU paketinden geri yazılır.
                pip + ["install", "-q", "--force-reinstall", "--no-deps", f"{ORT_GPU}=={ORT_VERSION}"]]
    return [pip + ["uninstall", "-q", "-y", ORT_GPU],
            pip + ["install", "-q", FASTEMBED_PIN],
            pip + ["install", "-q", "--force-reinstall", "--no-deps", ORT_CPU_PIN]]


def device_of(cfg: dict | None) -> str:
    d = (cfg or {}).get("device")
    return d if d in DEVICES else "cpu"


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var, "")
    return Path(v) if v and os.path.isabs(v) else Path.home() / default


def config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "vektor.json"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "bellek" / "vektor"


def model_cache_dir() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache") / "bellek" / "vektor-model"


def load_config() -> dict | None:
    """Etkin ayar ya da None. Bozuk/eksik dosya = kapalı."""
    if os.environ.get("BELLEK_VEKTOR", "") == "0":
        return None
    try:
        cfg = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict) or not cfg.get("enabled") or not isinstance(cfg.get("python"), str):
        return None
    return cfg


_TEMP_ROOTS = ("/tmp", "/var/tmp", "/dev/shm")


def supported() -> bool:
    """Vektör sunucusu UNIX soketi ister. Windows CPython'da `socket.AF_UNIX` yok (Win11'de ölçüldü); adlandırılmış
    kanal (multiprocessing.connection) kanca bütçesini dondurabildiği için Windows'ta vektör araması kapsam dışıdır."""
    return os.name != "nt" and hasattr(socket, "AF_UNIX")


def _is_under(p: str, base: str, mod=os.path) -> bool:
    """`p`, `base`'in kendisi ya da altında mı? Ayırıcı ve (Windows'ta) büyük/küçük harf platforma göre."""
    p, base = mod.normcase(mod.normpath(p)), mod.normcase(mod.normpath(base))
    if not base or mod.dirname(base) == base:  # kök ("/", "C:\") geçici sayılmaz
        return False
    return p == base or p.startswith(base.rstrip(mod.sep) + mod.sep)


def is_temp_vault(root: Path) -> bool:
    """Vault geçici dizinde mi (/tmp, /var/tmp, /dev/shm, $TMPDIR, Windows'ta %TEMP%)? Deneme/test kasası sayılır."""
    import tempfile
    try:
        p = os.path.realpath(str(root))
    except (OSError, ValueError):
        return False
    bases = {*_TEMP_ROOTS, os.path.realpath(tempfile.gettempdir())}
    return any(_is_under(p, base) for b in bases for base in {b, os.path.realpath(b)})


def enabled(root: Path | None = None) -> bool:
    """Cihaz ayarı açık mı; `root` verilirse o vault için. Geçici dizindeki vault'ta (deneme/test kasası) vektör
    varsayılan KAPALIDIR: yoksa her deneme kasası ~700 MB'lık bir sunucu açar (2026-11-30 dil.XP3d olayı).
    Yalnız açık `BELLEK_VEKTOR=1` geçici vault'ta da açar (vektör testleri)."""
    if not supported() or load_config() is None:
        return False
    if root is not None and is_temp_vault(root) and os.environ.get("BELLEK_VEKTOR", "") != "1":
        return False
    return True


def idle_for(root: Path) -> float:
    """Sunucunun boşta kalma süresi (sn): ana vault `vektor_idle_s`, geçici vault çok daha kısa."""
    from . import constants as C
    if is_temp_vault(root):
        return float(C.get("vektor_idle_tmp_s"))
    return float(C.get("vektor_idle_s"))


def socket_path(root: Path) -> Path:
    """Vault başına bir soket; kullanıcıya özel çalışma dizininde (unix soket yolu ≤108 karakter)."""
    run = os.environ.get("XDG_RUNTIME_DIR", "")
    h = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:16]
    name = f"bellek-vektor-{h}.sock"
    # sun_path sınırı (NUL dahil): Linux 108, macOS/BSD 104. Aşan XDG_RUNTIME_DIR yolu bind'de düşerdi.
    limit = 107 if sys.platform.startswith("linux") else 103
    if run and os.path.isabs(run) and os.path.isdir(run) and len(os.fsencode(os.path.join(run, name))) <= limit:
        base = Path(run)
    elif hasattr(os, "getuid"):
        base = Path("/tmp") / f"bellek-{os.getuid()}"
    else:  # Windows: uid yok; geçici dizin zaten kullanıcıya özeldir (soket orada kullanılmaz, yalnız durumda yazılır)
        import tempfile
        base = Path(tempfile.gettempdir()) / "bellek"
    return base / name


def log_path(root: Path) -> Path:
    return Path(root) / ".index" / "vektor-sunucu.log"


def request(root: Path, req: dict, timeout: float) -> dict | None:
    """Sunucuya tek istek. Bağlanamazsa, zaman aşarsa, yanıt bozuksa ya da platform desteklemiyorsa None."""
    if not supported():
        return None
    path = socket_path(root)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(path))
        s.sendall((json.dumps({"v": PROTOCOL, **req}, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 16)
            if not chunk:
                return None
            buf += chunk
        resp = json.loads(buf)
        return resp if isinstance(resp, dict) else None
    except (OSError, ValueError):
        return None
    finally:
        s.close()


def _spawn_lock(root: Path) -> Path:
    return socket_path(root).with_suffix(".spawn")


def spawn(root: Path, cfg: dict) -> bool:
    """Sunucuyu arka planda başlatır. Son 60 sn içinde başlatma denendiyse tekrar denemez (kanca fırtınası olmasın)."""
    lock = _spawn_lock(root)
    try:
        lock.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if lock.exists() and time.time() - lock.stat().st_mtime < 60:
            return False
        lock.write_text(str(os.getpid()), encoding="utf-8", newline="")
    except OSError:
        return False
    motor = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": str(motor), "BELLEK_VEKTOR": "1"}
    try:
        log = open(log_path(root), "ab")
    except OSError:
        log = subprocess.DEVNULL
    try:
        subprocess.Popen([cfg["python"], "-m", "bellek", "vektor", "serve", "--vault", str(Path(root).resolve())],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=str(motor),
                         start_new_session=True, close_fds=True)
        return True
    except OSError:
        try:  # başlatılamadıysa kilit kalmasın (yığılan bayat .spawn dosyaları)
            lock.unlink()
        except OSError:
            pass
        return False
    finally:
        if log is not subprocess.DEVNULL:
            log.close()


def search(root: Path, query: str, ids: list[str], tau: float, k: int, timeout: float) -> list[tuple[str, float]] | None:
    """`ids` içinden sorguya benzerliği ≥ tau olan en çok k kayıt, benzerliğe göre azalan. Kullanılamazsa None."""
    cfg = load_config()
    if cfg is None or not ids or k <= 0 or not enabled(root):
        return None
    resp = request(root, {"op": "search", "query": query, "ids": ids, "tau": tau, "k": k}, timeout)
    if resp is None:
        # Sunucu yok, çökmüş (bayat soket) ya da meşgul: başlatma denenir (60 sn'de bir); canlı eşi olan yeni
        # sunucu kendini kapatır. Bu tur sözcüksel kalır.
        spawn(root, cfg)
        return None
    hits = resp.get("hits")
    if not isinstance(hits, list):
        return None
    out = []
    for h in hits:
        if isinstance(h, list) and len(h) == 2 and isinstance(h[0], str) and isinstance(h[1], (int, float)):
            out.append((h[0], float(h[1])))
    return out


def warm(root: Path) -> None:
    """Oturum başında sunucuyu ısıtır (yoksa başlatır); hiçbir zaman hata fırlatmaz, beklemez."""
    try:
        cfg = load_config()
        if cfg is not None and enabled(root) and request(root, {"op": "ping"}, 0.2) is None:
            spawn(root, cfg)
    except Exception:  # noqa: BLE001 — kanca yolunda fail-open
        pass


def python_ok() -> bool:
    return sys.version_info >= (3, 10)


def installed_config() -> dict | None:
    """`vektor.json` kurulu ve venv + model dosyası diskte mevcut mu? (`BELLEK_VEKTOR=0`'dan bağımsız.)"""
    try:
        cfg = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict) or not cfg.get("enabled") or not isinstance(cfg.get("python"), str):
        return None
    if not Path(cfg["python"]).is_file():
        return None
    mc = model_cache_dir()
    if not mc.is_dir() or not any(mc.rglob("*.onnx")):
        return None
    return cfg


def _reason_from(stage: str, out: str = "", err: str = "", exc: BaseException | None = None) -> str:
    if exc is not None:
        return f"{stage}: {type(exc).__name__}: {str(exc).splitlines()[0][:100]}"
    lines = [ln.strip() for ln in (err + "\n" + out).splitlines() if ln.strip()]
    for ln in reversed(lines):
        if any(k in ln.lower() for k in ("error", "fail", "no space", "permission", "could not", "hata", "refused", "timed out")):
            return f"{stage}: {ln[:120]}"
    tail = lines[-1][:120] if lines else "çıkış kodu != 0"
    return f"{stage}: {tail}"


def _cleanup_partial(venv: Path, had_venv: bool, had_cache: bool) -> None:
    """Başarısız kurulumda yarım kalmış venv/model önbelleğini temizler; var olan kurulu ortama dokunmaz."""
    if not had_venv and venv.exists():
        _io.rmtree(venv, ignore_errors=True)
        try:
            data_dir().rmdir()
        except OSError:
            pass
    if not had_cache and model_cache_dir().exists():
        _io.rmtree(model_cache_dir(), ignore_errors=True)


def install(root: Path, *, device: str = "cpu", python: str | None = None, now: str = "",
            quiet: bool = False) -> dict:
    """Sanal ortam + fastembed + model indirme + `vektor.json`. Başarısız olursa yarım venv/model bırakmaz,
    ayar yazmaz ve `{"ok": False, "stage", "reason", "device"}` döner."""
    if device not in DEVICES:
        device = "cpu"
    if not supported():
        return {"ok": False, "stage": "platform", "device": device,
                "reason": "bu platformda vektör araması desteklenmiyor (UNIX soketi yok); arama sözcüksel kalır"}
    py = python or sys.executable
    venv = data_dir() / "venv"
    vpy = venv / "bin" / "python"
    motor = str(Path(__file__).resolve().parent.parent)
    had_venv = venv.exists()
    had_cache = model_cache_dir().exists()
    steps: list[tuple[str, list[str]]] = []
    if not vpy.exists():
        steps.append(("venv", [py, "-m", "venv", str(venv)]))
    for cmd in install_steps(str(vpy), device):
        steps.append(("pip", cmd))
    steps.append(("model", [
        str(vpy), "-c",
        "import json; from bellek import vektor_sunucu as s; i = {}; "
        f"d, q = s.fastembed_model(download=True, device={device!r}, info=i); "
        "print(json.dumps({'boyut': q(['deneme']).shape[1], 'device': i['device']}))",
    ]))
    env = {**os.environ, "PYTHONPATH": motor, "BELLEK_VEKTOR": "1"}
    got = "cpu"
    for k, (stage, cmd) in enumerate(steps):
        if not quiet:
            print("bellek vektor: " + " ".join(cmd[:5]) + (" …" if len(cmd) > 5 else ""), file=sys.stderr, flush=True)
        last = k == len(steps) - 1
        try:
            if quiet:
                r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            else:
                r = subprocess.run(cmd, env=env, stdout=subprocess.PIPE if last else None,
                                   stderr=subprocess.PIPE if quiet else None, text=True,
                                   encoding="utf-8", errors="replace")
        except (OSError, subprocess.SubprocessError) as e:
            _cleanup_partial(venv, had_venv, had_cache)
            return {"ok": False, "stage": stage, "reason": _reason_from(stage, exc=e), "device": device}
        if r.returncode != 0:
            _cleanup_partial(venv, had_venv, had_cache)
            return {"ok": False, "stage": stage, "reason": _reason_from(stage, r.stdout or "", r.stderr or ""), "device": device}
        if last:
            try:
                got = json.loads((r.stdout or "").strip().splitlines()[-1]).get("device", "cpu")
            except (ValueError, IndexError, AttributeError):
                got = "cpu"
    request(root, {"op": "quit"}, 2.0)  # eski cihazla çalışan sunucu kapanır; yenisi aşağıda açılır
    cfg = {"enabled": True, "python": str(vpy), "model": MODEL_ID, "device": got, "installed": now}
    cp = config_path()
    cp.parent.mkdir(parents=True, exist_ok=True)
    tmp = cp.with_name(f".{cp.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        tmp.replace(cp)
    finally:
        tmp.unlink(missing_ok=True)
    warm(root)
    return {"ok": True, "config": cfg, "device": got, "python": str(vpy)}
