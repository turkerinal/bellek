"""Kendiliğinden kurulan tek ek paket: `bellek-servis` (S-182).

Kaynağı ek paket deposundadır; bu motor sürümünün kurduğu sürüm, commit ve içerik özeti burada SABİTTİR. İndirilen klasörün
özeti tutmazsa hiçbir şey kurulmaz, çalıştırılmaz. Bu yüzden paket yalnız motor güncellemesiyle yenilenir: `extra.kur` kaydına
girmez, `extra otomatik` (S-148) ona dokunmaz.

Tetik: `setup`, `update` ve ayrık `update kontrol` (kancada ASLA). Soru sorulmaz; kurulunca kapatma komutu yazılır.
Kurulmayan yerler sessiz geçilir: Linux/systemd kullanıcı oturumu yok, gerçek ev dizini değil, misafir cihaz, varsayılan
olmayan kasa, elle kurulmuş aynı adlı birim. Kullanıcı kapattıysa (komutla ya da birimi silerek) yeniden kurulmaz.
Hiçbir hata çağıranı düşürmez; yarım kurulum geri alınır, sonraki tetikte yeniden denenir.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from . import _io, extra, guncelleme

AD = "bellek-servis"
SURUM = "0.2.0"
COMMIT = "dfe7b8feb2c2e5be98e5afe41a7238189c09f03a"
OZET = "340b0e5aacc2a12817f6e86ae3610e89c274c0e0080aea3aa42432c378ea03bc"
YOL = "paketler/bellek-servis"
KAPAT = f"./bellek extra kapat {AD}"
TIMER = "bellek-servis.timer"
BIRIMLER = (TIMER, "bellek-servis.service")


class ServisError(RuntimeError):
    """Kurulum tamamlanamadı (neden kullanıcıya gösterilir)."""


def _kayit_yolu() -> Path:
    return guncelleme._xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "servis-paketi.json"


def _hedef() -> Path:
    return guncelleme._xdg("XDG_DATA_HOME", ".local/share") / "bellek" / AD


def _birim_dizini() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def kayit() -> dict:
    """{"kapali": bool} ya da {"asama": "kuruluyor"|"kurulu", "surum", "ozet"}. Okunamayan dosya boş sayılmaz: `None`
    yerine kapalı döner, bozuk kayıt yüzünden kullanıcının kapattığı servis geri gelmesin."""
    try:
        d = json.loads(_kayit_yolu().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return {"kapali": True, "bozuk": True}
    return d if isinstance(d, dict) else {"kapali": True, "bozuk": True}


def _kaydet(d: dict) -> None:
    p = _kayit_yolu()
    p.parent.mkdir(parents=True, exist_ok=True)
    extra._yaz(p, d)


def ozet(dizin: Path) -> str:
    """Klasördeki bütün dosyaların adı ve içeriği. Bağlantı ya da özel dosya varsa reddedilir."""
    h = hashlib.sha256()
    for p in sorted(Path(dizin).rglob("*"), key=lambda p: p.relative_to(dizin).as_posix()):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ServisError("pakette beklenmeyen dosya türü var")
        if p.is_file():
            veri = p.read_bytes()
            h.update(f"{p.relative_to(dizin).as_posix()}\0{len(veri)}\0".encode() + veri)
    return h.hexdigest()


def _calis(args: list[str], cwd: Path | None = None, sure: float = 60) -> tuple[int, str]:
    try:
        r = subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=sure, stdin=subprocess.DEVNULL,
                           env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, type(e).__name__
    return r.returncode, (r.stdout + r.stderr).strip()


def _gercek_ev() -> bool:
    """HOME bu kullanıcının kendi ev dizini mi? Geçici HOME ile koşan kurulum gerçek systemd oturumuna birim yazmasın."""
    import pwd
    try:
        return Path.home().resolve() == Path(pwd.getpwuid(os.getuid()).pw_dir).resolve()
    except (KeyError, OSError, RuntimeError):
        return False


def _uygun(root: Path) -> str:
    """Boş metin: bu cihazda kurulabilir. Yoksa neden (çağıran sessiz geçer)."""
    if not sys.platform.startswith("linux") or not shutil.which("systemctl"):
        return "systemd yok"
    if not _gercek_ev():
        return "ev dizini kullanıcınınki değil"
    if not os.environ.get("XDG_RUNTIME_DIR") or _calis(["systemctl", "--user", "show-environment"], sure=15)[0] != 0:
        return "systemd kullanıcı oturumu yok"
    from . import cihaz
    from .projects import _read_config
    if cihaz.kimlik().get("misafir"):
        return "misafir cihaz"
    v = _read_config().get("vault")
    if not isinstance(v, str) or Path(v).expanduser().resolve() != Path(root).resolve():
        return "varsayılan kasa değil"
    return ""


def _birim_var() -> bool:
    return any((_birim_dizini() / b).exists() for b in BIRIMLER)


def _indir(gecici: Path) -> Path:
    """Sabit commit'i indirir ve özetini doğrular. Commit alınamazsa dalın ucu denenir; karar yine özetindir."""
    depo = gecici / "depo"
    g = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false", "-c", "core.symlinks=true"]
    extra._git_ok([*g, "init", "-q", str(depo)])
    g += ["-C", str(depo)]
    url = extra._git_url(extra.kaynak())
    neden = "ek paket deposuna ulaşılamadı"
    for ref in (COMMIT, "HEAD"):
        if extra._git([*g, "fetch", "-q", "--depth", "1", url, ref]).returncode != 0:
            continue
        _io.rmtree(depo / "paketler", ignore_errors=True)
        if extra._git([*g, "checkout", "-q", "FETCH_HEAD", "--", YOL]).returncode == 0 and ozet(depo / YOL) == OZET:
            return depo / YOL
        neden = "indirilen paketin özeti bu motorda sabitlenenle tutmuyor"
    raise ServisError(neden)


