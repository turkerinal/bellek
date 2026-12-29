"""Zamanlanmış görev (S-165): OpenChamber olmadan, işletim sisteminin kendi zamanlayıcısıyla ajan istemi.

`bellek zamanla ekle <ad> --istem "..." (--saat HH:MM[,HH:MM] [--gun pzt,per | --tarih YYYY-MM-DD] | --her DK)` bu
cihazda bir iş kaydeder ve zamanlayıcıya bağlar: Linux'ta systemd --user timer, Windows'ta Görev Zamanlayıcısı,
macOS'ta launchd. Bu modül kaydı, izin sınırını ve kurulumu yönetir; takvim `zamanla_takvim`, koşu (kilit, yedek
zincir, bildirim, hafıza kaydı) `zamanla_kosu` işidir.

İzin: varsayılan iş salt okunurdur. Dosya değiştiren (`--yaz`), betik çalıştıran (`--on-betik`) ya da webe çıkan
(`--web`) iş gözetimsiz yetki demektir; ajan oturumundan eklenirken, değiştirilirken ve sürdürülürken onay ister
(`onay_gerekir`). Değişiklik işin bütün tanımını yeniden yazar, eski yetki kendiliğinden taşınmaz.

Ortak nöbet: ilk işle birlikte 15 dakikada bir `bellek zamanla yokla` çalıştıran tek zamanlayıcı kurulur, son iş
silinince kalkar.

İşler cihaza özeldir: `~/.config/bellek/zamanla.json` (kasaya girmez).
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

from .. import extra
from . import zamanla_takvim as takvim_

AD_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
AJANLAR = ("claude", "opencode", "agy")
WEB_AJANLARI = ("claude", "opencode")  # agy'nin dosya okuması tam kapatılamıyor
EFORLAR = ("low", "medium", "high", "xhigh", "max")
BILDIRIMLER = ("sonuc", "hata")
YETKILER = ("oku", "form", "tam")  # dardan genişe
ZAMAN_ASIMI = 1800  # tek ajan denemesi (sn)
ON_BETIK_SURESI = 600
ONAY_BEKLEME = 3600  # `--yetki tam`: bir koşudaki onay beklemelerinin toplam payı (sn)
ZINCIR_EN_COK = 5
KADEME_HALKA = 3  # kademeli işte en çok bu kadar model denenir; zamanlayıcının süre sınırı buna göre kurulur
NOBET = "nobet"
NOBET_DK = 15
# Çıkış kodu: kota ve meşgul sonradan yeniden denenir, bildirimini motor yapar. systemd bunu başarı sayar
# (`SuccessExitStatus`), OnFailure ikinci bir alarm göndermez. 75 = EX_TEMPFAIL, `context.EXIT_LOCK` ile aynı.
GECICI_CIKIS = 75
CIKIS = {"tamam": 0, "atlandi": 0, "kota": GECICI_CIKIS, "mesgul": GECICI_CIKIS}
_MODEL_RE = re.compile(r"[A-Za-z0-9][^\s,]{0,199}")
_WEB_SABIT = {
    "SAYFA": "SAYFA_VARSAYILAN", "SAYFA_EN_AZ": "SAYFA_EN_AZ", "SAYFA_EN_COK": "SAYFA_EN_COK",
    "SURE": "SURE_VARSAYILAN", "SURE_EN_AZ": "SURE_EN_AZ", "SURE_EN_COK": "SURE_EN_COK",
}


def __getattr__(name: str):
    if name in _WEB_SABIT:
        from . import web_gorev
        return getattr(web_gorev, _WEB_SABIT[name])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class ZamanlaError(ValueError):
    pass


def _kosu():
    from . import zamanla_kosu
    return zamanla_kosu


# ---------------------------------------------------------------- iş kaydı


def config_path() -> Path:
    from .. import gece
    return gece.config_dir() / "zamanla.json"


def _oku() -> dict:
    """Kayıttaki işler. Bozuk dosya hatadır: boş sayılsa sonraki `ekle` bütün işleri silerdi."""
    try:
        d = json.loads(config_path().read_text(encoding="utf-8"))
        if not isinstance(d["isler"], dict):
            raise TypeError
        return d["isler"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ZamanlaError(f"iş listesi okunamadı ({config_path()}): {type(e).__name__}; dosyayı düzeltin") from e


def yukle() -> dict:
    """Kayıttaki işler, yazıldıkları biçimde (eski kayıtlar için `normalle`)."""
    try:
        return _oku()
    except ZamanlaError:
        return {}


def _kaydet(isler: dict) -> None:
    from .. import gece
    gece._write_private(config_path(), json.dumps({"isler": isler}, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _kilit():
    from .. import gece
    from ..locking import WaitLock
    gece.bakim.mkdir_private(config_path().parent)
    return WaitLock(config_path().with_name("zamanla.kilit"), timeout=120)


def normalle(is_: dict) -> dict:
    """Kaydı 2. sürüm biçimine getirir; eski kaydı (`saat` / `her_dk`, `surum` yok) da okur, girdiyi değiştirmez."""
    if not isinstance(is_, dict):
        raise ZamanlaError("iş kaydı bozuk")
    d = {"istem": "", "ajan": "", "mod": "oku", "vault": "", "model": None, "efor": None, "zincir": [],
         "on_betik": None, "web": None, "bildirim": "hata", "kademe": None, "araclar": None,
         **{k: v for k, v in is_.items() if k not in ("saat", "her_dk")}, "surum": 2}
    if "takvim" not in d:
        d["takvim"] = ({"tur": "gunluk", "saatler": [is_["saat"]]} if is_.get("saat")
                       else {"tur": "aralik", "her_dk": is_.get("her_dk")})
    try:
        d["takvim"] = takvim_.dogrula(d["takvim"])
    except takvim_.TakvimError as e:
        raise ZamanlaError(str(e)) from None
    if d["mod"] not in ("oku", "yaz", "web") or (d["mod"] == "web") != isinstance(d["web"], dict):
        raise ZamanlaError("iş kaydının kipi geçersiz")
    from . import model_secim
    if d["kademe"] is not None and d["kademe"] not in model_secim.KADEMELER:
        raise ZamanlaError("iş kaydının kademesi geçersiz")
    if d["araclar"] is not None and not (isinstance(d["araclar"], list) and set(map(str, d["araclar"])) <= set(AJANLAR)):
        raise ZamanlaError("iş kaydının araç listesi geçersiz")
    if d["web"]:
        from . import web_gorev
        d["web"] = {"siteler": [], "sayfa": web_gorev.SAYFA_VARSAYILAN,
                    "sure_sn": web_gorev.SURE_VARSAYILAN, "yetki": "oku", "oturum": None, **d["web"]}
        if d["web"]["yetki"] not in YETKILER:
            raise ZamanlaError("iş kaydının web yetkisi geçersiz")
    return d


def is_oku(ad: str) -> dict:
    ham = _oku().get(ad)
    if ham is None:
        raise ZamanlaError(f"iş yok: {ad} (`bellek zamanla liste`)")
    return normalle(ham)


# ---------------------------------------------------------------- iş tanımı


def _ad_dogrula(ad: str) -> None:
    if not AD_RE.fullmatch(ad or ""):
        raise ZamanlaError("ad: küçük harf, rakam ve '-' (en çok 40 karakter)")


def varsayilan_ajan(web: bool = False) -> str | None:
    return next((a for a in (WEB_AJANLARI if web else AJANLAR) if shutil.which(a)), None)


def _halka(ajan: str, model: str, web: bool) -> None:
    secenek = WEB_AJANLARI if web else AJANLAR
    if ajan not in secenek:
        raise ZamanlaError(f"ajan {ajan or '(kurulu CLI yok)'}: " + ("--web ile yalnız " if web else "yalnız ")
                           + ", ".join(secenek))
    if model and not _MODEL_RE.fullmatch(model):
        raise ZamanlaError(f"model geçersiz: {model!r}")


def zincir_coz(raw: str | None, *, web: bool = False) -> list[str]:
    """`ajan:model, ajan` → ["ajan:model", "ajan"]. Sözdizimi `llm.parse_chain` ile aynıdır; o, gece kararları için
    agy'yi reddettiğinden burada kullanılmaz."""
    out: list[str] = []
    for parca in (raw or "").split(","):
        if not parca.strip():
            continue
        ajan, _, model = (p.strip() for p in parca.partition(":"))
        ajan = ajan.lower()
        _halka(ajan, model, web)
        halka = f"{ajan}:{model}" if model else ajan
        if halka not in out:
            out.append(halka)
    if len(out) > ZINCIR_EN_COK:
        raise ZamanlaError(f"--zincir en çok {ZINCIR_EN_COK} halka")
    return out


