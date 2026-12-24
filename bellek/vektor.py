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
from dataclasses import dataclass
from pathlib import Path
from . import _io, derleme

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


LOOPBACK = "127.0.0.1"  # TCP taşıması yalnız geri döngü adresine bağlanır/bağlar; ağ arayüzü asla
# Windows'ta dinlenmeyen yerel porta bağlanma ~2,03 sn sürüyor (win11-test, 5/5 ölçüm): bağlanmadan önce uç nokta
# dosyası ve sunucu sürecinin canlılığı denetlenir, bağlanma süresi de bu sınırla kesilir.
CONNECT_TIMEOUT = 0.3


def tcp_mode() -> bool:
    """Taşıma: POSIX'te UNIX soketi; Windows'ta (CPython'da `socket.AF_UNIX` yok, Win11'de ölçüldü) yerel TCP +
    uç nokta dosyası (port, anahtar, pid). `BELLEK_VEKTOR_TCP=1` aynı TCP yolunu Linux'ta sınamak içindir."""
    return os.name == "nt" or os.environ.get("BELLEK_VEKTOR_TCP") == "1"


def supported() -> bool:
    """Vektör araması bu platformda çalışabilir mi? POSIX: UNIX soketi gerekir. Windows: yerel TCP (0.57.0)."""
    return os.name == "nt" or hasattr(socket, "AF_UNIX")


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


def ozel_dizin(d: Path) -> bool:
    """Soket dizinini 0700 kurar ve gerçekten bize ait, başkasına kapalı olduğunu doğrular. `XDG_RUNTIME_DIR` yoksa
    (macOS her zaman, bazı Linux oturumları) dizin herkesin yazabildiği `/tmp` altındadır: başka bir yerel kullanıcı
    `/tmp/bellek-<uid>`'yi önceden açarsa `exist_ok` onu kabul ederdi; soketi değiştirip arama sonucunu (ajan
    bağlamına giren metin) o verirdi. Sembolik bağ, başkasının dizini ya da grup/diğer izni varsa False."""
    try:
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not hasattr(os, "getuid"):
            return d.is_dir()
        import stat
        st = os.lstat(d)
        return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not (st.st_mode & 0o077)
    except OSError:
        return False


def socket_path(root: Path) -> Path:
    """Vault başına bir soket; kullanıcıya özel çalışma dizininde (unix soket yolu ≤108 karakter)."""
    run = os.environ.get("XDG_RUNTIME_DIR", "")
    h = hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:16]
    name = f"bellek-vektor-{h}.sock"
    # sun_path sınırı (NUL dahil): Linux 108, macOS/BSD 104. Aşan XDG_RUNTIME_DIR yolu bind'de düşerdi.
    limit = 107 if sys.platform.startswith("linux") else 103
    # Bize ait olmayan ya da herkesin yazabildiği XDG_RUNTIME_DIR (ör. bazı WSLg kurulumları 0777) kullanılmaz:
    # aşağıdaki özel dizine düşülür; yoksa `ozel_dizin` denetimi vektör aramasını orada bütünüyle kapatırdı.
    if run and os.path.isabs(run) and os.path.isdir(run) and len(os.fsencode(os.path.join(run, name))) <= limit \
            and ozel_dizin(Path(run)):
        base = Path(run)
    elif hasattr(os, "getuid"):
        base = Path("/tmp") / f"bellek-{os.getuid()}"
    else:  # Windows: uid yok; geçici dizin zaten kullanıcıya özeldir (soket orada kullanılmaz, yalnız durumda yazılır)
        import tempfile
        base = Path(tempfile.gettempdir()) / "bellek"
    return base / name


def log_path(root: Path) -> Path:
    """Sunucu günlüğü. Windows'ta vault dışında (uç nokta dosyasının yanında): sunucunun açık tuttuğu günlük, vault
    klasörünün silinmesini engellerdi (açık dosya Windows'ta silinemez)."""
    if os.name == "nt":
        return socket_path(root).with_suffix(".log")
    return Path(root) / ".index" / "vektor-sunucu.log"


def endpoint_path(root: Path) -> Path:
    """TCP taşımasında sunucunun yazdığı uç nokta dosyası: {"port", "token", "pid"} (kullanıcıya özel dizinde, 0600)."""
    return socket_path(root).with_suffix(".port")


def read_endpoint(root: Path) -> dict | None:
    return read_endpoint_file(endpoint_path(root))


def read_endpoint_file(path: Path) -> dict | None:
    """Uç nokta dosyasını doğrulayarak okur; bozuk/eksik alan ya da dosya yoksa None."""
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    port, token, pid = d.get("port"), d.get("token"), d.get("pid")
    if not (isinstance(port, int) and 0 < port < 65536 and isinstance(token, str) and len(token) >= 16
            and isinstance(pid, int) and pid > 0):
        return None
    return d


