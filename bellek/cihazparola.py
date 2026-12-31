"""Cihaz parolaları (S-210): başka cihazlarda yönetim komutu çalıştırmak için saklanan `sudo` parolaları.

Bu cihazın kendi `sudo` parolası SAKLANMAZ (S-48 burada aynen geçerli: `yetki` katalogu şifresizdir). Saklanan, öteki cihazların
parolasıdır; yol tektir:

  kullanıcının terminali → mühür (aracının açık anahtarı) → aracı dener → kullanıcı "Kaydet" der → anahtar kasası
  sonra: anahtar kasası → root aracısı açar → ssh girdisi → uzaktaki sudo

- Kayıt denemeden SONRA ve yalnız açık onayla yapılır (`hazirla`, `dene`, `kaydet`; S-214). Geçmeyen parola saklanmaz.
- Telegram'dan giriş (`parola-uzak`) ayrı bir yoldur: orada parola Telegram'dan ve bot sürecinden de geçer (DP-14).
- Düz parola terminal yolunda yalnız kullanıcının yazdığı süreçte, root aracısında ve hedefte bulunur; bu modülün `calistir` yolunda hiç yoktur.
- Kayıt listesi (`liste_yolu`) cihazda kalır: ad, adres, tarih. Kasaya girmez, `cihaz-yedek/`e de alınmaz (state dizini).
- Yedek isteğe bağlıdır: kayıt eklenirken kullanıcının kurtarma anahtarına AYRI mühürlenip kasada `parola-yedek/`e yazılır.
  Çözme anahtarı yalnız kullanıcıya bir kez gösterilir; hiçbir dosyaya yazılmaz.
- Onay (`calistir`): düzey aracının katalogundadır. Geniş ya da geri alınamaz iş PIN düzeyidir, otonom modda da sorulur."""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import secrets
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import anahtarkasa, cihaz, cihazaraci, duzey, sifre, yetki

EYLEM = "cihaz-araci"               # `yetki.CATALOG` adı
AMAC_YEDEK = b"cihaz-parola yedek"
YEDEK_DIZIN = "parola-yedek"
KURTARMA_ONEK = "BELLEK"
SUDO = "/usr/bin/sudo"


class ParolaHata(RuntimeError):
    """İleti kullanıcıya gösterilir; parola ya da anahtar içermez."""


# ---------------------------------------------------------------- yerel liste


class YedekHata(ParolaHata):
    """Parola KAYDEDİLDİ, yalnız yedeği yazılamadı."""


def liste_yolu() -> Path:
    from . import cihazyedek
    return cihazyedek.state_home() / "bellek" / "cihaz-parola.json"


def liste() -> dict:
    """{"cihazlar": {ad: {"kimlik", "kasa", "hedef", "port", "host", "zaman", "eylemler", "yedek", "red"}}, "yedek": açık anahtar | None}.
    Bu dosyayı kullanıcının her süreci yazabilir: parola yazılırken buradaki hedefe, izne ve yedek anahtarına GÜVENİLMEZ;
    iptal buradaki kimliğe dayanmaz (`cihazaraci.gecerli`); ekrana `goster` ile yazılır."""
    from . import kutu
    v = kutu._json_oku(liste_yolu())
    c = v.get("cihazlar")
    return {"cihazlar": {a: k for a, k in c.items() if cihazaraci.AD_RE.fullmatch(a) and isinstance(k, dict) and isinstance(k.get("kimlik"), str)} if isinstance(c, dict) else {},
            "yedek": v.get("yedek") if isinstance(v.get("yedek"), str) else None}


def goster(x) -> str:
    """Güvenilmeyen değer tek satırda ve denetim karaktersiz: ANSI dizisi ya da satır sonu ekrandaki uyarıyı gizleyemez."""
    return " ".join(yetki._plain(str(x)).split())[:300]


def yedek_izi(acik: str) -> str:
    try:
        return sifre.parmak_izi(sifre.b64c(acik))
    except sifre.SifreHata:
        raise ParolaHata("listedeki yedek anahtarı bozuk: `./bellek cihaz parola-yedek kapat`, sonra yeniden `ac`") from None


def _liste_yaz(v: dict) -> None:
    from . import kutu
    y = liste_yolu()
    y.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    kutu._json_yaz(y, v)
    os.chmod(y, 0o600)


def _kayit(ad: str) -> dict:
    k = liste()["cihazlar"].get(ad)
    if k is None:
        raise ParolaHata(f"{ad} için kayıtlı parola yok. Kullanıcı kendi terminalinde ekler: "
                         f"./bellek cihaz parola-ekle {ad} --hedef kullanıcı@adres")
    return k


# ---------------------------------------------------------------- aracı


def _araci_yolu() -> str:
    return yetki.CATALOG[EYLEM]["argv"][0]


def araci_durumu() -> str:
    """"guncel" | "eski" | "yok". Root'a ait olmayan dosya kurulu sayılmaz."""
    try:
        st = os.stat(_araci_yolu())
        if st.st_uid != 0 or st.st_mode & 0o022:
            return "yok"
        return "guncel" if Path(_araci_yolu()).read_text(encoding="utf-8").rstrip() == cihazaraci.metin().rstrip() else "eski"
    except (OSError, ValueError):
        return "yok"


