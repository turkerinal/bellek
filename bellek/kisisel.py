"""Kişisel katman (hafif): kişiler, yıllık tarihler ve rutinler — YENİ ALAN ve şema YOK.

Kayıtlar bugünkü `fact` kaydıdır; anlamı yalnız iki kuraldan gelir:
- `entity`: `kisi-<kısa-ad>` (bir kişi), `rutin` (alışkanlık) ya da `tarih` (kişiye bağlı olmayan tarih).
  `entity + attribute` anahtarlı yazım olduğundan aynı bilginin yeni yazımı eskisini geçersiz kılar (S-45).
- Etiketler: `yillik:AA-GG` (her yıl yinelenen tarih) ve isteğe bağlı `hatirlat:N` (kaç gün önceden).

Eski motorlar bu kayıtları sıradan `fact` olarak okur (şema 1). Kart yalnız kullanıcı kaynaklı (`user`/`import`)
ve `private` olmayan kayıtları gösterir; gece LLM'i kişisel ve `private` kayıtları hiç görmez (`gece_disi`).

Çok cihaz (P4): `cihaz:<ad>` etiketi bir işi bir cihaza bırakır (şemasız kural, `yillik:` gibi). Cihaz bağlamı
(kimlik, mod, özel kayıt izni) yalnız `cihaz_baglami` üzerinden ve `bellek.cihaz` modülünden (P1) tembel içe aktarmayla
gelir; modül yoksa ya da mod `tek-dal` ise bağlam boştur ve her şey bugünkü gibi çalışır.

Bu modül YAPMAZ: dosya okumaz/yazmaz, indekse bakmaz, saat okumaz (bugün çağırandan gelir). Tek istisna
`cihaz_baglami`dır: okumayı `bellek.cihaz` yapar, bu modül yalnız sonucu yorumlar.
"""

from __future__ import annotations

import re
from datetime import date

from . import textnorm

KISI_ONEK = "kisi-"
KISISEL_ENTITY = ("rutin", "tarih")
YILLIK_RE = re.compile(r"^yillik:(\d{2})-(\d{2})\Z")
HATIRLAT_RE = re.compile(r"^hatirlat:(\d{1,3})\Z")
# Cihaza iş (P4): `cihaz:<ad>`; ad, P1'in cihaz adı ve kimlik kuralıyla aynı karakterleri taşır (harf, rakam, nokta,
# alt çizgi, tire; en çok 32), karşılaştırma büyük/küçük harf duyarsızdır (etikette küçük harf). P1'in adı (AD_RE),
# misafir etiketi (MISAFIR_RE), `c-xxxxxxxx` kimliği ve eski özet kimliği bu kalıba girer. Etiket ≤40 karakter.
CIHAZ_ONEK = "cihaz:"
CIHAZ_AD_RE = re.compile(r"^[0-9a-z_-][0-9a-z._-]{0,31}\Z")
# Etiket öneki bu ikisinden biriyse kural etiketidir; biçimi bozuksa doctor uyarır. (`cihaz:` biçimini `task add
# --cihaz` yazımda denetler; elle yazılmış bozuk `cihaz:` etiketi hiçbir cihazla eşleşmez.)
KURAL_ONEKLERI = ("yillik:", "hatirlat:")
# Bugünkü tek cihaz davranışı; P1'in `mod(root)` değeri buysa çok cihaz kuralları devreye girmez.
TEK_DAL = "tek-dal"
# Kişi adı mesajda bu uzunluktan kısaysa eşleşme aranmaz ("al", "su" gibi kısa adlar her mesajda geçer).
AD_MIN = 3


def etiketler(row) -> list[str]:
    """İndeks satırının etiketleri (satır sonu ile ayrılmış) ya da kayıt sözlüğünün `tags` listesi."""
    try:
        v = row["tags"]
    except (KeyError, IndexError):
        return []
    if isinstance(v, list):
        return [t for t in v if isinstance(t, str)]
    return [t for t in (v or "").split("\n") if t]


def _entity(row) -> str:
    try:
        return row["entity"] or ""
    except (KeyError, IndexError):
        return ""


def kisi_adi(row) -> str | None:
    """`kisi-<ad>` varlığının adı (tire boşluk sayılır); kişi kaydı değilse None."""
    e = _entity(row)
    if e.startswith(KISI_ONEK) and len(e) > len(KISI_ONEK):
        return e[len(KISI_ONEK):]
    return None


def yillik(tags) -> tuple[int, int] | None:
    """İlk geçerli `yillik:AA-GG` etiketinin (ay, gün) değeri. 29 Şubat geçerlidir (artık olmayan yılda 28'i)."""
    for t in tags:
        m = YILLIK_RE.match(t)
        if m and _gecerli_ay_gun(int(m.group(1)), int(m.group(2))):
            return int(m.group(1)), int(m.group(2))
    return None


def hatirlat(tags) -> int | None:
    for t in tags:
        m = HATIRLAT_RE.match(t)
        if m:
            return int(m.group(1))
    return None