def _paket(komut: str, hedef: Path) -> tuple[int, str]:
    return _calis([sys.executable, "-m", "bellek_servis", komut], cwd=hedef, sure=120)


def _kur(onceki: dict) -> None:
    hedef = _hedef()
    hedef.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{AD}-", dir=hedef.parent) as t:
        yeni, eski = _indir(Path(t)), Path(t) / "eski"
        # Kullanıcı zamanlayıcıyı devre dışı bırakmışsa dosyalar yenilenir, zamanlayıcı açılmaz.
        ac = onceki.get("asama") != "kurulu" or _calis(["systemctl", "--user", "is-enabled", TIMER], sure=15)[0] == 0
        _kaydet({**onceki, "asama": onceki.get("asama") or "kuruluyor"})
        if hedef.exists():
            os.replace(hedef, eski)
        try:
            os.replace(yeni, hedef)
            if ac:
                rc, cikti = _paket("kur", hedef)
                if rc != 0:
                    raise ServisError("zamanlayıcı kurulamadı: " + (cikti.splitlines() or [f"çıkış {rc}"])[-1][:160])
        except (OSError, ServisError):
            if ac and hedef.exists():
                _paket("kaldir", hedef)
            _io.rmtree(hedef, ignore_errors=True)
            if eski.exists():
                os.replace(eski, hedef)
                if ac:
                    _paket("kur", hedef)
            raise
    _kaydet({"asama": "kurulu", "surum": SURUM, "ozet": OZET})


