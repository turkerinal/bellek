"""Gömülü motorun derlenmiş kopyaları (`.bellek/motor/**/__pycache__`, S-191): kurar ve kaynakla karşılaştırır.

- Dosyaları yalnız motor yazar: kurulum, güncelleme, geri alma, `install --refresh` hemen; tur sonu, gece/bakım turu,
  senkron ve Hermes/OpenCode oturum sonu değişiklik görünce (Python yükseltmesi, senkronla gelen motor). Öteki komut ve kancalar yazmaz (`sys.dont_write_bytecode`). Kaynağın özeti dosyanın içindedir: kaynak değişirse Python kopyayı
  kullanmaz, kaynağı derler. Yavaşlar ama yanlış kod çalışmaz.
- `__pycache__` git'te görünmez. İçine konan sahte bir dosya kaynağın yerine çalışır ve `git status` bunu göstermez.
  `denetle` kaynağı yeniden derleyip karşılaştırır; ölçüt git'in izlediği kaynaktır, saklanan bir özet değildir.
- Yalnız çalışan Python sürümünün kopyalarına bakılır; bu sürüm başkalarını yüklemez. Vektör sunucusunun Python'u farklı
  olabilir ve hiç tur sonu görmez: sunucu başlatılmadan başka sürümlerin kopyaları silinir (`yabancilari_sil`).

`BELLEK_DERLEME=0` kopya üretimini kapatır; var olan kopyaların denetimi sürer.
"""

from __future__ import annotations

import hashlib
import json
import marshal
import os
import sys
from importlib.util import MAGIC_NUMBER, source_hash
from pathlib import Path

MOTOR_REL = ".bellek/motor"
IZ_REL = ".index/derleme.json"
_BEKLEYEN = "bekleyen"  # henüz kullanıcıya bildirilmemiş sahte kopyalar
_KLASOR = "__pycache__"
_BASLIK = 16  # sihirli sayı (4) + bayrak (4) + kaynak özeti ya da zaman damgası ve boyut (8)
_OZETLI = (3).to_bytes(4, "little")  # özet dosyada ve her yüklemede kaynakla karşılaştırılır
_OZETLI_DENETIMSIZ = (1).to_bytes(4, "little")
_ZAMANLI = (0).to_bytes(4, "little")


def _etiket() -> str | None:
    """Python'un dosya adına yazdığı sürüm etiketi. `-O` ile çalışan süreç başka ad kullanır: hiç dokunulmaz."""
    return None if sys.flags.optimize else sys.implementation.cache_tag


def uretim_acik() -> bool:
    return os.environ.get("BELLEK_DERLEME", "").strip() != "0"


def _kaynaklar(motor: Path) -> list[Path]:
    return sorted(p for p in (motor / "bellek").rglob("*.py") if _KLASOR not in p.parts)


def _kopya(kaynak: Path, etiket: str) -> Path:
    return kaynak.parent / _KLASOR / f"{kaynak.stem}.{etiket}.pyc"


def _derle(kaynak: Path, veri: bytes):
    """(kod, dosya içeriği). Derlenemeyen kaynak SyntaxError/ValueError verir."""
    kod = compile(veri, str(kaynak), "exec", dont_inherit=True)
    return kod, MAGIC_NUMBER + _OZETLI + source_hash(veri) + marshal.dumps(kod)


def _calisir_mi(ham: bytes, kaynak: Path, veri: bytes) -> bool:
    """Python bu dosyayı kaynağın yerine çalıştırır mı? Çalıştırmayacağı (eski) dosya zararsızdır."""
    if ham[:4] != MAGIC_NUMBER:
        return False
    bayrak, kimlik = ham[4:8], ham[8:_BASLIK]
    if bayrak == _OZETLI_DENETIMSIZ:
        return True
    if bayrak == _OZETLI:
        return kimlik == source_hash(veri)
    if bayrak == _ZAMANLI:
        st = kaynak.stat()
        return kimlik == b"".join((int(x) & 0xFFFFFFFF).to_bytes(4, "little") for x in (st.st_mtime, st.st_size))
    return False


def _yaz(hedef: Path, icerik: bytes) -> bool:
    d = hedef.parent
    gecici = d / f".{hedef.name}.{os.getpid()}.tmp"
    try:
        if d.is_symlink():  # kopyalar motor klasörünün dışına yazılmaz
            d.unlink()
        d.mkdir(exist_ok=True)
        gecici.write_bytes(icerik)
        os.replace(gecici, hedef)
        return True
    except OSError:  # salt okunur kasa, dolu disk: motor kaynaktan çalışır
        try:
            gecici.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _sil(p: Path) -> None:
    try:
        p.unlink()
    except OSError:
        pass