def site_coz(raw: str | None) -> list[str]:
    if not (raw or "").strip():
        return []
    from . import devir, web_gorev
    try:
        return web_gorev.siteleri_coz(raw)
    except devir.DevirError as e:
        raise ZamanlaError(str(e)) from None


def betik_coz(raw: str) -> list[str]:
    """`--on-betik` metnini kabuksuz çalışacak argv'ye çevirir. Program ve var olan göreli dosyalar mutlak yola döner:
    onay metninde görünen komut, zamanı gelince başka bir PATH ya da klasörde başka bir dosyaya dönüşmesin."""
    try:
        if sys.platform == "win32":  # POSIX kuralı Windows yolundaki ters eğik çizgiyi yutardı
            argv = [a[1:-1] if len(a) > 1 and a[0] == a[-1] == '"' else a for a in shlex.split(raw, posix=False)]
        else:
            argv = shlex.split(raw)
    except ValueError as e:
        raise ZamanlaError(f"--on-betik çözülemedi: {e}") from None
    if not argv or len(raw) > 2000 or not all(a.isprintable() for a in argv):
        raise ZamanlaError("--on-betik boş, 2000 karakterden uzun ya da görünmeyen karakter içeriyor")
    prog = shutil.which(os.path.expanduser(argv[0]))
    if not prog:
        raise ZamanlaError(f"--on-betik çalıştırılabilir değil: {argv[0]}")
    return [os.path.abspath(prog), *(os.path.abspath(a) if not a.startswith("-") and os.path.isfile(a) else a
                                     for a in argv[1:])]


def _aralikta(ad: str, v: int | None, varsayilan: int, en_az: int, en_cok: int) -> int:
    v = varsayilan if v is None else v
    if not en_az <= v <= en_cok:
        raise ZamanlaError(f"{ad} {en_az}-{en_cok} olmalı")
    return v


def _web_alani(vault, site, sayfa, sure, yetki, oturum) -> dict:
    siteler = site_coz(site)
    if site is not None and not siteler:
        raise ZamanlaError("--site boş; bütün siteler için hiç yazmayın, sınırlamak için ör. --site ornek.com,ornek.org")
    from .. import web_surucu
    from . import devir, web_gorev
    try:  # sürücüsüz iş kurulmaz: ilk koşuda, gece düşerdi
        surucu = web_surucu.yukle(vault)
        siteler = siteler or web_gorev.varsayilan_siteler(surucu, oturum)
        web_gorev.siteleri_denetle(surucu, siteler)
    except (web_surucu.SurucuYok, devir.DevirError) as e:
        raise ZamanlaError(str(e)) from None
    if yetki is not None and yetki not in YETKILER:
        raise ZamanlaError(f"--yetki: {', '.join(YETKILER)}")
    if oturum is not None and not web_gorev.OTURUM_RE.fullmatch(oturum):
        raise ZamanlaError("--oturum: küçük harf, rakam, '-' ve '_' (en çok 40 karakter)")
    return {"siteler": siteler,
            "sayfa": _aralikta("--sayfa", sayfa, web_gorev.SAYFA_VARSAYILAN, web_gorev.SAYFA_EN_AZ, web_gorev.SAYFA_EN_COK),
            "sure_sn": _aralikta("--sure", sure, web_gorev.SURE_VARSAYILAN, web_gorev.SURE_EN_AZ, web_gorev.SURE_EN_COK),
            "yetki": yetki or "oku", "oturum": oturum}


