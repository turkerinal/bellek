"""Gece LLM denetimi kurulumu ve durumu (`bellek gece kur|durum|kaldir|bakim`) (S-67, S-107, S-108).

İki arka uç desteklenir:
- CLI arka ucu (varsayılan, S-108): kullanıcının zaten giriş yaptığı `opencode` ya da `claude` CLI'si
  (`--base` verilmezse otomatik algılanır: önce `opencode`, sonra `claude`; `--cli opencode|claude` ile
  zorlanabilir; `agy` kapsam dışıdır).
- OpenAI uyumlu HTTP uç nokta (`--base URL` + `--key-env`/`--key-file`/`--provider`, S-107).

Ayarlar ve anahtar YALNIZ kullanıcının yapılandırma dizininde (`~/.config/bellek/`, `XDG_CONFIG_HOME`
saygılı) ve `0600` izinle saklanır; vault içine ASLA anahtar yazılmaz. Zamanlayıcı: Linux + `systemctl --user`
varsa günlük user service + timer (`bellek-gece.service`, `bellek-gece.timer`, `Persistent=true`); Windows'ta
Görev Zamanlayıcısı, macOS'ta launchd LaunchAgent (`zamanlayici.py`). Kurulamazsa `zamanlayici: yok` ile elle
çalıştırma yönergesi basılır.

Bu modül YAPMAZ: kayıt metni göndermez, vault içine anahtar/ayar yazmaz, sır basmaz.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
from pathlib import Path

from . import bakim, gate, llm, zamanlayici

SERVICE = "bellek-gece.service"
TIMER = "bellek-gece.timer"
BAKIM_SERVICE = "bellek-bakim.service"
BAKIM_TIMER = "bellek-bakim.timer"
DEFAULT_SAAT = "03:30"
STATUS_REL = ".index/gece-durum.json"
BAKIM_STATUS_REL = ".index/bakim-durum.json"
DIKKAT_REL = ".index/dikkat.json"

_URL_RE = re.compile(r"^(https?)://([^/\s?#]+)(/[^\s#?]*)?$")
_SAAT_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_ENV_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_TOKEN_RE = re.compile(r"^[^\s\r\n\x00]+$")


_PLATFORM = sys.platform  # testler Windows/macOS dallarını bununla sınar


class GeceError(ValueError):
    """Geçersiz parametre veya ön koşul hatası."""


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var, "")
    return Path(v) if v and os.path.isabs(v) else Path.home() / default


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek"


def config_path() -> Path:
    return config_dir() / "gece.json"


def env_path() -> Path:
    return config_dir() / "gece.env"


def default_key_path() -> Path:
    return config_dir() / "llm.key"


def managed_key_marker_path() -> Path:
    return config_dir() / "llm.key.managed"


def _cleanup_managed_key(keep_path: Path | None = None, *, cfg: dict | None = None) -> list[str]:
    kp = default_key_path()
    mp = managed_key_marker_path()
    is_managed = bool((cfg and cfg.get("key_managed")) or mp.exists())
    removed: list[str] = []
    same = keep_path is not None and kp.exists() and keep_path.resolve() == kp.resolve()
    if is_managed and kp.exists() and not same:
        kp.unlink(missing_ok=True)
        removed.append(str(kp))
    if mp.exists():
        mp.unlink(missing_ok=True)
    return removed


def systemd_user_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd" / "user"


def service_path() -> Path:
    return systemd_user_dir() / SERVICE


def timer_path() -> Path:
    return systemd_user_dir() / TIMER


def parse_base_url(url: str) -> tuple[str, str, str]:
    """`(temiz_url, sema, host)` döndürür. Kimlik bilgisi, sorgu/parça veya denetim karakteri reddedilir."""
    s = (url or "").strip()
    if not s or any(c in s for c in ("\r", "\n", "\x00")):
        raise GeceError("--base geçerli bir http(s):// adresi olmalı")
    m = _URL_RE.match(s)
    if not m:
        raise GeceError("--base http:// ya da https:// ile başlayan geçerli bir URL olmalı (sorgu/boşluk yok)")
    scheme, auth = m.group(1), m.group(2)
    if "@" in auth:
        raise GeceError("--base URL içinde kullanıcı/parola taşımamalı")
    if auth.startswith("["):
        end = auth.find("]")
        if end < 0:
            raise GeceError("--base geçersiz IPv6 adresi")
        host = auth[: end + 1]
    else:
        host = auth.split(":", 1)[0]
    if not host or "." not in host and host not in ("localhost", "[::1]") and not host.startswith("["):
        # Tek etiketli yerel makine adlarına da izin ver, yalnız boş/bozuk olmasın.
        if not re.match(r"^[A-Za-z0-9.-]+$", host):
            raise GeceError(f"--base geçersiz ana makine adı: {host}")
    from . import llm
    if not llm.base_guvenli(s):  # G-07: anahtar düz metin dolaşmasın
        raise GeceError("--base https:// olmalı (düz http:// yalnız 127.0.0.1/localhost için)")
    return s.rstrip("/"), scheme, host


def validate_saat(saat: str | None) -> str:
    s = (saat or DEFAULT_SAAT).strip()
    if not _SAAT_RE.match(s):
        raise GeceError(f"--saat HH:MM biçiminde olmalı (00:00–23:59): {s!r}")
    return s


def _write_private(path: Path, text: str) -> Path:
    """Dosyayı 0600 (POSIX) ve atomik olarak yazar."""
    bakim.mkdir_private(path.parent)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if bakim.enabled():
            os.chmod(tmp, bakim.PRIVATE_FILE)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def _systemd_arg(s: str) -> str:
    if not any(c in s for c in ' \t"\'\\'):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _systemd_unit_arg(s: str) -> str:
    return _systemd_arg(s.replace("%", "%%"))


def _env_val(s: str) -> str:
    if any(c in s for c in ("\r", "\n", "\x00")):
        raise GeceError("ortam değeri satır sonu içeremez")
    if any(c in s for c in ' \t"\'\\#'):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return s


def systemd_available() -> str | None:
    """Linux üzerinde çalışan bir `systemctl --user` oturumu varsa ikili yolunu döndürür."""
    if not _PLATFORM.startswith("linux"):
        return None
    ctl = shutil.which("systemctl")
    if not ctl:
        return None
    try:
        r = subprocess.run([ctl, "--user", "show-environment"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return ctl if r.returncode == 0 else None


def service_text(vault: Path, env_file: Path, *, hata_bildir: bool = False, bakim_turu: bool = False) -> str:
    vault = Path(vault).resolve()
    launcher = vault / "bellek"
    on_fail = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    desc = "bellek gun ici bakim turu (kart + doktor)" if bakim_turu else "bellek gece LLM denetimi"
    flag = " --bakim" if bakim_turu else ""
    return (
        "[Unit]\n"
        f"Description={desc}\n"
        f"{on_fail}\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"TimeoutStartSec={timeout_start_sec()}\n"
        f"EnvironmentFile={_systemd_unit_arg(str(env_file))}\n"
        f"ExecStart={_systemd_unit_arg(str(launcher))} night --llm{flag} --vault {_systemd_unit_arg(str(vault).replace('$', '$$'))}\n"
    )


def bakim_saat(saat: str) -> str:
    """S-125: gün içi bakım turu gece turundan 12 saat sonra (03:30 → 15:30)."""
    hh, mm = validate_saat(saat).split(":")
    return f"{(int(hh) + 12) % 24:02d}:{mm}"


def bakim_service_path() -> Path:
    return systemd_user_dir() / BAKIM_SERVICE


def bakim_timer_path() -> Path:
    return systemd_user_dir() / BAKIM_TIMER


def install_bakim(root: Path, env_file: Path, saat: str, warnings: list[str]) -> str | None:
    """Gün içi bakım turunu (yalnız kart + doktor bakımı) systemd --user ile kurar; kurulamazsa None.
    Yalnız Linux/systemd: Windows/macOS'ta tek gece turu kalır (uyarı)."""
    ctl = systemd_available()
    if not ctl:
        warnings.append("gün içi bakım turu yalnız systemd --user ile kurulur; tek gece turu kaldı")
        return None
    sp, tp = bakim_service_path(), bakim_timer_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    hata_bildir = (sp.parent / "hata-bildir@.service").is_file()
    sp.write_text(service_text(root, env_file, hata_bildir=hata_bildir, bakim_turu=True), encoding="utf-8", newline="")
    tp.write_text(timer_text(saat, bakim_turu=True), encoding="utf-8", newline="")
    r1 = subprocess.run([ctl, "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    r2 = subprocess.run([ctl, "--user", "enable", "--now", BAKIM_TIMER], stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
    if r1.returncode == 0 and r2.returncode == 0:
        return saat
    uninstall_bakim()
    warnings.append("gün içi bakım turu etkinleştirilemedi (systemd --user)")
    return None


def uninstall_bakim() -> list[str]:
    removed: list[str] = []
    ctl = shutil.which("systemctl") if _PLATFORM.startswith("linux") else None
    sp, tp = bakim_service_path(), bakim_timer_path()
    if ctl and (sp.exists() or tp.exists()):
        subprocess.run([ctl, "--user", "disable", "--now", BAKIM_TIMER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for p in (tp, sp):
        if p.exists():
            p.unlink()
            removed.append(str(p))
    if ctl and removed:
        subprocess.run([ctl, "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return removed


def timer_text(saat: str, *, bakim_turu: bool = False) -> str:
    saat = validate_saat(saat)
    desc = "bellek gun ici bakim turu zamanlayicisi" if bakim_turu else "bellek gece LLM denetimi zamanlayicisi"
    return (
        "[Unit]\n"
        f"Description={desc}\n\n"
        "[Timer]\n"
        f"OnCalendar=*-*-* {saat}:00\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )


def load_env_file(path: Path) -> dict[str, str]:
    """`gece.env`'i (systemd EnvironmentFile biçimi, `_env_val` tırnaklaması) okur. Windows/macOS zamanlayıcısı
    ortamı `night --env-file` ile bundan yükler."""
    out: dict[str, str] = {}
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        key, sep, val = line.partition("=")
        if not sep or not _ENV_NAME_RE.match(key):
            raise GeceError(f"{path}:{n}: geçersiz satır")
        if len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            buf, i, body = [], 0, val[1:-1]
            while i < len(body):
                if body[i] == "\\" and i + 1 < len(body):
                    i += 1
                buf.append(body[i])
                i += 1
            val = "".join(buf)
        out[key] = val
    return out


def _env_yaz(ep: Path, lines: list[str]) -> None:
    """`gece.env`'i baştan yazar; kullanıcının elle koyduğu çağrı tavanı yeniden kurulumda silinmez."""
    try:
        tavan = load_env_file(ep).get("BELLEK_LLM_MAX_CALLS", "")
    except (OSError, ValueError, GeceError):
        tavan = ""
    if tavan.strip():
        lines = [*lines, f"BELLEK_LLM_MAX_CALLS={_env_val(tavan)}"]
    _write_private(ep, "\n".join(lines) + "\n")


def manual_command(vault: Path, env_file: Path, saat: str) -> str:
    vault = Path(vault).resolve()
    if not _PLATFORM.startswith("linux"):
        py = zamanlayici.win_python() if _PLATFORM == "win32" else sys.executable
        return (f'elle: "{py}" "{zamanlayici.motor_path(vault)}" night --llm --vault "{vault}" '
                f'--env-file "{env_file}"')
    hh, mm = validate_saat(saat).split(":")
    run = f"set -a; . {_systemd_arg(str(env_file))}; set +a; {_systemd_arg(str(vault / 'bellek'))} night --llm --vault {_systemd_arg(str(vault))}"
    return f"elle: sh -c '{run}'\ncron: {int(mm)} {int(hh)} * * * sh -c '{run}'"


def load_config() -> dict | None:
    try:
        data = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("enabled") is True else None


def detect_cli() -> str | None:
    """Otomatik CLI seçimi sırası: önce girişli `opencode`, sonra girişli `claude` (`agy` asla)."""
    return llm.detect_cli()


def _auto_cli(model: str) -> tuple[str | None, list[str]]:
    """S-108: önce girişli opencode (tek deneme çağrısıyla modeli doğrulanır), sonra girişli claude."""
    reasons: list[str] = []
    if llm.opencode_authenticated():
        try:
            llm.probe_cli("opencode", model)
            return "opencode", reasons
        except llm.LLMUnavailable as e:
            reasons.append(f"opencode modeli çalışmadı: {e}")
    if llm.claude_authenticated():  # giriş denetimi zaten tek deneme çağrısıdır
        if not model:
            return "claude", reasons
        try:
            llm.probe_cli("claude", model)
            return "claude", reasons
        except llm.LLMUnavailable as e:
            reasons.append(f"claude modeli çalışmadı: {e}")
    return None, reasons


def _service_path(cli: str, *more: str) -> str:
    """systemd --user PATH'i ~/.local/bin gibi dizinleri içermeyebilir: seçilen CLI'lerin ve Python'un dizinleri öne."""
    out: list[str] = []
    exes = [e for e in (shutil.which(c) for c in (cli, *more)) if e]
    if _PLATFORM == "win32":  # görev kullanıcı ortamını alır; yine de CLI ve Python dizini öne, sonra mevcut PATH
        rest = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d]
    else:
        rest = ["/usr/local/bin", "/usr/bin", "/bin"]
    for d in [os.path.dirname(e) for e in exes] + [os.path.dirname(sys.executable)] + rest:
        if d and d not in out:
            out.append(d)
    return (";" if _PLATFORM == "win32" else ":").join(out)


def _install_scheduler(root: Path, ep: Path, clean_saat: str, warnings: list[str]) -> str:
    # Çok cihazlı kasa (P3): uyduda zamanlayıcı kurulur ama turlar, bu cihaz yönetici olana dek atlanır.
    from . import tekil
    tk = tekil.karar(root, "gece")
    if not tk["izin"]:
        warnings.append(tk["neden"] + "; zamanlanmış turlar bu cihaz yönetici olana dek atlanır")
    if _PLATFORM in ("win32", "darwin") and os.environ.get("BELLEK_GECE_ZAMANLAYICI") == "0":
        warnings.append("BELLEK_GECE_ZAMANLAYICI=0: işletim sistemi zamanlayıcısı kurulmadı; elle çalıştırın")
        return "yok"
    if _PLATFORM == "win32":
        return zamanlayici.install_windows(root, ep, clean_saat, warnings)
    if _PLATFORM == "darwin":
        return zamanlayici.install_mac(root, ep, clean_saat, warnings)
    ctl = systemd_available()
    scheduler = "yok"
    if ctl:
        sp, tp = service_path(), timer_path()
        sp.parent.mkdir(parents=True, exist_ok=True)
        hata_bildir = (sp.parent / "hata-bildir@.service").is_file()
        sp.write_text(service_text(root, ep, hata_bildir=hata_bildir), encoding="utf-8", newline="")
        tp.write_text(timer_text(clean_saat), encoding="utf-8", newline="")
        r1 = subprocess.run([ctl, "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        r2 = subprocess.run([ctl, "--user", "enable", "--now", TIMER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if r1.returncode == 0 and r2.returncode == 0:
            scheduler = "systemd"
            # S-125: gün içi ikinci bakım turu (kart + doktor); gece turu tek başına uyarıları gidermeye yetmedi.
            install_bakim(root, ep, bakim_saat(clean_saat), warnings)
        else:
            subprocess.run([ctl, "--user", "disable", "--now", TIMER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([ctl, "--user", "reset-failed", TIMER, SERVICE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            sp.unlink(missing_ok=True)
            tp.unlink(missing_ok=True)
            subprocess.run([ctl, "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            warnings.append("systemd --user etkinleştirilemedi; elle zamanlayıcı kurun")
    return scheduler


def _check_variants(links: list[tuple[str, str]], warnings: list[str]) -> list[tuple[str, str]]:
    """S-126: opencode halkasının `#varyant`ı katalogda olmalı (yoksa kurulum hata verir); varyant verilmemişse
    kataloğun en yüksek eforu seçilir (uyarıyla görünür). Katalog okunamazsa deneme çağrısı sınar (opencode geçersiz
    varyantı "Variant unavailable" ile anında reddeder). claude halkasına dokunulmaz."""
    out: list[tuple[str, str]] = []
    for c, m in links:
        if c != "opencode" or not m:
            out.append((c, m))
            continue
        base, var = llm.split_variant(m)
        variants = llm.opencode_variants(base)
        if variants is None:
            out.append((c, m))
            continue
        if var and var not in variants:
            raise GeceError(f"halka opencode/{m}: '{var}' varyantı yok (katalogda: {', '.join(variants) or 'varyant yok'})")
        if not var and variants:
            top = llm.highest_variant(variants)
            warnings.append(f"halka opencode/{base}: varyant verilmedi, en yüksek efor seçildi: #{top}")
            m = f"{base}#{top}"
        out.append((c, m))
    return list(dict.fromkeys(out))


def validate_timeout(timeout: int | None) -> int | None:
    if timeout is None:
        return None
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not (1 <= timeout <= 3600):
        raise GeceError("--timeout 1-3600 arası tamsayı saniye olmalı")
    return timeout


def _install_chain(root: Path, zincir: str, clean_saat: str, now: str, timeout: int | None = None) -> dict:
    """Yedek zinciri kurulumu: her halka bir deneme çağrısıyla sınanır (gece her biri gerekirse denenecek);
    düşen halka uyarıdır, hiçbiri çalışmıyorsa kurulmaz (her gece başarısız olacak zamanlayıcı kurulmaz)."""
    try:
        links = llm.parse_chain(zincir)
    except llm.LLMUnavailable as e:
        raise GeceError(str(e)) from None
    if not links:
        raise GeceError("--zincir boş (biçim: cli:model, cli:model; örn. opencode:hesap/model, claude:sonnet)")
    for c, m in links:
        if m and not _TOKEN_RE.match(m):
            raise GeceError(f"--zincir modeli boşluk veya denetim karakteri içeremez: {m!r}")
    warnings: list[str] = []
    links = _check_variants(links, warnings)
    ok: list[str] = []
    for c, m in links:
        label = f"{c}/{m}" if m else c
        if not shutil.which(c):
            warnings.append(f"halka {label}: {c} bulunamadı (PATH'te yok)")
            continue
        try:
            llm.probe_cli(c, m)
            ok.append(label)
        except llm.LLMUnavailable as e:
            if c == "opencode" and "variant unavailable" in str(e).lower():
                # Geçersiz varyant her gece aynı hatayı verir: sessizce listede bırakılmaz (S-126).
                raise GeceError(f"halka {label}: geçersiz varyant — {e}") from None
            warnings.append(f"halka {label} deneme çağrısında düştü: {e} (listede kalır, gece yine denenir)")
    if not ok:
        raise GeceError("zincirin hiçbir halkası çalışmadı: " + "; ".join(warnings))
    prev_cfg = load_config()
    ep = env_path()
    manual = manual_command(root, ep, clean_saat)
    raw = ",".join(f"{c}:{m}" if m else c for c, m in links)
    clis = list(dict.fromkeys(c for c, _ in links))
    env_lines = [f"BELLEK_LLM_ZINCIR={_env_val(raw)}", f"PATH={_env_val(_service_path(*clis))}"]
    if timeout is not None:
        env_lines.append(f"BELLEK_LLM_TIMEOUT={timeout}")
    _env_yaz(ep, env_lines)
    _cleanup_managed_key(cfg=prev_cfg)
    scheduler = _install_scheduler(root, ep, clean_saat, warnings)
    first_c, first_m = links[0]
    cfg = {"enabled": True, "vault": str(root), "backend": "cli", "cli": first_c, "base_host": None,
           "base_scheme": None, "model": first_m or None, "zincir": [f"{c}/{m}" if m else c for c, m in links],
           "zincir_calisan": ok, "auth": "cli", "provider": None, "key_file": None, "key_managed": False,
           "saat": clean_saat, "env_file": str(ep), "scheduler": scheduler, "installed": now}
    if timeout is not None:
        cfg["timeout"] = timeout
    _write_private(config_path(), json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return {**cfg, "warnings": warnings, "manual": manual}


def install(root: Path, *, base: str | None = None, cli: str | None = None, model: str | None = None,
            key_env: str | None = None, key_file: str | None = None, provider: str | None = None,
            saat: str | None = None, now: str = "", zincir: str | None = None,
            timeout: int | None = None) -> dict:
    """0600 ayar/ortam dosyalarını (ve varsa systemd --user zamanlayıcısını) kurar."""
    root = Path(root).resolve()
    clean_saat = validate_saat(saat)
    clean_timeout = validate_timeout(timeout)
    if zincir is not None:
        if cli or model or base or key_env or key_file or provider:
            raise GeceError("--zincir ile --cli/--model/--base/--key-env/--key-file/--provider birlikte kullanılamaz "
                            "(her halka kendi cli:model değerini taşır)")
        return _install_chain(root, zincir, clean_saat, now, timeout=clean_timeout)
    if model is not None:
        model = model.strip()
        if not model or not _TOKEN_RE.match(model):
            raise GeceError("--model boşluk veya denetim karakteri içeremez")

    warnings: list[str] = []
    sources = [x for x in (key_env, key_file, provider) if x]
    if cli is not None:
        cli = cli.strip().lower()
        if cli not in llm.CLI_BACKENDS:
            raise GeceError(f"--cli yalnız {', '.join(llm.CLI_BACKENDS)} olabilir (agy kapsam dışı)")
        if base or sources:
            raise GeceError("--cli ile --base/--key-env/--key-file/--provider birlikte kullanılamaz")

    prev_cfg = load_config()
    ep = env_path()
    manual = manual_command(root, ep, clean_saat)

    if not base:
        if sources:
            raise GeceError("--key-env/--key-file/--provider yalnız --base ile kullanılır")
        hint = "başka model için --model sağlayıcı/model verin"
        if cli:
            if not shutil.which(cli):
                raise GeceError(f"{cli} bulunamadı (PATH'te yok)")
            try:
                llm.probe_cli(cli, model or "")
            except llm.LLMUnavailable as e:
                raise GeceError(f"{cli} deneme çağrısı başarısız: {e}; {hint}") from None
            chosen_cli = cli
        else:
            chosen_cli, reasons = _auto_cli(model or "")
            if not chosen_cli:
                raise GeceError(
                    "çalışan OpenCode ya da Claude Code girişi bulunamadı"
                    + (f" ({'; '.join(reasons)})" if reasons else "")
                    + "; birine giriş yapın, --cli opencode|claude --model sağlayıcı/model ile zorlayın "
                    "ya da --base <URL> ile uç nokta verin"
                )
            if chosen_cli == "opencode" and not model and llm.claude_authenticated():
                # S-122: iki girişli CLI varsa bayraksız kurulum yedek zinciri kurar: biri kota/hatayla düşerse gece
                # LLM'i yine çalışır (kullanıcı tercihi: "gece llm i mutlaka çalışsın"). Yalnız deneme çağrısından
                # geçen CLI'ler eklenir; açıkça --cli/--model verilirse tek CLI kalır.
                return _install_chain(root, "opencode, claude", clean_saat, now, timeout=clean_timeout)
            if reasons:
                warnings.append(f"{'; '.join(reasons)} → {chosen_cli} seçildi "
                                f"(opencode için: bellek gece kur --cli opencode --model sağlayıcı/model)")
        env_lines = [f"BELLEK_LLM_CLI={_env_val(chosen_cli)}", f"PATH={_env_val(_service_path(chosen_cli))}"]
        if model:
            env_lines.append(f"BELLEK_LLM_MODEL={_env_val(model)}")
        if clean_timeout is not None:
            env_lines.append(f"BELLEK_LLM_TIMEOUT={clean_timeout}")
        _env_yaz(ep, env_lines)
        _cleanup_managed_key(cfg=prev_cfg)
        scheduler = _install_scheduler(root, ep, clean_saat, warnings)
        cfg = {
            "enabled": True,
            "vault": str(root),
            "backend": "cli",
            "cli": chosen_cli,
            "base_host": None,
            "base_scheme": None,
            "model": model,
            "auth": "cli",
            "provider": None,
            "key_file": None,
            "key_managed": False,
            "saat": clean_saat,
            "env_file": str(ep),
            "scheduler": scheduler,
            "installed": now,
        }
        if clean_timeout is not None:
            cfg["timeout"] = clean_timeout
        _write_private(config_path(), json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        return {**cfg, "warnings": warnings, "manual": manual}

    clean_base, scheme, host = parse_base_url(base)
    if len(sources) > 1:
        raise GeceError("yalnız bir anahtar kaynağı verin: --key-env, --key-file ya da --provider")
    if not sources:
        raise GeceError("anahtar kaynağı gerekli: --key-env AD, --key-file YOL ya da --provider HESAP")

    env_lines = [f"BELLEK_LLM_BASE={_env_val(clean_base)}"]
    if model:
        env_lines.append(f"BELLEK_LLM_MODEL={_env_val(model)}")
    if clean_timeout is not None:
        env_lines.append(f"BELLEK_LLM_TIMEOUT={clean_timeout}")

    auth_kind = ""
    key_managed = False
    stored_provider = None
    stored_key_file = None

    if key_env:
        if not _ENV_NAME_RE.match(key_env):
            raise GeceError(f"--key-env geçersiz ortam değişkeni adı: {key_env!r}")
        val = os.environ.get(key_env, "").strip()
        if not val:
            raise GeceError(f"--key-env ortam değişkeni tanımsız veya boş: {key_env}")
        if any(c in val for c in ("\r", "\n", "\x00")):
            raise GeceError("--key-env değeri satır sonu içeremez")
        kp = default_key_path()
        _write_private(kp, val + "\n")
        _write_private(managed_key_marker_path(), "1\n")
        env_lines.append(f"BELLEK_LLM_KEY_FILE={_env_val(str(kp))}")
        auth_kind = "key_env"
        key_managed = True
        stored_key_file = str(kp)
    elif key_file:
        kp = Path(key_file).expanduser().resolve()
        if gate.inside_vault(root, str(kp)):
            raise GeceError("anahtar dosyası vault içinde olamaz (gizlilik/D2)")
        if not kp.is_file():
            raise GeceError(f"anahtar dosyası bulunamadı: {kp}")
        try:
            content = kp.read_text(encoding="utf-8").strip()
        except OSError as e:
            raise GeceError(f"anahtar dosyası okunamadı: {e}") from None
        if not content:
            raise GeceError(f"anahtar dosyası boş: {kp}")
        if bakim.enabled():
            mode = stat.S_IMODE(kp.stat().st_mode)
            if mode & 0o077:
                warnings.append(f"uyarı: {kp} izinleri gevşek ({oct(mode)}); chmod 600 önerilir")
        env_lines.append(f"BELLEK_LLM_KEY_FILE={_env_val(str(kp))}")
        auth_kind = "key_file"
        stored_key_file = str(kp)
    else:
        prov = (provider or "").strip()
        if not prov or not _TOKEN_RE.match(prov):
            raise GeceError("--provider geçersiz hesap adı")
        env_lines.append(f"BELLEK_LLM_PROVIDER={_env_val(prov)}")
        auth_kind = "provider"
        stored_provider = prov

    _env_yaz(ep, env_lines)
    if not key_managed:
        _cleanup_managed_key(keep_path=Path(stored_key_file) if stored_key_file else None, cfg=prev_cfg)
    scheduler = _install_scheduler(root, ep, clean_saat, warnings)

    cfg = {
        "enabled": True,
        "vault": str(root),
        "backend": "endpoint",
        "cli": None,
        "base_host": host,
        "base_scheme": scheme,
        "model": model,
        "auth": auth_kind,
        "provider": stored_provider,
        "key_file": stored_key_file,
        "key_managed": key_managed,
        "saat": clean_saat,
        "env_file": str(ep),
        "scheduler": scheduler,
        "installed": now,
    }
    if clean_timeout is not None:
        cfg["timeout"] = clean_timeout
    _write_private(config_path(), json.dumps(cfg, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return {**cfg, "warnings": warnings, "manual": manual}


def next_run(cfg: dict | None) -> str | None:
    """systemd timer kuruluysa sonraki çalışma zamanını döndürür (yoksa None). Görev Zamanlayıcısı/launchd için
    kurulu saatten yerel saatle hesaplanır."""
    if cfg and cfg.get("scheduler") in ("schtasks", "launchd") and cfg.get("saat"):
        from datetime import datetime
        return zamanlayici.next_local(validate_saat(cfg["saat"]), datetime.now())
    if not cfg or cfg.get("scheduler") != "systemd" or not timer_path().exists():
        return None
    ctl = systemd_available()
    if not ctl:
        return None
    try:
        r = subprocess.run(
            [ctl, "--user", "show", TIMER, "-p", "NextElapseUSecRealtime", "--value"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return None
    val = r.stdout.strip()
    return val if val and val not in ("n/a", "0", "-") else None


def load_last_run(root: Path | None) -> dict | None:
    if root is None:
        return None
    p = Path(root) / STATUS_REL
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _update_dikkat_gece_hata(root: Path, now: str, failed: bool) -> None:
    """`.index/dikkat.json` içindeki `gece_hata` alanını günceller (var olan denetim sayılarını korur)."""
    p = Path(root) / DIKKAT_REL
    data: dict = {"ts": now, "ders_sorun": 0, "ders_baseline": None, "karar_suphe": 0}
    try:
        cur = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(cur, dict) and isinstance(cur.get("ts"), str):
            data.update(cur)
    except (OSError, ValueError):
        pass
    if failed:
        data["gece_hata"] = True
    else:
        data.pop("gece_hata", None)
    _write_private(p, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def record_run(root: Path, now: str, *, ok: bool, error: str = "", detail: dict | None = None,
               bakim: bool = False) -> dict:
    """`night --llm` son çalışma sonucunu `.index/gece-durum.json`'a (gün içi bakım turu `--bakim`:
    `.index/bakim-durum.json`) yazar ve `.index/dikkat.json`'ı günceller."""
    root = Path(root)
    entry = {
        "ts": now,
        "ok": bool(ok),
        "error": (error or "")[:200],
        **(detail or {}),
    }
    rel = BAKIM_STATUS_REL if bakim else STATUS_REL
    _write_private(root / rel, json.dumps(entry, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    if ok and bakim:
        return entry  # başarılı bakım turu gece turunun hatasını örtmez (yinelenme denetimi o turda)
    _update_dikkat_gece_hata(root, now, failed=not ok)
    return entry


def record_skip(root: Path, now: str, *, bakim: bool, reason: str) -> None:
    """S-126: tur, öteki LLM turu sürdüğü için atlandı. Son sonuç (ok/hata) korunur; yalnız `son_atlama` eklenir."""
    p = Path(root) / (BAKIM_STATUS_REL if bakim else STATUS_REL)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["son_atlama"] = {"ts": now, "neden": reason[:200]}
    _write_private(p, json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def timeout_start_sec() -> str:
    """S-126: systemd güvenlik ağı — kod içi süre sınırı (gece_azami_sure_saat) + 1 saat; Type=oneshot'ta varsayılan
    sınırsızdır, takılan bir tur ertesi turla çakışabilirdi."""
    from . import constants as C
    return f"{int(C.get('gece_azami_sure_saat')) + 1}h"


def load_last_bakim(root: Path | None) -> dict | None:
    if root is None:
        return None
    try:
        data = json.loads((Path(root) / BAKIM_STATUS_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def bakim_next_run() -> str | None:
    """Gün içi bakım zamanlayıcısı kuruluysa sonraki çalışma (systemd); değilse None."""
    if not bakim_timer_path().exists():
        return None
    ctl = systemd_available()
    if not ctl:
        return None
    try:
        r = subprocess.run([ctl, "--user", "show", BAKIM_TIMER, "-p", "NextElapseUSecRealtime", "--value"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    val = r.stdout.strip() if r.returncode == 0 else ""
    return val if val and val not in ("n/a", "0", "-") else None


def bakim_timer_saat() -> str | None:
    try:
        txt = bakim_timer_path().read_text(encoding="utf-8")
    except OSError:
        return None
    m = re.search(r"OnCalendar=\*-\*-\* (\d{2}:\d{2}):00", txt)
    return m.group(1) if m else None


def clear_dikkat_error(root: Path | None, now: str = "") -> None:
    if root is None:
        return
    p = Path(root) / DIKKAT_REL
    if not p.is_file():
        return
    try:
        cur = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    if isinstance(cur, dict) and cur.get("gece_hata"):
        _update_dikkat_gece_hata(Path(root), now or str(cur.get("ts") or ""), failed=False)


def status(root: Path | None = None) -> dict:
    cfg = load_config()
    vroot = Path(root).resolve() if root else (Path(cfg["vault"]) if cfg and cfg.get("vault") else None)
    last = load_last_run(vroot)
    if cfg is None:
        return {"enabled": False, "backend": None, "cli": None, "base_host": None, "model": None, "scheduler": "yok",
                "saat": None, "next_run": None, "last_run": last, "config": str(config_path()), "tekil": _tekil(vroot)}
    backend = cfg.get("backend") or ("cli" if cfg.get("cli") else "endpoint")
    return {
        "enabled": True,
        "backend": backend,
        "cli": cfg.get("cli"),
        "base_host": cfg.get("base_host"),
        "model": cfg.get("model"),
        "zincir": cfg.get("zincir") or [],
        "auth": cfg.get("auth"),
        "provider": cfg.get("provider"),
        "scheduler": cfg.get("scheduler", "yok"),
        "saat": cfg.get("saat"),
        "next_run": next_run(cfg),
        "last_run": last,
        "config": str(config_path()),
        "env_file": cfg.get("env_file"),
        "vault": cfg.get("vault"),
        "bakim_saat": bakim_timer_saat(),
        "bakim_next_run": bakim_next_run(),
        "bakim_last_run": load_last_bakim(vroot),
        "tekil": _tekil(vroot),
    }


def _tekil(vroot: Path | None) -> dict:
    """P3: bu cihaz tekil işleri çalıştırır mı (yönetici seçilmemişse rol "")."""
    if vroot is None:
        return {"izin": True, "rol": "", "yonetici": None, "neden": ""}
    from . import tekil
    return tekil.karar(vroot, "gece")


def uninstall(root: Path | None = None, now: str = "") -> dict:
    cfg = load_config()
    vroot = Path(root).resolve() if root else (Path(cfg["vault"]) if cfg and cfg.get("vault") else None)
    removed: list[str] = []
    sp, tp = service_path(), timer_path()
    wants = systemd_user_dir() / "timers.target.wants" / TIMER
    managed_units = (
        sp.exists() or tp.exists() or wants.is_symlink() or wants.exists()
        or bool(cfg and cfg.get("scheduler") == "systemd")
    )
    if _PLATFORM == "win32" and (cfg is None or cfg.get("scheduler") == "schtasks"):
        removed.extend(zamanlayici.uninstall_windows())
    if _PLATFORM == "darwin":
        removed.extend(zamanlayici.uninstall_mac())
    ctl = shutil.which("systemctl") if _PLATFORM.startswith("linux") else None
    if managed_units and ctl:
        subprocess.run([ctl, "--user", "disable", "--now", TIMER], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([ctl, "--user", "stop", SERVICE], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    removed.extend(uninstall_bakim())
    for p in (tp, sp, env_path(), config_path()):
        if p.exists():
            p.unlink()
            removed.append(str(p))
    removed.extend(_cleanup_managed_key(cfg=cfg))
    if managed_units and ctl:
        subprocess.run([ctl, "--user", "daemon-reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    clear_dikkat_error(vroot, now=now)
    return {"removed": removed}
