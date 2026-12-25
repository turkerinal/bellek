"""Türkçe katlama, tokenizasyon, hafif kökleme, slug.

İndeks ve sorgu AYNI fonksiyonlardan geçer (11 §10). Ham metin yalnız görüntülemeye.
Bu modül saf fonksiyonlardan oluşur: G/Ç yok, saat yok, ağ yok.
"""

from __future__ import annotations

import functools
import hashlib
import re
import unicodedata

# İ→i  I→ı→i  ş→s  ğ→g  ü→u  ö→o  ç→c   (I önce ı'ya, sonra ı→i: noktasız/noktalı
# ayrımı aramada kaybolur; ışık / IŞIK / isik aynı kümeye düşer.)
_TR_MAP = str.maketrans({
    "İ": "i", "I": "i", "ı": "i", "i": "i",
    "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g",
    "Ü": "u", "ü": "u", "Ö": "o", "ö": "o",
    "Ç": "c", "ç": "c", "Â": "a", "â": "a", "Î": "i", "î": "i", "Û": "u", "û": "u",
})

# Unicode harf/rakam dizileri (alt çizgi ayırıcıdır). Eskiden `[a-z0-9]+` idi: Kiril, Yunan,
# CJK metin HİÇ token üretmiyor, bu kayıtlar aranamıyor ve normalize özetleri çakışıyordu
# (hepsi sha("") — farklı iddialar "aynı iddia" sayılıp yazılmıyordu). Türkçe katlama
# sonrası ASCII'dir; Türkçe/İngilizce token kümesi değişmez.
# Hece yazıları (abugida: Hint yazıları, Tay, Lao, Tibet, Myanmar, Khmer, Bali, Cava, Brahmi ailesi...): sesli
# harf işaretleri ve virama harfin KENDİSİDİR, aksan değildir. Bu bloklardaki işaretler (Mn/Mc/Me) silinmez ve
# sözcüğün parçası sayılır; yoksa "बैकअप" "कअप"a, "সার্ভার" "রভ"ye iniyordu. Latin/Yunan/Kiril aksanı ile
# Arapça hareke ve İbranice nikud (isteğe bağlı işaretler) eskisi gibi silinir.
_ABUGIDA_BLOKLARI = (
    (0x0900, 0x0DFF), (0x0E00, 0x0EFF), (0x0F00, 0x0FFF), (0x1000, 0x109F), (0x1700, 0x17FF), (0x1900, 0x1AAF),
    (0x1B00, 0x1BFF), (0x1C00, 0x1C4F), (0xA800, 0xA8FF), (0xA900, 0xA9FF), (0xAA00, 0xAAFF), (0xABC0, 0xABFF),
    (0x11000, 0x114FF), (0x11580, 0x11DFF),
)
_ABUGIDA_ISARET = frozenset(
    chr(c) for a, b in _ABUGIDA_BLOKLARI for c in range(a, b + 1) if unicodedata.category(chr(c)).startswith("M")
)


def _sinif(karakterler) -> str:
    """Karakter kümesinden sıralı aralıklarla bir regex karakter sınıfı gövdesi."""
    kod = sorted(ord(ch) for ch in karakterler)
    parcalar, i = [], 0
    while i < len(kod):
        j = i
        while j + 1 < len(kod) and kod[j + 1] == kod[j] + 1:
            j += 1
        parcalar.append(re.escape(chr(kod[i])) + ("-" + re.escape(chr(kod[j])) if j > i else ""))
        i = j + 1
    return "".join(parcalar)


_TOKEN_RE = re.compile(r"(?:[^\W_]|[" + _sinif(_ABUGIDA_ISARET) + r"])+")
# Boşluksuz yazılar (Han, kana, Hangul; Tay, Lao, Myanmar, Khmer): kelime sınırı yok; dizi örtüşen ikililere
# bölünür (tek karakterlik dizi kendisi kalır). Sözlüksüz, deterministik; sorgu ve indeks aynı yoldan geçer.
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff"
                     r"\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff]+")

# Bilinçli olarak KISA: "durum", "proje", "karar" gibi içerik kelimeleri burada
# YOKTUR (stopword_trap bandı). Yalnız bağlaç/edat/zamir.
STOPWORDS = frozenset(
    """
    ve veya ile ama fakat ancak ya da de ki mi mu bir bu su o icin gibi kadar daha cok
    en hem ne nasil niye hangi her hic sey ben sen biz siz onlar bunu sunu onu
    bunlar olarak olan oldu olur olsun var yok degil ise eger diye ayni sadece yalniz
    the a an and or of to in on for is are was were be been it this that with as at by
    from not no yes do does did can will
    """.split()
)