def _araci_acik(ad: str) -> str:
    """Aracının açık anahtarı. Dosya root'a ait değilse RET: başka anahtara mühürlenen parola başkasınındır."""
    y = Path(cihazaraci.DIZIN) / ad
    for p in (y, y.parent):
        try:
            st = os.lstat(p)
        except OSError:
            raise ParolaHata(kur_yonergesi()) from None
        if st.st_uid != 0 or st.st_mode & 0o022:
            raise ParolaHata(f"{p}: root'a ait değil ya da başkası yazabiliyor; durduruldu")
    return y.read_text(encoding="ascii").strip()


def iptaller() -> set[str]:
    """Aracının iptal listesi (herkes okur, yalnız root yazar)."""
    try:
        return set((Path(cihazaraci.DIZIN) / "iptal").read_text(encoding="ascii", errors="replace").split())
    except OSError:
        return set()


def kur_yonergesi() -> str:
    adlar = " ".join(dict.fromkeys([*yetki.enabled(), EYLEM]))
    return (f"parola aracısı {'eski' if araci_durumu() == 'eski' else 'kurulu değil'}. Bir kez, kendi terminalinizde: "
            f"`./bellek yetki kur {adlar}`, betiği okuyun, sonra `sudo sh ~/.config/bellek/yetki-kur.sh`")


def _araci(istek: dict, sure: float = cihazaraci.SURE_SN + 60) -> dict:
    """İstek standart girdiden gider; argüman yoktur (sudoers yalnız argümansız çağrıya izin verir)."""
    if os.environ.get("BELLEK_TEST_KOK"):  # `uyduonay.test_korumasi` gibi: yalnız reddettirir
        raise ParolaHata("test koşusu gerçek parola aracısını çağıramaz")
    try:
        r = subprocess.run([SUDO, "-n", _araci_yolu()], input=json.dumps({"v": cihazaraci.SURUM, **istek}), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=sure)
        v = json.loads(r.stdout)
        if isinstance(v, dict) and isinstance(v.get("durum"), str):
            return v
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    raise ParolaHata(kur_yonergesi() if araci_durumu() != "guncel" else "aracı yanıt vermedi; sudoers izni eksik olabilir: " + kur_yonergesi())


# ---------------------------------------------------------------- ekleme ve kaldırma


def hedef_coz(hedef: str, port: int) -> tuple[str, str]:
    k, _, a = (hedef or "").partition("@")
    if not cihazaraci.KULLANICI_RE.fullmatch(k) or not cihazaraci.ADRES_RE.fullmatch(a) or not 0 < port < 65536:
        raise ParolaHata("hedef `kullanıcı@adres` biçiminde olmalı")
    if k == "root":
        raise ParolaHata("root hesabı kullanılmaz: cihazda sudo yetkili bir hesap yazın (Debian minimal: root olarak "
                         "`adduser <hesap>`, `apt install sudo`, `adduser <hesap> sudo`)")
    return k, a


def ad_coz(root: Path | None, ad: str) -> str:
    """Eşleşmiş cihazın kimliği de verilebilir. Kasada olmayan cihaz (ör. depolama kutusu) kendi adıyla eklenir."""
    r = cihaz.bul(root, ad) if root is not None and ad else None
    if r is not None and r.get("durum") == cihaz.CIKARILDI:
        raise ParolaHata(f"{ad} kasadan çıkarılmış bir cihaz")
    ad = (r or {}).get("ad") or ad or ""
    if not cihazaraci.AD_RE.fullmatch(ad):
        raise ParolaHata("cihaz adı harf ya da rakamla başlar; harf, rakam, . _ - içerir (en çok 32)")
    return ad


def adaylar(root: Path | None) -> list[dict]:
    """Menüde görünen cihazlar: kaydı olanlar ve eşleşmiş öteki cihazlar. [{"ad", "kayit": liste kaydı | None}]"""
    v = dict(sorted(liste()["cihazlar"].items()))
    for r in cihaz.liste(root) if root is not None else ():
        if not r["bu_cihaz"] and not r["misafir"] and r["durum"] != cihaz.CIKARILDI and cihazaraci.AD_RE.fullmatch(r["ad"] or ""):
            v.setdefault(r["ad"], None)
    return [{"ad": a, "kayit": k} for a, k in v.items()]


