"""agy'yi dosya düzeyinde yalıtır (bubblewrap). Aynı dosya bellek'te ve telegram-yonlendirici'de durur: ikisini birlikte
değiştirin.

Neden: agy'nin `--sandbox`ı yalnız kabuğu kapatır; dosya araçları ve "sandbox dışında çalıştır" isteği sormadan bütün ev
dizinini okur. Burada süreç yalnız proje klasörünü, kendi girişini (`~/.gemini`) ve sistem programlarını görür. Git ayarı ve
kancaları, ajan ayarları ve agy'nin ayarı salt okunurdur; içeride YENİ açılan ayar ve Git dizinleri iş bitince ayıklanır
(`Kafes.bitir`): içeride yazılan bir ayar sonradan dışarıda komut çalıştıramasın.

Kalan açıklık: ağ açıktır (agy modele bağlanmak zorunda), agy'nin girişi ve eski konuşmaları içeriden görünür.
bwrap yoksa agy hiç başlatılmaz (`KafesHatasi`).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import threading
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows: agy_kafes yalnız Linux'ta (bwrap) çalışır ama modül her platformda içe aktarılır
    fcntl = None

O_BINARY = getattr(os, "O_BINARY", 0)  # Windows metin kipi LF→CRLF çevirmesin


class KafesHatasi(RuntimeError):
    """agy yalıtılamıyor; iş başlatılmadı."""


class KafesMesgul(KafesHatasi):
    """Başka bir agy kafesi çalışıyor: çağıran bekleyip yeniden deneyebilir."""


class Kesildi(BaseException):
    """Kafesli agy çalışırken süreç kesildi (SIGTERM/SIGHUP); temizlik bitince çıkış yapılır."""

    def __init__(self, sig: int):
        super().__init__(f"kesildi (sinyal {sig})")
        self.sig = sig


BWRAP_YOK = ("agy başlatılmadı: dosya yalıtımı için bubblewrap (bwrap) gerekir ve bu cihazda yok. Linux'ta `bubblewrap` "
             "paketini kurun ya da işi başka bir modele verin.")
GIRIS_YOK = ("agy yalıtılmış ortamda girişli değil (not signed in); iş başlatılmadı. Bir terminalde `SSH_TTY=1 agy login` çalıştırın: giriş "
             "anahtarlık yerine agy'nin kendi dosyasına yazılır (anahtarlık yalıtım içinden açılmaz).")
KARANTINA = ".agy-karantina"
_YASAK_KOK = {"/", "/tmp", "/var", "/var/tmp", "/home", "/root", "/mnt", "/media", "/srv", "/opt"}
_YASAK_ALT = ("/run", "/proc", "/sys", "/dev", "/etc", "/usr", "/boot")
# OpenCode'un proje çalışma ağaçları; bellek'in ve botun boş çalışma klasörleri
_KUTU_AGACI = re.compile(r"\.local/state/bellek/kutu/[^/]+/agac/[^/]+(?:/|$)")  # öteki cihazdan gelen işin çalışma ağacı
_NOKTALI_OLUR = (".local/share/opencode/worktree", ".cache/bellek", ".local/state/telegram-yonlendirici/asistan-agy")
# Dışarıda kendiliğinden komut/MCP/eklenti çalıştıran ajan ve düzenleyici ayarları (projenin her klasöründe).
# `.agents`, `.agent`, `_agents`, `_agent` agy'nin otomatik keşfettiği çalışma alanı özelleştirme kökleridir
# (hooks.json, plugins/<ad>/hooks.json, plugins/<ad>/mcp_config.json, plugins.json); var olanlar salt okunur
# bağlanır (SIGKILL'de de değişmez), içeride açılanlar ayıklanır.
_AYAR = {".mcp.json", "opencode.json", "opencode.jsonc", ".envrc", ".codex", ".opencode", ".cursor", ".gemini", ".kiro", ".pi", ".omp",
         ".hermes", ".agents", ".agent", "_agents", "_agent", ".antigravity-plugin", ".gemini-plugin", ".claude-plugin",
         "gemini-extension.json", ".bellek-vault"}
_ALT_AYAR = {".claude": ("settings.json", "settings.local.json", "hooks", "plugins", "plugins.json", "mcp.json"),
             ".bellek": ("motor",),
             ".vscode": ("tasks.json", "settings.json")}
_AZAMI_BAG = 1500
_GIT_AYARI = re.compile(r"core\.(?:repositoryformatversion|filemode|bare|logallrefupdates|ignorecase|precomposeunicode|symlinks"
                        r"|autocrlf|eol)|extensions\.objectformat|user\.(?:name|email)|init\.defaultbranch"
                        r"|branch\..+\.(?:remote|merge|rebase)|remote\..+\.(?:url|pushurl|fetch)", re.I | re.S)
_GIT_ADRES = re.compile(r"(?:https://|ssh://[\w]|[\w.-]+@[\w.-]+:|/|\.\.?/)(?!.*::)")
_GIZLI = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "ACCESS_KEY", "PRIVATE_KEY", "CREDENTIAL",
          "COOKIE", "AUTH_KEY")
_MASAUSTU = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "TMPDIR")


def ortam(env: dict, gecen: tuple[str, ...] = (), ssh: bool = False) -> dict:
    """Çocuğun ortamı: başka araçların gizli değişkenleri, SSH ve masaüstü bağlantıları geçmez. Ulaşılamayan anahtarlık
    adresi agy'yi kendi giriş dosyasına düşürür. `gecen`: yine de geçecek önekler. `ssh`: SSH'de açılmış girişi okusun."""
    sonuc = {}
    for k, v in env.items():
        u = k.upper()
        if u.startswith("SSH_") or u in _MASAUSTU:
            continue
        if any(i in u for i in _GIZLI) and not u.startswith(("GEMINI_", "GOOGLE_", "ANTIGRAVITY_", *gecen)):
            continue
        sonuc[k] = v
    sonuc["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
    if ssh:
        sonuc["SSH_TTY"] = "bellek"
    return sonuc


def _icinde(p: Path, ust: Path) -> bool:
    return p == ust or ust in p.parents


def _proje_koku(cwd: Path) -> Path:
    """Git deposunun kökü; depo yoksa ya da kök ev dizinini kapsıyorsa verilen klasör."""
    ev = Path.home().resolve()
    for p in (cwd, *cwd.parents):
        if _icinde(ev, p):
            break
        if os.path.lexists(p / ".git"):
            return p
    return cwd


def _denetle(p: Path, ek: bool = False) -> None:
    ev = Path.home().resolve()
    s = str(p)
    goreli = p.relative_to(ev).as_posix() if _icinde(p, ev) else ""
    if (s in _YASAK_KOK or _icinde(ev, p) or any(s == y or s.startswith(y + "/") for y in _YASAK_ALT)
            or (not ek and goreli.startswith(".") and goreli != "." and not _KUTU_AGACI.match(goreli)
                and not any(_icinde(p, ev / x) for x in _NOKTALI_OLUR))):
        raise KafesHatasi(f"agy bu klasörde çalıştırılmaz: {p}. Ev dizini, sistem klasörü ya da gizli ayar klasörü yerine "
                          "bir proje klasörü seçin.")


def _ac(d: Path, izin: int = 0o500) -> None:
    """Kullanıcının kendi klasöründe kapatılmış izni açar; bağlantıyı izlemez."""
    try:
        st = os.lstat(d)
        if stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and st.st_mode & izin != izin:
            os.chmod(d, stat.S_IMODE(st.st_mode) | 0o700)
    except OSError:
        pass


def _tara(kok: Path, onar: bool = False) -> tuple[list[Path], list[Path], list[Path]]:
    """(`.git` girdileri ve çıplak depolar, ajan ayarları, listelenemeyen klasörler); bağlantılar izlenmez. `onar`: kullanıcının
    kendi klasöründe okuma izni kapatılmışsa açılır (içeride gizlenmiş ayar taramadan kaçmasın)."""
    gitler: list[Path] = []
    ayarlar: list[Path] = []
    kapali: list[Path] = []

    if onar:
        _ac(kok)
    for ust, alt, dosyalar in os.walk(kok, onerror=lambda e: kapali.append(Path(e.filename))):
        u, adlar = Path(ust), {*alt, *dosyalar}
        if onar:
            for x in alt:
                _ac(u / x)
        if "HEAD" in adlar and ({"objects", "refs"} <= adlar or "commondir" in adlar):  # çıplak depo; içine de bakılır
            gitler.append(u)
        if ".git" in adlar:
            gitler.append(u / ".git")
        ayarlar += [u / x for x in sorted(adlar & _AYAR)]
        for d, xs in _ALT_AYAR.items():
            if d in adlar:
                ayarlar += [u / d] if (u / d).is_symlink() else [u / d / x for x in xs if os.path.lexists(u / d / x)]
        alt[:] = [x for x in alt if x != ".git" and x not in _AYAR]
    return gitler, ayarlar, kapali


def _no(p: Path) -> tuple[int, int]:
    st = os.lstat(p)
    return st.st_dev, st.st_ino


def _ilk_satir(p: Path) -> str:
    try:
        if not p.is_file():  # adlı boru okumayı kilitler
            return ""
        return p.read_text(encoding="utf-8", errors="replace").strip().splitlines()[0]
    except (OSError, IndexError):
        return ""


def _git_dizinleri(kok: Path) -> list[Path]:
    """Projenin Git dizinleri: [ortak dizin] ya da [ortak dizin, worktree dizini]. `.git` dosyasının gösterdiği yer geri bu
    projeyi göstermiyorsa hata: içeride yazılmış bir `.git` dosyası başka depoyu ya da klasörü açtıramasın."""
    g = kok / ".git"
    if not os.path.lexists(g):
        return []
    if g.is_symlink():
        raise KafesHatasi(f"{g} bir bağlantı; agy bu depoda çalıştırılmaz")
    if g.is_dir():
        return [g]
    m = re.match(r"gitdir:\s*(.+)$", _ilk_satir(g))
    d = (kok / m.group(1)).resolve() if m else None
    if d and d.is_dir():
        geri = _ilk_satir(d / "gitdir")
        ortak = (d / (_ilk_satir(d / "commondir") or "?")).resolve()
        if geri and (d / geri).resolve() == g and d.parent == ortak / "worktrees" and (ortak / "HEAD").is_file():
            return [ortak, d]
        try:  # alt modül: dizinin ayarı bu klasörü çalışma ağacı olarak gösterir
            a = re.search(r"(?m)^\s*worktree\s*=\s*(.+?)\s*$", (d / "config").read_text(encoding="utf-8"))
        except (OSError, UnicodeError):
            a = None
        if a and "modules" in d.parts and (d / a.group(1).strip('"')).resolve() == kok:
            return [d]
    raise KafesHatasi(f"{g} geçerli bir Git çalışma ağacını göstermiyor; agy başlatılmadı")


def _hedef(p: Path) -> tuple | None:
    """Bağlantının ya da `.git` dosyasının gösterdiği yer ve kimliği: taşınınca ya da hedefi değişince ayrı çıkar."""
    try:
        if p.is_symlink():
            h = p.resolve()
        elif p.name == ".git" and p.is_file():
            h = (p.parent / _ilk_satir(p).removeprefix("gitdir:").strip()).resolve()
        else:
            return None
        return str(h), _no(h) if h.exists() else None
    except (OSError, RuntimeError, ValueError):
        return ("?", None)


def _sabit_bag_yok(p: Path) -> None:
    """Korunan düzenli dosyanın başka sabit bağlantısı (hardlink) varsa reddeder: öteki addan yazılabilir olurdu."""
    st = os.lstat(p)
    if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
        raise KafesHatasi(f"{p} birden çok sabit bağlantıya (hardlink) sahip; agy bu projede çalıştırılmaz")


def _ro(p: Path) -> list[str]:
    if p.is_symlink():
        raise KafesHatasi(f"{p} bir bağlantı; agy bu projede çalıştırılmaz")
    if not p.exists():
        return []
    _sabit_bag_yok(p)
    return ["--ro-bind", str(p), str(p)]


def _ara_bag_yok(kok: Path, yol: Path) -> None:
    """`yol`un hiçbir ara adımı projede yazılabilir bir bağlantı olmasın: agy onu başka yere çevirip korunan hedefi
    değiştirirdi. Proje dışındaki bağlantılar yazılamaz, izlenir."""
    su = Path(yol.anchor)
    for ad in yol.parts[1:]:
        if ad == "..":
            su = su.parent
            continue
        su = su / ad
        if su.is_symlink():
            if _icinde(su, kok):
                raise KafesHatasi(f"{su} yolun ortasında bir bağlantı; agy bu projede çalıştırılmaz")
            su = su.resolve()


def _korunan_icini_denetle(kok: Path, p: Path) -> list[str]:
    """Korunan dizinin içindeki sabit bağlantıları reddeder; proje içine bakan sembolik bağlantı hedeflerini de salt
    okunur ve üst dizinleriyle sabitler (kırık bağlantıysa başlatmaz)."""
    if p.is_symlink() or not p.is_dir():
        return []
    ek: list[str] = []
    for ust, alt, dosyalar in os.walk(p, followlinks=False):
        u = Path(ust)
        for ad in (*alt, *dosyalar):
            q = u / ad
            if q.is_symlink():
                _ara_bag_yok(kok, q.parent / os.readlink(q))
                h = q.resolve()
                if _icinde(kok, h):
                    raise KafesHatasi(f"{q} projeyi kapsayan bir klasöre bağlantı; agy bu projede çalıştırılmaz")
                if _icinde(h, kok):
                    if not h.exists():
                        raise KafesHatasi(f"{q} proje içine bakan kırık bağlantı; agy bu projede çalıştırılmaz")
                    if h.is_dir():
                        ek += _korunan_icini_denetle(kok, h)
                    else:
                        _sabit_bag_yok(h)
                    ek += ["--ro-bind", str(h), str(h)]
                    anc = h.parent
                    while anc != kok and _icinde(anc, kok):
                        ek += ["--bind", str(anc), str(anc)]
                        anc = anc.parent
            else:
                _sabit_bag_yok(q)
    return ek


def _git_baglari(d: Path, yaz: bool, kendi: Path | None = None) -> list[str]:
    """Git dizini `d`: içerik yazılır (commit), ayar ve yönlendirmeler yazılmaz. Dizinler kendi üstüne bağlanır: bağlama
    noktası taşınıp yerine sahtesi konamaz. `kendi`: bu projenin worktree dizini; ötekiler ve alt modüller salt okunur."""
    if not yaz:
        return ["--ro-bind", str(d), str(d)]
    (d / "commondir").unlink(missing_ok=True)  # ana dizinde olmaz: git'e başka ayar dosyası okutur
    (d / "hooks").mkdir(exist_ok=True)
    (d / "config").touch()
    a = ["--bind", str(d), str(d)]
    for x in ("config", "hooks", "config.worktree", "modules"):
        a += _ro(d / x)
        if (d / x).is_dir() and not (d / x).is_symlink():
            for ust, _, dosyalar in os.walk(d / x, followlinks=False):
                for ad in dosyalar:
                    q = Path(ust) / ad
                    if not q.is_symlink():
                        _sabit_bag_yok(q)
    w = d / "worktrees"
    if w.is_dir():
        _ro(w)
        a += ["--bind", str(w), str(w)]
        for x in sorted(w.iterdir()):
            if x == kendi:
                a += ["--bind", str(x), str(x)]
                for y in ("commondir", "gitdir", "config.worktree"):
                    a += _ro(x / y)
            else:
                a += _ro(x)
    return a


def _karantina_adi(p: Path) -> Path:
    y, n = p.with_name(p.name + KARANTINA), 1
    while os.path.lexists(y):
        n += 1
        y = p.with_name(f"{p.name}{KARANTINA}-{n}")
    return y


def _git_temizle(d: Path) -> list[str]:
    """İş sırasında açılmış depo kalır, ama ayarında yalnız zararsız anahtarlar durur; kanca ve yönlendirme kenara alınır
    (depoyu kullanıcı açmış olabilir: hiçbiri silinmez). Dönen: kenara alınanların notları."""
    _ac(d, 0o700)
    for ust, alt, _ in os.walk(d):
        for x in alt:
            _ac(Path(ust) / x, 0o700)
    notlar: list[str] = []
    for x in ("commondir", "config.worktree", "hooks", "modules", "worktrees"):
        p = d / x
        if not os.path.lexists(p):
            continue
        if p.is_dir() and not p.is_symlink():
            icerik = list(p.iterdir())
            if x == "hooks" and all(q.name.endswith(".sample") for q in icerik) or not icerik:
                shutil.rmtree(p)  # `git init` örnekleri
                continue
        y = _karantina_adi(p)
        os.rename(p, y)
        notlar.append(f"iş sırasında açılan depoda etkisizleştirildi: {p} → {y.name}")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    kos = {"cwd": "/", "env": env, "capture_output": True, "timeout": 30, "stdin": subprocess.DEVNULL}
    cfg, yeni = d / "config", d / "config.agy-temiz"
    if os.path.lexists(yeni):
        yeni.unlink()
    yeni.touch()
    atilan = False
    if cfg.is_file() and not cfg.is_symlink():
        r = subprocess.run(["git", "config", "--file", str(cfg), "--no-includes", "-z", "--list"], **kos)
        for x in r.stdout.decode("utf-8", "replace").split("\0") if r.returncode == 0 else ():
            k, _, v = x.partition("\n")
            if _GIT_AYARI.fullmatch(k) and (not k.lower().endswith("url") or _GIT_ADRES.match(v)):
                subprocess.run(["git", "config", "--file", str(yeni), "--add", k, v], **kos)
            elif k:
                atilan = True
    if atilan:
        y = _karantina_adi(cfg)
        os.rename(cfg, y)
        notlar.append(f"iş sırasında açılan deponun ayarı sadeleştirildi, eskisi: {y}")
    os.replace(yeni, cfg)
    return notlar


_AGY_KOD = ("bin", "plugins", "plugin_cli_shims", "builtin", "mcp")  # agy'nin dışarıda da çalıştırabileceği yerler
_AGY_EK_AYAR = ("settings.local.json", "hooks.json", "mcp_config.json", "plugins.json")


def _agy_ev() -> list[str]:
    g = Path.home() / ".gemini"
    c = g / "antigravity-cli"
    for p in (c, g / "config", *(c / x for x in _AGY_KOD)):
        p.mkdir(parents=True, exist_ok=True)
    ayar = c / "settings.json"
    if not ayar.exists():
        ayar.write_text("{}\n", encoding="utf-8", newline="\n")
    a = ["--ro-bind", str(g), str(g), "--bind", str(c), str(c)]
    oturum = g / "antigravity-unified-session"
    if oturum.is_file():
        a += ["--bind", str(oturum), str(oturum)]
    for p in (ayar, *(c / x for x in _AGY_KOD)):
        a += ["--ro-bind", str(p), str(p)]
    for ad in _AGY_EK_AYAR:
        p = c / ad
        if os.path.lexists(p):
            a += _ro(p)
    return a


def _iz_dizini() -> Path:
    """Açık kafeslerin kurtarma kayıtları: bwrap içine bağlanmaz, SIGKILL sonrası yarım kalanları temizler."""
    return Path.home() / ".local" / "state" / "bellek" / "agy-kafes"


def _surec_basla(pid: int) -> str | None:
    """Linux `/proc/<pid>/stat` başlangıç damgası (alan 22); ölü/zombi süreçte None (PID yeniden kullanımına karşı)."""
    try:
        s = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    i = s.rfind(")")
    if i < 0:
        return None
    alan = s[i + 2:].split()
    if len(alan) <= 19 or alan[0] == "Z":
        return None
    return alan[19]


def _surec_canli(pid, basla) -> bool:
    if os.name == "nt":
        return True  # Windows'ta agy_kafes çalışmaz; os.kill(pid, 0) güvenli canlılık ölçümü değildir
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return False
    try:
        s = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
    except (FileNotFoundError, ProcessLookupError):
        return False
    except OSError:
        return True  # okuma/izin hatasında canlı süreç erken temizlenmesin
    i = s.rfind(")")
    if i < 0:
        return True
    alan = s[i + 2:].split()
    if len(alan) <= 19:
        return True
    if alan[0] == "Z":
        return False
    if isinstance(basla, str) and basla:
        return alan[19] == basla
    return True


@contextlib.contextmanager
def sinyal_ertele():
    """Alt süreç başlatılırken gelen SIGTERM/SIGHUP, süreç kimliği alınana dek ertelenir: yarıda kalan `Popen` öksüz
    süreç bırakmasın. Sinyal maskesi kullanılmaz (maske alt sürece miras kalır)."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    eskiler: dict = {}
    bekleyen: list = []
    for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None), signal.SIGINT):
        if s is not None and callable(h := signal.getsignal(s)):
            eskiler[s] = h
            signal.signal(s, lambda n, f: bekleyen.append((n, f)))
    try:
        yield
    finally:
        for s, h in eskiler.items():
            signal.signal(s, h)
        if bekleyen:
            n, f = bekleyen[0]
            eskiler[n](n, f)


