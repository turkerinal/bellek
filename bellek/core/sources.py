"""Kaynak yolları, dosya okuma ve alıntı doğrulama."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .. import textnorm
from .. import constants as C


# ---------------------------------------------------------------- kaynak durumu

_LINE_SUFFIX = re.compile(r"^(.*?):(\d+)(?:-\d+)?$")


# Başka makinenin ev dizini öneki (Linux home, Silverblue /var/home, root, macOS Users, Windows Users, WSL'den Windows
# diski /mnt/c/Users); kalan yol bu makinenin evine eklenir.
_FOREIGN_HOME = re.compile(r"^(?:(?:/var)?/home/[^/]+|/root|(?:/mnt/[A-Za-z])?/Users/[^/]+|"
                           r"[A-Za-z]:[\\/]Users[\\/][^\\/]+)[\\/](.+)$")


def _remap_home(p: Path) -> Path:
    """Denetim 2026-12-11: vault başka makinede (ya da başka kullanıcı adıyla) açılınca kayıtların mutlak kaynak yolu
    (eski makinedeki ev dizini altında bir proje dosyası) yok sayılıyor, kayıtların çoğu `missing` olup aramada 0,4 çarpanı yiyordu. Yol bulunamazsa
    ev dizini öneki bu makinenin ev dizinine çevrilip bir kez daha bakılır. Kayıt YENİDEN YAZILMAZ; yalnız türetilmiş
    durum (indeks, doktor) bu eşlemeyi kullanır, yazım doğrulaması kullanmaz."""
    m = _FOREIGN_HOME.match(str(p))
    if not m:
        return p
    cand = Path.home() / m.group(1).replace("\\", "/")
    return cand if cand != p and cand.exists() else p


def source_elsewhere(ref: str) -> bool:
    """`missing` kaynak bu makinede hiç bulunmayan bir dizin ağacında mı (başka cihazın dosyası).

    Kasa cihazlar arasında eşitlenir; laptopta yazılan kaydın kaynağı (`~/projeler/x/a.py`) bulut ya da ikinci
    cihazda hiç yoktur. Orada bunu "kaynak çürüdü" saymak doctor'un bayat oranını %98'e çıkarıyor ve gece bakımına
    yanlış aday veriyordu. Ölçüt: mutlak yolun (ve başka makine ev dizini eşlemesinin) var olan en yakın atası
    yalnız kök, ev dizini ya da ev dizinlerinin üstü. Proje klasörü bu makinede duruyor ama dosya silinmişse
    yine `missing` sayılır. Kasa içi (göreli) yol hiçbir zaman başka cihazın değildir."""
    raw = ref[5:] if ref.startswith("file:") else ref
    m = _LINE_SUFFIX.match(raw)
    if m and not Path(raw).exists():
        raw = m.group(1)
    if os.name != "nt" and re.match(r"^[A-Za-z]:[\\/]|^\\\\", raw):
        return True
    p = Path(raw).expanduser()
    if not p.is_absolute():
        return False
    try:
        home = Path.home()
    except (OSError, RuntimeError):
        return False
    trivial = {Path(p.anchor), home, home.parent}
    cands = [p]
    fm = _FOREIGN_HOME.match(str(p))
    if fm:
        foreign = Path(str(p)[:fm.start(1)].rstrip("/\\"))  # yazan makinenin ev dizini (`/home/<ad>`)
        trivial |= {foreign, foreign.parent}
        cands.append(home / fm.group(1).replace("\\", "/"))
    for c in cands:
        try:
            near = next((a for a in c.parents if a.exists()), Path(c.anchor))
        except OSError:
            return False
        if near not in trivial:
            return False
    return True


_ESKI_KASA_CACHE: dict = {}


def _eski_kasa() -> Path | None:
    """Yapılandırmadaki taşıma öncesi kasa yolu (`vault_eski`, S-129); dosya değişmedikçe önbellekten."""
    from ..projects import _config_file, _read_config
    f = _config_file()
    try:
        key = (str(f), f.stat().st_mtime_ns)
    except OSError:
        return None
    if _ESKI_KASA_CACHE.get("key") != key:
        v = _read_config().get("vault_eski")
        _ESKI_KASA_CACHE.update(key=key, val=Path(v).expanduser() if isinstance(v, str) and v else None)
    return _ESKI_KASA_CACHE.get("val")


def _remap_eski_kasa(vault: Path, p: Path) -> Path:
    """Kasa taşındıysa (S-129) kayıtlardaki eski kasa içi mutlak yol yeni kasaya çevrilir. Eski klasör yedek olarak
    durduğu için yol orada da bulunur; yine de güncel olan yeni kasadır. Kayıt YENİDEN YAZILMAZ."""
    ek = _eski_kasa()
    if ek is None:
        return p
    try:
        rel = p.relative_to(ek)
    except ValueError:
        return p
    cand = Path(vault) / rel
    return cand if cand.exists() else p


def resolve_file_ref(vault: Path, ref: str, *, remap: bool = False) -> Path:
    ref = ref[5:] if ref.startswith("file:") else ref
    m = _LINE_SUFFIX.match(ref)
    if m and not Path(ref).exists():
        ref = m.group(1)
    p = Path(ref).expanduser()
    if not p.is_absolute():
        p = Path(vault) / p
    if remap:
        q = _remap_eski_kasa(vault, p)
        if q is not p:
            return q
    if remap and not p.exists():
        q = _remap_home(Path(ref))
        return q if q.exists() else p
    return p


class _SrcFile:
    """Bir kaynak dosyasının tek okumalık görünümü: `catch_up` aynı dosyaya bağlı yüzlerce kaydı dosyayı
    bir kez okuyarak değerlendirir (S-74). `missing`: yok/okunamıyor · `big`: `source_max_bytes` üstünde."""
    __slots__ = ("missing", "big", "text", "_norm")

    def __init__(self, missing=False, big=False, text=""):
        self.missing, self.big, self.text, self._norm = missing, big, text, None

    def norm(self) -> str:
        if self._norm is None:
            self._norm = _norm_ws(self.text)
        return self._norm


def _load_source(p: Path, cap: int, truncate: bool) -> _SrcFile:
    """Dosyayı en çok `cap` bayt okur. `truncate` yanlışsa ve dosya capten büyükse OKUNMAZ (`big`)."""
    try:
        if not p.is_file():
            return _SrcFile(missing=True)
        big = p.stat().st_size > cap
        if big and not truncate:
            return _SrcFile(big=True)
        with open(p, "rb") as f:
            raw = f.read(cap) if big else f.read()
    except OSError:
        return _SrcFile(missing=True)
    return _SrcFile(text=raw.decode("utf-8", errors="replace"))


def source_status(vault: Path, src: dict, cache: dict | None = None, refresh: bool = False,
                  remap: bool = False) -> str | None:
    """fresh: alıntı kaynakta duruyor · stale: dosya var, alıntı yok · missing: dosya yok.

    Durum TÜRETİLİR (D4): dosyaya yazılmaz, her indekslemede yeniden hesaplanır.

    S-74 sınırları: `source_max_bytes`'tan büyük dosya yenilemede (`refresh=True`) OKUNMAZ ve None döner
    (çağıran kayıtlı durumu korur); yeni kayıtta (`refresh=False`) yalnız ilk `source_max_bytes` bayt okunur.
    `cache` (çözülmüş yol → dosya) verilirse aynı dosya bir kez okunur. Alıntı ham metinde olduğu gibi
    geçiyorsa boşluk normalleştirmesi atlanır (hızlı yol).
    """
    if src.get("type") != "file":
        return "fresh"
    p = resolve_file_ref(vault, src.get("ref", ""), remap=remap)
    key = str(p)
    f = cache.get(key) if cache is not None else None
    if f is None:
        f = _load_source(p, C.get("source_max_bytes"), truncate=not refresh)
        if cache is not None:
            cache[key] = f
    if f.missing:
        return "missing"
    if f.big:
        return None
    quote = (src.get("quote") or "").strip()
    if not quote:
        return "stale"
    return "fresh" if quote in f.text or _norm_ws(quote) in f.norm() else "stale"


def _norm_ws(s: str) -> str:
    return " ".join(s.split())


_HINT_MIN = 12  # bu uzunluktan kısa ortak başlangıç bilgi taşımaz ("the ", "- ")
_HINT_FOLD_MAX = 2_000_000  # katlama/markdown denetimi yalnız bu boyuta kadar (yazma kilidi altında çalışır)
_MD_CHARS = re.compile(r"[*`]")


def quote_hint(vault: Path, src: dict, cache: dict | None = None) -> str:
    """`source.quote_not_found` için ipucu. YALNIZ meta bilgi döner: dosyanın metni hiçbir zaman ipucuna girmez
    (2026-12-06 tez-antitez P3: dosya metni göstermek `--ref` ile keyfi dosya okuma kâhini ve dosyayı okumadan
    alıntı uydurma yolu olurdu). Gösterilen parça ajanın KENDİ alıntısındandır. Doğrulama kuralı gevşemez."""
    p = resolve_file_ref(vault, src.get("ref", ""))
    cap = C.get("source_max_bytes")
    try:
        size = p.stat().st_size
    except OSError:
        return ""
    f = cache.get(str(p)) if cache is not None else None
    if f is None:
        f = _load_source(p, cap, truncate=True)
    quote = _norm_ws((src.get("quote") or "").strip())
    if f.missing or not quote:
        return ""
    text = f.norm()
    if quote in text:
        return ""  # dosya arada değişti (TOCTOU): söylenecek ipucu yok
    hints = []
    if size > cap:
        hints.append(f"only the first {cap} bytes of the file are checked; quote a passage from that part")
    lo, hi = 0, len(quote)
    while lo < hi:  # alıntının dosyada geçen en uzun başlangıcı (ikili arama)
        mid = (lo + hi + 1) // 2
        if quote[:mid] in text:
            lo = mid
        else:
            hi = mid - 1
    if lo >= _HINT_MIN:
        hints.append(f"the first {lo} of {len(quote)} characters of your quote occur in the file; "
                     f"your quote diverges at: {quote[lo:lo + 20]!r}")
    if len(text) <= _HINT_FOLD_MAX:
        # Katlanınca/ayıklanınca boşalan alıntı ("***", yalnız birleşik işaret) her metinde "bulunur": en az 3 karakter.
        fq, mq = textnorm.fold_tr(quote), _MD_CHARS.sub("", quote)
        if len(fq.strip()) >= 3 and fq in textnorm.fold_tr(text):
            hints.append("the passage exists with different letter case, Turkish i/I or accents: copy it exactly")
        elif len(mq.strip()) >= 3 and mq in _MD_CHARS.sub("", text):
            hints.append("the passage exists with different markdown formatting (* or `): copy it verbatim as "
                         "written in the file")
    if not hints:
        hints.append(f"no {_HINT_MIN}-character start of your quote occurs in the file: re-read the file "
                     "(or check --ref) and copy one sentence verbatim")
    return "; ".join(hints)