# Denetim 2026-12-11: yalnız ARAMA terimlerinden düşen ek sözcükler (zamir, soru sözcüğü, soru eki, "etmek" yardımcı
# fiili). Kişisel asistan sorusu bunlarla dolu ("bana nasıl hitap etmelisin", "ne zaman", "kurabilir miyim") ve
# kayıtta karşılıkları yoktur; ortak terim sayısını şişirip ilgisiz kaydı kapıdan geçiriyor ya da gerçek kaydı
# bırakıyorlardı. Kullanıcı alıntısı eşiği, slug ve onay-sözcüğü denetimi çekirdek STOPWORDS'le kalır
# (güvenlik kuralı değişmesin: "bana üstadım de" yine iki içerik kelimesi sayılır).
ARAMA_STOPWORDS = STOPWORDS | frozenset(
    """
    bana beni sana seni bize bizi size sizi onlara bunlara sunlara bende sende
    misin miyim miyiz misiniz musun muyum muyuz musunuz midir mudur
    nerede neresi nereye nereden nerde hangisi hangileri kim kimin kime nedir zaman
    etmek etmeli etmelisin etmeliyim etmeliyiz etmem edeyim edelim eder ederim ederiz edebilir edebilirim
    """.split()
)

# Hafif Türkçe ek budayıcı (katlanmış ASCII üzerinde). Uzundan kısaya; sabit noktaya kadar (en çok 4 tur).
# Amaç dilbilimsel doğruluk değil, indeks ile sorgunun AYNI kökü üretmesi (suffix / suffix_pair bantları
# ölçer). Kural: _MIN_STEM (=4) karakter ya da daha kısa token hiç budanmaz; budanan kökte en az
# _MIN_STEM-1 (=3) karakter kalır (kedi→kedi, kedisi→ked).
_SUFFIXES = tuple(sorted(
    """
    iyorum iyorsun iyoruz iyor uyor irken arken erken urken makta mekte mak mek
    melisiniz malisiniz meliyim maliyim melisin malisin meliyiz maliyiz meli mali
    abilirim ebilirim abilir ebilir yalim yelim alim elim mam mem yayim yeyim ayim eyim
    arsa erse irsa irse ursa urse ir ur ar er
    acak ecek dik dim din duk dum dun tik tim di du mis mus inca ince unca unce ip up
    larindan lerinden larinda lerinde larina lerine larini lerini lariyla leriyle
    lari leri lar ler
    sindan sinden sinda sinde sina sine sini siyla siyle
    ndan nden nda nde nin nun nan nen ina ine ini inu
    dan den tan ten da de ta te
    yla yle yi yu ya ye
    imiz umuz miz muz larim lerim la le si su in un im um
    i u a e
    """.split(),
    key=len, reverse=True,
))
_EK_KUMESI = frozenset(_SUFFIXES)
_EK_UZUNLUKLARI = tuple(sorted({len(e) for e in _SUFFIXES}, reverse=True))
_MIN_STEM = 4
# Kısa iyelik ekleri (-im/-um) yalnız en az _MIN_STEM karakter kök bırakıyorsa budanır: "hitabım"→hitap,
# "adresim"→adres; ama "doğum"→dog, "günüm"→gun gibi kökün kendisini yiyen kesimler yapılmaz.
_UZUN_KOK_EKLERI = frozenset({"im", "um"})
_SOFTEN = {"g": "k", "b": "p", "d": "t"}  # ışığı→isig→isik, kitabı→kitab→kitap