def pid_alive(pid: int) -> bool:
    """Süreç yaşıyor mu? Windows'ta `os.kill(pid, 0)` süreci SONLANDIRIR; orada OpenProcess + GetExitCodeProcess."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # erişim reddi: süreç var (başka kullanıcının)
        try:
            code = wintypes.DWORD()
            if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            k32.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


@dataclass
class SearchTrace:
    """Tek çağrıya özel. Arama yapılamazsa nedeni taşır, sorgu veya sunucu metni içermez."""
    failure: str = "unavailable"


def connect(root: Path, timeout: float) -> tuple[socket.socket, str | None] | None:
    """Sunucuya bağlı soket ve (TCP'de) istek anahtarı; sunucu yoksa hızlıca None (kanca bütçesi)."""
    if tcp_mode():
        ep = read_endpoint(root)
        if ep is None or not pid_alive(ep["pid"]):
            return None
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(min(timeout, CONNECT_TIMEOUT))
        try:
            s.connect((LOOPBACK, ep["port"]))
        except OSError as exc:
            s.close()
            if isinstance(exc, TimeoutError):
                raise
            return None
        s.settimeout(timeout)
        return s, ep["token"]
    if not ozel_dizin(socket_path(root).parent):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(socket_path(root)))
    except OSError as exc:
        s.close()
        if isinstance(exc, TimeoutError):
            raise
        return None
    return s, None