def _gecerli_ay_gun(ay: int, gun: int) -> bool:
    try:
        date(2024, ay, gun)  # artık yıl: 02-29 geçerli
        return True
    except ValueError:
        return False


def bozuk_etiketler(tags) -> list[str]:
    """Kural önekiyle başlayıp biçimi geçersiz etiketler (doctor uyarısı; yazım durmaz)."""
    out = []
    for t in tags:
        if not t.startswith(KURAL_ONEKLERI):
            continue
        m = YILLIK_RE.match(t)
        if m and _gecerli_ay_gun(int(m.group(1)), int(m.group(2))):
            continue
        if HATIRLAT_RE.match(t):
            continue
        out.append(t)
    return out


def sonraki(ay: int, gun: int, bugun: date) -> date:
    """`bugun` ya da sonrasındaki ilk (ay, gün). 29 Şubat artık olmayan yılda 28 Şubat'a düşer."""
    for yil in (bugun.year, bugun.year + 1, bugun.year + 2):
        try:
            d = date(yil, ay, gun)
        except ValueError:
            d = date(yil, ay, gun - 1)
        if d >= bugun:
            return d
    raise ValueError("tarih hesaplanamadı")  # pragma: no cover — iki yıl içinde her zaman bulunur


def yaklasanlar(rows, bugun: date, pencere: int) -> list[tuple[int, str, object]]:
    """(kalan gün, "AA-GG", satır) — pencere içindeki yıllık tarihler, en yakın önce (eşitlikte kimlik).
    Kaydın `hatirlat:N` etiketi varsa onun penceresi N gündür."""
    out = []
    for r in rows:
        tags = etiketler(r)
        ag = yillik(tags)
        if ag is None:
            continue
        w = hatirlat(tags)
        w = pencere if w is None else w
        d = sonraki(ag[0], ag[1], bugun)
        kalan = (d - bugun).days
        if kalan <= w:
            out.append((kalan, f"{ag[0]:02d}-{ag[1]:02d}", r))
    out.sort(key=lambda x: (x[0], x[2]["id"]))
    return out


def kisisel_mi(row) -> bool:
    """Kişi, rutin ya da yıllık tarih kaydı mı (entity ya da etiket kuralıyla)?"""
    e = _entity(row)
    return e.startswith(KISI_ONEK) or e in KISISEL_ENTITY or yillik(etiketler(row)) is not None


def gece_disi(row) -> bool:
    """Gece LLM'ine (sağlayıcıya) gönderilmeyecek kayıt: kişisel kayıt ya da `private` görünürlük."""
    try:
        vis = row["visibility"]
    except (KeyError, IndexError):
        vis = None
    return vis == "private" or kisisel_mi(row)


def adlar_gecen(prompt: str, adlar) -> list[str]:
    """Mesajda geçen kişi adları. Ad bütün sözcük olarak aranır; ek kesme işaretiyle ayrılır ("Ornek'in" eşleşir,
    "Ornekler" eşleşmez). `ayse-nur` adı "Ayşe Nur" ile de eşleşir. Karşılaştırma Türkçe katlamalıdır (ş→s, İ→i)."""
    folded = textnorm.fold_tr(prompt)
    out = []
    for ad in sorted(set(adlar)):
        parcalar = [p for p in textnorm.fold_tr(ad).split("-") if p]
        if not parcalar or len("".join(parcalar)) < AD_MIN:
            continue
        rx = r"(?<![0-9a-z])" + r"[\s-]+".join(re.escape(p) for p in parcalar) + r"(?![0-9a-z])"
        if re.search(rx, folded):
            out.append(ad)
    return out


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


# Özel kayıt kapalı cihazda (ozel_kayit: hayir) indeks sorgularından düşen kayıtlar: private görünürlük ve
# kişisel katman (kişi, rutin, tarih varlıkları ve `yillik:` etiketi). `kisisel_mi` ile aynı kural, SQL biçiminde;
# `yillik:` öneki biçimine bakmadan düşer (bozuk etiketli kayıt da gösterilmez).
def ozel_disi_sql(alias: str = "") -> str:
    a = f"{alias}." if alias else ""
    return (f"AND {a}visibility != 'private' "
            f"AND NOT (COALESCE({a}entity, '') LIKE '{KISI_ONEK}%' "
            f"OR COALESCE({a}entity, '') IN ({', '.join(repr(e) for e in KISISEL_ENTITY)}) "
            f"OR (char(10) || COALESCE({a}tags, '') || char(10)) LIKE '%' || char(10) || 'yillik:%') ")


def ozel_kayit_mi(row) -> bool:
    """Özel kayıt kapalı cihazda gösterilmeyecek kayıt (`ozel_disi_sql` ile aynı kural, satır biçiminde)."""
    try:
        vis = row["visibility"]
    except (KeyError, IndexError):
        vis = None
    e = _entity(row)
    return (vis == "private" or e.startswith(KISI_ONEK) or e in KISISEL_ENTITY
            or any(t.startswith("yillik:") for t in etiketler(row)))