def _fold_tr_hesap(text: str) -> str:
    """Türkçe-güvenli küçük harf + aksan katlama. ASCII'ye en yakın biçimi döndürür."""
    # casefold: ß→ss, ς→σ; ASCII ve katlanmış Türkçe için lower() ile aynı. Sabit noktaya kadar:
    # büyük/küçük eşlemesi olmayan harf simgeleri (ℂ, 𝐒) NFKD'den SONRA büyük harfe açılır; tek tur
    # bunları büyük harf bırakıyor, "𝐒𝐞𝐫𝐯𝐞𝐫" yazılmış kayıt "server" aramasında çıkmıyordu.
    t = text
    for _ in range(3):
        t = t.translate(_TR_MAP).casefold()
        t = unicodedata.normalize("NFKD", t)
        # Hızlı yol (sonuç aynı): ASCII metinde birleşen işaret ya da abugida işareti yoktur, süzgeç bir şey atmaz;
        # küçük harfse casefold/çeviri değiştirmez (döngü biterdi), NFC kimliktir. NFKD büyük harf açtıysa ("𝐒"→"S")
        # hızlı yol alınmaz, ikinci tur eskisi gibi döner. Katlanmış Türkçe neredeyse hep ASCII'dir.
        if t.isascii() and t.lower() == t:
            return t
        t = "".join(ch for ch in t if ch in _ABUGIDA_ISARET or not unicodedata.combining(ch))
        if t.casefold() == t and t.translate(_TR_MAP) == t:  # NFKD büyük harf ya da ı açtıysa ikinci tur
            break
    # NFC: NFKD'nin jamo'ya ayırdığı Hangul hecelerini geri birleştirir (Latin için etkisiz).
    return unicodedata.normalize("NFC", t)


def _stem_hesap(token: str) -> str:
    t = token
    # Ek tablosu Türkçedir: yalnız ASCII (katlanmış Türkçe/İngilizce) kelime budanır.
    if t.isdigit() or len(t) <= _MIN_STEM or not t.isascii():
        return t
    # Sabit nokta: ek budama değişiklik kalmayana kadar sürer (en çok 4 tur). Sabit tur
    # sayısı aynı kelimenin farklı ekli biçimlerini farklı köke indiriyordu
    # (sertifikaların→sertifika, sertifikaları→sertifik); holdout h08 bunu gösterdi.
    for _ in range(4):
        # Her uzunlukta en çok bir ek sona uyar: tabloyu gezmek yerine uzundan kısaya kuyruk kümede aranır (S-196).
        for n in _EK_UZUNLUKLARI:
            suf = t[-n:]
            if suf in _EK_KUMESI and len(t) - n >= _MIN_STEM - (suf not in _UZUN_KOK_EKLERI):
                t = t[:-n]
                break
        else:
            break
    if len(t) >= _MIN_STEM and t[-1] in _SOFTEN:
        t = t[:-1] + _SOFTEN[t[-1]]
    return t


def _split_cjk(tok: str) -> list[str]:
    if not _CJK_RE.search(tok):
        return [tok]
    out: list[str] = []
    pos = 0
    for m in _CJK_RE.finditer(tok):
        if m.start() > pos:
            out.append(tok[pos:m.start()])
        run = m.group()
        out += [run] if len(run) == 1 else [run[i:i + 2] for i in range(len(run) - 1)]
        pos = m.end()
    if pos < len(tok):
        out.append(tok[pos:])
    return out


def raw_tokens(text: str) -> list[str]:
    return [p for tok in _TOKEN_RE.findall(fold_tr(text)) for p in _split_cjk(tok)]


# Tireli kimlikler (S-60, D-68, ADR-0007, gpt-5): belirteç ayırıcı tireyi böldüğü için "S-60" yalnız "60" kalıyor,
# tek harf düşüyordu; "S-60 kararı" araması S-80 kaydını getiriyordu (S-91). Kimlik AYRICA tek belirteç olarak
# eklenir ("s-60"); tire `_TOKEN_RE` belirtecinde bulunmadığı için sıradan kelimeyle çakışmaz. Parçalar yerinde kalır.
_ID_RE = re.compile(r"(?<![\w-])([a-z]{1,8})-(\d{1,6})(?!\w)")


def id_tokens(text: str) -> list[str]:
    """Metindeki tireli kimlik belirteçleri (katlanmış, ör. `s-60`), geçiş sırasıyla."""
    return [f"{a}-{n}" for a, n in _ID_RE.findall(fold_tr(text))]


def _terms_hesap_ham(text: str) -> list[str]:
    """terms'in budanmamış belirteçleri (stopword ve tek karakter düşmüş, kimlikler hariç)."""
    return [tok for tok in raw_tokens(text) if not ((len(tok) < 2 and not _CJK_RE.match(tok)) or tok in ARAMA_STOPWORDS)]


@functools.lru_cache(maxsize=8)
def _terms_onbellek(text: str) -> tuple[str, ...]:
    return tuple([stem(tok) for tok in _terms_hesap_ham(text)] + id_tokens(text))