def kur(motor: Path) -> int:
    """Bütün kopyaları siler ve çalışan Python için yeniden yazar; yazılan dosya sayısı."""
    from . import _io
    motor, etiket = Path(motor), _etiket()
    for d in list((motor / "bellek").rglob(_KLASOR)):
        if d.is_symlink():
            _sil(d)
        elif d.is_dir():
            _io.rmtree(d, ignore_errors=True)
    if etiket is None or not uretim_acik():
        return 0
    n = 0
    for k in _kaynaklar(motor):
        try:
            _, icerik = _derle(k, k.read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue  # bozuk kaynak içe aktarılırken kendi hatasını verir
        n += _yaz(_kopya(k, etiket), icerik)
    return n


def denetle(motor: Path, onar: bool = False) -> list[str]:
    """Python'un kaynak yerine çalıştıracağı ama kaynakla tutmayan kopyalar (motora göreli yollar).

    `onar`: sahte, eksik ve eski kopya kaynaktan yeniden yazılır (üretim kapalıysa silinir), sahipsiz kopya silinir."""
    motor, etiket = Path(motor), _etiket()
    if etiket is None or not (motor / "bellek").is_dir():
        return []
    sahte, beklenen = [], set()
    for k in _kaynaklar(motor):
        p = _kopya(k, etiket)
        beklenen.add(p)
        try:
            ham = p.read_bytes()
        except OSError:
            ham = None
        if ham is None and not (onar and uretim_acik()):
            continue
        try:
            veri = k.read_bytes()
        except OSError:
            continue
        try:
            kod, icerik = _derle(k, veri)
        except (SyntaxError, ValueError):
            kod = icerik = None
        if ham is not None and ham == icerik:
            continue
        if ham is not None and _calisir_mi(ham, k, veri):
            try:
                ayni = kod is not None and marshal.loads(ham[_BASLIK:]) == kod
            except (EOFError, ValueError, TypeError):
                ayni = False
            if not ayni:
                sahte.append(p.relative_to(motor).as_posix())
        if onar and not (icerik is not None and uretim_acik() and _yaz(p, icerik)):
            _sil(p)
    if onar:
        for p in (motor / "bellek").rglob(f"{_KLASOR}/*.{etiket}*.pyc"):
            if p not in beklenen:
                _sil(p)
    return sahte


def eksikler(motor: Path) -> list[str]:
    """Çalışan Python'un kullanabileceği kopyası olmayan kaynaklar (kancalar bunları her açılışta derler)."""
    motor, etiket = Path(motor), _etiket()
    if etiket is None or not uretim_acik():
        return []
    eksik = []
    for k in _kaynaklar(motor):
        try:
            if _calisir_mi(_kopya(k, etiket).read_bytes(), k, k.read_bytes()):
                continue
        except OSError:
            pass
        eksik.append(k.relative_to(motor).as_posix())
    return eksik


def yabancilari_sil(motor: Path) -> None:
    """Çalışan Python'dan başka sürümlerin kopyalarını siler: onları bu süreç denetleyemez."""
    etiket = _etiket()
    if etiket is not None:
        for p in (Path(motor) / "bellek").rglob(f"{_KLASOR}/*.pyc"):
            if f".{etiket}." not in p.name:
                _sil(p)


def _iz(motor: Path, etiket: str) -> str:
    """Kaynakların ve kopyaların dosya kimliği. İçerik okunmaz: her tur sonunda bakılır (yaklaşık 200 `stat`).
    Sihirli sayı da girer: aynı etiketli Python'un (ön sürüm → sürüm) kod biçimi değişebilir."""
    h = hashlib.sha256(MAGIC_NUMBER)
    for k in _kaynaklar(motor):
        for p in (k, _kopya(k, etiket)):
            try:
                s = os.lstat(p)
                h.update(f"{p}:{s.st_ino}:{s.st_size}:{s.st_mtime_ns}:{s.st_ctime_ns}\n".encode("utf-8", "surrogateescape"))
            except OSError:
                h.update(f"{p}:-\n".encode("utf-8", "surrogateescape"))
    return h.hexdigest()


def tur_sonu(root: Path, bildir: bool = True) -> list[str]:
    """Son denetimden beri dosyalardan biri değiştiyse tam denetim ve onarım; değilse yalnız `stat`.

    `bildir=False`: çağıranın kullanıcıya söz söyleyecek yeri yoktur (gece turu, senkron); bulunan sahte kopya yine
    onarılır, adı saklanır ve sıradaki tur sonunda bildirilir."""
    root, etiket = Path(root), _etiket()
    motor = root / MOTOR_REL
    if etiket is None or not (motor / "bellek").is_dir():
        return []
    kayit = root / IZ_REL
    try:
        izler = json.loads(kayit.read_text(encoding="utf-8"))
        izler = izler if isinstance(izler, dict) else {}
    except (OSError, ValueError):
        izler = {}
    acik = "1" if uretim_acik() else "0"
    b = izler.get(_BEKLEYEN)
    bekleyen = [x for x in b if isinstance(x, str)] if isinstance(b, list) else []
    degisti = izler.get(etiket) != acik + _iz(motor, etiket)
    if not degisti and not (bildir and bekleyen):
        return []
    sahte = list(dict.fromkeys(bekleyen + (denetle(motor, onar=True) if degisti else [])))
    izler[etiket] = acik + _iz(motor, etiket)
    izler[_BEKLEYEN] = [] if bildir else sahte
    _yaz(kayit, json.dumps(izler, sort_keys=True).encode("utf-8"))
    return sahte


def tazele(root: Path, now: str, nerede: str) -> None:
    """Tur sonu görmeyen yollar için `tur_sonu(bildir=False)`. Arıza çağıran işi bozmaz; sayılır."""
    try:
        tur_sonu(root, bildir=False)
    except Exception as e:  # noqa: BLE001 — fail-open
        from . import audit
        audit.count(root, now, "failopen_total", where=f"derleme:{nerede}", error=type(e).__name__)