def request(root: Path, req: dict, timeout: float, *, trace: SearchTrace | None = None) -> dict | None:
    """Sunucuya tek istek. Bağlanamazsa, zaman aşarsa, yanıt bozuksa ya da platform desteklemiyorsa None."""
    if not supported():
        return None
    s = None
    try:
        got = connect(root, timeout)
        if got is None:
            return None
        s, token = got
        msg = {"v": PROTOCOL, **req}
        if token is not None:
            msg["t"] = token
        s.sendall((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(1 << 16)
            if not chunk:
                return None
            buf += chunk
        resp = json.loads(buf)
        if isinstance(resp, dict):
            return resp
        if trace is not None:
            trace.failure = "invalid_response"
    except TimeoutError:
        if trace is not None:
            trace.failure = "timeout"
    except ValueError:
        if trace is not None:
            trace.failure = "invalid_response"
    except (OSError, AttributeError):
        return None
    finally:
        if s is not None:
            s.close()
    return None


def _spawn_lock(root: Path) -> Path:
    return socket_path(root).with_suffix(".spawn")


# Başlatma kaydı bu süre boyunca "hazırlanıyor" kanıtı sayılır; `spawn` da aynı süre içinde yeniden denemez.
STARTING_S = 60


def spawn(root: Path, cfg: dict) -> bool:
    """Sunucuyu arka planda başlatır. Son 60 sn içinde başlatma denendiyse tekrar denemez (kanca fırtınası olmasın)."""
    lock = _spawn_lock(root)
    try:
        if not ozel_dizin(lock.parent):
            return False
        if lock.exists() and time.time() - lock.stat().st_mtime < STARTING_S:
            return False
        lock.write_text(str(os.getpid()), encoding="utf-8", newline="")
    except OSError:
        return False
    motor = Path(__file__).resolve().parent.parent
    env = {**os.environ, "PYTHONPATH": str(motor), "BELLEK_VEKTOR": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    if motor == (Path(root) / derleme.MOTOR_REL).resolve():
        derleme.yabancilari_sil(motor)  # S-191: sunucunun Python'u farklıysa onun kopyalarını kimse denetlemez
    try:
        log_path(root).parent.mkdir(parents=True, exist_ok=True)
        log = open(log_path(root), "ab")
    except OSError:
        log = subprocess.DEVNULL
    cmd = [cfg["python"], "-m", "bellek", "vektor", "serve", "--vault", str(Path(root).resolve())]
    try:
        if os.name == "nt":  # çalışma dizini vault dışında: süreç dizini Windows'ta klasör silmeyi engeller
            log_path(root).parent.mkdir(parents=True, exist_ok=True)
            proc = _popen_detached_windows(cmd, log, env, str(socket_path(root).parent))
        else:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=str(motor),
                                    start_new_session=True, close_fds=True)
        _spawn_kaydi(lock, getattr(proc, "pid", None))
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


def _spawn_kaydi(lock: Path, pid) -> None:
    """Başlatma kaydına başlatılan sunucu sürecinin kimliğini ekler: "<başlatan> <sunucu>". Kayıt yazılamazsa
    başlatma yine geçerlidir; yalnız `starting()` o süreci hazırlanan sunucu olarak tanıyamaz."""
    if not isinstance(pid, int) or pid <= 0:
        return
    try:
        lock.write_text(f"{os.getpid()} {pid}", encoding="utf-8", newline="")
    except OSError:
        pass


# Geçerli süreç kimliği aralığı: Linux'ta en çok 2**22, Windows'ta DWORD. Dışındaki değer işletim sistemine sorulmaz.
_PID_MAX = 2**31 - 1


def _sunucu_sureci(pid: int, root: Path) -> bool:
    """`pid` bu kasanın yaşayan `vektor serve` süreci mi? Linux'ta komut satırında `vektor serve` ve bu kasanın
    `--vault` yolu da aranır (yeniden kullanılan kimlik ya da başka kasanın sunucusu kanıt sayılmaz)."""
    if not 0 < pid <= _PID_MAX or pid == os.getpid():
        return False
    try:
        if not pid_alive(pid):
            return False
    except (OSError, OverflowError, ValueError):
        return False
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
    except OSError:
        return True  # /proc yok (macOS, Windows): yalnız canlılık denetlenir
    try:
        vault = os.fsencode(str(Path(root).resolve()))
    except (OSError, ValueError):
        return False
    return (b"vektor" in argv and b"serve" in argv and b"--vault" in argv
            and argv.index(b"--vault") + 1 < len(argv) and argv[argv.index(b"--vault") + 1] == vault)


def starting(root: Path) -> bool:
    """Bu kasa için başlatılmış ve hâlâ hazırlanan bir sunucu var mı? Yalnız taze bir başlatma dosyası yetmez:
    dosyada kayıtlı sunucu süreci de yaşıyor olmalı. Kayıt `STARTING_S` saniyeden eskiyse, süreç ölmüşse, kimlik
    geçersizse ya da yoksa False (gerçek erişim sorunu). Hiçbir durumda hata fırlatmaz: arama sözcüksel sürer."""
    try:
        lock = _spawn_lock(root)
        age = time.time() - lock.stat().st_mtime
        parts = lock.read_text(encoding="utf-8").split()
        if not 0 <= age < STARTING_S or len(parts) != 2 or not parts[1].isdigit() or len(parts[1]) > 10:
            return False
        pid = int(parts[1])
        return 0 < pid <= _PID_MAX and pid != os.getpid() and _sunucu_sureci(pid, root)
    except Exception:  # noqa: BLE001 — kanca yolunda fail-open: durum kodu yanlışsa bile arama sürmeli
        return False


_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000


def _popen_detached_windows(cmd: list[str], log, env: dict, cwd: str):
    """Windows: konsolsuz, ayrı süreç grubu. Ajan kancayı "kapanınca öldür" iş nesnesinde (job) çalıştırıyorsa sunucu
    kancayla ölmesin diye işten kopar; iş kopmaya izin vermezse (erişim reddi) kopmadan başlatılır."""
    flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    kw = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, cwd=cwd, close_fds=True)
    try:
        return subprocess.Popen(cmd, creationflags=flags | _CREATE_BREAKAWAY_FROM_JOB, **kw)
    except OSError:
        return subprocess.Popen(cmd, creationflags=flags, **kw)


def venv_python(venv: Path) -> Path:
    """Sanal ortamın yorumlayıcısı: Windows'ta `Scripts\\python.exe`, POSIX'te `bin/python`."""
    return venv / "Scripts" / "python.exe" if os.name == "nt" else venv / "bin" / "python"


def search(root: Path, query: str, ids: list[str], tau: float, k: int, timeout: float, *,
           trace: SearchTrace | None = None) -> list[tuple[str, float]] | None:
    """`ids` içinden sorguya benzerliği ≥ tau olan en çok k kayıt, benzerliğe göre azalan. Kullanılamazsa None."""
    trace = trace or SearchTrace()
    if not ids or k <= 0:
        trace.failure = "skipped"
        return None
    cfg = load_config()
    if cfg is None or not enabled(root):
        # vector=True istense bile cihaz/kasa ayarı kapalıysa sunucuya hiç istek gitmez.
        trace.failure = "disabled"
        return None
    trace.failure = "unavailable"
    resp = request(root, {"op": "search", "query": query, "ids": ids, "tau": tau, "k": k}, timeout, trace=trace)
    if resp is None:
        # Zaman aşımında meşgul sunucuya ikinci bir süreç ekleme. Bağlantı yoksa: ya bu çağrı sunucuyu başlatır
        # ya da az önce başlatılmış (ör. oturum açılış kancası) ve hâlâ hazırlanan bir süreç vardır; ikisi de
        # `starting`. İkisi de değilse gerçek erişim sorunu (`unavailable`).
        if trace.failure == "unavailable" and (spawn(root, cfg) or starting(root)):
            trace.failure = "starting"
        return None
    hits = resp.get("hits")
    if "error" in resp or not isinstance(hits, list) or len(hits) > k:
        trace.failure = "invalid_response"
        return None
    out = []
    # Sunucu kosinüs benzerliğini altı ondalığa yuvarlar. Geçersiz bir satırı boş yanıt gibi sayma.
    for h in hits:
        if not (isinstance(h, list) and len(h) == 2 and isinstance(h[0], str) and h[0] in ids
                and type(h[1]) in (int, float) and tau - 1e-6 <= h[1] <= 1.000001):
            trace.failure = "invalid_response"
            return None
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
    from . import vcredist
    if vcredist.eksik():  # ~450 MB indirmeden önce: onnxruntime bu kitaplık olmadan yüklenemez (temiz Win11'de ölçüldü)
        return {"ok": False, "stage": "vcredist", "device": device, "reason": vcredist.NEDEN}
    py = python or sys.executable
    venv = data_dir() / "venv"
    vpy = venv_python(venv)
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
    env = {**os.environ, "PYTHONPATH": motor, "BELLEK_VEKTOR": "1", "PYTHONDONTWRITEBYTECODE": "1"}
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