def hazirla(root: Path | None, now: str, ad: str, hedef: str, port: int, host: str, parola: str, eylemler: list[str] | None = None,
            *, yedek: str | None | bool) -> dict:
    """Mühürler; hiçbir yere yazmaz. Dönen paket düz parola taşımaz: `dene`, sonra kullanıcı isterse `kaydet`.
    `yedek=False`: yedek açık olsa da bu kayıt yedeklenmez (Telegram yolu; kurtarma anahtarının izi orada onaylanamaz).
    `yedek`: kullanıcının parmak izini ONAYLADIĞI kurtarma anahtarı (None: yedek yok). Listeden yeniden okunmaz: parola
    yazılırken listeye konan başka bir anahtara mühürlenirdi."""
    kullanici, adres = hedef_coz(hedef, port)
    kid = kasa_kimligi(root, ad) or bagli().get(ad)  # adı değişmiş cihaz eski adıyla yenilenirken bağ yedeğe de girsin
    yuk = {"v": cihazaraci.SURUM, "kimlik": secrets.token_hex(16), "ad": ad, "kullanici": kullanici, "adres": adres, "port": port,
           "host_anahtari": host, "eylemler": sorted(set(eylemler)) if eylemler else None, "parola": parola, "zaman": now, "cihaz": kid}
    if yedek is not False and liste()["yedek"] != yedek:
        raise ParolaHata("yedek ayarı siz parolayı yazarken değişti; hiçbir şey kaydedilmedi. Bunu siz yapmadıysanız bu bilgisayarda "
                         "başka bir süreç parolanıza ulaşmaya çalışıyor olabilir")
    return _muhurle(yuk, yedek if yedek and root is not None else None)


def dene(h: dict) -> dict:
    """Bağlantıyı, parolayı ve sudo yetkisini kaydetmeden dener. Yanlış parola sınırını aracı tutar."""
    r = _araci({"islem": "sina", "ad": h["yuk"]["ad"], "muhur": h["muhur"]}, cihazaraci.SINA_SURE_SN + 30)
    return {"durum": r["durum"], "rc": r.get("rc"), "ileti": goster(r.get("ileti") or ""), "tamam": r["durum"] == "tamam" and r.get("rc") == 0}


def kasa_kimligi(root: Path | None, ad: str) -> str | None:
    return ((cihaz.bul(root, ad) if root is not None else None) or {}).get("id")


def _bagli() -> dict:
    r = _araci({"islem": "bagli"})
    if r["durum"] != "tamam":
        raise ParolaHata(f"aracı kayıtları okuyamadı: {r.get('ileti')}")
    return r


def bagli() -> dict:
    """Aracıda GEÇERLİ kayıtlar: {ad: cihaz kimliği | None}. Yerel liste değiştirilmiş olsa da doğrudur."""
    return _bagli()["adlar"]


def kapsam() -> dict:
    """Aracıdaki izinli işlemler: {ad: liste | None (hepsi)}. Yerel liste değiştirilerek genişletilemez."""
    return _bagli().get("eylemler") or {}


def baglar(root: Path | None, ad: str) -> list[str]:
    """Aracıda aynı cihaza ait adlar (adı değişmiş olabilir), önce `ad`. Ad artık BAŞKA bir cihazınsa RET: yeni parola yanlış
    cihaza bağlanır, `cihaz cikar` onu bulamazdı. Aynı kuralı aracı da zorlar; burada parola sorulmadan söylenir."""
    b, kid = bagli(), kasa_kimligi(root, ad)
    if b.get(ad) and kid and b[ad] != kid:
        raise ParolaHata(f"{ad} adıyla kayıtlı parola başka bir cihazın (adı sonradan değişmiş). Önce onu iptal edin: "
                         f"./bellek cihaz parola-iptal {ad}")
    return [*([ad] if ad in b else []), *(a for a, c in b.items() if a != ad and kid and c == kid)]


def _muhurle(yuk: dict, yedek: str | None) -> dict:
    try:
        duz = cihazaraci.yuk_paketle(yuk)
    except cihazaraci.AraciHata as e:
        raise ParolaHata(str(e)) from None
    return {"yuk": {a: d for a, d in yuk.items() if a != "parola"},
            "muhur": sifre.b64(sifre.muhurle(duz, sifre.b64c(_araci_acik("muhur.pub")), cihazaraci.AMAC)),
            "yedek": {"anahtar": yedek_izi(yedek), "muhur": sifre.b64(sifre.muhurle(duz, sifre.b64c(yedek), AMAC_YEDEK))} if yedek else None}


def _koy(root: Path | None, now: str, yuk: dict, yedek: str | None) -> dict:
    return kaydet(root, now, _muhurle(yuk, yedek))