def content_terms(text: str) -> set[str]:
    """Kullanıcı alıntısı eşiği için içerik kelimeleri: yalnız çekirdek STOPWORDS düşer (arama listesi değil)."""
    return {stem(tok) for tok in raw_tokens(text)
            if not ((len(tok) < 2 and not _CJK_RE.match(tok)) or tok in STOPWORDS)} | set(id_tokens(text))


def terms(text: str) -> list[str]:
    """Sıralı, tekrarlı kök listesi (stopword ve tek karakter düşer; tek CJK karakteri kalır). Tireli kimlikler
    (`s-60`) sona ek belirteç olarak eklenir. Önbellekli (aynı dev istem kanca yolunda defalarca soruluyordu);
    her çağrı YENİ liste döndürür."""
    return list(_terms_onbellek(text))


# Saf fonksiyon önbellekleri: kanca yolu aynı (≈1 MB'a dek) istemi `terms`/`fold_tr` ile defalarca işliyordu
# (5 sn bütçe yük altında aşılıyordu). Boyutlar küçük: uzun yaşayan süreçte (serve) en çok birkaç dev metin tutulur.
fold_tr = functools.lru_cache(maxsize=16)(_fold_tr_hesap)
fold_tr.__doc__ = _fold_tr_hesap.__doc__
stem = functools.lru_cache(maxsize=65536)(_stem_hesap)
stem.__doc__ = _stem_hesap.__doc__


# İndeks terimleri bu modülün tablolarından türer (ek tablosu, durak sözcükler, katlama, bölme). 0.75.0'da tablo
# değişti ama indeks sürümü artmadı: güncellenen motor eski köklerle kurulu indekse yeni köklerle soru sordu
# (canlı vault kopyasında sınav-2 MRR 0,956 → 0,911). Parmak izi indeks sürümüne girer; terim üretimi değişince
# indeks kendiliğinden yeniden kurulur, elle sürüm artırmayı unutmak artık mümkün değil.
_PARMAK_IZI_ORNEK = (
    "Kullanıcıların sertifikaları yenilenmeliydi; yapayım, geldi, azalınca, olursa, kotası, hitabım, "
    "ışığı kitabı S-60 Straße 𝐒𝐞𝐫𝐯𝐞𝐫 東京都 서울특별시 ภาษาไทย हिन्दी العربية Ελληνικά bana nerede etmek"
)


