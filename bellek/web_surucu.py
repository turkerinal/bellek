"""Web görevlerinin tarayıcı sürücüsü: ek paketten gelir, motor onu yalnız ONAYLANMIŞ KOPYASINDAN yükler (S-195).

Motorda tarayıcı kodu ve paket adı yoktur (S-116). `extra kur` ile kurulmuş bir pakette `bellek-surucu.json` varsa o paket
sürücü sunar:

    {"tur": "web", "arayuz": 1, "dizin": "surucu", "modul": "tarayici", "dosyalar": ["tarayici_vekil.py", "tarayici.py"]}

`dosyalar` yükleme sırasıdır: bir dosya yalnız kendinden öncekileri içe aktarabilir.

Paket projeler klasöründedir: ajan onu değiştirebilir, `extra otomatik` (S-148) kendiliğinden yeniler. Sürücü ise düğme
sınıfını, site sınırını ve oturum çerezlerini tutar. Bu yüzden:
- `ac` dosyaları kullanıcının PIN düzeyindeki onayıyla kapının koruduğu `.bellek/surucu/web/` altına kopyalar ve özetini
  yazar. Pakette sonradan ne değişirse değişsin çalışan sürücü değişmez; yeni sürüm yeni onay ister.
- `yukle` her süreçte dosyaları okuyup özeti karşılaştırır ve o baytları çalıştırır (derlenmiş kopya okunmaz); tutmazsa, fazladan dosya varsa ya da arayüz uymuyorsa yüklemez.
Onayda gösterilen özet, kopyalanan baytların özetidir (dosyalar bir kez okunur).

Sürücü yokken motorun geri kalanı eksiksiz çalışır; yalnız web görevleri "sürücü etkin değil" der.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import os
import re
import sys
import types
from pathlib import Path

from . import _io, extra

TUR, ARAYUZ, TANIM = "web", 1, "bellek-surucu.json"
DIZIN_REL = ".bellek/surucu/web"
KAYIT_REL = ".bellek/surucu/web.json"
PAKET = "bellek_web_surucu"
_DOSYA_RE = re.compile(r"[a-z][a-z0-9_]{0,40}\.py")
AZAMI_BAYT = 2_000_000

# Motorun sürücüden beklediği arayüz. Yüklerken denetlenir: imza ayrışırsa hata görev ortasında değil başta çıkar.
ISLEVLER = {
    "hazir": (), "site_dogrula": ("ad",), "finans_sitesi": ("host",), "oturum_liste": (), "oturum_sil": ("ad",),
    "oturum_ac": ("ad", "siteler", "finans", "sure_siniri")}
SINIF = {
    "__init__": ("siteler", "sayfa_siniri", "sure_siniri", "yetki", "oturum", "gorunur", "finans"),
    "ac": ("url",), "oku": (), "tikla": ("ref",), "ara": ("ref", "metin"), "kaydir": ("yon",), "ekran": (),
    "siniflandir": ("ref", "metin"), "islem": ("ref", "metin", "onay"), "onay_istegi": ("ref", "metin"), "onay_beklemesi": ()}
HATALAR = ("TarayiciHatasi", "EylemYasak", "OgeDegisti", "SinirAsildi", "OturumHatasi", "OturumMesgul", "OturumSuresiDoldu")

YOK = ("tarayıcı sürücüsü etkin değil. Sürücü ayrı bir ek pakettir: `./bellek extra ara tarayici` ile bulun, kurduktan sonra "
       "`./bellek web surucu ac` ile etkinleştirin")


class SurucuYok(RuntimeError):
    """Etkin sürücü yok ya da güvenle yüklenemiyor (neden kullanıcıya gösterilir)."""


def ozet(dosyalar: dict[str, bytes]) -> str:
    h = hashlib.sha256()
    for ad in sorted(dosyalar):
        h.update(f"{ad}\0{len(dosyalar[ad])}\0".encode() + dosyalar[ad])
    return h.hexdigest()


def _tanim(hedef: Path) -> dict | None:
    """Paketin sürücü tanımı; sürücü sunmayan pakette None. Bozuk tanım hatadır."""
    try:
        d = json.loads((hedef / TANIM).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise SurucuYok(f"{hedef / TANIM} okunamadı: {type(e).__name__}") from None
    if not isinstance(d, dict) or d.get("tur") != TUR:
        return None
    dosyalar = d.get("dosyalar")
    if (not isinstance(dosyalar, list) or not dosyalar or not all(isinstance(x, str) and _DOSYA_RE.fullmatch(x) for x in dosyalar)
            or f"{d.get('modul')}.py" not in dosyalar or not re.fullmatch(r"[a-z][a-z0-9_-]{0,40}", str(d.get("dizin")))):
        raise SurucuYok(f"{hedef / TANIM} geçersiz")
    if d.get("arayuz") != ARAYUZ:
        raise SurucuYok(f"paketin arayüz sürümü {d.get('arayuz')!r}, bu motor {ARAYUZ} bekliyor; motoru ya da paketi güncelleyin")
    return d


def _paket_oku(ad: str, kayit: dict) -> dict | None:
    hedef = Path(kayit["hedef"])
    d = _tanim(hedef)
    if d is None:
        return None
    veri = {}
    for x in dict.fromkeys(d["dosyalar"]):
        p = hedef / d["dizin"] / x
        try:
            if p.is_symlink() or p.stat().st_size > AZAMI_BAYT:
                raise SurucuYok(f"{p} beklenen türde ya da boyutta değil")
            veri[x] = p.read_bytes()
        except OSError as e:
            raise SurucuYok(f"{p} okunamadı: {type(e).__name__}") from None
    return {"ad": ad, "surum": kayit.get("surum"), "kaynak": kayit.get("kaynak"), "hedef": str(hedef), "modul": d["modul"],
            "dosyalar": veri, "ozet": ozet(veri)}


def katalog_farki(root: Path, a: dict) -> str:
    """Paket klasörü ve kurulum kaydı korunmaz, ajan ikisini de değiştirebilir: onay metni dosyaları indirilen katalog
    kopyasıyla karşılaştırıp söyler. O kopya da bu bilgisayardadır; sonuç kanıt değil, uyarıdır."""
    p = extra.bul((extra.katalog(root) or {}).get("paketler", []), a["ad"])
    try:
        b = _paket_oku(a["ad"], {"hedef": str(extra._depo(root) / p["yol"])}) if p and p.get("surum") == a["surum"] else None
    except (SurucuYok, KeyError, TypeError):
        b = None
    if b is None:
        return "karşılaştırılamadı (bu sürümün katalog kopyası bu bilgisayarda yok)"
    if (a["ozet"], a["modul"]) == (b["ozet"], b["modul"]):
        return "indirilen katalog kopyasıyla aynı"
    return "UYARI: dosyalar indirilen katalog kopyasından FARKLI; kurulduktan sonra değiştirilmiş"


def _bagsiz(root: Path) -> None:
    """Kapı yolları korur; sembolik bağ sürücüyü korunmayan bir klasöre taşırdı."""
    for p in (Path(root) / DIZIN_REL, (Path(root) / DIZIN_REL).parent):
        if p.is_symlink():
            raise SurucuYok(f"{p} sembolik bağ; bağı kaldırıp `./bellek web surucu ac` ile yeniden etkinleştirin")


def aday(root: Path) -> dict:
    """Kurulu paketlerden sürücü sunan tek paket."""
    adaylar = [a for ad, k in sorted(extra.kurulu_kayitlar(root).items()) if (a := _paket_oku(ad, k))]
    if not adaylar:
        raise SurucuYok("tarayıcı sürücüsü sunan kurulu paket yok; `./bellek extra ara tarayici` ile bulun")
    if len(adaylar) > 1:
        raise SurucuYok("birden çok paket tarayıcı sürücüsü sunuyor: " + ", ".join(a["ad"] for a in adaylar) + "; birini kaldırın")
    return adaylar[0]


def kayit(root: Path) -> dict | None:
    try:
        d = json.loads((Path(root) / KAYIT_REL).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        raise SurucuYok("sürücü kaydı okunamadı; `./bellek web surucu ac` ile yeniden etkinleştirin") from None
    if not isinstance(d, dict) or not isinstance(d.get("ozet"), str) or not isinstance(d.get("modul"), str) \
            or not isinstance(d.get("sira"), list):
        raise SurucuYok("sürücü kaydı bozuk; `./bellek web surucu ac` ile yeniden etkinleştirin")
    return d


def _dizin_oku(d: Path, k: dict) -> dict[str, bytes]:
    try:
        icerik = list(d.iterdir())
        if any(p.is_symlink() or not p.is_file() for p in icerik):
            raise SurucuYok("etkin sürücüde beklenmeyen dosya var; `./bellek web surucu ac` ile yeniden onaylayın")
        veri = {p.name: p.read_bytes() for p in icerik}
    except OSError as e:
        raise SurucuYok(f"etkin sürücü okunamadı: {type(e).__name__}; `./bellek web surucu ac` ile yeniden etkinleştirin") from None
    if ozet(veri) != k["ozet"]:
        raise SurucuYok("etkin sürücünün dosyaları onayladığınız hâlinden farklı; çalıştırılmadı. `./bellek web surucu ac` ile "
                        "yeniden onaylayın")
    return veri


def _calistir_moduller(kok: Path, ad: str, k: dict, veri: dict[str, bytes]):
    paket = types.ModuleType(ad)
    paket.__path__ = []  # alt modüller diskten aranmaz: yalnız aşağıda, özeti doğrulanmış baytlardan kurulur
    sys.modules[ad] = paket
    try:
        for x in k["sira"]:
            alt = types.ModuleType(f"{ad}.{x[:-3]}")
            alt.__file__, alt.__package__ = str(kok / x), ad
            alt.__kaynak__ = veri[x]  # ayrı süreç açan sürücü diski yeniden okumaz, bu baytları verir
            sys.modules[alt.__name__] = alt
            exec(compile(veri[x], alt.__file__, "exec", dont_inherit=True), alt.__dict__)  # noqa: S102 — onaylı, özeti tutan kod
            setattr(paket, x[:-3], alt)
        m = sys.modules[f"{ad}.{k['modul']}"]
        _denetle(m)
        return m
    except Exception as e:  # noqa: BLE001 — sürücü yabancı koddur; ne verirse versin web görevi açık nedenle kapalı kalır
        for x in [x for x in sys.modules if x == ad or x.startswith(ad + ".")]:
            del sys.modules[x]
        if isinstance(e, SurucuYok):
            raise
        raise SurucuYok(f"sürücü yüklenemedi: {type(e).__name__}: {str(e)[:200]}") from e


def etkinlestir(root: Path, a: dict, now: str) -> dict:
    """`aday` çıktısını korunan yere yazar. ONAY ÇAĞIRANINDIR. Yeni sürücü yüklenip doğrulanmadan eski sürücü
    bırakılmaz; hata olursa eski dosyalar ve kayıt aynen kalır."""
    root = Path(root)
    hedef, yeni, eski = root / DIZIN_REL, root / (DIZIN_REL + ".yeni"), root / (DIZIN_REL + ".eski")
    kayit_yolu = root / KAYIT_REL
    _bagsiz(root)
    for p in (yeni, eski, kayit_yolu):
        if p.is_symlink():
            raise SurucuYok(f"{p} sembolik bağ; bağı kaldırıp `./bellek web surucu ac` ile yeniden etkinleştirin")
    k = {"ad": a["ad"], "surum": a["surum"], "kaynak": a["kaynak"], "modul": a["modul"], "sira": list(a["dosyalar"]),
         "ozet": a["ozet"], "onaylandi": now}
    _io.rmtree(yeni, ignore_errors=True)
    yeni.mkdir(parents=True)
    try:
        for ad, veri in a["dosyalar"].items():
            (yeni / ad).write_bytes(veri)
        veri = _dizin_oku(yeni, k)
        sinama = f"{PAKET}_sinama_{k['ozet'][:16]}"
        try:
            _calistir_moduller(yeni.resolve(), sinama, k, veri)
        finally:
            for x in [x for x in sys.modules if x == sinama or x.startswith(sinama + ".")]:
                del sys.modules[x]
    except BaseException:
        _io.rmtree(yeni, ignore_errors=True)
        raise
    _io.rmtree(eski, ignore_errors=True)
    eski_kayit = kayit_yolu.read_bytes() if kayit_yolu.is_file() else None
    eski_tasindi = False
    try:
        if hedef.exists():
            hedef.rename(eski)
            eski_tasindi = True
        yeni.rename(hedef)
        extra._yaz(kayit_yolu, k)
        yukle(root)
    except BaseException:
        _io.rmtree(hedef, ignore_errors=True)
        _io.rmtree(yeni, ignore_errors=True)
        if eski_tasindi and eski.exists():
            eski.rename(hedef)
        if eski_kayit is not None:
            gecici = kayit_yolu.with_name(f".{kayit_yolu.name}.{os.getpid()}.geri.tmp")
            try:
                gecici.write_bytes(eski_kayit)
                os.replace(gecici, kayit_yolu)
            finally:
                gecici.unlink(missing_ok=True)
        else:
            kayit_yolu.unlink(missing_ok=True)
        raise
    _io.rmtree(eski, ignore_errors=True)
    return k


def kapat(root: Path) -> bool:
    """Etkin sürücüyü kaldırır. Oturumlar silinmez (`web oturum sil`)."""
    root = Path(root)
    p = root / KAYIT_REL
    vardi = p.exists() or (root / DIZIN_REL).exists()
    p.unlink(missing_ok=True)  # önce kayıt: yarıda kalırsa sürücü kapalı sayılır
    if (root / DIZIN_REL).exists():
        _io.rmtree(root / DIZIN_REL)
    return vardi


def _dogrulanmis(root: Path, k: dict) -> dict[str, bytes]:
    _bagsiz(root)
    return _dizin_oku(Path(root) / DIZIN_REL, k)


def _denetle(m) -> None:
    def adlar(f):
        return tuple(p for p in inspect.signature(f).parameters if p != "self")
    eksik = [f"{ad}()" for ad, beklenen in ISLEVLER.items() if not callable(getattr(m, ad, None)) or adlar(getattr(m, ad)) != beklenen]
    sinif = getattr(m, "Tarayici", None)
    eksik += [f"Tarayici.{ad}()" for ad, beklenen in SINIF.items()
              if not callable(getattr(sinif, ad, None)) or adlar(getattr(sinif, ad)) != beklenen]
    eksik += [ad for ad in HATALAR if not isinstance(getattr(m, ad, None), type)]
    if eksik:
        raise SurucuYok(f"sürücü bu motorla uyumlu değil ({', '.join(eksik[:5])}); motoru ya da paketi güncelleyin")


def yukle(root: Path):
    """Onaylanmış sürücü modülü. Yoksa ya da dosyaları onaydan sonra değiştiyse `SurucuYok`."""
    k = kayit(root)
    if k is None:
        raise SurucuYok(YOK)
    veri = _dogrulanmis(root, k)
    ad = f"{PAKET}_{k['ozet'][:16]}"  # her sürüm ayrı ad alır; süreç içinde eski sürüm yeninin yerine geçmez
    tam = f"{ad}.{k['modul']}"
    if tam in sys.modules:
        return sys.modules[tam]
    return _calistir_moduller(Path(root).resolve() / DIZIN_REL, ad, k, veri)


def durum(root: Path) -> dict:
    """{"etkin", "ad", "surum", "neden", "yeni"}. `yeni`: kurulu paket onaylanandan farklı (yeni onay bekliyor)."""
    out = {"etkin": False, "ad": None, "surum": None, "neden": None, "yeni": None}
    try:
        k = kayit(root)
        if k:
            out.update(ad=k.get("ad"), surum=k.get("surum"))
        yukle(root)
        out["etkin"] = True
    except SurucuYok as e:
        out["neden"], k = str(e), None
    try:
        a = aday(root)
        if k is None or a["ozet"] != k["ozet"]:
            out["yeni"] = {"ad": a["ad"], "surum": a["surum"]}
    except SurucuYok:
        pass
    return out


def guncelleme_notu(root: Path, ad: str) -> str | None:
    """`extra otomatik` etkin sürücünün paketini yenilediyse kullanıcıya gidecek satır; paket sürücü değilse None."""
    try:
        k = kayit(root)
        if not k or k.get("ad") != ad or aday(root)["ozet"] == k["ozet"]:
            return None
    except SurucuYok as e:
        return f"tarayıcı sürücüsü: {e}"
    return "Çalışan tarayıcı sürücüsü değişmedi; yenisine geçmek onayınızı ister: ./bellek web surucu ac"