def kaydet(root: Path | None, now: str, h: dict) -> dict:
    """Paketi geçerli kayıt yapar, anahtar kasasına koyar; adın önceki kaydı iptal olur."""
    yuk, muhur = h["yuk"], h["muhur"]
    v, ad = liste(), yuk["ad"]
    eski = v["cihazlar"].get(ad)
    kasa = anahtarkasa.sec()
    kasa.hazirla(ad)  # kilitli kasa eski kayıt iptal edilmeden anlaşılsın
    r = _araci({"islem": "kaydet", "ad": ad, "muhur": muhur})  # mühür başka yere yazılmadan: bkz. `cihazaraci.kaydet`
    if r["durum"] != "tamam":
        raise ParolaHata(f"yeni parola KAYDEDİLMEDİ: {r.get('ileti')}. Önceki kayıt varsa hâlâ geçerli olabilir; bakın: ./bellek cihaz parola-durum")
    try:
        kasa.yaz(ad, muhur)
        tamam = kasa.dogrula(ad, muhur)
    except anahtarkasa.KasaHata as e:
        raise ParolaHata(f"anahtar kasasına yazılamadı ({e}). Önceki parola iptal edildi, yenisi saklanmadı: yeniden ekleyin") from None
    if not tamam:
        raise ParolaHata("anahtar kasası yazılanı geri vermedi; önceki parola iptal edildi, yenisi saklanmadı: yeniden ekleyin")
    k = {"kimlik": yuk["kimlik"], "kasa": kasa.ad, "hedef": f"{yuk['kullanici']}@{yuk['adres']}", "port": yuk["port"],
         "host": yuk["host_anahtari"], "zaman": now, "eylemler": yuk["eylemler"], "yedek": False, "red": None}
    v["cihazlar"][ad] = k
    _liste_yaz(v)
    if eski and eski.get("kasa") not in (None, kasa.ad):
        with contextlib.suppress(anahtarkasa.KasaHata):  # yalnız temizlik: aracı eski mührü zaten iptal etti
            anahtarkasa.sec(eski["kasa"]).sil(ad)
    for a in r["adlar"]:  # aynı cihazın eski adı; silinemeyen ölü kayıt `parola-durum`da görünür
        _temizle(root, now, a)
    v = liste()
    v["cihazlar"][ad] = k
    if h["yedek"] and root is not None:
        try:
            yedek_yaz(root, now, h["yedek"], yuk["kimlik"], ad)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as e:  # git, disk ya da gizlilik denetimi: parola zaten kayıtlı, bunu söylemeden durmak yanıltır
            raise YedekHata(f"parola KAYDEDİLDİ ama yedeği yazılmadı ({goster(e) or type(e).__name__})") from None
        k["yedek"] = True
        _liste_yaz(v)
    return k


def _temizle(root: Path | None, now: str, ad: str, listeden: bool = True) -> list[str]:
    """Anahtar kasası, güncel yedek ve liste. Bir adım olmazsa ötekiler yine yapılır; eksik kaldıysa kayıt listede durur."""
    k, eksik = (liste()["cihazlar"].get(ad) or {}).get("kasa"), []
    try:
        kasalar, kapali = ([anahtarkasa.sec(k)], []) if anahtarkasa.bilinen(k) else anahtarkasa.hepsi()  # liste kaydı yok ya da bozuk: hepsi
    except anahtarkasa.KasaHata as e:
        kasalar, kapali = [], []
        eksik.append(str(e))
    for kasa in kasalar:
        try:
            kasa.sil(ad)
        except anahtarkasa.KasaHata as e:
            eksik.append(f"{kasa.ad}: {e}")
    eksik += [f"{x} anahtar kasasına ulaşılamadı, kayıt orada kalmış olabilir: masaüstü oturumunu açıp yeniden deneyin" for x in kapali]
    if root is not None:
        try:
            yedek_sil(root, now, ad)
        except (OSError, RuntimeError) as e:
            eksik.append(f"yedek silinemedi ({type(e).__name__})")
    v = liste()
    if listeden and not eksik and v["cihazlar"].pop(ad, None) is not None:
        _liste_yaz(v)
    return eksik


def _iptal(istek: dict) -> tuple[list[str], list[str]]:
    """(aracının iptal ettiği adlar, eksik)."""
    try:
        r = _araci({"islem": "iptal", **istek})
    except ParolaHata as e:
        return [], [f"aracı iptali yazmadı: {e}"]
    return (r["adlar"], []) if r["durum"] == "tamam" else ([], [f"aracı iptali yazmadı: {r.get('ileti')}"])


def kaldir(root: Path | None, now: str, ad: str, iptal: bool) -> dict:
    """`sil`: kasadan, listeden ve güncel yedekten kaldırır. `iptal` ayrıca aracıya kalıcı ret yazdırır: kaydın daha önce
    kopyalanmış hâli de çalışmaz. İptal adla yapılır; liste kaydı silinmiş ya da değiştirilmiş olsa da işler. Aracıda o adla
    geçerli kayıt yoksa HATA: listeye konan sahte ad "iptal edildi" dedirtemez."""
    adlar, eksik = [], []
    if iptal:
        if not cihazaraci.AD_RE.fullmatch(ad):
            raise ParolaHata("cihaz adı geçersiz")
        adlar, eksik = _iptal({"ad": ad})
        if not adlar and not eksik:
            raise ParolaHata(f"aracıda {ad} adıyla geçerli parola yok; bu komutla HİÇBİR ŞEY iptal edilmedi. Aracıda geçerli olanlar: "
                             f"{', '.join(sorted(bagli())) or 'yok'}. Listede kalan kaydı `./bellek cihaz parola-sil {ad}` kaldırır")
    elif not cihazaraci.AD_RE.fullmatch(ad):
        raise ParolaHata("cihaz adı geçersiz")
    eksik += _temizle(root, now, ad, listeden=not eksik)  # iptal bitmediyse kayıt listede görünür kalır
    return {"ad": ad, "iptal": iptal and bool(adlar), "eksik": eksik}


