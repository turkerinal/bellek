"""agy'yi dosya düzeyinde yalıtır (bubblewrap). Aynı dosya bellek'te ve telegram-yonlendirici'de durur: ikisini birlikte
değiştirin.

Neden: agy'nin `--sandbox`ı yalnız kabuğu kapatır; dosya araçları ve "sandbox dışında çalıştır" isteği sormadan bütün ev
dizinini okur. Burada süreç yalnız proje klasörünü, kendi girişini (`~/.gemini`) ve sistem programlarını görür. Git ayarı ve
kancaları ile agy'nin ayarı salt okunurdur: içeride yazılan bir ayar sonradan dışarıda komut çalıştıramasın.

Kalan açıklık: ağ açıktır (agy modele bağlanmak zorunda), agy'nin girişi ve eski konuşmaları içeriden görünür.
bwrap yoksa agy hiç başlatılmaz (`KafesHatasi`).
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path


class KafesHatasi(RuntimeError):
    """agy yalıtılamıyor; iş başlatılmadı."""


BWRAP_YOK = ("agy başlatılmadı: dosya yalıtımı için bubblewrap (bwrap) gerekir ve bu cihazda yok. Linux'ta `bubblewrap` "
             "paketini kurun ya da işi başka bir modele verin.")
GIRIS_YOK = ("agy yalıtılmış ortamda girişli değil (not signed in); iş başlatılmadı. Bir terminalde `SSH_TTY=1 agy login` çalıştırın: giriş "
             "anahtarlık yerine agy'nin kendi dosyasına yazılır (anahtarlık yalıtım içinden açılmaz).")
_YASAK_KOK = {"/", "/tmp", "/var", "/var/tmp", "/home", "/root", "/mnt", "/media", "/srv", "/opt"}
_YASAK_ALT = ("/run", "/proc", "/sys", "/dev", "/etc", "/usr", "/boot")
# OpenCode'un proje çalışma ağaçları; bellek'in ve botun boş çalışma klasörleri
_NOKTALI_OLUR = (".local/share/opencode/worktree", ".cache/bellek", ".local/state/telegram-yonlendirici/asistan-agy")
# Dışarıda kendiliğinden komut çalıştıran ajan ayarları: varsa salt okunur (kasada motor ve kancalar da).
_KORUNAN = (".claude/settings.json", ".claude/settings.local.json", ".agents/hooks.json", ".mcp.json", ".codex", ".opencode",
            "opencode.json", "opencode.jsonc", ".bellek/motor", "bellek")
_GIZLI = ("TOKEN", "SECRET", "PASSWORD", "PASSWD", "API_KEY", "APIKEY", "ACCESS_KEY", "PRIVATE_KEY", "CREDENTIAL",
          "COOKIE", "AUTH_KEY")
_MASAUSTU = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "TMPDIR")


def ortam(env: dict, gecen: tuple[str, ...] = ()) -> dict:
    """Çocuğun ortamı: başka araçların gizli değişkenleri, SSH ve masaüstü bağlantıları geçmez. Ulaşılamayan anahtarlık
    adresi agy'yi kendi giriş dosyasına düşürür. `gecen`: yine de geçecek önekler."""
    sonuc = {}
    for k, v in env.items():
        u = k.upper()
        if u.startswith("SSH_") or u in _MASAUSTU:
            continue
        if any(i in u for i in _GIZLI) and not u.startswith(("GEMINI_", "GOOGLE_", "ANTIGRAVITY_", *gecen)):
            continue
        sonuc[k] = v
    sonuc["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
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
            or (not ek and goreli.startswith(".") and goreli != "." and not any(_icinde(p, ev / x) for x in _NOKTALI_OLUR))):
        raise KafesHatasi(f"agy bu klasörde çalıştırılmaz: {p}. Ev dizini, sistem klasörü ya da gizli ayar klasörü yerine "
                          "bir proje klasörü seçin.")


def _korunan(kok: Path) -> list[str]:
    a: list[str] = []
    for x in _KORUNAN:
        p = kok / x
        if x == "bellek" and not (kok / ".bellek-vault").is_file():
            continue
        if p.exists():
            a += ["--ro-bind", str(p), str(p)]
    return a


def _ilk_satir(p: Path) -> str:
    try:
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