def terim_parmak_izi() -> str:
    """Terim üretiminin (`terms`) kısa parmak izi: tablolar ve sabit bir örnek metnin çıktısı."""
    h = hashlib.sha256()
    for parca in (_SUFFIXES, sorted(STOPWORDS), sorted(ARAMA_STOPWORDS), sorted(_UZUN_KOK_EKLERI),
                  sorted(_SOFTEN.items()), _MIN_STEM, _terms_hesap_ham(_PARMAK_IZI_ORNEK),
                  [_stem_hesap(t) for t in _terms_hesap_ham(_PARMAK_IZI_ORNEK)], id_tokens(_PARMAK_IZI_ORNEK)):
        h.update(repr(parca).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()[:10]


def onbellek_temizle() -> None:
    """Testler ve ölçüm için: textnorm önbelleklerini boşaltır."""
    for f in (fold_tr, stem, _terms_onbellek):
        f.cache_clear()


# Yalnız onay/devam sözcüklerinden oluşan mesaj ("tamam", "evet devam et", "ok go on") konu adlandırmaz; yine de
# hemen her kayıt bu sözcüklerden birini taşıdığı için kanca ilgisiz kayıt enjekte ediyordu (S-92). Katlanmış,
# budanmamış biçimler. İçerik kelimesi (durum, proje, kota...) burada YOKTUR: tek konu sözcüğü aramayı açık tutar.
ACK_WORDS = frozenset(
    """
    evet hayir tamam tamamdir tmm tm peki olur olsun devam et etsin edelim ediyoruz edebilirsin edin
    bitti bitir onay onayla onayliyorum onayladim kabul hepsi hepsini yap yapalim yapabilirsin yapin
    basla baslayalim baslat hadi tesekkur tesekkurler tesekkurederim sagol sagolun eyvallah aynen harika
    super guzel iyi anlasildi anladim tabii tabi elbette dogru lutfen simdi
    ok okay okey yes yep yeah sure thanks thank you done go on continue proceed please good great fine
    """.split()
)
_ACK_MAX_TOKENS = 12


def strip_ack(text: str) -> str:
    """Kanca sorgusu için: onay/dolgu sözcükleri ("tamam", "devam et", "lütfen") çıkarılmış sorgu. Hemen her kayıt
    bu sözcüklerden birini taşıdığı için karışık mesajda ilgisiz kayıtları öne çıkarıyorlardı (S-92). Konu sözcüğü
    kalmazsa metin DEĞİŞMEZ; tireli kimlikler korunur. Notlar değişmeden indekslenir (yalnız sorgu tarafı)."""
    toks = raw_tokens(text)
    kept = [t for t in toks if t not in ACK_WORDS]
    if len(kept) == len(toks) or not any(t not in STOPWORDS for t in kept):
        return text
    return " ".join(kept + id_tokens(text))


def is_ack_only(text: str) -> bool:
    """Mesaj yalnız onay/devam sözcüklerinden (ve bağlaçlardan) mı oluşuyor? Boş, uzun ya da tek bir başka
    sözcük/sayı/kimlik içeren mesaj False döner."""
    toks = raw_tokens(text)
    if not toks or len(toks) > _ACK_MAX_TOKENS or id_tokens(text):
        return False
    return all(t in ACK_WORDS or t in STOPWORDS for t in toks) and any(t in ACK_WORDS for t in toks)


def term_set(text: str) -> set[str]:
    return set(terms(text))


def slugify(text: str, max_words: int, max_chars: int) -> str:
    # Slug id'ye girer (schema.ID_RE: ASCII). Latin dışı metinde slug "kayit" olur; arama etkilenmez.
    ascii_toks = [w for w in raw_tokens(text) if w.isascii()]
    words = [w for w in ascii_toks if w not in STOPWORDS] or ascii_toks or ["kayit"]
    slug = "-".join(words[:max_words])[:max_chars].strip("-")
    return slug or "kayit"


def norm_text_hash(text: str) -> str:
    """Enjeksiyon yankısı karşılaştırması için normalize metin özeti (D10)."""
    # Token çıkmayan metin (yalnız simge/emoji) boş dizeye çökmesin: farklı iddialar
    # aynı özeti alıp "aynı iddia" sayılıyordu (veri kaybı). Ham metne geri düşülür.
    norm = " ".join(raw_tokens(text)) or " ".join(text.casefold().split())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Satır kırıcılar ve kontrol karakterleri: C0 (sekme HARİÇ), DEL, C1 (\x85 dahil), U+2028/U+2029.
# Çevresindeki yatay boşlukla birlikte TEK boşluğa iner; sekme ve sıradan boşluk dizileri
# olduğu gibi kalır (meşru kayıtların içerik özeti değişmesin diye).
_BREAK_RE = re.compile(r"[ \t]*[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]+[ \t]*")


def one_line(text):
    """Tek satır olması gereken alanı (text, desen, etiket…) tek satıra indirir.

    Satır içi basılan alan satır sonu taşırsa karta sahte bölüm/kayıt satırı sokabilir
    (`\\n## Pinned notes\\n- [doc:…]`). Yazımda ve her basım noktasında aynı fonksiyon
    kullanılır. Dize olmayan değer (None, sayı) aynen döner."""
    if not isinstance(text, str):
        return text
    if text.isprintable():
        return text
    return _BREAK_RE.sub(" ", text)


def one_line_row(row, skip: tuple[str, ...] = ("body",)) -> dict:
    """İndeks satırının (sqlite3.Row ya da dict) dize alanlarını tek satıra indirir; `skip`
    alanları (çok satırlı gövde) dokunulmadan kalır."""
    return {k: (v if k in skip else one_line(v)) for k, v in dict(row).items()}


# Kapanışı unutulmuş blok metnin sonuna dek özeldir (sızdırmaktansa fazlasını çıkarır; işaret metinde görünür kalır).
# Ters tırnak içindeki `<private>` etiketin kendisinden söz eder, açılış sayılmaz.
_PRIVATE_RE = re.compile(r"<private>.*?</private>|(?<!`)<private>(?!`).*\Z", re.DOTALL | re.IGNORECASE)


def strip_private(text: str) -> tuple[str, int]:
    """`<private>…</private>` bölümlerini ve kapanmamış `<private>` sonrasını çıkarır; (temiz metin, çıkarılan blok sayısı)."""
    cleaned, n = _PRIVATE_RE.subn("[özel içerik çıkarıldı]", text)
    return cleaned, n