def hazirla(vault: Path, ad: str, istem: str, *, simdi: datetime, ajan: str | None = None, saat: str | None = None,
            her_dk: int | None = None, gun: str | None = None, tarih: str | None = None, yaz: bool = False,
            model: str | None = None, efor: str | None = None, zincir: str | None = None, on_betik: str | None = None,
            web: bool = False, site: str | None = None, sayfa: int | None = None, sure: int | None = None,
            yetki: str | None = None, oturum: str | None = None, bildirim: str | None = None,
            kademe: str | None = None) -> dict:
    """Seçenekleri denetleyip iş kaydını kurar; hiçbir şey yazmaz (onaydan önce çağrılır)."""
    _ad_dogrula(ad)
    if ad == NOBET:
        raise ZamanlaError(f"'{NOBET}' ortak nöbet zamanlayıcısının adı; başka ad verin")
    if not (istem or "").strip() or "\x00" in istem:
        raise ZamanlaError("--istem boş ya da geçersiz")
    if yaz and web:
        raise ZamanlaError("--yaz ile --web birlikte kullanılmaz: web işi dosya değiştiremez")
    if not web and any(v is not None for v in (site, sayfa, sure, yetki, oturum)):
        raise ZamanlaError("--site, --sayfa, --sure, --yetki ve --oturum yalnız --web ile kullanılır")
    if kademe and (ajan or model or efor or zincir):
        raise ZamanlaError("--kademe aracı ve modeli kendisi seçer; --ajan, --model, --efor ve --zincir ile birlikte verilmez")
    ajan = ajan or varsayilan_ajan(web) or ""
    _halka(ajan, model or "", web)
    halkalar = [h for h in zincir_coz(zincir, web=web) if h != (f"{ajan}:{model}" if model else ajan)]
    if efor is not None and efor not in EFORLAR:
        raise ZamanlaError(f"--efor: {', '.join(EFORLAR)}")
    if efor and ajan == "opencode" and not model:  # yedeklere efor gitmez
        raise ZamanlaError("opencode'da efor modelin varyantıdır: --efor için --model de verin")
    if bildirim is not None and bildirim not in BILDIRIMLER:
        raise ZamanlaError(f"--bildirim: {', '.join(BILDIRIMLER)}")
    kasa = str(Path(vault).resolve())
    if not kasa.isprintable() or kasa != kasa.strip():
        raise ZamanlaError("kasa yolu zamanlayıcıya yazılamaz (görünmeyen karakter ya da sonda boşluk)")
    try:
        t = takvim_.olustur(saat=saat, her_dk=her_dk, gun=gun, tarih=tarih)
    except takvim_.TakvimError as e:
        raise ZamanlaError(str(e)) from None
    if takvim_.sonraki(t, simdi) is None:
        raise ZamanlaError(f"zaman geçmiş: {takvim_.metin(t)}")
    d = {"surum": 2, "istem": istem.strip(), "ajan": ajan, "mod": "web" if web else "yaz" if yaz else "oku",
            "vault": kasa, "takvim": t, "model": model or None, "efor": efor, "zincir": halkalar,
            "on_betik": betik_coz(on_betik) if on_betik is not None else None,
            "web": _web_alani(vault, site, sayfa, sure, yetki, oturum) if web else None, "bildirim": bildirim or "hata",
            "kademe": None, "araclar": None}
    return kademe_ver(d, kademe) if kademe else d


def kademe_ver(is_: dict, kademe: str) -> dict:
    """İşi kademeye bağlar: araç ve model her koşuda `bellek model` tablosundan seçilir, gerisi aynı kalır. Tabloyu ajan da
    değiştirebilir; onay gereken iş bu yüzden yalnız onay anında kurulu olan ve onay metninde yazan araçlarla koşar."""
    web = is_["mod"] == "web"
    return {**is_, "kademe": kademe, "ajan": varsayilan_ajan(web) or is_["ajan"], "model": None, "efor": None, "zincir": [],
            "araclar": [a for a in (WEB_AJANLARI if web else AJANLAR) if shutil.which(a)] if onay_gerekir(is_) else None}


def ajan_metni(is_: dict) -> str:
    if is_["kademe"]:
        from . import model_secim
        return (f"{model_secim.KADEMELER[is_['kademe']][0].lower()} kademe (model `bellek model` tablosundan; araç: "
                f"{' ya da '.join(is_['araclar']) if is_['araclar'] else 'tablodaki'})")
    return " → ".join([f"{is_['ajan']}:{is_['model']}" if is_["model"] else is_["ajan"], *is_["zincir"]])


# ---------------------------------------------------------------- izin


def onay_gerekir(is_: dict) -> bool:
    """Gözetimsiz çalışınca salt okunurun ötesine geçen iş: dosya değiştirir, betik çalıştırır ya da webe çıkar. Web
    işi yetkisi `oku` olsa da sorulur; yoksa genişletme onayı işi silip yeniden ekleyerek aşılırdı."""
    return is_["mod"] != "oku" or bool(is_["on_betik"])


IZIN_REL = ".bellek/surucu/gorevler.json"  # kapının koruduğu klasör; git'e girmez


def pin_gerekir(is_: dict) -> bool:
    """Açık hesapla ya da form/düğme yetkisiyle gözetimsiz web işi: otonom modda da kullanıcıya sorulur."""
    w = is_.get("web") or {}
    return bool(w.get("oturum")) or w.get("yetki", "oku") != "oku"