def cihaz_iptal(root: Path, now: str, kid: str, ad: str) -> dict | None:
    """`cihaz cikar`: cihazın bütün kayıtları, adı değişmiş olsa da. None: bu bilgisayarda cihaz parolası kullanılmıyor."""
    if araci_durumu() == "yok" and not liste()["cihazlar"]:
        return None
    adlar, eksik = _iptal({"ad": ad if cihazaraci.AD_RE.fullmatch(ad) else kid, "cihaz": kid})
    supheli = []  # bağsız kayıtlar ve çıkarılan adla ama BAŞKA kimlikle duran kayıt: hangisinin olduğu bilinmez, kullanıcıya söylenir
    if adlar or not eksik:
        try:
            supheli = sorted(a for a, c in bagli().items() if not c or a == ad)
        except ParolaHata as e:
            eksik.append(f"bu cihazın başka kaydı kaldı mı bilinmiyor: {e}")
    for a in adlar:
        eksik += _temizle(root, now, a)
    return {"adlar": adlar, "eksik": eksik, "supheli": supheli}


# ---------------------------------------------------------------- çalıştırma


def onay_metni(ad: str, eylem: str, arg: list[str], neden: str, plan: dict | None = None) -> str:
    e = cihazaraci.UZAK[eylem]
    ek = ""
    if plan:
        ek = f"\n\n{'Kaldırılacak' if eylem == 'apt-yetim' else 'Kurulacak'} {len(plan['paketler'])} paket: {', '.join(plan['paketler'])}"
        ek += f"\nKorunacak: {', '.join(plan['korunan'])}" if plan["korunan"] else ""
        ek += f"\nPlan özeti: {plan['ozet'][:16]} (plan değişirse işlem yapılmaz)"
    return yetki._plain(f"bellek, {ad} cihazında YÖNETİCİ yetkisiyle şu işlemi yapmak istiyor:\n\n"
                        f"Cihaz: {ad}\nİşlem: {' '.join([eylem, *arg])}\nKomut: {e.get('komut') or e['betik'].replace('$1', arg[0] if arg else '')}\n"
                        f"Etkisi: {e['aciklama']}\nGeri alınabilir mi: {e['geri']}{ek}\n\nAjanın gerekçesi:\n{neden}\n\n"
                        + yetki._SORU.format(timeout=yetki.ONAY_TIMEOUT))


_PLAN_RE = re.compile(r"(PLAN|KORUNAN) ([a-z0-9][a-z0-9+.:-]{1,120}(?: [A-Za-z0-9.+:~-]{1,120})?)")


def _plan_coz(cikti: str) -> dict | None:
    """`…-plan` çıktısı. None: yapılacak iş yok. Tanınmayan plan satırı RET: kullanıcı görmediği paketi onaylamasın."""
    satir = [s for s in cikti.splitlines() if s.startswith(("PLAN ", "KORUNAN ", "OZET "))]
    if not satir:
        return None
    ozet, m = satir.pop().removeprefix("OZET "), [_PLAN_RE.fullmatch(s) for s in satir]
    p = {"ozet": ozet, "paketler": [x[2] for x in m if x and x[1] == "PLAN"], "korunan": [x[2] for x in m if x and x[1] == "KORUNAN"]}
    if not cihazaraci.OZET_RE.fullmatch(ozet) or not all(m) or not p["paketler"]:
        raise ParolaHata("cihazın bildirdiği plan okunamadı; hiçbir şey yapılmadı")
    return p


def calistir(root: Path | None, now: str, ad: str, eylem: str, arg: list[str], neden: str | None, ask=None) -> dict:
    """Aracının yanıtı. Parola bu süreçten hiç geçmez: kasadan mühür okunur, aracıya mühür gider.
    Planlı işlemde (`plan`) önce plan alınır, kullanıcı onu görür ve aracıya planın özeti gider (S-215)."""
    e = cihazaraci.UZAK.get(eylem) or {}
    try:
        arg = cihazaraci.arg_denetle(e.get("plan", eylem), arg)
    except cihazaraci.AraciHata as h:
        raise ParolaHata(f"{h} (cihaz işlemleri: {', '.join(cihazaraci.UZAK)})") from None
    k = _kayit(ad)
    if k.get("red"):
        raise ParolaHata(f"{ad} bu parolayı {goster(k['red'])} tarihinde kabul etmedi; hesap kilitlenmesin diye yeniden denenmez. "
                         f"Kullanıcı kendi terminalinde yeniler: ./bellek cihaz parola-ekle {ad}")
    neden = yetki.check_reason(neden)
    onay, plan = "gerekmiyor", None
    gorunen = [f"{ad}:{eylem}", *arg]
    if "plan" in e:
        r = _gonder(root, now, ad, k, e["plan"], arg, [f"{ad}:{e['plan']}", *arg], "gerekmiyor", neden)
        plan = _plan_coz(r["cikti"]) if r["durum"] == "tamam" and r.get("rc") == 0 else None
        if plan is None:  # yapılacak iş yok ya da plan RET: kullanıcıya boşuna sorulmaz
            return _temiz(r)
    if e["duzey"] != duzey.ONAYSIZ:
        sor = ask or (lambda b, m, **kw: yetki.ask_consent(b, m, root=root, **kw))
        if not sor(f"bellek — {ad} cihazında yönetici işlemi", onay_metni(ad, eylem, arg, neden, plan),
                   baglam={"tur": "yetki", "duzey": e["duzey"], "eylem": f"cihaz:{eylem}", "komut": " ".join(gorunen)}):
            _iz(root, now, eylem, gorunen, None, "reddedildi", neden)
            raise ParolaHata("kullanıcı onaylamadı (ya da süre doldu). Israr etme; gerekirse kullanıcıya nedenini sor.")
        onay = "onaylandi"
    ek = {"paketler": ", ".join(plan["paketler"])} if plan else {}
    return _temiz(_gonder(root, now, ad, k, eylem, [plan["ozet"], *arg] if plan else arg, gorunen, onay, neden, **ek))


