"""Web görevlerinin tarayıcı sürücüsü: kurulu `agent-browser` CLI'sini gözetimsiz ve güvenilmeyen kullanım için sarar.

Kim güvenilmez: sayfa (düşmanca olabilir) ve eylemi isteyen model (sayfadan yönlendirilmiş olabilir). Bu yüzden
kararların hepsi burada, kodda verilir; model CLI'yi, tarayıcıyı ve ağı görmez, yalnız bu sınıfın döndürdüğü temizlenmiş
metni ve öğe listesini görür.

- Her örnek boş geçici profil, rastgele oturum adı ve temiz ortamla açılır. Kullanıcının tarayıcısı, profili ve öteki
  agent-browser oturumları kullanılmaz; `close --all` çağrılmaz.
- Site sınırı `tarayici_vekil`dedir: tarayıcının tek çıkışı yerel süzgeç vekilidir ve Linux'ta tarayıcı yalnız o vekilin
  göründüğü ayrı bir ağ alanında çalışır. Buradaki adres denetimleri (gezinmeden önce ve her eylemden sonra) ikinci kattır.
- `tikla` bağlantıya fareyle basmaz: denetlenen hedef adresi açar. Sayfanın tıklama betiği çalışmaz, açılan adres
  modele gösterilen adrestir.
- Oturumlu kip (`oturum=`): yalnız kullanıcının `oturum_ac` ile açtığı görünür pencerede KENDİSİNİN giriş yaptığı, işe özel
  profil kullanılır. O pencerede uzaktan denetim kapısı yoktur: hiçbir şey okunmaz, kaydedilmez. Bu kip yalnız Firefox ve
  ağ kafesiyle çalışır; kafes açılamıyorsa kapalıdır.
- `islem` (düğme, form) sınıfı kodda verir (`siniflandir`) ve `yetki`yi kendisi uygular. Geri alınamaz adım yalnız
  `tam` yetkide ve o öğeye, sayfaya ve metne bağlı tek kullanımlık onayla yapılır. Kesin olan: site sınırı, parola/kart/kod
  alanlarının tipi, onay zorunluluğu. Sezgisel olan: bir düğmenin ne yaptığının etiket, form ve sayfadan çıkarılması;
  bu yüzden bilinmeyen her düğme "geri alınamaz" sayılır.
- Ana süreç nasıl ölürse ölsün kafes süreci tarayıcıyı ve geçici dosyaları temizler; ayrıca ömür sınırı vardır.

Yapmaz: CAPTCHA ya da giriş duvarı aşmaz, parola/kart/kod alanı doldurmaz, dosya yüklemez/indirmez, sayfada betik
çalıştırmaz, tarayıcının kendi korumalı alanını kapatmaz, hiçbir şey indirmez/kurmaz.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import tempfile
import time
import unicodedata
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from .. import _io
from . import tarayici_vekil as ag
from .tarayici_vekil import parse_qsl, unquote, urljoin, urlsplit  # yalnız adres ayrıştırma; ağ erişimi vekildedir

ONAY_BEKLEME_TAVANI = 1800.0  # insan onayı beklerken süre bütçesinden düşülmeyen toplam saniye
METIN_TAVANI = 40_000
OGE_TAVANI = 200
AD_TAVANI = 200
BOS = "about:blank"
_ON_EK = "bellek-tarayici-"
# Modele sunulan, üzerinde eylem istenebilen roller. Başlık ve iç çerçeve gibi roller listeye girmez.
_ROLLER = frozenset({"link", "button", "textbox", "searchbox", "combobox", "checkbox", "radio", "switch", "spinbutton",
                     "slider", "tab", "menuitem", "menuitemcheckbox", "menuitemradio", "option", "listbox"})


class TarayiciHatasi(RuntimeError):
    """Tarayıcı eylemi yapılamadı."""


class TarayiciYok(TarayiciHatasi):
    """agent-browser ya da uygun bir tarayıcı yok."""


class SiteIzinYok(TarayiciHatasi):
    """Adres izinli site listesinin dışında; sayfadan çıkıldı, içeriği verilmedi."""


class EylemYasak(TarayiciHatasi):
    """Eylem bu yetkiyle ya da hiçbir yetkiyle yapılmaz."""


class OnayGerek(EylemYasak):
    """Eylem ancak insan onayıyla yapılır (`onay_istegi` ile istenir)."""


class OturumHatasi(TarayiciHatasi):
    """Oturumla ilgili hataların ortak tabanı (uygunsuz ad, saklanamayan ya da silinemeyen oturum)."""


class OturumYok(OturumHatasi):
    """Bu adla açılmış oturum yok (hiç açılmamış, yarım kalmış ya da silinmiş)."""


class OturumMesgul(OturumHatasi):
    """Oturumu şu anda başka bir koşu kullanıyor."""


class OturumSuresiDoldu(OturumHatasi):
    """Oturumlu koşu bir giriş sayfasına düştü; kullanıcı `oturum_ac` ile yeniden giriş yapmalı.

    Sezgiseldir ve yalnız `oturum=` ile açılan koşuda, sayfa okunurken verilir. İki belirtiden biri yeter:
    1. İstenen adres giriş adresi değilken sayfa bir giriş adresine yönlendi (`/login`, `/uye-girisi`, `login.` alan
       adı gibi; tek başına `giris` "başlangıç" da demek olduğundan parola alanı da aranır).
    2. Sayfada tek parola alanlı bir giriş formu var ve sayfa esasen o form: adres, başlık ya da h1 giriş diyor veya form
       dışında neredeyse hiç metin yok. Üst/yan menüdeki küçük giriş formu, gizli form ve parola değiştirme formu sayılmaz.
    Parola sormayan, adresi ve başlığı da belli etmeyen bir giriş sayfası yakalanmaz. Giriş liste dışı bir alan
    adındaysa bunun yerine `SiteIzinYok` gelir."""


class SinirAsildi(TarayiciHatasi):
    """Süre, sayfa ya da veri sınırı doldu."""


class OgeDegisti(TarayiciHatasi):
    """Öğe listede yok ya da gösterildiğinden beri değişti; sayfa yeniden okunmalı."""


@dataclass
class Sayfa:
    url: str
    baslik: str
    metin: str
    ogeler: list
    notlar: list = field(default_factory=list)


@dataclass(eq=False)
class Onay:
    """Tek bir işlemin onay isteği. `ozet` insana gösterilir; `onayla()` yalnız insanın "evet"inden sonra çağrılır.
    Bir kez kullanılır; öğe, sayfa, form değerleri ya da metin değişmişse geçersizdir."""
    kimlik: str
    ozet: dict
    _iz: str = field(repr=False, default="")
    _zaman: float = field(repr=False, default=0.0)
    onaylandi: bool = False

    def onayla(self) -> "Onay":
        self.onaylandi = True
        return self


class _Komut(Exception):
    """agent-browser komutu hata döndürdü (ileti sayfa metni taşıyabilir; olduğu gibi yukarı verilmez)."""


class _Zaman(Exception):
    pass


def site_dogrula(ad: str) -> str:
    """Site listesine yazılacak adı düzeltir (`Ornek.COM.` -> `ornek.com`, varsa `:kapı` kalır); uygun değilse Türkçe
    açıklamalı `SiteIzinYok`. İş kaydı oluşturulurken CLI'lar bunu çağırır; kurucu aynı kuralı yeniden uygular."""
    try:
        liste = ag.SiteListesi([ad])
    except ag.AdresHatasi as e:
        raise SiteIzinYok(f"{str(e)[:1].upper()}{str(e)[1:]}.") from None
    _, _, kapi = str(ad).strip().partition(":")
    return liste.adlar[0] + (f":{int(kapi)}" if kapi else "")


# --- metin temizliği ---------------------------------------------------------------------------------------------------

_GORUNMEZ = dict.fromkeys([0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, *range(0x180B, 0x1810),
                           *range(0xFE00, 0xFE10), *range(0xE0000, 0xE1000)])