def _git_baglari(kok: Path, yaz: bool) -> list[str]:
    a: list[str] = []
    dizinler = _git_dizinleri(kok)
    if not dizinler:
        return a
    for d in dizinler:
        a += ["--bind" if yaz else "--ro-bind", str(d), str(d)]
    if (kok / ".git").is_file():
        a += ["--ro-bind", str(kok / ".git"), str(kok / ".git")]
    korunan: list[Path] = []
    for d in dizinler:
        if d == dizinler[0]:
            temizle_dizin(d)
            (d / "hooks").mkdir(exist_ok=True)
        korunan += [d / x for x in ("config", "hooks", "config.worktree", "gitdir")]
        if d != dizinler[0]:
            korunan.append(d / "commondir")
        for ust, alt, dosyalar in os.walk(d / "modules"):
            if "config" in dosyalar and "HEAD" in dosyalar:
                korunan += [Path(ust) / "config", Path(ust) / "hooks"]
            alt[:] = [x for x in alt if x not in ("objects", "refs", "logs", "hooks")]
    for p in korunan:
        if p.is_symlink():
            raise KafesHatasi(f"{p} bir bağlantı; agy bu depoda çalıştırılmaz")
        if p.exists():
            a += ["--ro-bind", str(p), str(p)]
    return a


def temizle_dizin(d: Path) -> None:
    """Ana Git dizininde `commondir` olmaz; varsa içeride yazılmıştır ve git'e başka bir ayar dosyası okutur."""
    p = d / "commondir"
    if os.path.lexists(p) and d.parent.name != "worktrees":
        p.unlink()


def temizle(cwd) -> None:
    """İş bitince: içeride yazılmış olabilecek, dışarıda komut çalıştırabilecek Git yönlendirmesini siler."""
    try:
        d = _git_dizinleri(_proje_koku(Path(cwd).resolve()))
        if d:
            temizle_dizin(d[0])
    except (KafesHatasi, OSError):
        pass


def _agy_ev() -> list[str]:
    g = Path.home() / ".gemini"
    c = g / "antigravity-cli"
    for p in (c, g / "config", c / "bin", c / "plugins"):
        p.mkdir(parents=True, exist_ok=True)
    ayar = c / "settings.json"
    if not ayar.exists():
        ayar.write_text("{}\n", encoding="utf-8", newline="\n")
    a = ["--ro-bind", str(g), str(g), "--bind", str(c), str(c)]
    oturum = g / "antigravity-unified-session"
    if oturum.is_file():
        a += ["--bind", str(oturum), str(oturum)]
    for p in (ayar, c / "bin", c / "plugins", *(x for x in (c / "plugin_cli_shims", c / "builtin", c / "mcp") if x.exists())):
        a += ["--ro-bind", str(p), str(p)]
    return a


def sar(cmd: list[str], cwd, *, yaz: bool = True, ek_yaz=(), ek_oku=(), path: str | None = None) -> list[str]:
    """`cmd` (ilk öğe agy'nin yolu) yalıtılmış olarak çalışacak argv. `yaz=False`: proje salt okunur."""
    bwrap = shutil.which("bwrap", path=path)
    if not bwrap:
        raise KafesHatasi(BWRAP_YOK)
    cwd = Path(cwd).resolve()
    if not cwd.is_dir():
        raise KafesHatasi(f"klasör yok: {cwd}")
    kok = _proje_koku(cwd)
    _denetle(kok)
    yaz = yaz or (kok / ".bellek-vault").is_file()  # kasada bellek kancaları kayıt tutar; yazmayı agy'nin plan kipi kapatır
    a = [bwrap, "--die-with-parent", "--unshare-pid", "--unshare-ipc", "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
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
    for p in ek_oku:
        a += ["--ro-bind-try", str(p), str(p)]
    for p in (Path(x).resolve() for x in ek_yaz):
        if p != kok and p.exists():
            _denetle(p, ek=True)
            a += ["--bind", str(p), str(p)] + _korunan(p) + _git_baglari(p, True)
    a += ["--bind" if yaz else "--ro-bind", str(kok), str(kok)] + _korunan(kok) + _git_baglari(kok, yaz)
    # Yalıtım dışında açık duran ortak agy sunucusuna bağlanmasın: iş orada, yalıtımsız çalışırdı.
    ek = ["--no-server"] if "-p" in cmd and "--no-server" not in cmd else []
    return [*a, "--chdir", str(cwd), "--", exe, *cmd[1:], *ek]