def _gonder(root: Path | None, now: str, ad: str, k: dict, eylem: str, arg: list[str], gorunen: list[str], onay: str, neden: str, **ek) -> dict:
    kayit = anahtarkasa.sec(k.get("kasa")).istek(ad)
    r = _araci({"islem": "calistir", "ad": ad, "eylem": eylem, "arg": arg, **kayit}) if kayit else {"durum": "kayit-yok"}
    if r["durum"] == "kayit-yok":
        raise ParolaHata(f"anahtar kasasında {ad} kaydı yok; kullanıcı yeniden ekler: ./bellek cihaz parola-ekle {ad}")
    _iz(root, now, eylem, gorunen, r.get("rc"), onay, neden, sonuc=r["durum"], **ek)
    if r["durum"] == "parola-red":
        v = liste()
        if ad in v["cihazlar"]:
            v["cihazlar"][ad]["red"] = now
            _liste_yaz(v)
    return {**r, "cikti": str(r.get("cikti") or "")}


def _temiz(r: dict) -> dict:
    from . import secretscan
    return {**r, "cikti": secretscan.redact(r["cikti"], level="tam", replacement="[GİZLİ]"), "ileti": goster(r.get("ileti") or "")}


def _iz(root: Path | None, now: str, eylem: str, argv: list[str], rc, onay: str, neden: str, **ek) -> None:
    """Günlük satırı: cihaz adı ve işlem. Adres, mühür ve çıktı yazılmaz."""
    if root is not None:
        yetki._log(Path(root), now, f"cihaz:{eylem}", argv, rc, via="cihaz-araci", onay=onay, neden=neden, **ek)


@contextlib.contextmanager
def _anahtar_komutu(hedef: str, port: int, host: str, *secenek: str):
    """Aracının SSH açık anahtarını hedefe koyan `ssh` komutu. `restrict`: anahtar uçbirim, yönlendirme ve vekil açamaz."""
    acik = " ".join(_araci_acik("ssh_ed25519.pub").split()[:2])
    if not cihazaraci.HOST_RE.fullmatch(acik):
        raise ParolaHata("aracının SSH anahtarı okunamadı")
    adres = hedef_coz(hedef, port)[1]
    betik = ("umask 077; mkdir -p ~/.ssh; f=~/.ssh/authorized_keys; touch $f; "
             f"grep -qF '{acik}' $f || {{ [ -z \"$(tail -c 1 $f)\" ] || echo >> $f; echo 'restrict {acik} bellek-cihaz-araci' >> $f; }}")
    with tempfile.TemporaryDirectory(prefix="bellek-kh-") as d:
        kh = Path(d) / "kh"
        kh.write_text(f"{adres if port == 22 else f'[{adres}]:{port}'} {host}\n", encoding="ascii", newline="\n")
        # `-F /dev/null`: ~/.ssh/config'teki HostName, ProxyCommand ya da KnownHostsCommand giriş parolasını başka yere sordurmasın
        yield [cihazaraci.SSH, "-F", "/dev/null", "-T", "-p", str(port), "-o", f"UserKnownHostsFile={kh}", "-o", "GlobalKnownHostsFile=/dev/null",
               "-o", "StrictHostKeyChecking=yes", "-o", "HostKeyAlgorithms=ssh-ed25519", *secenek, "--", hedef,
               f"/bin/sh -c {cihazaraci._tek(betik)}"]


def anahtar_ekle(hedef: str, port: int, host: str) -> bool:
    """Kullanıcının terminalinde; ssh giriş parolasını kendisi sorar."""
    with _anahtar_komutu(hedef, port, host) as k:
        return subprocess.run(k, env={**os.environ, "SSH_ASKPASS_REQUIRE": "never"}).returncode == 0