def tamamla(root: Path) -> dict:
    """Eksikse kurar, sabit sürüm değiştiyse yeniler. {"durum": ..., "satir": kullanıcıya tek satır ya da ""}."""
    try:
        return _tamamla(Path(root))
    except (OSError, ServisError, extra.ExtraError) as e:
        neden = str(e) if isinstance(e, (ServisError, extra.ExtraError)) else type(e).__name__
        return {"durum": "kurulamadi", "satir": f"{AD}: kurulamadı ({neden}); sonra kendiliğinden yeniden denenir"}
    except Exception as e:  # noqa: BLE001 — isteğe bağlı paket kurulumu/güncellemeyi asla düşürmez
        return {"durum": "kurulamadi", "satir": f"{AD}: kurulamadı ({type(e).__name__})"}


def _tamamla(root: Path) -> dict:
    if "0" in (os.environ.get("BELLEK_SERVIS", "").strip(), os.environ.get("BELLEK_EXTRA", "").strip()) or kayit().get("kapali"):
        return {"durum": "kapali", "satir": ""}
    neden = _uygun(root)
    if neden:
        return {"durum": "uygun_degil", "neden": neden, "satir": ""}
    import fcntl
    _kayit_yolu().parent.mkdir(parents=True, exist_ok=True)
    with open(_kayit_yolu().with_suffix(".kilit"), "w", encoding="utf-8", newline="") as kilit:
        try:
            fcntl.flock(kilit, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"durum": "suruyor", "satir": ""}
        k = kayit()
        if k.get("kapali"):
            return {"durum": "kapali", "satir": ""}
        if not k.get("asama") and _birim_var():
            return {"durum": "elle_kurulu", "satir": ""}
        if k.get("asama") == "kurulu":
            if not _birim_var():
                _kaydet({"kapali": True})
                return {"durum": "kapali", "satir": f"{AD}: birimi silinmiş, kapalı sayıldı (açmak: ./bellek extra ac {AD})"}
            if k.get("ozet") == OZET and (_hedef() / "bellek_servis" / "__main__.py").is_file():
                return {"durum": "guncel", "satir": ""}
        _kur(k)
    if k.get("asama") == "kurulu":
        return {"durum": "guncellendi", "satir": f"{AD}: {k.get('surum')} → {SURUM} güncellendi (kapatmak: {KAPAT})"}
    return {"durum": "kuruldu", "satir": f"{AD} {SURUM} kuruldu: kasayı 15 dakikada bir denetler (kapatmak: {KAPAT})"}


def kapat() -> str:
    """Kalıcı kapatır; yalnız bellek'in kurduğu kopyayı kaldırır. Yedekler ve ayar dosyası kalır."""
    k = kayit()
    _kaydet({"kapali": True})
    if not k.get("asama"):
        return f"{AD}: kapalı; kendiliğinden kurulmaz" + (" (elle kurulmuş kopyaya dokunulmadı)" if _birim_var() else "")
    hedef = _hedef()
    rc, cikti = _paket("kaldir", hedef) if hedef.is_dir() else (0, "")
    if rc != 0 or _birim_var():
        raise ServisError(f"kapalı olarak kaydedildi ama zamanlayıcı kaldırılamadı: {cikti[-160:]}. Elle: systemctl --user "
                          f"disable --now {TIMER}")
    _io.rmtree(hedef, ignore_errors=True)
    return f"{AD}: kapatıldı ve kaldırıldı; yedekler ~/.local/state/{AD} altında kaldı"


def ac(root: Path) -> dict:
    """Kapatma kararını geri alır ve hemen kurmayı dener."""
    if kayit().get("kapali"):
        _kayit_yolu().unlink(missing_ok=True)
    r = tamamla(root)
    return {**r, "satir": r["satir"] or {
        "guncel": f"{AD}: zaten kurulu ({SURUM})", "elle_kurulu": f"{AD}: elle kurulmuş kopya var; dokunulmadı",
        "kapali": f"{AD}: BELLEK_SERVIS=0 ya da BELLEK_EXTRA=0 kapatıyor", "suruyor": f"{AD}: kurulum sürüyor",
    }.get(r["durum"], f"{AD}: bu cihazda kurulmaz ({r.get('neden')})")}