@contextlib.contextmanager
def kesinti_koru():
    """Ana iş parçacığında SIGTERM/SIGHUP doğrudan öldürmesin, Kesildi yükseltsin: alt süreç grubu kesilir ve
    `finally` bloğundaki `Kafes.bitir()` yeni ayarları hemen ayıklar."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    sinyaller = [s for s in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if s is not None]
    eskiler = {}

    def tut(sig, _frame):
        raise Kesildi(sig)

    for s in sinyaller:
        eskiler[s] = signal.getsignal(s)
        signal.signal(s, tut)
    try:
        yield
    finally:
        for s, eski in eskiler.items():
            signal.signal(s, eski)


def _ayikla_anlik(kokler: list[Path], gitler: list[Path], bilinen: dict[tuple[int, int], tuple | None],
                  git_var: dict[tuple[int, int], set[str]], agy_ek_var: set[str],
                  agy_cli: Path | None) -> tuple[list[str], bool]:
    """İçeride açılmış, dışarıda kendiliğinden komut çalıştırabilecek ayarları etkisizleştirir.
    Dönen: (kullanıcıya notlar, tüm ayıklamalar hatasız tamamlandı mı)."""
    notlar: list[str] = []
    tamam = True
    gercek_kokler = [k.resolve() for k in kokler if k.is_dir()]
    dogrulanmis_gitler: list[Path] = []
    for g in gitler:
        try:
            if g.is_dir() and not g.is_symlink() and g.resolve() == g and _no(g) in git_var:
                dogrulanmis_gitler.append(g)
        except OSError:
            continue

    def hedef_guvenli(p: Path) -> bool:
        try:
            ust = p.parent.resolve()
        except OSError:
            return False
        if ust != p.parent:
            return False  # üst dizinlerden biri bağlantı: kafes dışına sapmasın
        if any(_icinde(ust, k) for k in gercek_kokler):
            return True
        if agy_cli is not None and ust == agy_cli.resolve():
            return True
        return any(_icinde(ust, g) for g in dogrulanmis_gitler)

    def ayikla(p: Path) -> None:
        if not hedef_guvenli(p):
            raise OSError(f"güvensiz ayıklama yolu: {p}")
        y = _karantina_adi(p)
        _ac(p.parent, 0o700)
        os.rename(p, y)
        notlar.append(f"agy'nin açtığı ayar etkisizleştirildi: {p} → {y.name}")

    def dene(is_, p: Path) -> None:
        nonlocal tamam
        try:
            is_(p)
        except (OSError, subprocess.SubprocessError) as e:
            tamam = False
            notlar.append(f"UYARI: {p} ayıklanamadı ({type(e).__name__}); içine bakmadan o klasörde git ya da ajan çalıştırmayın")

    def git_yon_temizle(d: Path) -> None:
        for x in (d, d / "worktrees", *((d / "worktrees").glob("*") if not (d / "worktrees").is_symlink() else ())):
            _ac(x, 0o700)
        for ad in list(Kafes._yonler(d)):
            if ad not in git_var[_no(d)]:
                dene(ayikla, d / ad)

    def git_dizini(d: Path) -> None:
        if d.is_symlink() or d.resolve() != d or not any(_icinde(d, k) for k in gercek_kokler):
            raise OSError(f"güvensiz git yolu: {d}")
        if _no(d) not in git_var:
            try:
                notlar.extend(_git_temizle(d))
                return None
            except (OSError, subprocess.SubprocessError):
                return ayikla(d)  # temizlenemeyen depo bütün olarak kenara alınır
        git_yon_temizle(d)

    def eski(p: Path) -> bool:
        return _no(p) in bilinen and bilinen[_no(p)] == _hedef(p)

    def agac_mi(g: Path) -> bool:
        try:
            d = _git_dizinleri(g.parent)
        except (KafesHatasi, OSError):
            return False
        return len(d) == 2 and d[0] in dogrulanmis_gitler

    bulunan = []
    for kok in gercek_kokler:
        gitler_k, ayarlar, kapali = _tara(kok, onar=True)
        bulunan += gitler_k
        if (kok / ".bellek-vault").is_file() and os.path.lexists(kok / "bellek"):  # kasanın çalıştırılan komutu
            ayarlar = [*ayarlar, kok / "bellek"]
        for p in ayarlar:
            if os.path.lexists(p) and not eski(p):
                dene(ayikla, p)
        for p in kapali:
            if os.path.lexists(p) and not eski(p):
                tamam = False
                notlar.append(f"UYARI: {p} okunamadığı için denetlenemedi; içine bakmadan o klasörde git ya da ajan çalıştırmayın")
    if agy_cli and agy_cli.is_dir():
        for ad in _AGY_EK_AYAR:
            p = agy_cli / ad
            if ad not in agy_ek_var and os.path.lexists(p):
                dene(ayikla, p)
    # Önce başlangıçta doğrulanmış ortak Git dizinleri (yalnız yönlendirme temizliği; başka depoyu asla silmez),
    # sonra proje kökleri içinde bulunmuş Git dizinleri, en son `.git` dosyaları ve bağlantılar.
    for g in dict.fromkeys(dogrulanmis_gitler):
        dene(git_yon_temizle, g)
    for g in dict.fromkeys(bulunan):
        if g.is_dir() and not g.is_symlink() and g not in dogrulanmis_gitler:
            dene(git_dizini, g)
    for g in dict.fromkeys(bulunan):
        if os.path.lexists(g) and (g.is_symlink() or not g.is_dir()) and not eski(g) and not agac_mi(g):
            dene(ayikla, g)

    def yeni_kanca(g: Path) -> None:
        """İş sırasında açılan çalışma ağacı ya da depo: göreli `core.hooksPath` onun içinde yazılabilir bir klasörü
        gösterebilir; o klasör kenara alınır. Yalnız yeni ağacın içine dokunulur; yol üstündeki ilk bağlantı
        hedefine gidilmeden kendisi alınır."""
        ust = g.parent if g.name == ".git" else g
        d = g if g.is_dir() else _git_dizinleri(ust)[-1]
        r = subprocess.run(["git", f"--git-dir={d}", "config", "--path", "--get", "core.hooksPath"], cwd="/",
                           capture_output=True, text=True, encoding="utf-8", errors="surrogateescape", timeout=30,
                           stdin=subprocess.DEVNULL)
        if r.returncode != 0 or not r.stdout.strip():
            return
        yol = Path(r.stdout.rstrip("\n"))
        if yol.is_absolute():
            if not _icinde(yol, ust):  # ağacın dışı işten önce salt okunur bağlandı
                return
            yol = yol.relative_to(ust)
        parcalar = list(yol.parts)
        if parcalar[-2:] == [".husky", "_"]:
            del parcalar[-1]
        h = ust
        for ad in parcalar:
            if ad == "..":
                return
            h = h / ad
            if h.is_symlink():
                break
            if not os.path.lexists(h):
                return
        if h != ust:
            ayikla(h)

    for g in dict.fromkeys(bulunan):
        if os.path.lexists(g) and not g.is_symlink() and _no(g) not in bilinen:
            try:
                yeni_kanca(g)
            except KafesHatasi:
                pass  # geçersiz `.git` yukarıda kenara alındı
            except (OSError, subprocess.SubprocessError) as e:
                tamam = False
                notlar.append(f"UYARI: {g} kanca yolu denetlenemedi ({type(e).__name__})")
    return notlar, tamam


def _yarim_temizle(iz_dizini: Path | None = None) -> tuple[list[str], bool]:
    """Zorla sonlanan önceki agy kafeslerinden kalan kayıtları temizler. Dönen: (notlar, tüm ölü kayıtlar temiz mi)."""
    d = Path(iz_dizini) if iz_dizini else _iz_dizini()
    if not d.is_dir():
        return [], True
    notlar: list[str] = []
    hepsi_tamam = True
    for p in sorted(d.glob("*.json")):
        if p.name.startswith("."):
            continue
        try:
            with open(p, "r+b") as f:
                if fcntl is not None:
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    veri = json.loads(f.read().decode("utf-8"))
                except (ValueError, UnicodeError):
                    p.unlink(missing_ok=True)
                    continue
                if not isinstance(veri, dict):
                    p.unlink(missing_ok=True)
                    continue
                if not veri.get("basarisiz") and _surec_canli(veri.get("pid"), veri.get("basla")):
                    continue
                kokler = [Path(x) for x in veri.get("kokler") or () if isinstance(x, str)]
                gitler = [Path(x) for x in veri.get("gitler") or () if isinstance(x, str)]
                bilinen: dict[tuple[int, int], tuple | None] = {}
                for row in veri.get("bilinen") or ():
                    if isinstance(row, list) and len(row) == 3 and isinstance(row[0], int) and isinstance(row[1], int):
                        h = row[2]
                        bilinen[(row[0], row[1])] = (
                            (str(h[0]), tuple(h[1]) if isinstance(h[1], list) and len(h[1]) == 2 else None)
                            if isinstance(h, list) and len(h) == 2 else None
                        )
                git_var = {(r[0], r[1]): {str(x) for x in r[2]} for r in veri.get("git_var") or ()
                           if isinstance(r, list) and len(r) == 3 and isinstance(r[0], int) and isinstance(r[1], int)
                           and isinstance(r[2], list)}
                agy_ek_var = {str(x) for x in veri.get("agy_ek_var") or () if isinstance(x, str)}
                agy_cli = Path(veri["agy_cli"]) if isinstance(veri.get("agy_cli"), str) else None
                parca, tamam = _ayikla_anlik(kokler, gitler, bilinen, git_var, agy_ek_var, agy_cli)
                notlar += parca
                if tamam:
                    p.unlink(missing_ok=True)
                else:
                    hepsi_tamam = False  # başarısız ayıklama kaydı silinmez; sonraki açılış güvenilir saymasın
                    notlar.append(f"UYARI: ayıklanamayan işin kurtarma kaydı: {p}")
        except BlockingIOError:
            continue  # kaydı başka bir temizleyici tutuyor
        except OSError as e:
            hepsi_tamam = False
            notlar.append(f"UYARI: kurtarma kaydı işlenemedi: {p} ({type(e).__name__})")
    return notlar, hepsi_tamam


def yarim_temizle(iz_dizini: Path | None = None) -> list[str]:
    """Zorla sonlanan (SIGKILL vb.) önceki agy kafeslerinden kalan yeni ayar ve Git yönlendirmelerini ayıklar."""
    return _yarim_temizle(iz_dizini)[0]


def girisli_ortam(kafes: Kafes, agy: str, env: dict) -> dict | None:
    """Yalıtım içinde agy'nin girişli olduğu ortam; giriş yoksa None. Ölçülemezse ilk ortam (iş engellenmez). Masaüstünde ve
    SSH'de açılan giriş ayrı yerde durur: ikisi de denenir. Kota harcamaz."""
    for ssh in (False, True):
        o = ortam(env, ssh=ssh)
        try:
            p = subprocess.run(kafes.argv([agy, "login", "--status"]), env=o, cwd=kafes.cwd, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=20, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return ortam(env)
        if p.returncode == 0:
            return o
        if "not signed in" not in (p.stdout + p.stderr).lower():
            return ortam(env)
    return None


class Kafes:
    """Bir agy işinin yalıtımı: `argv` komutu sarar, `bitir` iş bitince (düşse de) çağrılır ve ayıklananları döner.
    `yaz=False`: proje salt okunur."""

    def __init__(self, cwd, *, yaz: bool = True, ek_yaz=(), ek_oku=(), path: str | None = None):
        self._kilit_fd = None
        self._iz: Path | None = None
        self.bwrap = shutil.which("bwrap", path=path)
        if not self.bwrap:
            raise KafesHatasi(BWRAP_YOK)
        self.cwd = Path(cwd).resolve()
        if not self.cwd.is_dir():
            raise KafesHatasi(f"klasör yok: {self.cwd}")
        self.ek_oku: list[str] = []
        self.kokler: list[Path] = []
        self.gitler: list[Path] = []
        self.bilinen: dict[tuple[int, int], tuple | None] = {}  # kimlik → bağlantının ya da `.git` dosyasının hedefi
        self.git_var: dict[tuple[int, int], set[str]] = {}  # git dizini → işten önce de var olan ayar ve yönlendirmeler
        self._agy_cli = Path.home() / ".gemini" / "antigravity-cli"
        self._kilit_al()
        try:
            self.onceki_notlar, temiz = _yarim_temizle()  # önceki kesilmiş işten kalan ayarlar yeni taramaya sızmasın
            if not temiz:
                raise KafesHatasi("\n".join(["önceki kesilmiş agy işinden ayıklanamayan ayar kaldı; elle kontrol etmeden yeni iş "
                                             "başlatılmaz", *self.onceki_notlar]))
            self.agy_ek_var = {ad for ad in _AGY_EK_AYAR if os.path.lexists(self._agy_cli / ad)}
            kok = _proje_koku(self.cwd)
            _denetle(kok)
            yaz = yaz or (kok / ".bellek-vault").is_file()  # kasada kancalar kayıt tutar; yazmayı agy'nin plan kipi kapatır
            bag: list[str] = []
            for p in dict.fromkeys(Path(x).resolve() for x in ek_oku if x):
                if p.exists():
                    bag += ["--ro-bind", str(p), str(p)]
                else:
                    self.ek_oku.append(str(p))
            for p in dict.fromkeys(Path(x).resolve() for x in ek_yaz if x):
                if p != kok and p.exists():
                    _denetle(p, ek=True)
                    bag += self._kok(p, True)
            bag += self._kok(kok, yaz)
            self.baglar = self._sirala(bag)
            if len(self.baglar) > 3 * _AZAMI_BAG:
                raise KafesHatasi(f"{kok} altında çok fazla depo ve ajan ayarı var; agy'ye daha dar bir proje klasörü verin")
        except BaseException:
            self._kilit_birak()
            if isinstance(sys.exc_info()[1], OSError):
                raise KafesHatasi(f"agy yalıtımı kurulamadı: {sys.exc_info()[1]}") from None
            raise

    def _kilit_al(self) -> None:
        """Eşzamanlı kafesler birbirinin geçici ayarını başlangıç görüntüsüne almasın (tek etkin kafes kilidi)."""
        if fcntl is None:
            return
        d = _iz_dizini()
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(d / "calisma.kilit", os.O_RDWR | os.O_CREAT | O_BINARY, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            raise KafesMesgul("başka bir agy kafesi şu an çalışıyor; bitmesini bekleyin") from None
        except OSError:
            os.close(fd)
            raise
        self._kilit_fd = fd

    def _kilit_birak(self) -> None:
        fd, self._kilit_fd = self._kilit_fd, None
        if fd is not None:
            with contextlib.suppress(OSError):
                if fcntl is not None:
                    fcntl.flock(fd, fcntl.LOCK_UN)
                os.close(fd)

    def __del__(self):
        self._kilit_birak()

    def _sirala(self, bag: list[str]) -> list[str]:
        """Üst klasör önce bağlanır: sonradan bağlanan üst, altındaki salt okunur bağları örterdi. Aynı yolda ve salt okunur
        klasörün altında salt okunur kazanır (ayrıca verilen kökler dışında)."""
        ro: dict[Path, bool] = {}
        for tur, _, yol in zip(bag[::3], bag[1::3], bag[2::3], strict=True):
            p = Path(yol)
            ro[p] = ro.get(p, False) or tur == "--ro-bind"
        sonuc: list[str] = []
        for p in sorted(ro, key=lambda x: (len(x.parts), str(x))):
            if ro[p] or p in self.kokler or not any(ro.get(u) for u in p.parents):
                sonuc += ["--ro-bind" if ro[p] else "--bind", str(p), str(p)]
        return sonuc

    def _kok(self, kok: Path, yaz: bool) -> list[str]:
        if kok.is_file() and not kok.is_symlink():
            if yaz:
                self.kokler.append(kok)
            return ["--bind" if yaz else "--ro-bind", str(kok), str(kok)]
        a = ["--bind" if yaz else "--ro-bind", str(kok), str(kok)]
        dizinler = _git_dizinleri(kok)
        if dizinler:
            a += _git_baglari(dizinler[0], yaz, dizinler[-1])
            if yaz:
                self._git_ani(dizinler[0])
            if (kok / ".git").is_file():
                a += _ro(kok / ".git")
        if not yaz:
            return a
        a += self._kanca_baglari(kok, kok, *((dizinler[-1], dizinler[0]) if dizinler else (None, None)))
        self.kokler.append(kok)
        gitler, ayarlar, kapali = _tara(kok)
        if kok in gitler:
            raise KafesHatasi(f"{kok} çıplak bir Git deposu; agy'ye çalışma ağacı olan bir klasör verin")
        if (kok / ".bellek-vault").is_file():
            ayarlar += [x for x in (kok / ".bellek" / "motor", kok / "bellek") if os.path.lexists(x)]
        for k in kapali:
            self.bilinen[_no(k)] = None
            a += ["--ro-bind", str(k), str(k)]
        for g in (*gitler, *ayarlar):
            self.bilinen[_no(g)] = _hedef(g)
            if g.is_symlink():
                if g.parent == kok or g.parent.parent == kok:
                    _ro(g)
                _ara_bag_yok(kok, g.parent / os.readlink(g))
                h = g.resolve()
                if _icinde(kok, h):
                    raise KafesHatasi(f"{g} projeyi kapsayan bir klasöre bağlantı; agy bu projede çalıştırılmaz")
                if _icinde(h, kok) and h.exists():  # bağlantı izlenince okunan gerçek ayar
                    if h.is_dir():
                        a += _korunan_icini_denetle(kok, h)
                    else:
                        _sabit_bag_yok(h)
                    a += ["--ro-bind", str(h), str(h)]
            elif g in gitler and g.is_dir():
                if g != kok / ".git":
                    a += _git_baglari(g, True) + self._kanca_baglari(kok, g.parent if g.name == ".git" else g, g, g)
                    self._git_ani(g)
            else:
                a += _ro(g)
                if g.name == ".git" and g.is_file() and g.parent != kok:  # alt modül ya da worktree kancaları
                    m = re.match(r"gitdir:\s*(.+)$", _ilk_satir(g))
                    d = (g.parent / m.group(1)).resolve() if m else None
                    if d and d.is_dir():
                        ortak = (d / (_ilk_satir(d / "commondir") or ".")).resolve()
                        a += self._kanca_baglari(kok, g.parent, d, ortak)
                if g.is_dir() and not g.is_symlink():
                    a += _korunan_icini_denetle(kok, g)
                if g in ayarlar and g.parent != kok:  # `.claude` taşınıp yerine sahtesi konamasın
                    a += ["--bind", str(g.parent), str(g.parent)]
        return a

    @staticmethod
    def _kanca_baglari(kok: Path, ust: Path, d: Path | None, ortak: Path | None) -> list[str]:
        """Git'in proje içinden çalıştıracağı kancalar: `hooks` içindeki bağlantıların hedefleri ve etkin
        `core.hooksPath` (`ust`: çalışma ağacı, `d`: Git dizini, `ortak`: ayarın durduğu dizin; depo yoksa yalnız
        genel ve sistem ayarı denetlenir)."""
        a = _korunan_icini_denetle(kok, ortak / "hooks") if ortak else []
        nere = d or kok
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith("GIT_CONFIG")}

        def ayar(*arg: str) -> str:
            try:
                r = subprocess.run(["git", *arg], cwd="/", env=env, capture_output=True, text=True, encoding="utf-8",
                                   errors="surrogateescape", timeout=30, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.SubprocessError) as e:
                if not d and isinstance(e, FileNotFoundError):  # git kurulu değil, depo da yok: çalıştıracak kanca yok
                    return ""
                raise KafesHatasi(f"{nere} kanca ayarı okunamadı: {type(e).__name__}") from None
            if r.returncode not in (0, 1):  # 1: anahtar yok
                raise KafesHatasi(f"{nere} Git ayarı okunamadı; agy başlatılmadı")
            return r.stdout

        # Include zinciri (depo, genel ve sistem ayarı): yazılabilir bir dosyaya ya da bağlantıya uzanan reddedilir.
        ev = Path.home()
        genel = [Path(env["GIT_CONFIG_GLOBAL"])] if env.get("GIT_CONFIG_GLOBAL") else [
            ev / ".gitconfig", Path(env.get("XDG_CONFIG_HOME") or ev / ".config") / "git" / "config"]
        kendi = (ortak / "config", d / "config.worktree") if d else ()
        sira = [*kendi, Path("/etc/gitconfig"), *genel]
        gorulen: set[Path] = set()
        while sira:
            dosya = sira.pop()
            if dosya in gorulen:
                continue
            gorulen.add(dosya)
            if len(gorulen) > 100:
                raise KafesHatasi(f"{nere} Git ayarı çok fazla dosya içeriyor; agy başlatılmadı")
            if dosya not in kendi:
                _ara_bag_yok(kok, dosya)
                if _icinde(dosya.resolve(), kok):
                    raise KafesHatasi(f"{dosya} proje içinden alınan bir Git ayarı (include); agy bu projede çalıştırılmaz")
            if not dosya.is_file():
                continue
            cikti = ayar("config", "--file", str(dosya), "--no-includes", "-z", "--get-regexp", r"^include(if\..*)?\.path$")
            sira += [dosya.parent / os.path.expanduser(x.partition("\n")[2]) for x in filter(None, cikti.split("\0"))]
        depo = [f"--git-dir={d}"] if d else []
        deger = ayar(*depo, "config", "--path", "--get", "core.hooksPath").rstrip("\n")
        if not deger or (not d and not os.path.isabs(deger)):  # depo yokken göreli yol iş sırasında açılanda ele alınır
            return a
        if not os.path.isabs(deger) and ".." in Path(deger).parts:
            raise KafesHatasi(f"core.hooksPath göreli ve '..' içeriyor ({deger}); agy bu projede çalıştırılmaz")
        h = ust / deger
        _ara_bag_yok(kok, h)
        g = h.resolve()
        if _icinde(kok, g):
            raise KafesHatasi(f"core.hooksPath projeyi kapsıyor ({h}); agy bu projede çalıştırılmaz")
        if not _icinde(g, kok):
            return a
        if g.name == "_" and g.parent.name == ".husky":  # husky: `_` içindeki sarmalayıcı bir üstteki betiği çalıştırır
            g = g.parent
        g.mkdir(parents=True, exist_ok=True)
        a += _ro(g) + _korunan_icini_denetle(kok, g)
        ara = g.parent
        while ara != kok and _icinde(ara, kok):
            a += ["--bind", str(ara), str(ara)]
            ara = ara.parent
        return a

    @staticmethod
    def _yonler(d: Path):
        """Git dizininde başka ayar okutan girdiler (göreli adlarıyla)."""
        w = d / "worktrees"
        for ad in ("commondir", "config.worktree", "modules"):
            if os.path.lexists(d / ad):
                yield ad
        if w.is_symlink():
            yield "worktrees"
        elif w.is_dir():
            for x in sorted(w.iterdir()):
                ortak = x / "commondir"
                try:
                    tamam = (not x.is_symlink() and ortak.is_file() and not ortak.is_symlink()
                             and ortak.read_bytes().strip() == b"../..")
                except OSError:
                    tamam = False
                if x.is_symlink() or x.is_dir() and not tamam:
                    yield f"worktrees/{x.name}"
                elif os.path.lexists(x / "config.worktree"):
                    yield f"worktrees/{x.name}/config.worktree"

    def _git_ani(self, d: Path) -> None:
        self.gitler.append(d)
        self.bilinen[_no(d)] = None
        self.git_var[_no(d)] = set(self._yonler(d))

    def argv(self, cmd: list[str]) -> list[str]:
        """`cmd`: ilk öğe agy'nin yolu."""
        a = [self.bwrap, "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
        for x in ("/bin", "/sbin", "/lib", "/lib32", "/lib64"):
            if os.path.islink(x):
                a += ["--symlink", os.readlink(x), x]
            elif os.path.isdir(x):
                a += ["--ro-bind", x, x]
        for x in ("/opt", "/nix", "/sys"):
            a += ["--ro-bind-try", x, x]
        ad = os.path.realpath("/etc/resolv.conf")
        if ad.startswith("/run/"):
            a += ["--ro-bind-try", os.path.dirname(ad), os.path.dirname(ad)]
        a += ["--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--dir", "/var/tmp", "--dir", str(Path.home())]
        a += _agy_ev()
        exe = os.path.abspath(cmd[0])
        gercek = os.path.realpath(exe)
        for hedef in dict.fromkeys((gercek, exe)):
            if not hedef.startswith(("/usr/", "/opt/", "/nix/", "/bin/")):  # sistem yolları zaten görünür
                a += ["--ro-bind", gercek, hedef]
        for p in self.ek_oku:
            a += ["--ro-bind-try", p, p]
        # Yalıtım dışında açık duran ortak agy sunucusuna bağlanmasın: iş orada, yalıtımsız çalışırdı.
        ek = ["--no-server"] if "-p" in cmd and "--no-server" not in cmd else []
        self._iz_yaz()
        return [*a, *self.baglar, "--chdir", str(self.cwd), "--", exe, *cmd[1:], *ek]

    def _iz_yaz(self, basarisiz: bool = False) -> None:
        """Çalışma öncesi kurtarma kaydı: yaz=False kiplerinde bile ortak agy ayarları SIGKILL sonrası temizlenir."""
        d = _iz_dizini()
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self._iz is None:
            self._iz = d / f"{os.getpid()}-{secrets.token_hex(6)}.json"
        veri = {
            "v": 1, "basarisiz": basarisiz, "pid": os.getpid(), "basla": _surec_basla(os.getpid()),
            "kokler": [str(p) for p in self.kokler],
            "gitler": [str(p) for p in self.gitler],
            "bilinen": [[k[0], k[1], None if v is None else [v[0], list(v[1]) if v[1] else None]]
                        for k, v in self.bilinen.items()],
            "git_var": [[k[0], k[1], sorted(v)] for k, v in self.git_var.items()],
            "agy_ek_var": sorted(self.agy_ek_var),
            "agy_cli": str(self._agy_cli),
        }
        gecici = self._iz.with_name(f".{self._iz.name}.tmp")
        gecici.write_text(json.dumps(veri), encoding="utf-8", newline="\n")
        os.chmod(gecici, 0o600)
        os.replace(gecici, self._iz)

    def iz_sil(self) -> None:
        """İş hiç başlatılmadıysa kurtarma kaydını ve kilidi bırakır."""
        if self._iz is not None:
            self._iz.unlink(missing_ok=True)
            self._iz = None
        self._kilit_birak()

    def bitir(self) -> list[str]:
        with kesinti_koru(), sinyal_ertele():  # ayıklama sürerken gelen sinyal yarıda kesmesin
            return self._bitir()

    def _bitir(self) -> list[str]:
        """İçeride açılmış, dışarıda kendiliğinden komut çalıştırabilecek ayarları etkisizleştirir. Dönen: kullanıcıya notlar."""
        notlar = list(self.onceki_notlar)
        self.onceki_notlar = []
        tamam = False
        try:
            parca, tamam = _ayikla_anlik(self.kokler, self.gitler, self.bilinen, self.git_var, self.agy_ek_var, self._agy_cli)
            notlar += parca
            if tamam and self._iz is not None:
                self._iz.unlink(missing_ok=True)
                self._iz = None
        finally:
            try:
                if not tamam and self._iz is not None:
                    self._iz_yaz(basarisiz=True)  # süreç yaşasa da sonraki kafes yeniden ayıklar ya da başlamaz
            finally:
                self._kilit_birak()
        return notlar