def temizle(metin: str, tavan: int | None = None, *, satir: bool = True) -> str:
    """Denetim, yön, sıfır genişlik, etiket ve özel kullanım karakterlerini atar (modelden metin gizleme yolları);
    bellek'in kendi notuna benzeyen satır başlarını etkisizleştirir."""
    m = str(metin or "").replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace("\u2029", "\n")
    m = m.translate(_GORUNMEZ)
    m = "".join(c for c in m if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs", "Cn"))
    m = re.sub(r"\[(\s*bellek)", r"(\1", m, flags=re.I)
    if satir:
        m = re.sub(r"[^\S\n]+", " ", m)
        m = re.sub(r" ?\n ?", "\n", m)
        m = re.sub(r"\n{3,}", "\n\n", m).strip()
    else:
        m = re.sub(r"\s+", " ", m).strip()
    if tavan is not None and len(m) > tavan:
        m = m[:tavan].rstrip() + "…"
    return m


# --- motor bulma ---------------------------------------------------------------------------------------------------------

def _playwright_chromium() -> str | None:
    ev = Path.home()
    kokler = [ev / ".cache" / "ms-playwright", ev / "Library" / "Caches" / "ms-playwright"]
    aday = []
    for kok in kokler:
        for desen in ("chromium-*/chrome-linux*/chrome",
                      "chromium-*/chrome-mac*/*.app/Contents/MacOS/*"):
            for p in kok.glob(desen):
                no = re.search(r"chromium-(\d+)", str(p))
                if p.is_file() and os.access(p, os.X_OK):
                    aday.append((int(no[1]) if no else 0, str(p)))
    return max(aday)[1] if aday else None


def motorlar() -> list[tuple[str, str]]:
    """Bu makinede kurulu, kullanılabilecek motorlar: [(motor, yol)], tercih sırasıyla. Hiçbir şey indirilmez.

    Firefox önce gelir: ağ sınırı iki motorda da aynı vekil/kafesle sağlanır (ölçüldü), ama sistem Firefox'u paket
    yöneticisiyle güncellenir; Playwright'ın Chromium'u kendiliğinden güncellenmez."""
    bulunan = []
    firefox = (shutil.which("firefox") or shutil.which("firefox-esr")
               or next((p for p in ("/Applications/Firefox.app/Contents/MacOS/firefox",) if os.access(p, os.X_OK)), None))
    if firefox:
        bulunan.append(("firefox", firefox))
    chromium = next((y for y in map(shutil.which, ("google-chrome-stable", "google-chrome", "chromium",
                                                   "chromium-browser")) if y), None) or _playwright_chromium()
    if chromium:
        bulunan.append(("chrome", chromium))
    return bulunan


def hazir() -> tuple[bool, str]:
    """(kullanılabilir mi, Türkçe açıklama)."""
    if os.name == "nt":
        return False, "Web görevleri Windows'ta henüz kapalı: site sınırı orada sınanmadı."
    eksik = []
    if not shutil.which("agent-browser"):
        eksik.append("`agent-browser` komutu kurulu değil (Arch/CachyOS: `sudo pacman -S agent-browser`; "
                     "diğerleri: https://agent-browser.dev)")
    m = motorlar()
    if not m:
        eksik.append("tarayıcı yok: Firefox 150 ya da üstü (önerilen) ya da Chromium kurun")
    if eksik:
        return False, "Web görevleri için eksik: " + "; ".join(eksik) + "."
    return True, f"agent-browser ve {'Firefox' if m[0][0] == 'firefox' else 'Chromium'} hazır."


# --- sayfa HTML'inden öğe bağlamı -----------------------------------------------------------------------------------------

_BOS_ETIKET = frozenset("area base br col embed hr img input link meta param source track wbr".split())


class _Dugum:
    __slots__ = ("ad", "oz", "ust", "alt")

    def __init__(self, ad, oz, ust):
        self.ad, self.oz, self.ust, self.alt = ad, oz, ust, []

    def gez(self):
        yigin = [self]
        while yigin:
            d = yigin.pop()
            yield d
            yigin.extend(x for x in reversed(d.alt) if isinstance(x, _Dugum))

    def atalar(self):
        d = self.ust
        while d is not None:
            yield d
            d = d.ust

    def metin(self, tavan=4000) -> str:
        cikti, yigin, n = [], [self], 0
        while yigin and n < tavan:
            d = yigin.pop()
            if isinstance(d, str):
                cikti.append(d)
                n += len(d)
            elif d.ad not in ("script", "style", "template", "noscript"):
                yigin.extend(reversed(d.alt))
        return re.sub(r"\s+", " ", " ".join(cikti)).strip()[:tavan]


class _Belge(HTMLParser):
    """Tarayıcının verdiği DOM dökümünü (get html) ağaca çevirir. Belge HTML'i kurallı serileştirildiği için
    kapanışlar tamdır; gölge DOM ve iç çerçeveler dökümde yoktur (oradaki öğeler bulunamaz ve eylem reddedilir)."""

    def __init__(self, html: str):
        super().__init__(convert_charrefs=True)
        self.kok = self._uc = _Dugum("#belge", {}, None)
        self.feed(html)
        self.close()

    def handle_starttag(self, ad, oz):
        d = _Dugum(ad, {k: (v or "") for k, v in reversed(oz)}, self._uc)
        self._uc.alt.append(d)
        if ad not in _BOS_ETIKET:
            self._uc = d

    def handle_startendtag(self, ad, oz):
        self.handle_starttag(ad, oz)

    def handle_endtag(self, ad):
        d = self._uc
        while d is not None and d.ad != ad:
            d = d.ust
        if d is not None and d.ust is not None:
            self._uc = d.ust

    def handle_data(self, veri):
        self._uc.alt.append(veri)

    def bul(self, sec) -> list[_Dugum]:
        return [d for d in self.kok.gez() if sec(d)]


def _tur(d: _Dugum) -> str:
    return d.oz.get("type", "").strip().lower()


def _form(d: _Dugum, belge: _Belge) -> _Dugum | None:
    """Öğenin formu: `form="id"` özniteliği, yoksa en yakın <form> atası."""
    if d.oz.get("form"):
        return next((f for f in belge.bul(lambda x: x.ad == "form") if f.oz.get("id") == d.oz["form"]), None)
    return next((a for a in d.atalar() if a.ad == "form"), None)


def _form_ogeleri(form: _Dugum, belge: _Belge) -> list[_Dugum]:
    return belge.bul(lambda x: x.ad in ("input", "button", "select", "textarea") and _form(x, belge) is form)


_KATLA = str.maketrans({"ı": "i", "ş": "s", "ğ": "g", "ç": "c", "ö": "o", "ü": "u", "â": "a", "î": "i", "û": "u"})


def _duz(metin: str) -> str:
    """Karşılaştırma biçimi: küçük harf, Türkçe harfler ASCII, aksansız, camelCase ve ayraçlar boşluk."""
    m = re.sub(r"(?<=[a-zçğıöşü0-9])(?=[A-ZÇĞİÖŞÜ])", " ", str(metin or "")).replace("İ", "i").replace("I", "i")
    m = unicodedata.normalize("NFKD", m.lower().translate(_KATLA))
    m = "".join(c for c in m if not unicodedata.combining(c) and unicodedata.category(c) not in ("Cf", "Cc"))
    return re.sub(r"[^a-z0-9]+", " ", m).strip()


# Doldurulmayan alanlar: parola, kart/hesap numarası, tek kullanımlık kod, dosya.
_GIZLI_ALAN = re.compile(
    r"\b(sifre\w*|parola\w*|pass(?:word|wd|code|phrase)?|pwd|pin|pin kodu|otp|totp|2fa|mfa|one time|tek kullanimlik|"
    r"(?:dogrulama|onay|guvenlik|sms|aktivasyon) kodu|(?:verification|security|auth\w*|sms) code|"
    r"cvv2?|cvc2?|csc|cc (?:num\w*|no|exp\w*|csc|cvc|name)|card ?(?:number|no|num|holder|cvc|exp\w*)|"
    r"kart (?:no|numara\w*|sahibi|uzerindeki\w*|son)|credit ?card|kredi karti|debit|iban|son kullanma|expir\w+ date|"
    r"secret|gizli soru\w*|private key|seed phrase|recovery (?:code|phrase)|kurtarma kodu)\b")


def _gizli_alan(d: _Dugum, ad: str = "") -> bool:
    if _tur(d) in ("password", "file"):
        return True
    oto = d.oz.get("autocomplete", "").lower()
    if "cc-" in oto or "one-time-code" in oto or "password" in oto:
        return True
    return any(_GIZLI_ALAN.search(_duz(x)) for x in
               (d.oz.get("name"), d.oz.get("id"), d.oz.get("placeholder"), d.oz.get("aria-label"), ad) if x)


# --- işlem sınıflandırma (sezgisel; bilinmeyen = geri alınamaz) ---------------------------------------------------------

_ISARETLER = [(ad, re.compile(r"\b(?:" + desen + r")\b")) for ad, desen in (
    ("ödeme/sipariş", r"ode|oden\w*|odeme\w*|odeyin|odeyerek|satin al\w*|siparis\w*|sepet\w*|abone\w*|bagis\w*|rezerv\w*|kirala\w*|"
                      r"teklif ver\w*|havale|eft|transfer\w*|para (?:gonder|yatir|cek)\w*|pay|pays|payment\w*|checkout|purchase\w*|"
                      r"buy|order|orders|subscri\w*|donat\w*|book now|reserve|bid|upgrade"),
    ("silme/iptal", r"sil|silin|silme\w*|silinsin|siliniz|kaldir\w*|iptal\w*|sonlandir\w*|delete\w*|remov\w*|cancel\w*|erase|destroy\w*|"
                    r"discard|revoke\w*|terminate|purge|wipe|danger"),
    ("mesaj/gönderi", r"gonder\w*|yayinla\w*|yayimla\w*|paylas\w*|mesaj\w*|yanitla\w*|cevapla\w*|yorum\w*|ilet|davet\w*|send|submit|"
                      r"publish\w*|post|tweet|share|repl(?:y|ies)|comment\w*|invite\w*|message\w*"),
    ("başvuru/kayıt", r"basvur\w*|apply|application|kayit ol\w*|kaydol\w*|uye ol\w*|uyelik\w*|register|registration|sign ?up|enroll?|"
                      r"randevu\w*"),
    ("hesap/güvenlik", r"sifre\w*|parola\w*|password\w*|hesap(?!la)\w*|hesab\w*|account\w*|guvenlik\w*|security|2fa|mfa|yetki\w*|"
                       r"izin ver\w*|authori[sz]e\w*|grant|allow access|cikis(?: yap\w*)?|oturum\w*|log ?out|sign ?out|giris yap\w*|"
                       r"log ?in|sign ?in|onay\w*|confirm\w*|approve\w*|kabul (?:et|ediyor)\w*|agree|imzala\w*|profil\w*|ayar\w*|settings"),
)]
_SIRADAN = re.compile(
    r"(?:devam(?: et)?|ileri|geri|sonraki|onceki|ara|bul|filtrele|sirala|goster|listele|daha fazla(?: goster| yukle)?|"
    r"tumunu (?:gor|goster)|genislet|daralt|kapat|vazgec|temizle|sifirla|yenile|uygula|hesapla|sec|ac|menu|"
    r"next|previous|prev|back|continue|search|find|filter|sort|show(?: more| all)?|view(?: more| all)?|load more|more|"
    r"expand|collapse|close|clear|reset|refresh|apply filters?|go)\Z")
# Oturumluyken adres açmak da işlem yapabilir (/logout, ?action=delete). Yalnız bütün parça bir eylem adıysa sayılır;
# haber başlığı gibi uzun parçalar sayılmaz.
_EYLEM_SOZ = frozenset("""logout signout logoff cikis delete remove destroy sil kaldir unsubscribe cancel iptal approve onayla
confirm buy purchase satinal pay ode send gonder publish yayinla vote oyla like follow unfollow join leave accept reject revoke
disable enable activate deactivate reset add ekle""".split())


def _adres_eylemi(url: str) -> str:
    """Adres, açılması durum değiştirebilecek bir eylem adresine benziyorsa o sözcük; yoksa boş."""
    u = urlsplit(url)
    for parca in u.path.split("/"):
        soz = _duz(unquote(parca).rpartition(".")[0] or unquote(parca)).split()
        if 0 < len(soz) <= 3 and (soz[0] in _EYLEM_SOZ or "".join(soz[:2]) in _EYLEM_SOZ):
            return soz[0]
    for k, v in parse_qsl(u.query, keep_blank_values=True):
        for x in ((k,) if k.lower() in ("q", "query", "s", "search", "ara", "arama", "keyword") else (k, v)):
            soz = _duz(x).split()
            if 0 < len(soz) <= 2 and (soz[0] in _EYLEM_SOZ or "".join(soz) in _EYLEM_SOZ):
                return soz[0]
    return ""


# Oturumun düştüğünü anlama (sezgisel; `OturumSuresiDoldu` belgesine bakın).
_GIRIS_PARCA = frozenset("""login signin logon wplogin userlogin girisyap uyegirisi uyegiris kullanicigirisi kullanicigiris
oturumac""".split())
_GIRIS_METIN = re.compile(r"\b(?:giris yap\w*|(?:uye|kullanici|musteri) giris\w*|oturum ac\w*|log ?in|sign ?in|log ?on)\b|^giris\b")


def _giris_adresi(url: str) -> str:
    """"kesin" (`/login` gibi), "belki" (`/giris`) ya da boş."""
    u = urlsplit(url)
    parcalar = [_duz(re.sub(r"\.(?:php|aspx?|jsp|html?|do)\Z", "", unquote(x), flags=re.I)).replace(" ", "")
                for x in [x for x in u.path.split("/") if x][-2:]]
    if any(x in _GIRIS_PARCA for x in parcalar) or (u.hostname or "").partition(".")[0] in ("login", "signin", "giris"):
        return "kesin"
    return "belki" if "giris" in parcalar else ""


def _giris_sayfasi(belge: _Belge, baslik: str, adres: str = "") -> bool:
    """Sayfa esasen tek parola alanlı bir giriş formu mu? (Menüdeki küçük giriş formu değil.)"""
    def gorunmez(d):
        for x in (d, *d.atalar()):
            if (x.ad in ("header", "nav", "footer", "aside", "template", "noscript") or "hidden" in x.oz
                    or x.oz.get("aria-hidden") == "true" or (x.ad == "dialog" and "open" not in x.oz)
                    or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", x.oz.get("style", ""), re.I)):
                return True
        return False
    parolalar = [d for d in belge.bul(lambda x: x.ad == "input" and _tur(x) == "password") if not gorunmez(d)]
    if len(parolalar) != 1 or parolalar[0].oz.get("autocomplete", "").strip().lower() == "new-password":
        return False
    form = _form(parolalar[0], belge)
    govde = next(iter(belge.bul(lambda x: x.ad == "body")), belge.kok)
    if adres or any(_GIRIS_METIN.search(_duz(x)) for x in (baslik, *(h.metin(200) for h in belge.bul(lambda x: x.ad == "h1")))):
        return True
    ic = (form or govde).metin() + " " + " ".join(
        x.oz.get("value", "") for x in (_form_ogeleri(form, belge) if form else []) if _tur(x) in ("submit", "button"))
    disi = len(govde.metin()) - (len(form.metin()) if form else 0)
    return bool(_GIRIS_METIN.search(_duz(ic))) and disi < 200


# Banka, yatırım ve ödeme siteleri. Liste ve sözcük kuralı EKSİKTİR (adı bunları çağrıştırmayan bir site yakalanmaz);
# asıl sınır kullanıcının yazdığı site listesidir.
_FINANS_SITE = frozenset("""
ziraatbank.com.tr isbank.com.tr garantibbva.com.tr akbank.com yapikredi.com.tr halkbank.com.tr vakifbank.com.tr
qnb.com.tr qnbfinansbank.com denizbank.com teb.com.tr ing.com.tr enpara.com kuveytturk.com.tr albaraka.com.tr
turkiyefinans.com.tr sekerbank.com.tr odeabank.com.tr hsbc.com.tr fibabanka.com.tr papara.com ininal.com tosla.com
midas.com.tr getmidas.com matriksdata.com gedik.com infoyatirim.com osmanlimenkul.com.tr a1capital.com.tr
btcturk.com paribu.com binance.com binance.tr coinbase.com kraken.com okx.com bybit.com kucoin.com bitget.com
paypal.com stripe.com wise.com revolut.com iyzico.com payoneer.com skrill.com interactivebrokers.com etoro.com
robinhood.com fidelity.com schwab.com vanguard.com chase.com wellsfargo.com citi.com
""".split())
_FINANS_SOZ = re.compile(r"bank|menkul|yatirim|broker|kripto|crypto|bitcoin|forex|kambiyo")


def finans_sitesi(host: str) -> bool:
    return bool(any(host == s or host.endswith("." + s) for s in _FINANS_SITE) or _FINANS_SOZ.search(host))


# --- oturum deposu -------------------------------------------------------------------------------------------------------

def _depo() -> Path:
    x = os.environ.get("XDG_DATA_HOME") or ""
    return (Path(x) if os.path.isabs(x) else Path.home() / ".local" / "share") / "bellek" / "tarayici"


def oturum_yolu(ad: str) -> Path:
    """Oturumun klasörü (var olmayabilir). Kasa içine düşen ya da sembolik bağlantılı yol reddedilir."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,39}", str(ad or "")):
        raise OturumHatasi("Oturum adı küçük harf, rakam, '-' ve '_' ile en çok 40 karakter olmalı.")
    p = _depo() / ad
    gercek = p.resolve()
    if any((u / ".bellek-vault").exists() for u in (gercek, *gercek.parents)):
        raise OturumHatasi("Oturum deposu bir bellek kasasının içine düşüyor; çerezler kasaya yazılmaz.")
    if p.is_symlink() or _depo().is_symlink():
        raise OturumHatasi("Oturum klasörü sembolik bağlantı olamaz.")
    return p


def _oturum_kaydi(ad: str) -> dict:
    p = oturum_yolu(ad)
    try:
        k = json.loads((p / "oturum.json").read_text(encoding="utf-8"))
        ag.SiteListesi(k["siteler"])
        return k
    except (OSError, ValueError, KeyError, TypeError):
        raise OturumYok(f"'{ad}' oturumu yok ya da tamamlanmamış; önce `bellek web oturum ac {ad}` ile giriş yapın.") from None


@contextlib.contextmanager
def _oturum_kilidi(p: Path):
    import fcntl
    with open(p / "kilit", "a+b") as f:
        os.chmod(p / "kilit", 0o600)
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise OturumMesgul(f"'{p.name}' oturumu şu anda başka bir koşuda kullanılıyor.") from None
        yield


def _izinleri_sik(p: Path) -> None:
    for kok, klasorler, dosyalar in os.walk(p):
        os.chmod(kok, 0o700)
        for ad in dosyalar:
            y = os.path.join(kok, ad)
            if not os.path.islink(y):
                with contextlib.suppress(OSError):
                    os.chmod(y, 0o600)


def oturum_liste() -> list[dict]:
    """[{"ad","siteler","acildi","finans"}]; çerez ya da sayfa bilgisi okunmaz."""
    cikti = []
    try:
        adlar = sorted(x.name for x in _depo().iterdir() if x.is_dir() and not x.name.startswith("."))
    except OSError:
        return []
    for ad in adlar:
        try:
            k = _oturum_kaydi(ad)
        except OturumHatasi:
            continue
        cikti.append({"ad": ad, "siteler": k["siteler"], "acildi": k.get("acildi"), "finans": bool(k.get("finans"))})
    return cikti


def oturum_sil(ad: str) -> bool:
    """Oturumun profilini siler ve silindiğini doğrular. (Dosya sistemi anlık görüntüleri/yedekleri kapsam dışıdır.)"""
    p = oturum_yolu(ad)
    if not p.is_dir():
        raise OturumYok(f"'{ad}' oturumu yok.")
    with _oturum_kilidi(p):
        copluk = p.with_name(f".sil-{secrets.token_hex(6)}")
        os.rename(p, copluk)
    for eski in _depo().glob(".sil-*"):
        _io.rmtree(eski, ignore_errors=True)
    if p.exists() or list(_depo().glob(".sil-*")):
        raise OturumHatasi(f"'{ad}' oturumu tam silinemedi: {_depo()} altında dosya kaldı.")
    return True


def _ekran_ortami() -> dict:
    """Görünür pencere için ekran bağlantısı (Wayland soketi mutlak yolla; koşunun kendi XDG_RUNTIME_DIR'i ayrıdır)."""
    o, e = {}, os.environ
    if e.get("WAYLAND_DISPLAY"):
        y = os.path.join(e.get("XDG_RUNTIME_DIR") or "/nonexistent", e["WAYLAND_DISPLAY"])
        if os.path.exists(y):
            o.update(WAYLAND_DISPLAY=y, MOZ_ENABLE_WAYLAND="1")
    if e.get("DISPLAY"):
        o["DISPLAY"] = e["DISPLAY"]
        o["XAUTHORITY"] = e.get("XAUTHORITY") or str(Path.home() / ".Xauthority")
    if not o and sys.platform != "darwin":
        raise TarayiciHatasi("Görünür pencere için masaüstü oturumu yok (DISPLAY/WAYLAND_DISPLAY).")
    return o


# --- sürücü ----------------------------------------------------------------------------------------------------------------

_POLITIKA = {"default": "deny", "allow": ["close", "navigate", "url", "title", "snapshot", "gettext", "innerhtml", "count",
                                          "getattribute", "inputvalue", "wait", "scroll", "focus", "fill", "press",
                                          "tab_list", "tab_switch", "tab_close", "dialog", "stream_disable"]}

# Tarayıcı ayarları: ağ sınırını kafes koyar; bunlar kafesin olmadığı sistemde ve kafesin içinde ikinci kattır.
_FIREFOX_AYAR = {
    "network.proxy.type": 1, "network.proxy.http": "127.0.0.1", "network.proxy.ssl": "127.0.0.1",
    "network.proxy.no_proxies_on": "", "network.proxy.allow_hijacking_localhost": True,
    "network.proxy.failover_direct": False, "network.proxy.allow_bypass": False,
    "network.trr.mode": 5, "network.dns.disablePrefetch": True, "network.dns.disablePrefetchFromHTTPS": True,
    "network.prefetch-next": False, "network.predictor.enabled": False, "network.http.speculative-parallel-limit": 0,
    "network.http.http3.enable": False, "network.webtransport.enabled": False, "media.peerconnection.enabled": False,
    "network.protocol-handler.external-default": False, "network.captive-portal-service.enabled": False,
    "network.connectivity-service.enabled": False, "dom.serviceWorkers.enabled": False, "dom.push.enabled": False,
    "browser.safebrowsing.malware.enabled": False, "browser.safebrowsing.phishing.enabled": False,
    "browser.safebrowsing.downloads.enabled": False, "app.update.auto": False, "app.normandy.enabled": False,
    "extensions.update.enabled": False, "extensions.getAddons.cache.enabled": False,
    "datareporting.policy.dataSubmissionEnabled": False, "datareporting.healthreport.uploadEnabled": False,
    "toolkit.telemetry.enabled": False, "toolkit.telemetry.unified": False,
    "browser.startup.page": 0, "browser.startup.homepage": BOS, "browser.newtabpage.enabled": False,
    "browser.aboutwelcome.enabled": False, "browser.shell.checkDefaultBrowser": False,
    "browser.sessionstore.resume_from_crash": False, "browser.cache.disk.enable": False,
    "signon.rememberSignons": False, "browser.formfill.enable": False, "extensions.formautofill.addresses.enabled": False,
    "extensions.formautofill.creditCards.enabled": False, "dom.disable_open_during_load": True,
}
_CHROME_ARG = ("--disable-quic", "--dns-prefetch-disable", "--force-webrtc-ip-handling-policy",
               "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-pings")

_PDF_SEC = ('#viewer.pdfViewer, embed[type="application/pdf"], '
            'body[style*="overflow:hidden"][style*="background-color:rgb(40,40,40)"]')
_CAPTCHA_SEC = ('iframe[src*="recaptcha"], iframe[src*="hcaptcha.com"], iframe[src*="challenges.cloudflare.com"], '
                '.g-recaptcha, .h-captcha, .cf-turnstile, #challenge-form, #challenge-running')
_CAPTCHA_METIN = re.compile(r"(?i)verify (?:that )?you are (?:a )?human|are you a robot|robot olmadığınızı|insan olduğunuzu"
                            r"|unusual traffic|checking your browser|just a moment\.\.\.")


# Tarayıcıların kendi arka plan istekleri; vekil engeller, kullanıcıya "eksik site" diye gösterilmez.
_TARAYICI_KENDI = frozenset({"clients2.google.com", "update.googleapis.com", "accounts.google.com", "www.google.com",
                             "ads.mozilla.org", "incoming.telemetry.mozilla.org"})
_TARAYICI_SON = (".gvt1.com", ".services.mozilla.com", ".cdn.mozilla.net")


def _artik_temizle() -> None:
    """Ana süreci ve kafesi birlikte ölmüş (ör. servis grubu öldürülmüş) eski koşuların klasörlerini siler."""
    try:
        import fcntl
    except ImportError:
        return
    for p in Path(tempfile.gettempdir()).glob(_ON_EK + "*"):
        try:
            if p.is_symlink() or p.stat().st_uid != os.getuid() or time.time() - p.stat().st_mtime < 60:
                continue
            with open(p / "kilit", "a+b") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                ag.surecleri_oldur(str(p))
                _io.rmtree(p, ignore_errors=True)
        except OSError:
            continue


class Tarayici:
    """Tek web görevinin tarayıcısı. `with Tarayici(["ornek.com"]) as t: t.ac("https://ornek.com/")`."""

    SAYFA_SN = 30.0
    # Yalnız testler alt sınıfta değiştirir (yerel sahte site). Kurucu, CLI, ayar dosyası ve ortam buraya ulaşamaz.
    _coz = staticmethod(ag.dns_coz)
    _ip_denetle = staticmethod(ag.ip_acik)
    _MOTOR: str | None = None
    _AYRIK = True

    def __init__(self, siteler, *, sayfa_siniri: int = 20, sure_siniri: float = 600, yetki: str = "oku",
                 oturum: str | None = None, gorunur: bool = False, finans: bool = False):
        try:
            self.liste = ag.SiteListesi(siteler)
        except ag.AdresHatasi as e:
            raise SiteIzinYok(str(e)) from None
        if yetki not in ("oku", "form", "tam"):
            raise EylemYasak("Yetki 'oku', 'form' ya da 'tam' olmalı.")
        self.yetki, self.oturum, self.gorunur, self.finans = yetki, oturum, bool(gorunur), bool(finans)
        parasal = [h for h in self.liste.adlar if finans_sitesi(h)]
        if parasal and not finans:
            raise SiteIzinYok(f"Banka/yatırım/ödeme sitesi varsayılan olarak kapalı: {', '.join(parasal)}. "
                              "Yalnız açık ek seçenekle ve salt okunur açılır.")
        if finans and yetki != "oku":
            raise EylemYasak("Banka/yatırım/ödeme sitelerinde yetki en çok 'oku' olabilir.")
        if oturum is not None:
            self._oturum_denetle(oturum)
        self.sayfa_siniri, self.sure_siniri = max(1, int(sayfa_siniri)), max(5.0, float(sure_siniri))
        self.sayfa_sayisi = 0
        self._bitis = 0.0
        self._kafes: ag.Kafes | None = None
        self._vekil: ag.Vekil | None = None
        self._kok = ""
        self._ogeler: dict[str, dict] = {}
        self._url = self._istenen = ""
        self._acik = False
        self._engellenen: list[str] = []
        self._inen_sayi = 0
        self._oturum_acik = None
        self._onaylar: dict[str, Onay] = {}
        self._bekleme = 0.0

    def _oturum_denetle(self, ad: str) -> None:
        k = _oturum_kaydi(ad)
        if not self.liste.alt_kume(ag.SiteListesi(k["siteler"])):
            raise SiteIzinYok(f"'{ad}' oturumu yalnız şu siteler için açıldı: {', '.join(k['siteler'])}. "
                              "Başka site için oturumu yeniden açın.")
        if k.get("finans") and not self.finans:
            raise SiteIzinYok(f"'{ad}' bir banka/yatırım oturumu; açık ek seçenek gerekir.")

    # --- ömür ---
    def __enter__(self) -> "Tarayici":
        ok, neden = hazir()
        if not ok:
            raise TarayiciYok(neden)
        self._bitis = time.monotonic() + self.sure_siniri
        _artik_temizle()
        try:
            if self.oturum is not None:
                self._oturum_denetle(self.oturum)
                kilit = _oturum_kilidi(oturum_yolu(self.oturum))
                kilit.__enter__()
                self._oturum_acik = kilit
            self._baslat()
        except BaseException:
            self.kapat()
            raise
        return self

    def __exit__(self, *_a) -> None:
        self.kapat()

    @property
    def engellenen(self) -> list[str]:
        """Sayfaların istediği ama listede olmayan alan adları (yalnız ad). Görev eksik içerik görüyorsa kullanıcı ekler."""
        ek = self._vekil.engellenen if self._vekil else []
        return [h for h in dict.fromkeys(self._engellenen + ek) if h not in _TARAYICI_KENDI and h != "127.0.0.1"
                and not h.endswith(_TARAYICI_SON)]

    @property
    def ag_kafesi(self) -> bool:
        """Site sınırını çekirdek mi koyuyor (True), yalnız vekil ve tarayıcı ayarı mı (False)?"""
        return bool(self._kafes and self._kafes.ayrik)

    def _motor_sec(self) -> tuple[str, str]:
        if self.oturum is not None:
            yol = dict(motorlar()).get("firefox")
            if not yol:
                raise TarayiciYok("Oturumlu görevler yalnız Firefox ile çalışır; Firefox kurulu değil.")
            return "firefox", yol
        m = [x for x in motorlar() if self._MOTOR in (None, x[0])]
        if not m:
            raise TarayiciYok("Uygun tarayıcı bulunamadı.")
        return m[0]

    def _ortam(self, kok: str, cli: str) -> dict:
        dugum = shutil.which("node")
        yollar = [os.path.dirname(cli), *([os.path.dirname(dugum)] if dugum else []), "/usr/local/bin", "/usr/bin", "/bin"]
        return {"PATH": os.pathsep.join(dict.fromkeys(yollar)), "HOME": f"{kok}/ev", "TMPDIR": f"{kok}/tmp",
                "XDG_RUNTIME_DIR": f"{kok}/run", "XDG_CONFIG_HOME": f"{kok}/ev/.config",
                "XDG_CACHE_HOME": f"{kok}/ev/.cache", "XDG_DATA_HOME": f"{kok}/ev/.local",
                "LANG": "C.UTF-8", "AGENT_BROWSER_SOCKET_DIR": f"{kok}/soket", "AGENT_BROWSER_NO_VERSION_CHECK": "1",
                "AGENT_BROWSER_CONFIG": f"{kok}/ayar.json", "AGENT_BROWSER_DEFAULT_TIMEOUT": str(int(self.SAYFA_SN * 1000)),
                "MOZ_CRASHREPORTER_DISABLE": "1", "MOZ_DISABLE_AUTO_SAFE_MODE": "1", "MOZ_REMOTE_SETTINGS_DEVTOOLS": "0"}

    def _omur(self) -> float:
        return max(5.0, self._bitis - time.monotonic()) + 60 + (ONAY_BEKLEME_TAVANI - self._bekleme)

    def _baslat(self) -> None:
        import fcntl
        self._motor, yol = self._motor_sec()
        cli = shutil.which("agent-browser") or ""
        ekran = _ekran_ortami() if self.gorunur else {}
        self._kok = kok = os.path.realpath(tempfile.mkdtemp(prefix=_ON_EK))
        for ad in ("ev", "tmp", "run", "soket", "inen", "ekran"):
            os.mkdir(f"{kok}/{ad}", 0o700)
        self._kilit = open(f"{kok}/kilit", "w+b")  # noqa: SIM115 — koşu boyunca açık kalır (sahiplik işareti)
        fcntl.flock(self._kilit, fcntl.LOCK_EX)
        Path(kok, "ayar.json").write_text("{}", encoding="utf-8", newline="\n")
        self._politika_yaz()
        ortam, kimlik = {**self._ortam(kok, cli), **ekran}, None
        try:
            if not self._AYRIK:
                raise ag.KafesHatasi("kapalı")
            self._kafes = ag.Kafes(kok, ortam, self._omur())
        except ag.KafesHatasi:
            self._kafessiz()
            kimlik = ("bellek", secrets.token_urlsafe(24))
            self._kafes = ag.Kafes(kok, ortam, self._omur(), ayrik=False, kimlik=kimlik)
        self._vekil = ag.Vekil(self.liste, coz=self._coz, denetle=self._ip_denetle, kimlik=kimlik)
        self._vekil.baslat(self._kafes.dinleyici)
        self._taban = [cli, "--session", "b" + secrets.token_hex(8), "--json", "--engine", self._motor,
                       "--action-policy", f"{kok}/politika.json", "--download-path", f"{kok}/inen",
                       "--idle-timeout", f"{int(self._omur())}s"]
        if self._motor == "firefox":
            self._taban += ["--executable-path", self._firefox_sar(yol)]
        else:
            self._taban += ["--executable-path", yol, "--proxy-bypass", "<-loopback>", "--no-webmcp",
                            "--args", "\n".join(_CHROME_ARG)]
            if not kimlik:
                self._taban += ["--proxy", f"http://127.0.0.1:{self._kafes.port}"]
        if self.gorunur:
            self._taban.append("--headed")
        self._kafes.kapat_komutu([*self._taban, "close"])
        self._acik = False

    def _politika_yaz(self, *ek: str) -> None:
        """agent-browser'ın kendi eylem politikası (son kat): tıklama yalnız onaylı `islem` sürerken açılır."""
        gecici = Path(self._kok, "politika.yeni")
        gecici.write_text(json.dumps({**_POLITIKA, "allow": [*_POLITIKA["allow"], *ek]}), encoding="utf-8", newline="\n")
        os.replace(gecici, Path(self._kok, "politika.json"))

    @contextlib.contextmanager
    def _izin(self, *ek: str):
        self._politika_yaz(*ek)
        try:
            yield
        finally:
            if self._kok:
                self._politika_yaz()

    def _kafessiz(self) -> None:
        """Ağ kafesi açılamadı: anonim okuma vekil + tarayıcı ayarıyla sürer, oturumlu kip kapalı kalır."""
        if self.oturum is not None:
            raise TarayiciHatasi("Oturumlu görev açılmadı: çekirdek ayrı ağ alanına izin vermiyor, site sınırı kesin "
                                 "sağlanamaz (oturumsuz görevler çalışır).")

    def _firefox_sar(self, yol: str) -> str:
        """Firefox'u, agent-browser'ın açtığı geçici profile kendi ayarlarımızı ekleyerek başlatan küçük betik."""
        ayar = {**_FIREFOX_AYAR, "network.proxy.http_port": self._kafes.port, "network.proxy.ssl_port": self._kafes.port}
        Path(self._kok, "ayar.js").write_text(
            "".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in ayar.items()), encoding="utf-8", newline="\n")
        betik = Path(self._kok, "firefox")
        betik.write_text(self._sar_metni(yol), encoding="utf-8", newline="\n")
        betik.chmod(0o700)
        return str(betik)

    def _sar_metni(self, yol: str) -> str:
        import shlex
        if self.oturum is not None:  # kalıcı profil: agent-browser'ın ayarları + bizimkiler her koşuda yeniden yazılır
            profil = shlex.quote(str(oturum_yolu(self.oturum) / "profil"))
            return ("#!/bin/sh\no=\nfor a do\n  shift\n"
                    f"  if [ \"$o\" = -profile ]; then cat \"$a/user.js\" {shlex.quote(self._kok + '/ayar.js')} "
                    f"> {profil}/user.js || exit 1; a={profil}; fi\n"
                    "  set -- \"$@\" \"$a\"\n  o=$a\ndone\n"
                    f"exec {shlex.quote(yol)} \"$@\"\n")
        return ("#!/bin/sh\no=\nfor a do\n  shift\n"
                f"  if [ \"$o\" = -profile ]; then cat {shlex.quote(self._kok + '/ayar.js')} >> \"$a/user.js\" || exit 1; fi\n"
                "  set -- \"$@\" \"$a\"\n  o=$a\ndone\n"
                f"exec {shlex.quote(yol)} \"$@\"\n")

    def _durdur(self) -> None:
        """Tarayıcıyı ve bu koşunun bütün süreçlerini kapatır, geçici klasörü siler."""
        if self._vekil:
            self._engellenen = list(dict.fromkeys(self._engellenen + self._vekil.engellenen))
        if self._kafes:
            self._kafes.kapat()
        if self._vekil:
            self._vekil.kapat()
        if self._kok:
            ag.surecleri_oldur(self._kok)
            _io.rmtree(self._kok, ignore_errors=True)
        if getattr(self, "_kilit", None):
            self._kilit.close()
        self._kafes = self._vekil = self._kilit = None
        self._kok, self._acik, self._ogeler, self._url, self._inen_sayi = "", False, {}, "", 0

    def kapat(self) -> None:
        self._durdur()
        self._bitis = 0.0
        self._onaylar.clear()
        if self._oturum_acik is not None:
            p = oturum_yolu(self.oturum)
            with contextlib.suppress(OSError):
                (p / "profil" / "user.js").unlink()
            _izinleri_sik(p)
            self._oturum_acik.__exit__(None, None, None)
            self._oturum_acik = None

    @contextlib.contextmanager
    def onay_beklemesi(self):
        """İnsan yanıtı beklenirken görevin süresi işlemez (toplam `ONAY_BEKLEME_TAVANI` saniyeye kadar)."""
        bas = time.monotonic()
        try:
            yield
        finally:
            gecen = min(time.monotonic() - bas, ONAY_BEKLEME_TAVANI - self._bekleme)
            self._bekleme += gecen
            self._bitis += gecen

    # --- komut ---
    def _calis(self, *arg: str, sure: float | None = None) -> dict:
        """Tek agent-browser komutu (argv, kabuksuz). Başarısızsa `_Komut`; süre/veri taşarsa `_Zaman`."""
        kalan = self._bitis - time.monotonic()
        if kalan <= 0 or self._kafes is None:
            self._durdur()
            raise SinirAsildi("Web görevinin süre sınırı doldu.")
        if self._vekil.asildi:
            self._durdur()
            raise SinirAsildi("Sayfalar veri sınırından fazlasını indirdi; tarayıcı kapatıldı.")
        try:
            r = self._kafes.calistir([*self._taban, *arg], min(sure or self.SAYFA_SN, kalan))
        except ag.KafesHatasi:
            self._durdur()
            raise TarayiciHatasi("Tarayıcı beklenmedik biçimde kapandı.") from None
        if r["zaman"] or r["buyuk"] or r["koptu"]:
            raise _Zaman()
        try:
            j = json.loads(r["cikti"])
        except ValueError:
            raise _Komut((r["hata"] or r["cikti"])[:500]) from None
        if not isinstance(j, dict) or not j.get("success"):
            if isinstance(j, dict) and j.get("code") == "page_wedged":
                raise _Zaman()
            raise _Komut(str(j.get("error") if isinstance(j, dict) else j)[:500])
        veri = j.get("data")
        return veri if isinstance(veri, dict) else {}

    def _kilitlendi(self) -> SinirAsildi:
        """Sayfa tarayıcıyı kilitledi: tarayıcı kapatılır, sonraki `ac` temiz bir tarayıcıyla açar."""
        self._durdur()
        return SinirAsildi("Sayfa yanıt vermedi ya da çok büyük; tarayıcı kapatıldı. Yeni bir adres açılabilir.")

    def _hazirla(self) -> None:
        if self._bitis and self._kafes is None and self._bitis > time.monotonic():
            self._baslat()
        if not self._acik:
            try:
                self._calis("open", BOS, sure=60)
                self._acik = True
                self._calis("stream", "disable")  # agent-browser'ın canlı görüntü kapısı kullanılmaz
            except _Zaman:
                raise self._kilitlendi() from None
            except _Komut as e:
                m = temizle(str(e), 200, satir=False)
                self._durdur()
                raise TarayiciHatasi(f"Tarayıcı açılamadı: {m}") from None

    # --- adres denetimi ---
    def _denetle(self, url: str) -> str:
        """Adresi (biçim, liste, DNS) denetler; düzeltilmiş adresi döndürür."""
        try:
            _, host, port, duz = ag.url_ayir(url)
        except ag.AdresHatasi as e:
            raise SiteIzinYok(f"Adres açılmadı: {e}.") from None
        if not self.liste.izinli(host, port):
            raise SiteIzinYok(f"Adres açılmadı: {host} izinli site listesinde değil ({', '.join(self.liste.adlar)}).")
        if not self.finans and finans_sitesi(host):
            raise SiteIzinYok(f"Adres açılmadı: {host} banka/yatırım/ödeme sitesi görünüyor; varsayılan olarak kapalı.")
        return duz

    def _etki_denetle(self, url: str) -> None:
        eylem = _adres_eylemi(url) if self.oturum is not None else ""
        if eylem:
            raise EylemYasak(f"Bu adres açık hesapta işlem yapabilir ('{eylem}'); okuma olarak açılmaz.")

    def _izinli(self, url: str) -> bool:
        try:
            self._denetle(url)
            return True
        except SiteIzinYok:
            return False

    @staticmethod
    def _host(url: str) -> str:
        m = re.match(r"https?://([^/?#]*)", str(url or ""), re.I)
        return temizle(m[1].rpartition("@")[2], 253, satir=False) if m else "bilinmeyen adres"

    def _terk(self, host: str, neden: str = "izinli site listesinde değil") -> SiteIzinYok:
        """Sayfadan çıkar; içerik verilmez."""
        self._ogeler, self._url = {}, ""
        try:
            self._calis("open", BOS)
        except (_Komut, _Zaman):
            self._durdur()
        return SiteIzinYok(f"Sayfadan çıkıldı: {host} {neden}.")

    def _url_al(self) -> str:
        return str(self._calis("get", "url").get("url") or "")

    # --- eylem sonrası ---
    def _yerles(self, son: float) -> list[str]:
        """Yükleme bitene ve bekleyen istek kalmayana kadar (sınırlı) bekler; eksik kaldıysa not döndürür."""
        notlar = []
        try:
            self._calis("wait", "--load", "load", "--timeout", str(max(500, int((son - time.monotonic()) * 1000))),
                        sure=max(1.0, son - time.monotonic()) + 5)
        except (_Komut, _Zaman):
            notlar.append("Sayfa süresi içinde tam yüklenmedi; metin eksik olabilir.")
        sakin, bit = 0, min(son, time.monotonic() + 3)
        while time.monotonic() < bit and sakin < 3:
            sakin = 0 if self._vekil.bekliyor() else sakin + 1
            time.sleep(0.1)
        return notlar

    def _pencereler(self) -> list[str]:
        """Açılan iletişim kutusunu reddeder; yeni sekmeleri tek sekmeye indirir. İzinli olmayan etkin sekme hatadır."""
        notlar = []
        for _ in range(5):
            if not self._calis("dialog", "status").get("hasDialog"):
                break
            try:
                self._calis("dialog", "dismiss")
            except _Komut:
                pass
            notlar.append("Sayfanın açtığı onay kutusu reddedildi.")
        sekmeler = self._calis("tab", "list").get("tabs") or []
        if len(sekmeler) <= 1:
            return notlar
        etkin = next((s for s in sekmeler if s.get("active")), sekmeler[0])
        disari = etkin is not sekmeler[0] and etkin.get("url") != BOS and not self._izinli(etkin.get("url"))
        kalan = sekmeler[0] if disari or etkin.get("url") == BOS else etkin
        for s in sekmeler:
            if s is not kalan:
                try:
                    self._calis("tab", "close", str(s.get("tabId")))
                except _Komut:
                    pass
        try:
            self._calis("tab", str(kalan.get("tabId")))
        except _Komut:
            pass
        if disari:
            raise self._terk(self._host(etkin.get("url")))
        notlar.append("Sayfa yeni sekme açtı; tek sekme bırakıldı.")
        return notlar

    def _indirme(self) -> None:
        inen = os.listdir(f"{self._kok}/inen")
        if len(inen) > self._inen_sayi:
            for ad in inen:
                try:
                    os.unlink(f"{self._kok}/inen/{ad}")
                except OSError:
                    pass
            self._inen_sayi = len(os.listdir(f"{self._kok}/inen"))
            self._ogeler = {}
            raise EylemYasak("Adres bir dosya indiriyor; indirme yasak, dosya silindi.")

    def _sonuc(self, son: float) -> Sayfa:
        """Her eylemden sonra: bekle, sekmeleri/indirmeyi/adresi denetle, ancak ondan sonra içeriği oku."""
        notlar = self._pencereler()
        notlar += self._yerles(son)
        notlar += [n for n in self._pencereler() if n not in notlar]
        self._indirme()
        return self._oku(notlar)

    def _sayac(self) -> None:
        if self.sayfa_sayisi >= self.sayfa_siniri:
            raise SinirAsildi(f"Sayfa sınırı doldu ({self.sayfa_siniri}).")
        self.sayfa_sayisi += 1

    def _git(self, url: str, kaynak: str | None = None) -> Sayfa:
        duz = self._denetle(url)
        self._sayac()
        self._istenen = duz
        self._hazirla()
        _, host, port, _ = ag.url_ayir(duz)
        try:
            self._vekil.adresler(host, port)
        except ag.AdresHatasi as e:
            raise SiteIzinYok(f"Adres açılmadı: {e}.") from None
        except OSError:
            raise TarayiciHatasi(f"{host} adına ulaşılamadı (DNS).") from None
        son = time.monotonic() + self.SAYFA_SN
        self._ogeler, self._url = {}, ""
        try:
            # Önce boş sayfa: yanıt gelmezse eski sayfanın içeriği yeni adresin içeriği sanılmasın (Firefox'ta `open`
            # yavaş sayfada eski adresle "başarılı" dönüyor).
            self._calis("open", BOS)
            isaret, hata = self._vekil.isaret(), ""
            ek = ["--headers", json.dumps({"Referer": kaynak})] if kaynak else []
            try:
                self._calis("open", duz, *ek)
            except _Komut as e:
                hata = str(e)
            simdiki = self._url_al()
            while simdiki == BOS and not hata and time.monotonic() < son:
                self._indirme()
                if self._vekil.engel_sonrasi(isaret):
                    break
                time.sleep(0.1)
                simdiki = self._url_al()
            self._indirme()
            if hata or simdiki == BOS:
                engel = self._vekil.engel_sonrasi(isaret)
                if simdiki.startswith("http") and not self._izinli(simdiki):
                    raise self._terk(self._host(simdiki))
                if engel:
                    raise self._terk(engel[-1], "izinli site listesinde değil ya da özel ağ adresine çözülüyor")
                if "imed out" not in hata and hata:
                    self._terk("")
                    raise TarayiciHatasi(f"{host} açılamadı (bağlantı ya da sertifika hatası).")
                if simdiki == BOS:
                    self._terk("")
                    raise SinirAsildi(f"{host} {self.SAYFA_SN:.0f} saniye içinde yanıt vermedi.")
            return self._sonuc(son)
        except _Zaman:
            raise self._kilitlendi() from None
        except _Komut:
            raise TarayiciHatasi("Sayfa okunamadı; adresi yeniden açın.") from None

    # --- okuma ---
    def _agac(self) -> tuple[str, dict[str, dict]]:
        """(adres, {ref: öğe}). İç çerçevelerin içindeki öğeler alınmaz: bağlamları denetlenemez."""
        v = self._calis("snapshot", "-u")
        refs = v.get("refs") if isinstance(v.get("refs"), dict) else {}
        ogeler: dict[str, dict] = {}
        cerceve = None
        for satir in str(v.get("snapshot") or "").split("\n"):
            m = re.match(r"( *)- ([A-Za-z]+)\b.*?\[(?:[^\]]*, )?ref=(e\d+)(?:, ([^\n]*))?\]", satir)
            girinti = len(satir) - len(satir.lstrip(" "))
            if cerceve is not None and girinti <= cerceve:
                cerceve = None
            if not m or m[3] not in refs or m[3] in ogeler:
                continue
            rol = str(refs[m[3]].get("role") or "")
            if cerceve is None and rol == "Iframe":
                cerceve = girinti
                continue
            if cerceve is not None or rol not in _ROLLER:
                continue
            u = re.search(r"\burl=(.*)\Z", m[4] or "")
            ogeler[m[3]] = {"ref": m[3], "rol": rol, "ad": temizle(refs[m[3]].get("name"), AD_TAVANI, satir=False),
                            "hedef": self._hedef(u[1]) if u and rol == "link" else ""}
        return str(v.get("origin") or ""), ogeler

    @staticmethod
    def _hedef(url: str) -> str:
        try:
            return ag.url_ayir(url)[3]
        except ag.AdresHatasi:
            return ""

    def _say(self, sec: str) -> int:
        try:
            return int(self._calis("get", "count", sec).get("count") or 0)
        except (_Komut, TypeError, ValueError):
            return 0

    def _oku(self, notlar: list[str]) -> Sayfa:
        for deneme in range(3):
            once = self._url_al()
            if not self._izinli(once):
                raise self._terk(self._host(once))
            try:
                if self._say(_PDF_SEC) or re.search(r"\.pdf(?:[?#]|\Z)", once, re.I):
                    self._ogeler, self._url = {}, once
                    ileti = "Bu adres bir PDF. Tarayıcı PDF'in sayfalarını tam vermiyor; metin okunamadı."
                    return Sayfa(self._hedef(once), "", f"[bellek: {ileti}]", [], [ileti])
                govde = self._calis("get", "text", "body")
                kaynak, ogeler = self._agac()
                baslik = str(self._calis("get", "title").get("title") or "")
                sonra = self._url_al()
            except _Komut:
                time.sleep(0.3)  # belge okunurken değişti
                continue
            if once == sonra and all(x in ("", once) for x in (str(govde.get("origin") or ""), kaynak)):
                break
        else:
            if not self._izinli(self._url_al()):
                raise self._terk(self._host(self._url_al()))
            raise TarayiciHatasi("Sayfa okunurken sürekli değişiyor; içerik alınamadı.")
        parolali = bool(self._say('input[type="password"]'))
        if self.oturum is not None:
            self._oturum_dustu_mu(once, baslik, parolali)
        metin = temizle(govde.get("text"))
        notlar = list(notlar)
        if len(metin) > METIN_TAVANI:
            metin = metin[:METIN_TAVANI].rstrip()
            notlar.append(f"Metin uzun; ilk {METIN_TAVANI} karakter verildi, gerisi KESİLDİ.")
        if len(ogeler) > OGE_TAVANI:
            notlar.append(f"{len(ogeler)} öğeden ilk {OGE_TAVANI} tanesi listelendi, gerisi KESİLDİ.")
            ogeler = dict(list(ogeler.items())[:OGE_TAVANI])
        if self._say(_CAPTCHA_SEC) or _CAPTCHA_METIN.search(baslik + "\n" + metin[:3000]):
            notlar.append("Sayfada robot doğrulaması (CAPTCHA) var; bellek bunu aşmaz. İçerik eksik olabilir.")
        if parolali:
            notlar.append("Sayfada giriş formu var; içerik oturum istiyor olabilir. bellek parola girmez.")
        if self._say('iframe[src*=".pdf"], object[type="application/pdf"], embed[src*=".pdf"]'):
            notlar.append("Sayfaya gömülü bir PDF var; içeriği okunmadı.")
        self._ogeler, self._url = ogeler, once
        bas = "".join(f"[bellek: {n}]\n" for n in notlar)
        return Sayfa(self._hedef(once), temizle(baslik, 300, satir=False), bas + metin,
                     [dict(o) for o in ogeler.values()], notlar)

    def _oturum_dustu_mu(self, adres: str, baslik: str, parolali: bool) -> None:
        giris = _giris_adresi(adres)
        dustu = giris == "kesin" and not _giris_adresi(self._istenen)
        if not dustu and parolali:
            dustu = _giris_sayfasi(_Belge(str(self._calis("get", "html", "html").get("html") or "")), baslik, giris)
        if dustu:
            self._ogeler, self._url = {}, ""
            raise OturumSuresiDoldu(f"'{self.oturum}' oturumunun süresi dolmuş görünüyor: {self._host(adres)} giriş sayfası "
                                    f"gösterdi. `bellek web oturum ac {self.oturum}` ile yeniden giriş yapın.")

    def _acik_sayfa(self) -> None:
        if not self._url or self._kafes is None:
            raise TarayiciHatasi("Açık sayfa yok; önce bir adres açın.")

    def _taze(self, ref: str) -> dict:
        """Öğe hâlâ gösterilen öğe mi? Sayfayı yeniden okuyup rol, ad ve hedefi karşılaştırır."""
        self._acik_sayfa()
        m = re.fullmatch(r"@?(e\d{1,7})", str(ref or "").strip())
        if not m or m[1] not in self._ogeler:
            raise OgeDegisti("Öğe bu sayfanın listesinde yok; sayfayı yeniden okuyun.")
        eski = self._ogeler[m[1]]
        adres = self._url_al()
        if not self._izinli(adres):
            raise self._terk(self._host(adres))
        if adres != self._url or self._agac()[1].get(m[1]) != eski:
            raise OgeDegisti("Öğe gösterildiğinden beri değişti; sayfayı yeniden okuyun.")
        return eski

    # --- bağlam çözümleme ---
    _OZNITELIK = ("id", "name", "type", "class", "role", "href", "placeholder", "aria-label", "autocomplete", "form",
                  "formaction", "formmethod", "onclick", "value", "title")

    def _cozumle(self, ref: str) -> tuple[_Belge, list[_Dugum]]:
        """Öğenin DOM dökümündeki karşılıkları. Aynı öznitelik ve içeriğe sahip birden çok öğe varsa HEPSİ döner; karar
        en kötüsüne göre verilir. Gölge DOM'daki öğe bulunmaz (boş liste)."""
        oz = {}
        for ad in self._OZNITELIK:
            v = self._calis("get", "attr", "@" + ref, ad).get("value")
            oz[ad] = None if v is None else str(v)
        ic = _Belge(str(self._calis("get", "html", "@" + ref).get("html") or "")).kok
        belge = _Belge(str(self._calis("get", "html", "html").get("html") or ""))
        rol = self._ogeler[ref]["rol"]
        alan = {"textbox": ("input", "textarea"), "searchbox": ("input", "textarea"), "spinbutton": ("input",),
                "combobox": ("input", "select", "button", "textarea"), "checkbox": ("input",), "radio": ("input",),
                "link": ("a", "area")}.get(rol)

        def uygun(d):
            if any(d.oz.get(k) != v for k, v in oz.items()):
                return False
            return alan is None or d.ad in alan or d.oz.get("role") == rol or (
                rol in ("textbox", "searchbox") and "contenteditable" in d.oz)
        # İçerik görünen metinle değil iç yapıyla karşılaştırılır: gizli parçayla başka öğeye benzetilemesin.
        return belge, belge.bul(lambda d: d.ust is not None and uygun(d) and self._ic(d) == self._ic(ic))

    # --- genel eylemler ---
    def _sarmala(self, is_):
        """Komut hatalarını kullanıcı hatasına çevirir; ham ileti (sayfa metni taşıyabilir) dışarı çıkmaz."""
        try:
            return is_()
        except _Zaman:
            raise self._kilitlendi() from None
        except _Komut:
            raise TarayiciHatasi("Eylem yapılamadı; sayfayı yeniden okuyun.") from None

    def ac(self, url: str) -> Sayfa:
        """Adresi açar. Liste dışına yönlenirse sayfadan çıkar ve `SiteIzinYok` verir. Oturumlu koşuda giriş sayfasına
        düşerse `OturumSuresiDoldu` (sezgisel; `oku` ve öteki eylemler de verir)."""
        self._etki_denetle(self._denetle(url))
        return self._git(url)

    def oku(self) -> Sayfa:
        self._acik_sayfa()

        def is_():
            notlar = self._pencereler()
            self._indirme()
            return self._oku(notlar)
        return self._sarmala(is_)

    def tikla(self, ref: str) -> Sayfa:
        """Yalnız bağlantı: hedefi denetler ve o adresi açar (sayfanın tıklama betiği çalışmaz)."""
        oge = self._sarmala(lambda: self._taze(ref))
        if oge["rol"] != "link":
            raise EylemYasak("Yalnız bağlantılara tıklanır; düğme ve form için işlem isteği gerekir.")
        if not oge["hedef"]:
            raise EylemYasak("Bu bağlantı bir adres açmıyor (betik ya da desteklenmeyen şema).")
        if self._ayni_belge(oge["hedef"]):
            raise EylemYasak("Bu bağlantı yeni sayfa açmıyor (sayfa içi ya da betik); işlem isteği gerekir.")
        self._etki_denetle(oge["hedef"])
        return self._git(oge["hedef"], self._kaynak(oge["hedef"]))

    def _ayni_belge(self, hedef: str) -> bool:
        return "#" in hedef and hedef.partition("#")[0] == self._hedef(self._url).partition("#")[0]

    def _kaynak(self, hedef: str) -> str | None:
        """Aynı sitedeki bağlantıda tarayıcının göndereceği Referer (bazı siteler onsuz sahte 404 veriyor)."""
        a, b = ag.url_ayir(self._url), ag.url_ayir(hedef)
        return a[3].partition("#")[0] if a[:3] == b[:3] else None

    def ara(self, ref: str, metin: str) -> Sayfa:
        """Arama kutusuna yazar ve Enter'a basar. Yalnız GET formundaki arama alanı; parola alanı olan form olmaz."""
        metin = str(metin or "")
        if not metin.strip() or len(metin) > 300 or temizle(metin, satir=False) != metin.strip():
            raise EylemYasak("Arama metni boş, çok uzun ya da görünmez karakter içeriyor.")

        def is_():
            oge = self._taze(ref)
            self._arama_mi(oge)
            self._sayac()
            son = time.monotonic() + self.SAYFA_SN
            self._calis("fill", "@" + oge["ref"], "--", metin.strip())
            if self._taze(oge["ref"]) and self._url_al() != self._url:
                raise OgeDegisti("Sayfa yazarken değişti.")
            self._ogeler = {}
            isaret = self._vekil.isaret()
            self._calis("press", "Enter")
            return self._gidis(son, isaret)
        return self._sarmala(is_)

    def _gidis(self, son: float, isaret: int) -> Sayfa:
        """Tıklama/Enter sonrası: gezinme başladıysa yanıtını bekler (yavaş sayfada eski içerik verilmesin)."""
        time.sleep(0.25)
        while self._vekil.bekliyor() and time.monotonic() < son:
            time.sleep(0.1)
        s = self._sonuc(son)
        engel = self._vekil.engel_sonrasi(isaret)
        if engel:
            s.notlar.append("Listede olmayan alan adına istek engellendi: " + ", ".join(engel[:5]))
        return s

    def _arama_mi(self, oge: dict) -> None:
        hata = EylemYasak("Bu alan, GET formundaki bir arama kutusu olarak doğrulanamadı.")
        if oge["rol"] not in ("searchbox", "textbox", "combobox"):
            raise hata
        belge, dugumler = self._cozumle(oge["ref"])
        if not dugumler:
            raise hata
        for d in dugumler:
            form = _form(d, belge)
            aranir = (_tur(d) == "search" or d.oz.get("role") == "searchbox"
                      or any(a.ad == "search" or a.oz.get("role") == "search" for a in d.atalar()))
            if d.ad not in ("input", "textarea") or not aranir or form is None or _gizli_alan(d, oge["ad"]):
                raise hata
            alanlar = _form_ogeleri(form, belge)
            if form.oz.get("method", "").strip().lower() in ("post", "dialog") or any(
                    _gizli_alan(x) or "formaction" in x.oz or x.oz.get("formmethod", "get").lower() != "get"
                    for x in alanlar):
                raise hata
            taban = next((b.oz.get("href", "") for b in belge.bul(lambda x: x.ad == "base" and "href" in x.oz)), "")
            self._etki_denetle(self._denetle(urljoin(urljoin(self._url, taban), form.oz.get("action", ""))))

    def kaydir(self, yon: str = "asagi") -> Sayfa:
        yonler = {"asagi": "down", "aşağı": "down", "yukari": "up", "yukarı": "up", "down": "down", "up": "up"}
        if yon not in yonler:
            raise EylemYasak("Kaydırma yönü 'asagi' ya da 'yukari' olmalı.")
        self._acik_sayfa()

        def is_():
            self._calis("scroll", yonler[yon], "1200")
            return self._sonuc(time.monotonic() + self.SAYFA_SN)
        return self._sarmala(is_)

    def ekran(self) -> Path:
        """Görünen sayfanın yerel görüntüsü (0600). Dosya bağlam kapanınca silinir; gerekiyorsa önce kopyalanır."""
        self._acik_sayfa()

        def is_():
            if not self._izinli(self._url_al()):
                raise self._terk(self._host(self._url_al()))
            yol = Path(self._kok, "ekran", f"{secrets.token_hex(6)}.png")
            with self._izin("screenshot"):
                self._calis("screenshot", str(yol))
            yol.chmod(0o600)
            return yol
        return self._sarmala(is_)

    # --- işlem ---
    _METIN_ROL = frozenset({"textbox", "searchbox", "combobox", "spinbutton"})

    def siniflandir(self, ref: str, metin: str | None = None) -> dict:
        """{"tur": "gezinme|form|geri_alinamaz|yasak", "neden", "etiket"}. Karar sayfadan ve öğeden çıkar, istekten değil."""
        return self._sarmala(lambda: self._incele(self._taze(ref), metin)[0])

    def _incele(self, oge: dict, metin: str | None) -> tuple[dict, str, list[dict]]:
        """(sınıf, parmak izi, form alanlarının şu anki değerleri)."""
        def sinif(tur, neden):
            return {"tur": tur, "neden": neden, "etiket": oge["ad"]}
        if oge["rol"] == "link" and oge["hedef"] and not self._ayni_belge(oge["hedef"]):
            if not self._izinli(oge["hedef"]):
                s = sinif("yasak", f"{self._host(oge['hedef'])} izinli site listesinde değil")
            elif _adres_eylemi(oge["hedef"]):
                s = sinif("geri_alinamaz", f"adres bir işlem yapıyor olabilir ('{_adres_eylemi(oge['hedef'])}')")
            else:
                s = sinif("gezinme", "bağlantı")
            return s, self._parmak(oge, metin, s, "", []), []
        belge, dugumler = self._cozumle(oge["ref"])
        if oge["rol"] in self._METIN_ROL:
            s = sinif(*self._alan_sinifi(oge, dugumler, metin))
        elif metin is not None:
            s = sinif("yasak", "bu öğeye metin yazılamaz")
        else:
            s = sinif(*self._dugme_sinifi(oge, belge, dugumler))
        alanlar = self._alan_degerleri() if s["tur"] != "yasak" else []
        baglam = "\n".join(self._dokum(_form(d, belge) or d) for d in dugumler)
        return s, self._parmak(oge, metin, s, baglam, alanlar), alanlar

    @classmethod
    def _ic(cls, d: _Dugum) -> list[str]:
        return [" ".join(x.split()) if isinstance(x, str) else cls._dokum(x) for x in d.alt]

    @staticmethod
    def _dokum(kok: _Dugum) -> str:
        cikti = []
        for d in kok.gez():
            cikti.append(f"<{d.ad} {sorted(d.oz.items())}>" + "|".join(" ".join(x.split()) for x in d.alt if isinstance(x, str)))
        return "\n".join(cikti)

    def _parmak(self, oge: dict, metin: str | None, s: dict, baglam: str, alanlar: list[dict]) -> str:
        ham = json.dumps([self._url_al(), self._calis("get", "title").get("title"), oge, metin, s, baglam, alanlar],
                         ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(ham.encode("utf-8", "surrogatepass")).hexdigest()

    def _alan_degerleri(self) -> list[dict]:
        """Sayfadaki metin alanlarının değerleri (onayda insana gösterilir). Parola/kart/kod alanının değeri okunmaz."""
        cikti = []
        for o in [o for o in self._ogeler.values() if o["rol"] in self._METIN_ROL][:40]:
            oz = {k: str(self._calis("get", "attr", "@" + o["ref"], k).get("value") or "")
                  for k in ("type", "name", "id", "autocomplete", "placeholder", "aria-label")}
            if _gizli_alan(_Dugum("input", oz, None), o["ad"]):
                cikti.append({"ad": o["ad"], "deger": "(gizli alan, okunmadı)"})
                continue
            try:
                v = self._calis("get", "value", "@" + o["ref"]).get("value")
            except _Komut:
                v = ""
            if v:
                cikti.append({"ad": o["ad"], "deger": temizle(v, 2000)})
        return cikti

    @staticmethod
    def _alan_sinifi(oge: dict, dugumler: list[_Dugum], metin: str | None) -> tuple[str, str]:
        if not dugumler:
            return "yasak", "alanın türü doğrulanamadı"
        if any(_gizli_alan(d, oge["ad"]) or _tur(d) == "hidden" for d in dugumler):
            return "yasak", "parola, kart, kod ve dosya alanlarını bellek doldurmaz; kullanıcı görünür pencerede kendisi yazar"
        if metin is None:
            return "yasak", "alana yazılacak metin verilmedi"
        return "form", "form alanı doldurma (gönderme yok)"

    def _dugme_sinifi(self, oge: dict, belge: _Belge, dugumler: list[_Dugum]) -> tuple[str, str]:
        """Düğme, onay kutusu, menü ve betikli bağlantı. Birden çok eş varsa en kötü sınıf geçerlidir."""
        if not dugumler:
            return "geri_alinamaz", "öğenin bağlamı görülemiyor (gölge DOM olabilir)"
        sonuc = ("form", "sıradan düğme")
        for d in dugumler:
            tur, neden = self._tek_dugme(oge, belge, d)
            if tur == "yasak":
                return tur, neden
            if tur == "geri_alinamaz" and sonuc[0] == "form":
                sonuc = tur, neden
        return sonuc

    def _tek_dugme(self, oge: dict, belge: _Belge, d: _Dugum) -> tuple[str, str]:
        form = _form(d, belge)
        alanlar = _form_ogeleri(form, belge) if form is not None else belge.bul(
            lambda x: x.ad == "input" and _form(x, belge) is None)
        if any(_gizli_alan(x) for x in alanlar):
            return "yasak", "formda parola, kart, kod ya da dosya alanı var; bu adımı kullanıcı kendisi yapar"
        secim = oge["rol"] in ("checkbox", "radio")
        gonderir = not secim and form is not None and (
            (d.ad == "button" and _tur(d) in ("", "submit")) or (d.ad == "input" and _tur(d) in ("submit", "image")))
        yontem = (d.oz.get("formmethod") or (form.oz.get("method", "") if form is not None else "")).strip().lower()
        taban = next((b.oz.get("href", "") for b in belge.bul(lambda x: x.ad == "base" and "href" in x.oz)), "")
        eylem = d.oz.get("formaction") or (form.oz.get("action", "") if form is not None else "")
        if gonderir and not self._izinli(urljoin(urljoin(self._url, taban), eylem)):
            return "yasak", "form izinli site listesinin dışına gönderiyor"

        def bak(yer: str, *metinler) -> tuple[str, str] | None:
            for m in metinler:
                duz = _duz(str(m or "")[:4000])
                for ad, desen in _ISARETLER:
                    if desen.search(duz):
                        return "geri_alinamaz", f"{ad} işareti ({yer})"
            return None

        ek = [f"{k} {v}"[:300] for k, v in d.oz.items() if k.startswith(("data-", "hx-", "on")) or k == "href"]
        etiketler = [oge["ad"], d.metin(), *(d.oz.get(k, "") for k in ("value", "title", "aria-label", "id", "name"))]
        bulgu = bak("düğme", *etiketler, *ek, "danger" if "danger" in d.oz.get("class", "") else "")
        if bulgu:
            return bulgu
        if form is not None and secim:
            return "form", "form içi seçim (gönderme yok)"
        if form is not None:
            gizliler = [f"{x.oz.get('name', '')} {x.oz.get('value', '')}" for x in alanlar if _tur(x) == "hidden"]
            fek = [f"{k} {v}"[:300] for k, v in form.oz.items() if k in ("id", "name") or k.startswith(("data-", "hx-", "on"))]
            yol = urlsplit(eylem)
            bulgu = bak("form", unquote(yol.path), unquote(yol.query), *gizliler, *fek, form.metin())
            if bulgu:
                return bulgu
            gorunen = [x for x in alanlar if x.ad in ("input", "select", "textarea")
                       and _tur(x) not in ("hidden", "submit", "button", "image", "reset")]
            if yontem == "post" and not gorunen:
                return "geri_alinamaz", "görünür alanı olmayan gönderim formu; ne yaptığı belirsiz"
        siradan = all(_SIRADAN.match(_duz(x)) for x in (oge["ad"], d.metin() or d.oz.get("value", "")) if _duz(x))
        if not siradan or not _duz(oge["ad"]):
            return "geri_alinamaz", "düğmenin ne yaptığı belirsiz"
        if not (gonderir and yontem != "post"):  # GET formu yalnız sayfa açar; sayfa başlığı onu değiştirmez
            basliklar = [x.metin(300) for x in belge.bul(lambda x: x.ad in ("h1", "title"))[:4]]
            kutu = next((a.metin(2000) for a in d.atalar() if a.ad == "dialog" or a.oz.get("role") in ("dialog", "alertdialog")), "")
            bulgu = bak("sayfa", kutu, *basliklar, unquote(urlsplit(self._url).path))
            if bulgu:
                return bulgu
        return "form", "sıradan düğme"

    def onay_istegi(self, ref: str, metin: str | None = None) -> Onay:
        """İnsana gösterilecek onay isteği. Yasak ya da bu yetkiyle hiç yapılmayacak işlem için istek üretilmez."""
        def is_():
            oge = self._taze(ref)
            s, iz, alanlar = self._incele(oge, metin)
            self._yetki(s, onayli=True)
            o = Onay(secrets.token_hex(12), {"url": self._hedef(self._url), "hedef": oge["hedef"], "rol": oge["rol"], **s,
                                             "metin": metin, "alanlar": alanlar}, iz, time.monotonic())
            self._onaylar[o.kimlik] = o
            return o
        self._acik_sayfa()
        return self._sarmala(is_)

    def _yetki(self, s: dict, *, onayli: bool) -> None:
        """Yetki tablosu. Çağıranın sözüne değil, kodun verdiği sınıfa bakar."""
        ad = f"\"{s['etiket']}\" ({s['neden']})"
        if s["tur"] == "yasak":
            raise EylemYasak(f"İşlem yapılmaz: {ad}.")
        if self.finans and s["tur"] != "gezinme":
            raise EylemYasak(f"Banka/yatırım/ödeme sitesinde yalnız okunur: {ad}.")
        if s["tur"] == "geri_alinamaz":
            if self.yetki != "tam":
                raise EylemYasak(f"Geri alınamaz olabilecek işlem '{self.yetki}' yetkisiyle yapılmaz: {ad}.")
            if not onayli:
                raise OnayGerek(f"Geri alınamaz olabilecek işlem için insan onayı gerekir: {ad}.")
        if s["tur"] == "form" and self.yetki == "oku" and not onayli:
            raise OnayGerek(f"'oku' yetkisinde form işlemi için insan onayı gerekir: {ad}.")

    def islem(self, ref: str, metin: str | None = None, *, onay: Onay | None = None) -> Sayfa:
        """Düğmeye basar ya da alanı doldurur (Enter'a basmaz). Sınıf işlemden hemen önce yeniden hesaplanır; onay
        yalnız bir kez ve yalnız gösterilen öğe, sayfa, form değerleri ve metin için geçerlidir."""
        kayitli = self._onaylar.pop(onay.kimlik, None) if isinstance(onay, Onay) else None
        if metin is not None and (len(metin) > 5000 or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", metin)):
            raise EylemYasak("Metin çok uzun ya da denetim karakteri içeriyor.")

        def is_():
            oge = self._taze(ref)
            s, iz, _ = self._incele(oge, metin)
            onayli = (kayitli is not None and kayitli is onay and onay.onaylandi is True and kayitli._iz == iz
                      and time.monotonic() - kayitli._zaman < ONAY_BEKLEME_TAVANI)
            if onay is not None and not onayli:
                raise OnayGerek("Onay geçersiz: kullanılmış, verilmemiş ya da öğe/sayfa/metin onaydan sonra değişmiş.")
            self._yetki(s, onayli=onayli)
            if s["tur"] == "gezinme" or (oge["hedef"] and oge["rol"] == "link" and not self._ayni_belge(oge["hedef"])):
                return self._git(oge["hedef"], self._kaynak(oge["hedef"]))
            self._sayac()
            son, isaret = time.monotonic() + self.SAYFA_SN, self._vekil.isaret()
            hedef = "@" + oge["ref"]
            if metin is None:
                with self._izin("click"):
                    self._calis("click", hedef)
            elif oge["rol"] == "combobox" and all(d.ad == "select" for d in self._cozumle(oge["ref"])[1]):
                with self._izin("select"):
                    self._calis("select", hedef, metin)
            else:
                self._calis("fill", hedef, "--", metin)
            return self._gidis(son, isaret)
        self._acik_sayfa()
        return self._sarmala(is_)


class _GirisPenceresi(Tarayici):
    """Kullanıcının kendisinin giriş yaptığı Firefox penceresi. agent-browser ve uzaktan denetim kapısı kullanılmaz:
    bellek pencerede ne yazıldığını, hangi sayfanın açık olduğunu ve çerezleri okumaz."""
    _BASLIKSIZ = False  # ikisini de yalnız testler alt sınıfta değiştirir
    _ILK = "https://{}/"

    def pencere(self, p: Path, sure: float) -> tuple[dict, float]:
        import fcntl
        yol = self._motor_sec()[1]
        ekran = {} if self._BASLIKSIZ else _ekran_ortami()
        self._bitis = time.monotonic() + sure
        self._kok = kok = os.path.realpath(tempfile.mkdtemp(prefix=_ON_EK))
        for ad in ("ev", "tmp", "run", "inen"):
            os.mkdir(f"{kok}/{ad}", 0o700)
        self._kilit = open(f"{kok}/kilit", "w+b")  # noqa: SIM115
        fcntl.flock(self._kilit, fcntl.LOCK_EX)
        try:
            self._kafes = ag.Kafes(kok, {**self._ortam(kok, yol), **ekran}, sure + 60)
        except ag.KafesHatasi:
            self._kafessiz()
        self._vekil = ag.Vekil(self.liste, coz=self._coz, denetle=self._ip_denetle)
        self._vekil.baslat(self._kafes.dinleyici)
        self._firefox_sar(yol)
        ayar = Path(kok, "ayar.js").read_text(encoding="utf-8")
        (p / "profil" / "user.js").write_text(
            ayar + f'user_pref("browser.download.dir", {json.dumps(kok + "/inen")});\n'
                   'user_pref("browser.download.folderList", 2);\n', encoding="utf-8", newline="\n")
        ilk = self.liste.kayitlar[0]
        argv = [yol, *(["--headless"] if self._BASLIKSIZ else []), "-profile", str(p / "profil"), "-no-remote",
                "-new-instance", self._ILK.format(ilk)]
        bas = time.monotonic()
        r = self._kafes.pencere(argv, sure)
        return r, time.monotonic() - bas


def oturum_ac(ad: str, siteler, *, finans: bool = False, sure_siniri: float = 900) -> dict:
    """Görünür Firefox penceresi açar; kullanıcı giriş yapıp pencereyi kapatınca profil saklanır.

    Döner: {"ad","siteler","engellenen"}. `engellenen`: giriş sırasında istenen ama listede olmayan alan adları (giriş
    başka bir alan adından geçiyorsa oturum o ad da listeye yazılarak yeniden açılır). Yalnız kalıcı çerezler saklanır:
    kullanıcı sitede "beni hatırla"yı seçmelidir. Aynı adla yeniden çağrı girişi yeniler ve site listesini değiştirir."""
    return _oturum_ac(_GirisPenceresi, ad, siteler, finans=finans, sure_siniri=sure_siniri)


def _oturum_ac(sinif, ad: str, siteler, *, finans: bool = False, sure_siniri: float = 900) -> dict:
    p = oturum_yolu(ad)
    t = sinif(siteler, finans=finans, gorunur=True)
    if os.name == "nt" or "firefox" not in dict(motorlar()):
        raise TarayiciYok("Oturum açmak için Firefox gerekir (Linux).")
    t.oturum = ad
    yeni = not (p / "oturum.json").is_file()
    p.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(p.parent, 0o700)
    (p / "profil").mkdir(parents=True, exist_ok=True)
    os.chmod(p, 0o700)
    tamam = False
    try:
        with _oturum_kilidi(p):
            try:
                r, gecen = t.pencere(p, max(5.0, float(sure_siniri)))
            finally:
                t._durdur()
                with contextlib.suppress(OSError):
                    (p / "profil" / "user.js").unlink()
                _izinleri_sik(p)
            if r["kod"] not in (0, None) and gecen < 5 and not r["zaman"]:
                raise TarayiciHatasi("Firefox penceresi açılamadı.")
            kayit = {"surum": 1, "siteler": t.liste.kayitlar, "finans": bool(finans),
                     "acildi": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
            gecici = p / "oturum.yeni"
            gecici.write_text(json.dumps(kayit, ensure_ascii=False), encoding="utf-8", newline="\n")
            os.chmod(gecici, 0o600)
            os.replace(gecici, p / "oturum.json")
            tamam = True
    finally:
        if yeni and not tamam:
            _io.rmtree(p, ignore_errors=True)
    return {"ad": ad, "siteler": kayit["siteler"], "engellenen": t.engellenen}


if sys.platform == "win32":  # pragma: no cover — modül içe aktarılabilir kalır, `hazir()` kapalı der
    Tarayici._AYRIK = False
