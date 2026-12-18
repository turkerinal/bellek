"""Cihaz etiketleri ve özel kayıt kuralı (çok cihaz, P4) — YENİ ALAN ve şema YOK.

`cihaz:<ad>` etiketi bir işi bir cihaza bırakır (şemasız kural). Cihaz bağlamı (kimlik, mod, özel kayıt izni) yalnız
`cihaz_baglami` üzerinden ve `bellek.cihaz` modülünden (P1) tembel içe aktarmayla gelir; modül yoksa ya da mod `tek-dal`
ise bağlam boştur ve her şey tek cihazdaki gibi çalışır. Gece LLM'i `private` kayıtları hiç görmez (`gece_disi`).

S-163: kişiler, yıllık tarihler ve rutinler katmanı kaldırıldı (hiç kullanılmamıştı); o kayıtlar sıradan `fact`tır.

Bu modül YAPMAZ: dosya okumaz/yazmaz, indekse bakmaz, saat okumaz. Tek istisna `cihaz_baglami`dır: okumayı
`bellek.cihaz` yapar, bu modül yalnız sonucu yorumlar.
"""

from __future__ import annotations

import re

# Cihaza iş (P4): `cihaz:<ad>`; ad, P1'in cihaz adı ve kimlik kuralıyla aynı karakterleri taşır (harf, rakam, nokta,
# alt çizgi, tire; en çok 32), karşılaştırma büyük/küçük harf duyarsızdır (etikette küçük harf). P1'in adı (AD_RE),
# misafir etiketi (MISAFIR_RE), `c-xxxxxxxx` kimliği ve eski özet kimliği bu kalıba girer. Etiket ≤40 karakter.
CIHAZ_ONEK = "cihaz:"
CIHAZ_AD_RE = re.compile(r"^[0-9a-z_-][0-9a-z._-]{0,31}\Z")
# Bugünkü tek cihaz davranışı; P1'in `mod(root)` değeri buysa çok cihaz kuralları devreye girmez.
TEK_DAL = "tek-dal"


def etiketler(row) -> list[str]:
    """İndeks satırının etiketleri (satır sonu ile ayrılmış) ya da kayıt sözlüğünün `tags` listesi."""
    try:
        v = row["tags"]
    except (KeyError, IndexError):
        return []
    if isinstance(v, list):
        return [t for t in v if isinstance(t, str)]
    return [t for t in (v or "").split("\n") if t]


def gece_disi(row) -> bool:
    """Gece LLM'ine (sağlayıcıya) gönderilmeyecek kayıt: `private` görünürlük."""
    try:
        return row["visibility"] == "private"
    except (KeyError, IndexError):
        return False


# --- Çok cihaz (P4) ---------------------------------------------------------------------------------------------

def cihaz_etiketi(ad: str) -> str:
    """`cihaz:<ad>` etiketi; ad küçültülür, biçimi geçersizse ValueError."""
    ad = (ad or "").strip().lower()
    if not CIHAZ_AD_RE.match(ad):
        raise ValueError(f"geçersiz cihaz adı: {ad!r} (harf, rakam, nokta, alt çizgi ve tire; en çok 32 karakter)")
    return CIHAZ_ONEK + ad


def cihazlar(tags) -> list[str]:
    """Kaydın geçerli `cihaz:<ad>` etiketlerindeki adlar (sıralı, tekil)."""
    out = set()
    for t in tags:
        if t.startswith(CIHAZ_ONEK):
            ad = t[len(CIHAZ_ONEK):].lower()
            if CIHAZ_AD_RE.match(ad):
                out.add(ad)
    return sorted(out)


class CihazBaglami:
    """Bu cihazın çok cihazlı bağlamı. `dalli` False iken (tek-dal ya da P1 yok) çok cihaz kuralları kapalıdır."""

    __slots__ = ("dalli", "adlar", "ozel_kapali")

    def __init__(self, dalli: bool = False, adlar=(), ozel_kapali: bool = False):
        self.dalli = dalli
        self.adlar = frozenset(a.lower() for a in adlar if a)
        self.ozel_kapali = ozel_kapali

    def hedef(self, row) -> str | None:
        """İş satırının hedefi: "bu" (bu cihaza), "baska" (başka cihaza) ya da None (etiketsiz ya da mod kapalı)."""
        if not self.dalli:
            return None
        ads = cihazlar(etiketler(row))
        if not ads:
            return None
        return "bu" if self.adlar & set(ads) else "baska"


BOS_BAGLAM = CihazBaglami()


def _alan(v, ad):
    if isinstance(v, dict):
        return v.get(ad)
    return getattr(v, ad, None)


def cihaz_baglami(root) -> CihazBaglami:
    """P1 arayüzünden (`bellek.cihaz`: kimlik(), mod(root), ozel_izinli(root)) bağlamı kurar.

    - Modül yoksa ya da `mod(root)` hata verirse: boş bağlam (bugünkü davranış; fail-open, çünkü mod bilinmiyor).
    - Mod `tek-dal` ise: boş bağlam.
    - Mod çok cihazlıysa: `ozel_izinli` hata verirse özel kayıtlar KAPALI sayılır (gizlilikte fail-closed);
      kimlik okunamazsa cihaz adı boş kalır (bu cihaza iş eşleşmez)."""
    try:
        from . import cihaz  # type: ignore[attr-defined]  # P1 (cihaz.py) birleşene dek yok
    except ImportError:
        return BOS_BAGLAM
    try:
        mod = cihaz.mod(root)
    except Exception:  # noqa: BLE001 — mod okunamazsa bugünkü davranış
        return BOS_BAGLAM
    if not mod or mod == TEK_DAL:
        return BOS_BAGLAM
    try:
        ozel_kapali = not cihaz.ozel_izinli(root)
    except Exception:  # noqa: BLE001 — gizlilikte kuşkuda gösterme
        ozel_kapali = True
    try:
        k = cihaz.kimlik()
        adlar = [str(x) for x in (_alan(k, "ad"), _alan(k, "id")) if x]
    except Exception:  # noqa: BLE001
        adlar = []
    return CihazBaglami(True, adlar, ozel_kapali)


# Özel kayıt kapalı cihazda (ozel_kayit: hayir) indeks sorgularından düşen kayıtlar: `private` görünürlük.
def ozel_disi_sql(alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    return f"AND {a}visibility != 'private' "


def ozel_kayit_mi(row) -> bool:
    """Özel kayıt kapalı cihazda gösterilmeyecek kayıt (`ozel_disi_sql` ile aynı kural, satır biçiminde)."""
    return gece_disi(row)