def anahtar_ekle_parolayla(hedef: str, port: int, host: str, parola: str) -> bool:
    """Önce var olan SSH anahtarlarıyla, olmazsa hesabın az önce yazılan parolasıyla (sudo ve giriş parolası aynıdır): kullanıcıya
    ikinci kez sorulmaz. Parola argümana ya da ortama girmez, sahte uçbirimden gider."""
    kendi = Path.home() / ".ssh" / "id_ed25519_bellek"
    ek = ["-o", f"IdentityFile={kendi}"] if kendi.is_file() else []
    with _anahtar_komutu(hedef, port, host, "-o", "BatchMode=yes", "-o", "ConnectTimeout=15", *ek) as k:
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            if subprocess.run(k, stdin=subprocess.DEVNULL, capture_output=True, timeout=45).returncode == 0:
                return True
    with _anahtar_komutu(hedef, port, host, "-o", "PubkeyAuthentication=no", "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=15",
                         "-o", "PreferredAuthentications=password,keyboard-interactive") as k:
        return _ucbirimden(k, parola)


def _ucbirimden(komut: list[str], parola: str, sure: float = 45) -> bool:
    """`ssh` parolayı yalnız uçbirimden okur. Yalnız yankı kapandığında (ssh gerçekten parola beklerken) ve bir kez yazılır;
    çıktı okunur ama saklanmaz."""
    import pty
    import select
    import signal
    import termios
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execve(komut[0], komut, {**os.environ, "SSH_ASKPASS_REQUIRE": "never", "LC_ALL": "C"})
        finally:
            os._exit(127)
    son, yazildi, bitti = time.monotonic() + sure, False, False
    try:
        while time.monotonic() < son:
            if not yazildi and not termios.tcgetattr(fd)[3] & termios.ECHO:
                os.write(fd, parola.encode("utf-8") + b"\n")
                yazildi = True
            if select.select([fd], [], [], 0.1)[0] and not os.read(fd, 4096):
                break
    except OSError:  # Linux: karşı uç kapanınca okuma EIO verir
        bitti = True
    finally:
        if not bitti:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        os.close(fd)
        kod = os.waitpid(pid, 0)[1]
    return os.waitstatus_to_exitcode(kod) == 0


# ---------------------------------------------------------------- yedek (yalnız özel kasa)


def kurtarma_metni(gizli: bytes) -> str:
    """32 bayt anahtar + 3 bayt sağlama → 14 dörtlü. Kullanıcı kâğıda ya da parola yöneticisine yazar."""
    s = base64.b32encode(gizli + hashlib.sha256(b"kurtarma" + gizli).digest()[:3]).decode("ascii")
    return "-".join([KURTARMA_ONEK, *(s[i:i + 4] for i in range(0, 56, 4))])


def kurtarma_coz(metin: str) -> bytes:
    s = "".join((metin or "").upper().split()).replace("-", "").removeprefix(KURTARMA_ONEK)
    try:
        b = base64.b32decode(s)
    except ValueError:
        b = b""
    if len(b) != 35 or hashlib.sha256(b"kurtarma" + b[:32]).digest()[:3] != b[32:]:
        raise ParolaHata("kurtarma anahtarı eksik ya da yanlış yazılmış")
    return b[:32]


def ozel_kasa_denetimi(root: Path, now: str) -> None:
    """Yedek yalnız git'le izlenen kasaya yazılır; kasanın HER uzağı gizli doğrulanmalı. Gönderim anında senkron yeniden denetler."""
    from . import kasa, senkron, vault, vcs
    if root is None or not vault.is_vault(root) or not vcs.is_repo(root):
        raise ParolaHata("yedek için git ile izlenen bir kasa gerekir")
    if cihaz.kimlik()["misafir"]:
        raise ParolaHata("geçici (misafir) ortamda parola yedeği alınmaz")
    for ad, urls in kasa.uzaklar(root).items():
        for u in urls:
            g = senkron.gizlilik_karari(root, u, now)
            if not g["ok"]:
                raise ParolaHata(f"kasanın '{ad}' uzağı " + ("herkese açık" if g.get("public") else "gizli olarak doğrulanamadı")
                                 + "; parola yedeği yazılmadı")


def yedek_ac(root: Path, now: str) -> tuple[str, str]:
    """(kurtarma metni, parmak izi). Metni çağıran yalnız ekrana yazar; kaydedilen açık anahtardır (`yedek_sabitle`)."""
    ozel_kasa_denetimi(root, now)
    g, a = sifre.anahtar_cifti()
    return kurtarma_metni(g), sifre.b64(a)


def yedek_sabitle(acik: str) -> None:
    v = liste()
    v["yedek"] = acik
    for k in v["cihazlar"].values():
        k["yedek"] = False  # eski anahtara mühürlü yedek yeni anahtarla açılmaz
    _liste_yaz(v)


def _yedek_dizini(root: Path) -> Path:
    return Path(root) / YEDEK_DIZIN / cihaz.kimlik()["id"]


def _yedek_oku(p: Path) -> dict | None:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) and v.get("v") == cihazaraci.SURUM and isinstance(v.get("muhur"), str) else None


def _commit(root: Path, now: str, ileti: str, pre: list[str]) -> None:
    from . import vcs
    vcs.commit(root, now, ileti, trusted=vcs.trust_except((YEDEK_DIZIN + "/",), pre))