def _izin_ozeti(is_: dict) -> str:
    d = normalle(is_)
    d = {k: d[k] for k in ("istem", "ajan", "model", "efor", "zincir", "on_betik", "mod", "web", "vault")
         } | ({k: d[k] for k in ("kademe", "araclar")} if d["kademe"] else {})  # kademesiz eski onaylar geçerli kalır
    return hashlib.sha256(json.dumps(d, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _izinler(vault: Path) -> dict:
    try:
        d = json.loads((Path(vault) / IZIN_REL).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}  # okunamayan iz onay sayılmaz
    return d if isinstance(d, dict) else {}


def izin_var(vault: Path, ad: str, is_: dict) -> bool:
    """Koşacak kayıt onaylanan kayıtla aynı mı? İş dosyası ev klasöründedir, onu her ajan düzenleyebilir."""
    return _izinler(vault).get(ad) == _izin_ozeti(is_)


def _izin_kaydet(vault: Path, ad: str, ozet: str | None) -> None:
    p = Path(vault) / IZIN_REL
    d = _izinler(vault)
    yeni = {k: v for k, v in d.items() if k != ad} | ({ad: ozet} if ozet else {})
    if yeni != d:
        if p.parent.is_symlink() or p.is_symlink():
            raise ZamanlaError(f"{p.parent} sembolik bağ; onay kaydedilmedi")
        p.parent.mkdir(parents=True, exist_ok=True)
        extra._yaz(p, yeni)


def izin_yaz(vault: Path, ad: str, is_: dict | None) -> None:
    """Onaylanan işin özetini saklar; `is_` None ya da onay gerektirmeyen iş: izi siler. ONAY ÇAĞIRANINDIR."""
    _izin_kaydet(vault, ad, _izin_ozeti(is_) if is_ and onay_gerekir(is_) else None)


_YETKI_METNI = {"oku": "yalnız okur; form doldurmaz, düğmeye basmaz",
                "form": "form doldurur ve sıradan düğmelere KENDİLİĞİNDEN basar",
                "tam": "form doldurur, düğmelere basar; geri alınamaz her adımı size ayrıca sorar"}


def yetki_satirlari(is_: dict) -> list[str]:
    out = []
    if is_["mod"] == "yaz":
        out.append("dosya değiştirebilir ve komut çalıştırabilir")
    if is_["on_betik"]:
        out.append(f"her koşuda önce şu komut çalışır: {shlex.join(is_['on_betik'])}")
    if is_["web"]:
        from . import web_gorev
        w = is_["web"]
        out += [f"web siteleri: {web_gorev.site_metni(w['siteler'])} (en çok {w['sayfa']} sayfa, {w['sure_sn']} sn)",
                f"web yetkisi: {w['yetki']} ({_YETKI_METNI[w['yetki']]})",
                f"web oturumu: {w['oturum']} (bu oturumda AÇIK HESAPLARINIZLA gezer)" if w["oturum"]
                else "web oturumu: yok (hesapsız)"]
    return out


def genisleme(eski: dict | None, yeni: dict) -> list[str]:
    """Var olan işin değişiklikle kazandığı yetkiler."""
    if not eski:
        return []
    try:
        eski = normalle(eski)
    except ZamanlaError:
        return ["eski kayıt okunamıyor; bütün yetkiler yeni sayılır"]
    out = []
    if yeni["mod"] != eski["mod"] and yeni["mod"] != "oku":
        out.append(f"kip {eski['mod']} → {yeni['mod']}")
    if yeni["on_betik"] and yeni["on_betik"] != eski["on_betik"]:
        out.append("ön betik " + ("değişiyor" if eski["on_betik"] else "ekleniyor"))
    yw, ew = yeni["web"], eski["web"] or {"siteler": [], "yetki": "oku", "oturum": None}
    if yw:
        ek = [] if "*" in ew["siteler"] else [s for s in yw["siteler"] if s not in ew["siteler"]]
        if ek:
            out.append(f"yeni site: {'bütün siteler' if '*' in ek else ', '.join(ek)}")
        if YETKILER.index(yw["yetki"]) > YETKILER.index(ew["yetki"]):
            out.append(f"web yetkisi {ew['yetki']} → {yw['yetki']}")
        if yw["oturum"] and yw["oturum"] != ew["oturum"]:
            out.append(f"web oturumu {ew['oturum'] or 'yok'} → {yw['oturum']}")
    return out


def onay_istegi(ad: str, is_: dict, eski: dict | None = None, *, surdur: bool = False) -> dict:
    """`_onay_al` isteği. Metin aynı komutta aynı kalır (onay kodu metne bağlıdır): anlık saat içermez."""
    istem = "".join(c if c.isprintable() or c == "\n" else "\ufffd" for c in is_["istem"])
    if len(istem) > 3000:
        istem = f"{istem[:3000]}\n[… istemin {len(istem) - 3000} karakteri daha var, burada gösterilmedi]"
    soru = "yeniden başlatılsın mı?" if surdur else "değiştirilsin mi?" if eski else "kurulsun mu?"
    s = [f"Zamanlanmış görev '{ad}' {soru}", "", "Başında kimse yokken çalışır:",
         *(f"- {y}" for y in yetki_satirlari(is_)), f"Takvim: {takvim_.metin(is_['takvim'])}",
         f"Ajan: {ajan_metni(is_)}", f"Kasa: {is_['vault']}"]
    g = [] if surdur else genisleme(eski, is_)
    if g:
        s.append(f"Var olan işin yetkisi GENİŞLİYOR: {'; '.join(g)}")
    pin = {"duzey": "pin"} if pin_gerekir(is_) else {}
    return {"baslik": "bellek — zamanlanmış görev yetkisi", "eylem": "zamanla", **pin,
            "metin": "\n".join(s) + f"\n\nİstem:\n{istem}\n\nOnaylıyor musunuz?"}


# ---------------------------------------------------------------- zamanlayıcı metinleri (saf, sınanabilir)


def sure_siniri(is_: dict) -> int:
    """Bir koşunun en uzun süresi (sn): ön betik + ana ajan ve yedeklerin her birine tam süre + onay beklemesi + kayıt
    payı. Motorun kendi sınırları önce dolar; işletim sisteminin sınırı motor asılırsa devreye girer."""
    web = is_["web"] or {}
    deneme = max(ZAMAN_ASIMI, web.get("sure_sn", 0) + 600) + 60
    halka = KADEME_HALKA if is_["kademe"] else 1 + len(is_["zincir"])
    return (halka * deneme + (ON_BETIK_SURESI if is_["on_betik"] else 0)
            + (ONAY_BEKLEME if web.get("yetki") == "tam" else 0) + 300)


def _programlar(is_: dict) -> list[str]:
    kademeli = [a for a in (WEB_AJANLARI if is_["web"] else AJANLAR) if shutil.which(a)] if is_["kademe"] else []
    return list(dict.fromkeys([is_["ajan"], *kademeli, *(h.partition(":")[0] for h in is_["zincir"]),
                               *(["agent-browser"] if is_["web"] else [])]))


def _tanim(ad: str, is_: dict) -> dict:
    """İşin zamanlayıcı tanımı (üç platform için ortak)."""
    t = is_["takvim"]
    return {"ad": ad, "aciklama": f"bellek zamanlanmis gorev: {ad}", "vault": is_["vault"],
            "args": ["zamanla", "calistir", ad], "sure": sure_siniri(is_), "programlar": _programlar(is_),
            "systemd": takvim_.systemd_satirlari(t), "launchd": takvim_.launchd(t), "schtasks": takvim_.schtasks_xml(t)}


def _nobet_tanimi(isler: dict[str, dict]) -> dict:
    """Ortak nöbet. Dakikalar :00/:15'ten kaydırılır ki o anlarda başlayan işlerle yarışıp onları kaçmış saymasın.
    `Persistent` yoktur: açılışta işlerin kendi telafisiyle aynı anda koşardı, sonraki yoklama en geç 15 dk sonradır.
    Süre sınırı bütün işleri art arda telafi etmeye yeter."""
    sirali = [i for _, i in sorted(isler.items())]
    kasalar = [i["vault"] for i in sirali]
    return {"ad": NOBET, "aciklama": "bellek zamanlanmis gorev nobeti",
            "vault": next((k for k in kasalar if Path(k).is_dir()), kasalar[0]), "args": ["zamanla", "yokla"],
            "sure": sum(sure_siniri(i) for i in sirali) + 300,
            "programlar": list(dict.fromkeys(p for i in sirali for p in _programlar(i))),
            "systemd": [f"OnCalendar=*-*-* *:07/{NOBET_DK}:00"],
            "launchd": {"StartCalendarInterval": [{"Minute": m} for m in range(7, 60, NOBET_DK)]},
            "schtasks": (f"<TimeTrigger><Repetition><Interval>PT{NOBET_DK}M</Interval>"
                         "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>"
                         "<StartBoundary>2026-01-01T00:07:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>")}


def _birim(ad: str) -> str:
    return f"bellek-zamanla-{ad}"


def _etiket(ad: str) -> str:
    return f"com.bellek.zamanla.{ad}"


def _args(tanim: dict) -> list[str]:
    from ..zamanlayici import motor_path
    return [str(motor_path(Path(tanim["vault"]))), *tanim["args"], "--vault", tanim["vault"]]


def service_text(tanim: dict, *, hata_bildir: bool = False) -> str:
    from ..gece import _service_path, _systemd_unit_arg
    # ExecStart'ta `$` değişken açar, `$$` düz `$` olur; çalıştırılan dosyanın kendi yolunda bu kural yoktur.
    cmd = " ".join([_systemd_unit_arg(sys.executable),
                    *(_systemd_unit_arg(a).replace("$", "$$") for a in _args(tanim))])
    on_fail = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    return (f"[Unit]\nDescription={tanim['aciklama']}\n{on_fail}\n[Service]\nType=oneshot\n"
            f"TimeoutStartSec={tanim['sure']}\nSuccessExitStatus={GECICI_CIKIS}\n"
            f"Environment={_systemd_unit_arg('PATH=' + _service_path(*tanim['programlar']))}\n"
            # WorkingDirectory tırnak tanımaz: yol olduğu gibi yazılır, yalnız `%` kaçırılır.
            f"WorkingDirectory={tanim['vault'].replace('%', '%%')}\n"
            f"ExecStart={cmd}\n")


def timer_text(tanim: dict) -> str:
    return (f"[Unit]\nDescription={tanim['aciklama']} (zamanlayici)\n\n[Timer]\n" + "\n".join(tanim["systemd"])
            + "\n\n[Install]\nWantedBy=timers.target\n")


def task_xml(tanim: dict) -> bytes:
    from ..zamanlayici import _win_q, win_python
    args = _args(tanim)
    if any('"' in a for a in args):
        raise ZamanlaError('yol çift tırnak (") içeremez')
    m, *rest = args
    argstr = _win_q(m) + " " + " ".join(_win_q(a) if a == tanim["vault"] else a for a in rest)
    x = escape
    text = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>{x(tanim['aciklama'])}</Description></RegistrationInfo>
  <Triggers>{tanim['schtasks']}</Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT{tanim['sure']}S</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{x(win_python())}</Command>
      <Arguments>{x(argstr)}</Arguments>
      <WorkingDirectory>{x(tanim['vault'])}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    return text.replace("\n", "\r\n").encode("utf-16")


def plist_path(ad: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_etiket(ad)}.plist"


def plist_bytes(tanim: dict) -> bytes:
    from ..gece import _service_path
    return plistlib.dumps({
        "Label": _etiket(tanim["ad"]), "ProgramArguments": [sys.executable, *_args(tanim)],
        "EnvironmentVariables": {"PATH": _service_path(*tanim["programlar"])},
        "WorkingDirectory": tanim["vault"], "ProcessType": "Background", **tanim["launchd"]})


# ---------------------------------------------------------------- zamanlayıcıya bağlama


def _kur(tanim: dict) -> tuple[str, list[str]]:
    """Zamanlayıcıyı kurar. Kurulamazsa kendi izini siler ve ZamanlaError; `yok` yalnız systemd bulunmayan Linux'tur."""
    from .. import gece, zamanlayici as z
    ad, plat = tanim["ad"], gece._PLATFORM
    if plat == "win32":
        veri, cfg = task_xml(tanim), gece.config_dir()
        gece.bakim.mkdir_private(cfg)
        fd, tmp = tempfile.mkstemp(prefix="bellek-zamanla-", suffix=".xml", dir=str(cfg))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(veri)
            ok = z._run([z.schtasks_exe(), "/Create", "/TN", _birim(ad), "/XML", tmp, "/F"]) == 0
        finally:
            Path(tmp).unlink(missing_ok=True)
        if ok:
            return "schtasks", []
        raise ZamanlaError(f"Görev Zamanlayıcısı'na kaydedilemedi: {_birim(ad)}")
    if plat == "darwin":
        p, domain, veri = plist_path(ad), f"gui/{z._uid()}", plist_bytes(tanim)
        if p.is_file() and p.read_bytes() == veri and _kurulu(ad):
            return "launchd", []  # yeniden yükleme, o an süren koşuyu öldürürdü
        z._run([z.LAUNCHCTL, "bootout", f"{domain}/{_etiket(ad)}"])
        gece._write_private(p, veri.decode("utf-8"))
        if z._run([z.LAUNCHCTL, "bootstrap", domain, str(p)]) == 0:
            return "launchd", []
        p.unlink(missing_ok=True)
        raise ZamanlaError(f"launchd LaunchAgent yüklenemedi: {_etiket(ad)}")
    ctl = gece.systemd_available()
    if not ctl:
        return "yok", ["systemd --user yok: iş kendiliğinden ÇALIŞMAZ; elle `bellek zamanla dene " + ad
                       + "` ya da başka bir zamanlayıcıdan `bellek zamanla calistir " + ad + "`"]
    d, birim = gece.systemd_user_dir(), _birim(ad)
    hata_bildir = (d / "hata-bildir@.service").is_file()
    try:
        gece._write_private(d / f"{birim}.service", service_text(tanim, hata_bildir=hata_bildir))
        gece._write_private(d / f"{birim}.timer", timer_text(tanim))
        if z._run([ctl, "--user", "daemon-reload"]) == 0:
            # Eski `Persistent` damgası kalırsa saati değişen iş, eski koşuya göre kaçmış sayılıp hemen koşardı.
            z._run([ctl, "--user", "stop", f"{birim}.timer"])
            z._run([ctl, "--user", "clean", "--what=state", f"{birim}.timer"])
            if z._run([ctl, "--user", "enable", "--now", f"{birim}.timer"]) == 0:
                return "systemd", []
    except BaseException:
        _kaldir(ad)
        raise
    _kaldir(ad)
    raise ZamanlaError(f"systemd --user zamanlayıcısı etkinleştirilemedi: {birim}.timer")


def _kurulu(ad: str) -> bool:
    """Zamanlayıcı işletim sisteminde gerçekten kayıtlı mı?"""
    from .. import gece, zamanlayici as z
    if gece._PLATFORM == "win32":
        return z._run([z.schtasks_exe(), "/Query", "/TN", _birim(ad)]) == 0
    if gece._PLATFORM == "darwin":
        return z._run([z.LAUNCHCTL, "print", f"gui/{z._uid()}/{_etiket(ad)}"]) == 0
    ctl = gece.systemd_available()
    return bool(ctl) and z._run([ctl, "--user", "is-enabled", "--quiet", f"{_birim(ad)}.timer"]) == 0


def _kaldir(ad: str) -> list[str]:
    from .. import gece, zamanlayici as z
    plat = gece._PLATFORM
    removed: list[str] = []
    if plat == "win32":
        if not _kurulu(ad):
            return removed
        if z._run([z.schtasks_exe(), "/Delete", "/TN", _birim(ad), "/F"]) != 0:
            raise ZamanlaError(f"Görev Zamanlayıcısı'ndan silinemedi: {_birim(ad)}")
        return [f"schtasks:{_birim(ad)}"]
    if plat == "darwin":
        z._run([z.LAUNCHCTL, "bootout", f"gui/{z._uid()}/{_etiket(ad)}"])
        p = plist_path(ad)
        if p.exists():
            p.unlink()
            removed.append(str(p))
        return removed
    d = gece.systemd_user_dir()
    units = [d / f"{_birim(ad)}.timer", d / f"{_birim(ad)}.service"]
    ctl = shutil.which("systemctl") if plat.startswith("linux") else None
    if ctl and any(u.exists() for u in units):
        z._run([ctl, "--user", "disable", "--now", units[0].name])
        z._run([ctl, "--user", "clean", "--what=state", units[0].name])
    for u in units:
        if u.exists():
            u.unlink()
            removed.append(str(u))
    if ctl and removed:
        z._run([ctl, "--user", "daemon-reload"])
    return removed


def _saglam(isler: dict) -> dict[str, dict]:
    """Okunabilen işler, 2. sürüm biçiminde. Bozuk kayıt ötekileri durdurmaz; `liste` onu arıza olarak gösterir."""
    out = {}
    for ad, i in isler.items():
        try:
            out[ad] = normalle(i)
        except ZamanlaError:
            continue
    return out


def _nobet_esitle(isler: dict) -> list[str]:
    """Ortak nöbeti iş listesine uydurur: iş varsa kurar/yeniler, yoksa kaldırır."""
    if not isler:
        return _kaldir(NOBET)
    saglam = _saglam(isler)
    if saglam:
        _kur(_nobet_tanimi(saglam))
    return []


# ---------------------------------------------------------------- işlemler


def kur(ad: str, is_: dict, now: str) -> dict:
    """İşi kaydeder, onay izini yazar, zamanlayıcısını ve ortak nöbeti kurar. ONAY ÇAĞIRANINDIR. Herhangi biri
    kurulamazsa önceki duruma dönülür (yeni iş silinir, eski tanım yeniden kurulur) ve ZamanlaError."""
    with _kilit():
        isler = _oku()
        eski = isler.get(ad)
        yeni = {k: v for k, v in is_.items() if k != "durakladi"}
        kasa = Path(yeni["vault"])
        eski_iz = _izinler(kasa).get(ad)
        try:
            izin_yaz(kasa, ad, yeni)
        except (ZamanlaError, OSError) as e:
            sonuc = "iş kurulmadı" if eski is None else "önceki tanım geçerli"
            raise ZamanlaError(f"{e}; {sonuc}") from e
        # `baslangic`: bundan önceki planlı anlar kaçmış sayılmaz (koşu motoru için).
        yeni.update(baslangic=now, zamanlayici="kuruluyor")
        isler[ad] = yeni
        _kaydet(isler)
        try:
            yeni["zamanlayici"], uyarilar = _kur(_tanim(ad, yeni))
            _nobet_esitle(isler)
            _kaydet(isler)
        except BaseException as e:  # noqa: BLE001 — geri alınır ve yeniden yükselir
            sorun = _geri_al(isler, ad, eski, kasa, eski_iz)
            if isinstance(e, (ZamanlaError, OSError)):
                sonuc = "iş kurulmadı" if eski is None else "değişiklik geri alındı, önceki tanım geçerli"
                raise ZamanlaError("; ".join(x for x in (str(e), sonuc, sorun) if x)) from e
            raise
        if eski and eski.get("vault") and str(eski["vault"]) != str(kasa):
            try:
                izin_yaz(Path(eski["vault"]), ad, None)
            except (ZamanlaError, OSError):
                pass
    uyarilar += [f"{p} bu cihazda bulunamadı; kurulana dek onu kullanan koşu başarısız olur"
                 for p in _programlar(yeni) if not shutil.which(p)]
    return {"ad": ad, **yeni, "uyarilar": uyarilar}


def _geri_al(isler: dict, ad: str, eski: dict | None, kasa: Path | None = None, eski_iz: str | None = None) -> str:
    """Başarısız kurulumdan sonra önceki durum. Kayıt her durumda gerçeği söyler; geri alınamayan kısım döner."""
    sorun = []
    if eski is None:
        isler.pop(ad, None)
    else:
        isler[ad] = eski
    _kaydet(isler)
    if kasa is not None:
        try:
            _izin_kaydet(kasa, ad, eski_iz)
        except (ZamanlaError, OSError) as e:
            sorun.append(f"onay kaydı geri alınamadı ({e})")
    try:
        _kaldir(ad)
        if eski is not None and not eski.get("durakladi"):
            _kur(_tanim(ad, normalle(eski)))
    except (ZamanlaError, OSError) as e:
        if eski is None:
            sorun.append(f"zamanlayıcı kalıntısı silinemedi ({e})")
        else:
            sorun.append(f"ama zamanlayıcısı kurulamadı, iş kendiliğinden ÇALIŞMAZ ({e})")
            isler[ad] = {**eski, "zamanlayici": "yok"}
            _kaydet(isler)
    try:
        _nobet_esitle(isler)
    except (ZamanlaError, OSError) as e:
        sorun.append(f"ortak nöbet güncellenemedi ({e})")
    return "; ".join(sorun)


def ekle(vault: Path, ad: str, istem: str, *, now: str, **secenek) -> dict:
    return kur(ad, hazirla(vault, ad, istem, simdi=an(now), **secenek), now)


def sil(ad: str) -> dict:
    _ad_dogrula(ad)
    uyarilar = []
    with _kilit():
        isler = _oku()
        if ad == NOBET and ad not in isler:
            raise ZamanlaError("ortak nöbet son iş silinince kendiliğinden kalkar")
        kaldirilan = _kaldir(ad)  # önce zamanlayıcı: kalkmazsa kayıt durur, iş sahipsiz tetiklenmez
        eski = isler.pop(ad, None)
        vardi = eski is not None
        if vardi:
            _kaydet(isler)
            try:
                izin_yaz(eski["vault"], ad, None)
            except (ZamanlaError, OSError, KeyError, TypeError) as e:
                uyarilar.append(f"işin onay kaydı silinemedi: {type(e).__name__}")
        try:
            kaldirilan += _nobet_esitle(isler)
        except (ZamanlaError, OSError) as e:
            uyarilar.append(f"ortak nöbet güncellenemedi: {e}")
    if vardi:
        _kosu().sil_durum(ad)
    return {"ad": ad, "silindi": vardi, "kaldirilan": kaldirilan, "uyarilar": uyarilar}


def duraklat(ad: str) -> dict:
    """Zamanlayıcıyı kaldırır, tanımı ve koşu durumunu tutar."""
    with _kilit():
        isler = _oku()
        if ad not in isler:
            raise ZamanlaError(f"iş yok: {ad} (`bellek zamanla liste`)")
        _kaldir(ad)
        isler[ad] = {**isler[ad], "durakladi": True}
        _kaydet(isler)
    return {"ad": ad, "durakladi": True}


def surdur(ad: str, is_: dict, now: str) -> dict:
    """Duraklatılan işi (ya da zamanlayıcısı bozulan / eski biçimde kurulu işi) yeniden kurar. `is_`: onaylanan kayıt."""
    if takvim_.sonraki(is_["takvim"], an(now)) is None:
        raise ZamanlaError(f"zaman geçmiş: {takvim_.metin(is_['takvim'])}")
    return kur(ad, is_, now)


def an(now: str) -> datetime:
    """`utcnow` metni → yerel saat (saat farkı taşır)."""
    return datetime.fromisoformat(now.replace("Z", "+00:00")).astimezone()


def _atla(ad: str, neden: str) -> dict:
    return {"ad": ad, "ok": True, "durum": "atlandi", "ozet": neden, "kullanilan": None, "deneme": 0}


def calistir(vault: Path, ad: str, now: str, *, tetik: str = "zamanlayici") -> dict:
    """İşi şimdi çalıştırır (`zamanla_kosu.kos`)."""
    is_ = is_oku(ad)
    if tetik == "zamanlayici":
        if is_.get("durakladi"):
            return _atla(ad, "iş duraklatılmış")
        t = is_["takvim"]
        if t["tur"] == "tek":  # launchd yıl bilmez, aynı gün her yıl tetikler
            fark = an(now).timestamp() - datetime.fromisoformat(t["zaman"]).timestamp()
            if fark < -60 or fark > 300 * 86400:
                return _atla(ad, "tek seferlik işin zamanı değil")
    return _kosu().kos(Path(is_["vault"] or vault), ad, is_, now, tetik=tetik)


def cikis(r: dict, *, zamanlayici: bool) -> int:
    """Koşunun çıkış kodu. Başarısız iş zamanlayıcıdan 75 döner: motor arızayı kaydetti ve bir kez bildirdi, systemd'nin
    OnFailure alarmı her koşuda yinelenirdi. Motor bildiremediyse ya da kendisi çökerse 1 kalır: ikinci kanal alarm verir."""
    if zamanlayici and r["durum"] == "basarisiz" and not r.get("bildirim_bekleyen"):
        return GECICI_CIKIS
    return CIKIS.get(r["durum"], 1)


def yokla(now: str) -> list[dict]:
    """Ortak nöbet: duraklatılmamış işleri kasalarına göre motora yoklatır. Bir kasanın hatası ötekileri durdurmaz."""
    gruplar: dict[str, dict] = {}
    for ad, i in _saglam(_oku()).items():
        if not i.get("durakladi") and i.get("zamanlayici") != "kuruluyor":
            gruplar.setdefault(i["vault"], {})[ad] = i
    out, hata = [], None
    for kasa, isler in sorted(gruplar.items()):
        try:
            if not Path(kasa).is_dir():
                raise ZamanlaError(f"kasa bulunamadı: {kasa}")
            out += _kosu().yokla(Path(kasa), isler, an(now))
        except Exception as e:  # noqa: BLE001 — öteki kasalar da yoklansın; hata sonunda yükselir
            hata = hata or e
    if hata is not None:
        raise hata
    return out


def nobet_cikisi(hata: str | None, now: str) -> int:
    """Nöbetin çıkış kodu. Süren arıza her 15 dakikada systemd alarmı üretmesin: aynı hata günde bir kez 1, sonra 75."""
    from .. import gece
    p = gece._xdg("XDG_STATE_HOME", ".local/state") / "bellek" / "zamanla-nobet.json"
    if hata is None:
        p.unlink(missing_ok=True)
        return 0
    iz = {"gun": now[:10], "hata": hata}
    try:
        if json.loads(p.read_text(encoding="utf-8")) == iz:
            return GECICI_CIKIS
    except (OSError, ValueError):
        pass
    try:
        gece._write_private(p, json.dumps(iz, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return 1


def _kosu_arizalari(d: dict) -> list[str]:
    """`zamanla_kosu.durum` içinden insanın bilmesi gerekenler."""
    out = []
    if d.get("ariza"):
        out.append(f"{d['ariza'].get('ozet')} ({d['ariza'].get('kez')} kez)")
    if d.get("insan_bakisi"):
        out.append(f"elle bakın, iş yarıda kalmış olabilir: {d['insan_bakisi'].get('neden')}")
    if d.get("yarim"):
        out.append("son koşu yarıda kesildi")
    if d.get("kayit_hatasi"):
        out.append("bulgu hafızaya yazılamadı")
    if d.get("bildirimler"):
        out.append(f"gönderilemeyen bildirim: {len(d['bildirimler'])}")
    if d.get("bozuk"):
        out.append("koşu durumu dosyası bozuk")
    return out


def liste(now: str) -> dict[str, dict]:
    """Her iş: kayıt + `sonraki` (yerel, ISO), `son` (motorun durumu), `arizalar`."""
    simdi, out = an(now), {}
    isler = _oku()
    nobet = bool(isler) and _kurulu(NOBET)
    for ad, ham in sorted(isler.items()):
        try:
            i = normalle(ham)
        except ZamanlaError as e:
            out[ad] = {"kayit": ham, "sonraki": None, "son": {}, "arizalar": [f"kayıt okunamıyor: {e}"]}
            continue
        arizalar = []
        sonraki = None if i.get("durakladi") else takvim_.sonraki(i["takvim"], simdi)
        if sonraki is not None:
            care = f"(`bellek zamanla surdur {ad}`)"
            if not _kurulu(ad):
                arizalar.append(f"zamanlayıcı kurulu değil, iş kendiliğinden çalışmaz {care}")
            elif "surum" not in ham:
                arizalar.append(f"eski biçimde kurulu; yenileyin {care}")
            elif not nobet:
                arizalar.append(f"ortak nöbet kurulu değil, kaçan koşu telafi edilmez {care}")
        if not Path(i["vault"]).is_dir():
            arizalar.append(f"kasa bulunamadı: {i['vault']}")
        elif onay_gerekir(i) and not izin_var(Path(i["vault"]), ad, i):
            arizalar.append(f"onay kaydı yok ya da tanım değişmiş, çalışmaz (`bellek zamanla surdur {ad}`)")
        try:
            son = _kosu().durum(ad) or {}
            arizalar += _kosu_arizalari(son)
        except (OSError, ValueError) as e:
            son = {}
            arizalar.append(f"koşu durumu okunamadı: {type(e).__name__}")
        out[ad] = {**i, "sonraki": sonraki.isoformat(timespec="minutes") if sonraki else None, "son": son,
                   "arizalar": arizalar}
    return out