def yedek_yaz(root: Path, now: str, muhurlu: dict, kimlik: str, ad: str) -> None:
    """Dosyada açık duran: ad, tarih, hangi kurtarma anahtarına mühürlendiği. Adres ve kullanıcı adı mührün içindedir."""
    from . import vcs
    ozel_kasa_denetimi(root, now)
    pre = vcs.guarded_paths(root)
    d = _yedek_dizini(root)
    d.mkdir(parents=True, exist_ok=True)
    v = {"v": cihazaraci.SURUM, "ad": ad, "zaman": now, **muhurlu}
    for p in d.glob("*.json"):
        if (_yedek_oku(p) or {}).get("ad") == ad:
            p.unlink()
    (d / f"{kimlik}.json").write_text(json.dumps(v, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="")
    _commit(root, now, f"bellek: parola yedeği yazıldı ({ad}, şifreli)", pre)


def yedek_sil(root: Path, now: str, ad: str | None = None) -> int:
    """Bu cihazın yazdığı yedeklerden birini (ya da hepsini) güncel ağaçtan kaldırır; git geçmişindeki şifreli kopya kalır."""
    from . import vault, vcs
    if not vault.is_vault(root) or not vcs.is_repo(root):
        return 0
    pre, n = vcs.guarded_paths(root), 0
    for p in _yedek_dizini(root).glob("*.json"):
        if ad is None or (_yedek_oku(p) or {}).get("ad") == ad:
            p.unlink()
            n += 1
    if n:
        _commit(root, now, f"bellek: parola yedeği kaldırıldı ({ad or 'hepsi'})", pre)
    return n


def yedek_kapat(root: Path, now: str) -> int:
    v = liste()
    v["yedek"] = None
    for k in v["cihazlar"].values():
        k["yedek"] = False
    _liste_yaz(v)
    return yedek_sil(root, now)


def yedekler(root: Path) -> list[dict]:
    """Kasadaki bütün yedekler, en yeni önce (öteki cihazların yazdıkları dahil)."""
    out = [{**v, "dosya": p} for p in (Path(root) / YEDEK_DIZIN).glob("*/*.json") if (v := _yedek_oku(p)) is not None]
    return sorted(out, key=lambda v: str(v.get("zaman")), reverse=True)


def geri(root: Path, now: str, gizli: bytes, ad: str | None = None) -> dict:
    """Yedekleri açar, bu cihazın aracısına yeniden mühürler. Var olan kaydın üstüne yalnız adı verilirse yazar; aynı cihazın
    BAŞKA adla geçerli kaydı varsa hiç yazmaz (aracı onu iptal ederdi). Bir kaydın hatası ötekileri durdurmaz. Kimlik korunur:
    bu cihazda iptal edilmiş kayıt (ör. git geçmişinden çıkarılmış eski yedek) geri konmaz.
    `hedefler`: mührün içinden (hesap@adres, kapı, SSH kimliği, izinli işlemler); çağıran bunları listeden yeniden okumaz."""
    var, konan, acilmayan, iptal, gorulen, hedefler = liste()["cihazlar"], [], [], [], set(), {}
    gecerli, atlanan = bagli(), {}
    for v in yedekler(root):
        try:
            duz = sifre.ac(sifre.b64c(v["muhur"]), gizli, AMAC_YEDEK)
            yuk = cihazaraci.yuk_denetle(json.loads(duz))
        except (sifre.SifreHata, cihazaraci.AraciHata, ValueError, RecursionError):
            acilmayan.append(goster(v.get("ad")))
            continue
        a = yuk["ad"]
        if a in gorulen or (ad is not None and a != ad):
            continue
        if yuk["kimlik"] in iptaller():
            iptal.append(a)
            continue
        gorulen.add(a)
        if diger := [x for x, c in gecerli.items() if x != a and c and c == yuk.get("cihaz")]:
            atlanan[a] = f"aynı cihazın {', '.join(diger)} adıyla geçerli parolası var; bu yedeği istiyorsanız önce onu iptal edin"
            continue
        if ad is None and (a in var or a in gecerli):
            atlanan[a] = f"zaten kayıtlı; üstüne yazmak için `./bellek cihaz parola-geri {a}`"
            continue
        try:
            _koy(root, now, yuk, None)
        except (ParolaHata, anahtarkasa.KasaHata, OSError, LookupError, TypeError, ValueError) as e:
            atlanan[a] = goster(e) or type(e).__name__
            gecerli[a] = yuk.get("cihaz") or gecerli.get(a)  # aracıya girmiş olabilir: aynı cihazın eski yedeği onu iptal etmesin
            continue
        konan.append(a)
        gecerli[a] = yuk.get("cihaz") or gecerli.get(a)
        hedefler[a] = (f"{yuk['kullanici']}@{yuk['adres']}", yuk["port"], yuk["host_anahtari"], yuk["eylemler"])
    return {"konan": konan, "hedefler": hedefler, "atlanan": atlanan, "acilmayan": [a for a in dict.fromkeys(acilmayan) if a not in gorulen],
            "iptal": [a for a in dict.fromkeys(iptal) if a not in gorulen]}
