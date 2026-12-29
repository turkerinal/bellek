"""İşin zorluğuna göre model seçimi (S-208): üç kademe, her birinde sıralı bir model listesi.

- `hafif`: özet, tarama, listeleme, biçim düzeltme.  `orta`: kod yazma, hata düzeltme, araştırma.
- `guclu`: mimari karar, inatçı hata, güvenlik incelemesi (düşük eforla: güçlü model az düşünsün, işi ucuz model yapsın).

Tablo cihaza özeldir (`~/.config/bellek/model.json`): araçlar, abonelikler ve kotalar cihazdan cihaza değişir. İlk
modelin kotası doluysa, girişi düşmüşse ya da kurulu değilse iş sıradakine geçer.

Tablo KENDİLİĞİNDEN DEĞİŞMEZ. `model_tara` dökümü günde bir yenilenir; ondan ve bu cihazın kota/iş geçmişinden
gerekçeli öneri çıkar (yeni sürüm, kalkan model, sık dolan kota, düşen işler, eksik yedek). Kullanıcı onaylar, reddeder ya da
kendisi seçer; her değişiklik `geri` ile geri alınır. Öneri hesabı model çağırmaz ve belirlenimlidir: aynı veriyle
aynı öneri ve aynı kimlik çıkar.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from .. import constants as C
from . import model_tara
from .model_tara import CLILER, EFORLAR, GIRIS, HATA, HAZIR, YOK

KADEMELER = {  # ad: (başlık, ne için, varsayılan efor)
    "hafif": ("Hafif", "özet, tarama, listeleme, biçim düzeltme", "medium"),
    "orta": ("Orta", "kod yazma, hata düzeltme, araştırma", "medium"),
    "guclu": ("Güçlü", "mimari karar, inatçı hata, güvenlik incelemesi", "low"),
}
TARA_ENV = "BELLEK_MODEL_TARA"
GECMIS = 20
_REF_RE = re.compile(r"(claude|codex|opencode|agy):([A-Za-z0-9][^\s,#]{0,199})(?:#(low|medium|high|xhigh|max))?")
_GUN = 86400


class SecimHatasi(ValueError):
    pass


# ---------------------------------------------------------------- kayıt


def ref_coz(ref: str) -> tuple[str, str, str | None]:
    """`cli:model[#efor]` → (cli, model, efor)."""
    m = _REF_RE.fullmatch(str(ref).strip())
    if not m:
        raise SecimHatasi(f"model biçimi `araç:model` ya da `araç:model#efor` olmalı: {ref}")
    return m[1], m[2], m[3]


def ref_yaz(cli: str, model: str, efor: str | None) -> str:
    return f"{cli}:{model}#{efor}" if efor else f"{cli}:{model}"


def ayar_yolu() -> Path:
    from ..gece import config_dir
    return config_dir() / "model.json"


def ayar() -> dict:
    """Kayıtlı tablo. Bozuk dosya hatadır: boş sayılsa sonraki değişiklik kullanıcının seçimlerini silerdi."""
    try:
        d = json.loads(ayar_yolu().read_text(encoding="utf-8"))
        k = d.get("kademeler") or {}
        for ad in KADEMELER:
            for r in k.get(ad) or []:
                ref_coz(r)
        return {"kademeler": {ad: list(k.get(ad) or []) for ad in KADEMELER if k.get(ad)},
                "gecmis": list(d.get("gecmis") or []), "red": dict(d.get("red") or {})}
    except FileNotFoundError:
        return {"kademeler": {}, "gecmis": [], "red": {}}
    except (OSError, ValueError, AttributeError, TypeError) as e:
        raise SecimHatasi(f"model tablosu okunamadı ({ayar_yolu()}): {type(e).__name__}; dosyayı düzeltin ya da "
                          "silin") from e


def kuruldu(a: dict | None = None) -> bool:
    return bool((a or ayar())["kademeler"])


def _kilit():
    from ..gece import bakim
    from ..locking import WaitLock
    bakim.mkdir_private(ayar_yolu().parent)
    return WaitLock(ayar_yolu().with_name("model.kilit"), timeout=10)


def _kaydet(a: dict) -> None:
    from ..gece import _write_private
    _write_private(ayar_yolu(), json.dumps(a, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def _degistir(yeni: dict, neden: str, now: str) -> None:
    """Kademeleri değiştirir; önceki hâl `geri` için saklanır. Kilit çağırandadır."""
    a = ayar()
    a["gecmis"] = [*a["gecmis"], {"ts": now, "neden": neden, "onceki": a["kademeler"]}][-GECMIS:]
    a["kademeler"] = {**a["kademeler"], **yeni}
    _kaydet(a)


# ---------------------------------------------------------------- döküm


def envanter() -> dict:
    d = model_tara.oku("envanter")
    a = d.get("araclar")
    if not isinstance(a, dict) or not all(isinstance(x, dict) for x in a.values()):
        return {}  # bozuksa yeniden taranır
    for cli, k in model_tara.kota_oku().items():  # son okunan kota (tarama ya da iş öncesi)
        if cli in a:
            a[cli].update({"bakis": k["bakis"], **({"kota": k["kota"], "kota_an": k["an"]} if "kota" in k else {})})
    return d


def _modeller(env: dict) -> list[dict]:
    return [m for a in (env.get("araclar") or {}).values() for m in a.get("modeller") or []]


def _bul(env: dict, cli: str, model: str) -> dict | None:
    return next((m for m in _modeller(env) if m["cli"] == cli and m["model"] == model), None)


def kademe_bul(m: dict) -> str | None:
    """Modelin kademesi, 1M token çıktı fiyatından. Fiyatı bilinmeyen modelin kademesi yoktur."""
    c = m.get("cikti")
    if not c:
        return None
    return "hafif" if c <= C.get("model_hafif_usd") else "orta" if c <= C.get("model_orta_usd") else "guclu"


def _efor(eforlar: list[str], istenen: str) -> str | None:
    """İstenen efor, yoksa ondan düşük en yakını, o da yoksa en düşüğü."""
    if not eforlar:
        return None
    sinir = EFORLAR.index(istenen)
    alt = [e for e in eforlar if EFORLAR.index(e) <= sinir]
    return alt[-1] if alt else eforlar[0]


def _uzaklik(m: dict, efor: str) -> int:
    """Eforu adına gömülü modelde (agy) istenen efora uzaklık."""
    return abs(EFORLAR.index(m["efor_sabit"]) - EFORLAR.index(efor)) if m.get("efor_sabit") else 0


def _ref(m: dict, efor: str | None) -> str:
    return ref_yaz(m["cli"], m["model"], _efor(m.get("eforlar") or [], efor) if efor else None)


def ad_metni(m: dict | None, ref: str) -> str:
    cli, model, efor = ref_coz(ref)
    ad = m["ad"] if m else model
    return f"{ad} ({cli}{', efor ' + efor if efor else ''})"


# ---------------------------------------------------------------- kota ve kullanım geçmişi


def _satirlar(root: Path | None) -> list[dict]:
    from .. import istatistik
    return istatistik.oku(root) if root else []


class Kota:
    """Havuzların son bilinen doluluğu ve son günlerdeki baskısı (istatistik günlüğü + son tarama). Ağa çıkmaz."""

    def __init__(self, env: dict, satirlar: list[dict], simdi: float):
        self.simdi = simdi
        self._son: dict[tuple, tuple] = {}
        self._gun: dict[tuple, set] = {}
        sinir = _iso(simdi - C.get("model_kota_gun") * _GUN)
        for r in satirlar:
            if r.get("t") == "kota" and r["ts"] >= sinir:
                self._ekle(r.get("p"), r.get("pen"), r.get("y"), r.get("s"), r["ts"])
            elif r.get("t") == "red" and r["ts"] >= sinir and (s := model_tara._an(r.get("s"))):
                self._ekle(r.get("p"), r.get("pen"), 1.0, s, r["ts"])  # sohbette yenen "sınıra ulaşıldı" reddi
        for a in (env.get("araclar") or {}).values():
            self.isle(a.get("kota") or [], _iso(a["kota_an"]) if a.get("kota_an") else str(env.get("zaman") or ""))

    def isle(self, kotalar: list[dict], ts: str) -> None:
        for k in kotalar:
            self._ekle(k["havuz"], k["pencere"], k["kullanim"], k["sifirlanma"], ts)

    def _ekle(self, havuz, pen, y, s, ts: str) -> None:
        if not isinstance(y, (int, float)) or not isinstance(pen, str):
            return
        k, ts = (havuz, pen), min(ts, _iso(self.simdi))  # saat geri alındıysa ileri tarihli kayıt yeni okumayı örtmesin
        if k not in self._son or ts >= self._son[k][2]:
            self._son[k] = (y, s, ts)
        if y >= C.get("model_kota_basinc"):
            self._gun.setdefault(k, set()).add(ts[:10])

    def _ilgili(self, m: dict):
        """`7g-opus` gibi modele özel pencere yalnız o modeli bağlar."""
        for k in {*self._son, *self._gun}:
            ozel = k[1].partition("-")[2]
            if k[0] == m["havuz"] and (not ozel or ozel in m["id"].lower()):
                yield k

    def _acik(self, m: dict):
        """Sıfırlanmamış pencereler (doluluk, sıfırlanma). Sıfırlanma anı bilinmiyorsa kayıt 5 saat geçerli sayılır."""
        for k in self._ilgili(m):
            y, s, ts = self._son.get(k, (None, None, ""))
            if y is not None and (s > self.simdi if isinstance(s, (int, float)) else ts >= _iso(self.simdi - 5 * 3600)):
                yield y, s

    def doluluk(self, m: dict) -> float | None:
        """Açık pencerelerin en dolusu (0-1)."""
        return max((y for y, _ in self._acik(m)), default=None)

    def acilis(self, m: dict) -> float | None:
        """Dolu pencerelerin hepsinin sıfırlandığı an; biri bile bilinmiyorsa None."""
        s = [s for y, s in self._acik(m) if y >= C.get("model_kota_dolu")]
        return max(s) if s and None not in s else None

    def dolu(self, m: dict) -> bool:
        return (self.doluluk(m) or 0) >= C.get("model_kota_dolu")

    def sik_gun(self, m: dict) -> int:
        return len(set().union(*(self._gun.get(k, set()) for k in self._ilgili(m))))

    def sik(self, m: dict) -> bool:
        return self.sik_gun(m) >= C.get("model_kota_sik")


def _iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(now: str) -> float:
    try:
        return datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return time.time()


def _kullanilan(satirlar: list[dict], simdi: float) -> set[tuple[str, str]]:
    """Son 30 günde bu kasada çalışmış (havuz, model) çiftleri: abonelikte kullanılan model API anahtarıyla da sayılmaz."""
    sinir = _iso(simdi - 30 * _GUN)
    return {(str(r.get("p")), str(r.get("m"))) for r in satirlar if r.get("t") == "adim" and r["ts"] >= sinir}


# ---------------------------------------------------------------- aday


def _onerilir(m: dict, kullanilan: set) -> bool:
    """OpenCode'da token başına ödenen sağlayıcı kendiliğinden önerilmez (habersiz fatura çıkmasın); abonelik kapsamındaki
    ya da kullanıcının zaten çalıştırdığı model önerilir. Öteki CLI'ler kullanıcının kendi hesabıdır."""
    return bool(m.get("cikti")) and not m.get("eski") and not m.get("kayip") and (
        m["cli"] != "opencode" or bool(m.get("abonelik")) or (m["havuz"], m["id"]) in kullanilan)


def _asilmis(m: dict, hepsi: list[dict]) -> bool:
    """Aynı havuzda aynı ailenin daha yeni ve daha pahalı olmayan modeli var mı? Çeşitler de elenir."""
    for d in hepsi:
        if d is m or d["havuz"] != m["havuz"] or d["cli"] != m["cli"] or not d.get("cikti") or d.get("eski") \
                or d.get("kayip"):
            continue
        if re.match(re.escape(d["id"]) + "-[a-z]", m["id"]) and m["cikti"] >= d["cikti"] and kademe_bul(d) == kademe_bul(m):
            return True  # `x-fast`, `x-healthcare`: aynı modelin daha ucuz olmayan çeşidi (`x-pro` üst kademedeyse ayrı modeldir)
        if (d["aile"] == m["aile"] and d["id"] != m["id"] and (d.get("tarih") or "") > (m.get("tarih") or "")
                and d["cikti"] <= m["cikti"]):
            return True
    return False


def adaylar(env: dict, kademe: str, kota: Kota, kullanilan: set, simdi: float) -> list[dict]:
    """Kademenin havuz başına en uygun modeli, önerilen sırayla. Hafifte en ucuz, güçlüde güçlülerin en ucuzu, ortada
    orta bandın en iyisi; eskimiş ve aşılmış model geriye düşer. Sık dolan havuz sona kalır."""
    hepsi = _modeller(env)
    taze = (datetime.fromtimestamp(simdi, timezone.utc) - timedelta(days=C.get("model_taze_gun"))).strftime("%Y-%m-%d")
    yon = -1 if kademe == "orta" else 1
    efor = KADEMELER[kademe][2]
    grup: dict[str, list[dict]] = {}
    for m in hepsi:
        durum = (env["araclar"].get(m["cli"]) or {}).get("durum")
        if (durum in (HAZIR, HATA) and kademe_bul(m) == kademe and _onerilir(m, kullanilan) and not _asilmis(m, hepsi)):
            grup.setdefault(m["havuz"], []).append(m)

    out = []
    for g in grup.values():
        en_yeni = sorted(g, key=lambda m: m.get("tarih") or "", reverse=True)
        out.append(min(en_yeni, key=lambda m: ((m.get("tarih") or "") < taze, (m["havuz"], m["id"]) not in kullanilan
                                               if m["cli"] == "opencode" else False, yon * m["cikti"],
                                               not m.get("takma", True), _uzaklik(m, efor))))
    return sorted(out, key=lambda m: (kota.sik(m), yon * m["cikti"], CLILER.index(m["cli"])))


# ---------------------------------------------------------------- öneri


def _duzelt(kademe: str, zincir: list[str], env: dict, kota: Kota, ideal: list[dict]) -> tuple[list[str], list[str]]:
    """Var olan zincire en az dokunuşla düzeltme: (yeni zincir, nedenler)."""
    efor = KADEMELER[kademe][2]
    yeni, nedenler = [], []
    hepsi = _modeller(env)
    for ref in zincir:
        cli, model, e = ref_coz(ref)
        arac, m = env["araclar"].get(cli) or {}, _bul(env, cli, model)
        if arac.get("durum") == YOK:
            nedenler.append(f"{cli} bu cihazda artık kurulu değil")
            continue
        if arac.get("durum") != HAZIR:  # giriş düşmüş ya da yanıt vermiyor: geçici olabilir, tabloya dokunulmaz
            yeni.append(ref)
            continue
        if not m:
            yerine = next((d for d in ideal if d["cli"] == cli), None)
            nedenler.append(f"{model} artık {cli} model listesinde yok")
            if yerine:
                yeni.append(_ref(yerine, e or efor))
            continue
        ustun = [d for d in hepsi if d["cli"] == cli and d["havuz"] == m["havuz"] and d["aile"] == m["aile"]
                 and not d.get("eski") and not d.get("kayip") and (d.get("tarih") or "") > (m.get("tarih") or "")
                 and d.get("cikti") and m.get("cikti") and d["cikti"] <= m["cikti"] and d.get("efor_sabit") == m.get("efor_sabit")]
        if ustun:
            d = max(ustun, key=lambda d: (d["tarih"], bool(d.get("takma"))))
            yeni.append(_ref(d, e))
            nedenler.append(f"{d['ad']} çıktı, {m['ad']} modelinden " +
                            ("ucuz" if d["cikti"] < m["cikti"] else "yeni ve aynı fiyatta"))
            continue
        yeni.append(ref)
    ilk: dict = {}
    for r in yeni:
        ilk.setdefault(ref_coz(r)[:2], r)
    yeni = list(ilk.values())  # aynı model iki eforla iki halka olmasın
    # Aracı bu taramada okunamayan halka da yedektir: geçici arıza yeni bir halka eklettirmez.
    havuzlar = {(_bul(env, *ref_coz(r)[:2]) or {}).get("havuz") or ref_coz(r)[0] for r in yeni}
    if len(yeni) < 2 or len(havuzlar) < 2:
        ek = next((d for d in ideal if d["havuz"] not in havuzlar), None)
        if ek:
            yeni = [*yeni[:C.get("model_zincir") - 1], _ref(ek, efor)]
            nedenler.append(f"{'model yoktu' if len(yeni) == 1 else 'yedek yok: kota dolarsa iş kalır'}, "
                            f"{ek['ad']} ({ek['cli']}) eklendi")
    if len(yeni) > 1:
        cli, model, _ = ref_coz(yeni[0])
        m = _bul(env, cli, model)
        rahat = [r for r in yeni[1:] if (d := _bul(env, *ref_coz(r)[:2])) and m and d["havuz"] != m["havuz"]
                 and not kota.sik(d)]
        if m and rahat and kota.sik(m):
            nedenler.append(f"{m['havuz']} kotası son {C.get('model_kota_gun')} günün {kota.sik_gun(m)} gününde %80'i aştı")
            yeni = [rahat[0], *(r for r in yeni if r != rahat[0])]
    return (yeni, nedenler) if nedenler else (zincir, [])


def _ilk_zincir(kademe: str, env: dict, kota: Kota, kullanilan: set, simdi: float, a: dict) -> list[str]:
    """Henüz seçilmemiş kademeye önerilen zincir; kullanıcı onu reddettiyse boş."""
    z = [_ref(m, KADEMELER[kademe][2]) for m in adaylar(env, kademe, kota, kullanilan, simdi)[:C.get("model_zincir")]]
    return [] if oneri_kimligi(kademe, z) in a["red"] else z


def oneri_kimligi(kademe: str, zincir: list[str]) -> str:
    return f"{kademe}-{hashlib.sha256('|'.join([kademe, *zincir]).encode()).hexdigest()[:6]}"


def oneriler(root: Path | None, now: str, *, a: dict | None = None, env: dict | None = None,
             satirlar: list[dict] | None = None) -> list[dict]:
    """Bekleyen öneriler (kademe başına en çok bir). Reddedilen öneri aynı zincirle yeniden çıkmaz."""
    a, env = a or ayar(), env if env is not None else envanter()
    if not env.get("araclar"):
        return []
    simdi = _epoch(now)
    satirlar = _satirlar(root) if satirlar is None else satirlar
    kota, kullanilan = Kota(env, satirlar, simdi), _kullanilan(satirlar, simdi)
    out = []
    for kademe, (baslik, ne, _) in KADEMELER.items():
        eski = a["kademeler"].get(kademe) or []
        if eski:
            yeni, nedenler = _duzelt(kademe, eski, env, kota, adaylar(env, kademe, kota, kullanilan, simdi))
        else:
            yeni, nedenler = _ilk_zincir(kademe, env, kota, kullanilan, simdi, a), [f"{ne} işleri için ilk seçim"]
        kimlik = oneri_kimligi(kademe, yeni)
        if not yeni or yeni == eski or kimlik in a["red"]:
            continue
        adlar = [ad_metni(_bul(env, *ref_coz(r)[:2]), r) for r in yeni]
        out.append({"id": kimlik, "kademe": kademe, "baslik": baslik, "nedenler": nedenler, "eski": eski, "yeni": yeni,
                    "yeni_adlar": adlar, "metin": f"{baslik} işler: {adlar[0]}"
                    + (f", yedek {', '.join(adlar[1:])}" if adlar[1:] else "") + f". Neden: {'; '.join(nedenler)}."})
    return out


# ---------------------------------------------------------------- değiştirme


def _cozumle(env: dict, kademe: str, metin: str) -> str:
    """Kullanıcının yazdığı ad → ref. Araç yazılmadan da olur (`haiku`, `gpt-6-luna#high`): tam ad önce, sonra kimlik ya
    da görünen ad aranır; birden çok hesapta varsa sorulur."""
    ad, _, efor = metin.strip().partition("#")
    if efor and efor not in EFORLAR:
        raise SecimHatasi(f"efor: {', '.join(EFORLAR)}")
    cli, iki, kalan = ad.partition(":")
    cli, ad = (cli, kalan) if iki and cli in CLILER else (None, ad)
    hepsi = [m for m in _modeller(env) if not cli or m["cli"] == cli]
    if cli and not hepsi:  # bu araç hiç taranmadı: kullanıcının yazdığı olduğu gibi alınır
        ref = ref_yaz(cli, ad, efor or None)
        ref_coz(ref)
        return ref
    k = ad.casefold()
    bulunan = ([m for m in hepsi if k == m["model"].casefold()] or
               [m for m in hepsi if k in (m["id"].casefold(), m["ad"].casefold(), m["model"].rpartition("/")[2].casefold())])
    if not bulunan:
        raise SecimHatasi(f"model bulunamadı: {ad} (`bellek model liste`; yeni geldiyse önce `bellek model tara`)")
    if len({(m["cli"], m["havuz"], m["id"]) for m in bulunan}) > 1:
        raise SecimHatasi(f"{ad} birden çok yerde var, birini yazın: "
                          + ", ".join(sorted(ref_yaz(m["cli"], m["model"], None) for m in bulunan)))
    istenen = efor or KADEMELER[kademe][2]
    m = min(bulunan, key=lambda m: _uzaklik(m, istenen))
    var = m.get("eforlar") or [x["efor_sabit"] for x in bulunan if x.get("efor_sabit")]
    if efor and efor not in var:
        raise SecimHatasi(f"{m['ad']} modelinde efor seçenekleri: {', '.join(var) or 'yok'}")
    return _ref(m, istenen)


def sec(kademe: str, metin: str, now: str) -> str:
    """Tek model: başa geçer, öncekiler yedek kalır. Virgüllü liste: zincirin tamamı odur."""
    if kademe not in KADEMELER:
        raise SecimHatasi(f"kademe: {', '.join(KADEMELER)}")
    env = envanter()
    parca = [p for p in metin.split(",") if p.strip()]
    if not parca:
        raise SecimHatasi("model yazın, ör. `bellek model sec hafif haiku`")
    if len(parca) > C.get("model_zincir"):
        raise SecimHatasi(f"bir kademede en çok {C.get('model_zincir')} model olur")
    refler = list(dict.fromkeys(_cozumle(env, kademe, p) for p in parca))
    with _kilit():
        eski = ayar()["kademeler"].get(kademe) or []
        # Aynı modelin başka eforlu eski satırı yedek sayılmaz.
        kalan = [r for r in eski if ref_coz(r)[:2] not in {ref_coz(y)[:2] for y in refler}] if len(parca) == 1 else []
        yeni = [*refler, *kalan][:C.get("model_zincir")]
        if yeni == eski:
            return f"{KADEMELER[kademe][0]}: zaten böyle, değişiklik yok"
        _degistir({kademe: yeni}, f"{kademe} seçildi", now)
    return f"{KADEMELER[kademe][0]}: {zincir_metni(yeni, env)}"


def zincir_metni(zincir: list[str], env: dict) -> str:
    adlar = [ad_metni(_bul(env, *ref_coz(r)[:2]), r) for r in zincir]
    return adlar[0] + (f" · yedek: {', '.join(adlar[1:])}" if adlar[1:] else "") if adlar else "model yok"


def _secilen(root: Path | None, kimlikler: list[str], now: str) -> list[dict]:
    """İstenen bekleyen öneriler (`hepsi` ya da kimlikler). Biri bile geçerli değilse hata: yarım uygulanmaz."""
    bekleyen = {o["id"]: o for o in oneriler(root, now)}
    if kimlikler == ["hepsi"]:
        if not bekleyen:
            raise SecimHatasi("bekleyen öneri yok")
        return list(bekleyen.values())
    yok = [k for k in kimlikler if k not in bekleyen]
    if yok:
        raise SecimHatasi(f"öneri yok ya da artık geçerli değil: {', '.join(yok)} (güncel liste: `bellek model`)")
    return [bekleyen[k] for k in dict.fromkeys(kimlikler)]


def onayla(root: Path | None, kimlikler: list[str], now: str) -> list[str]:
    with _kilit():
        secilen = _secilen(root, kimlikler, now)
        _degistir({o["kademe"]: o["yeni"] for o in secilen}, "öneri onaylandı", now)
    env = envanter()
    return [f"{o['baslik']}: {zincir_metni(o['yeni'], env)}" for o in secilen]


def reddet(root: Path | None, kimlikler: list[str], now: str) -> list[str]:
    with _kilit():
        secilen = _secilen(root, kimlikler, now)
        a = ayar()
        a["red"] = dict(sorted({**a["red"], **{o["id"]: now for o in secilen}}.items(), key=lambda x: str(x[1]))[-100:])
        _kaydet(a)
    return [f"{o['baslik']}: öneri reddedildi, tablo değişmedi" for o in secilen]


def geri(now: str) -> str:
    """Son değişikliği geri alır; art arda çağrılırsa bir öncekine gider."""
    with _kilit():
        a = ayar()
        if not a["gecmis"]:
            raise SecimHatasi("geri alınacak değişiklik yok")
        son = a["gecmis"].pop()
        onceki = son.get("onceki") if isinstance(son, dict) else None
        a["kademeler"] = {k: v for k, v in (onceki or {}).items() if k in KADEMELER}
        _kaydet(a)
    env = envanter()
    return "geri alındı: " + ("; ".join(f"{KADEMELER[k][0]} {zincir_metni(v, env)}" for k, v in a["kademeler"].items())
                              or "model tablosu boş")


# ---------------------------------------------------------------- çözüm (iş anında)


def _veri(root: Path | None, now: str) -> SimpleNamespace:
    from . import devir_is
    env, simdi, satirlar = envanter(), _epoch(now), _satirlar(root)
    return SimpleNamespace(root=root, now=now, simdi=simdi, a=ayar(), env=env, satirlar=satirlar, kota=Kota(env, satirlar, simdi),
                           kullanilan=_kullanilan(satirlar, simdi), engeller=devir_is.engeller())


def _arac(v: SimpleNamespace, cli: str) -> dict:
    return (v.env.get("araclar") or {}).get(cli) or {}


def _taze_sn() -> int:
    return C.get("model_kota_taze_dk") * 60


def _taze(v: SimpleNamespace, an) -> bool:
    return 0 <= v.simdi - (an or 0) < _taze_sn()


def _kota_tazele(v: SimpleNamespace, cliler: list[str]) -> None:
    """Bu araçların kotasını, son bakış eskidiyse aracın kendisinden okur. Günlük taramayı beklemeden değişen kotayı görür."""
    from .. import istatistik
    if os.environ.get(TARA_ENV, "").strip() == "0":
        return
    cliler = [c for c in dict.fromkeys(cliler) if (a := _arac(v, c)).get("durum") == HAZIR and shutil.which(c)
              and not _taze(v, a.get("bakis")) and not (c == "opencode" and str(a.get("surum")).startswith("1."))]
    if not cliler:
        return
    for cli, kotalar in model_tara.kota_bak(cliler, int(v.simdi)).items():
        a = _arac(v, cli)
        a["bakis"] = int(v.simdi)
        if kotalar:
            a.update(kota=kotalar, kota_an=int(v.simdi))
            v.kota.isle(kotalar, v.now)
        for k in kotalar if v.root and not istatistik.kapali() else []:
            if k["kullanim"] >= C.get("model_kota_basinc"):  # günlüğe yalnız "sık doluyor" ölçüsünü ilgilendiren okuma
                istatistik.kota_yaz(v.root, v.now, cli, k["havuz"], k["pencere"], k["kullanim"], k["sifirlanma"])


HEPSI_DOLU = "kullanılabilen bütün kotalar dolu"


def _saat(epoch: float) -> str:
    return f"{datetime.fromtimestamp(epoch).astimezone():%d.%m %H:%M}"


def durum_bak(ref: str, v: SimpleNamespace) -> tuple[str, str]:
    """Bir halkanın şu anki durumu: (hazir | yok | giris | kota | engel | bilinmiyor, not)."""
    from . import devir_is
    cli, model, _ = ref_coz(ref)
    if not shutil.which(cli):
        return "yok", f"{cli} kurulu değil"
    m, arac, engel = _bul(v.env, cli, model), _arac(v, cli), v.engeller.get(cli)
    if engel and engel.get("engel") == "giris":
        return "giris", f"{cli} girişi düşmüş"
    if arac.get("durum") == GIRIS:
        return "giris", f"{cli} girişi yok"
    if m and v.kota.dolu(m):
        acilis = v.kota.acilis(m)
        return "kota", f"{m['havuz']} kotası %{100 * (v.kota.doluluk(m) or 0):.0f} dolu" + (f", açılış {_saat(acilis)}" if acilis else "")
    if engel:
        takilan = next((x for x in _modeller(v.env) if x["cli"] == cli and engel.get("model") in (x["model"], x["id"])), None)
        # Takılmadan sonra okunan kota boşsa pencere açılmıştır; aynı aracın başka havuzu da engelli sayılmaz.
        acildi = (arac.get("kota_an") or 0) >= (devir_is._ts(engel.get("bitis")) or v.simdi) + _taze_sn()
        if not acildi and not (m and takilan and takilan["havuz"] != m["havuz"]):
            return "engel", f"{cli} son işte kotaya takıldı"
    if arac.get("durum") == HAZIR and not m:
        return "yok", f"{model} artık {cli} listesinde yok"
    return ("hazir", "") if m else ("bilinmiyor", "henüz taranmadı")


def coz(kademe: str, root: Path | None, now: str, *, haric: str | None = None, araclar=None,
        denenen=()) -> tuple[list[dict], list[str]]:
    """Kademenin şu an kullanılabilir modelleri, sırayla: ([{ref, cli, model, efor, ad}], atlananların notu).

    `haric`: çağıran CLI (kendine devir yok). `araclar`: yalnız bu CLI'ler. `denenen`: bu işte kotaya ya da girişe takılmış
    (cli, model) çiftleri; dolu sayılır, yinelenmez. Kota iş başlamadan okunur; dolu model yalnız o
    an atlanır, tablo değişmez, kota açılınca sıra kendiliğinden eski hâline döner. Kademenin bütün kotaları doluysa bir
    üst kademe geçici olarak kullanılır; alt kademeye hiç düşülmez (iş sessizce zayıf modele kalmasın). Hiçbirinde yer
    yoksa liste boştur ve son not `HEPSI_DOLU` ile başlar (ilk açılış saatiyle)."""
    if kademe not in KADEMELER:
        raise SecimHatasi(f"kademe: {', '.join(KADEMELER)}")
    return _coz(kademe, _veri(root, now), haric, araclar, True, denenen)


def _coz(kademe: str, v: SimpleNamespace, haric=None, araclar=None, tazele=False, denenen=()) -> tuple[list[dict], list[str]]:
    notlar, belirsiz, acilis = [], [], []
    sira = list(KADEMELER)
    for k in sira[sira.index(kademe):]:
        hazir, dolu = [], False
        zincir = v.a["kademeler"].get(k) or []
        if not zincir and v.env.get("araclar"):  # henüz seçilmedi: kademe yine çalışır, hiçbir şey kaydedilmez
            zincir = _ilk_zincir(k, v.env, v.kota, v.kullanilan, v.simdi, v.a)
            if zincir and k == kademe:
                notlar.append("model tablosu onaylanmadı, önerilen sıra kullanılıyor (`bellek model`)")
        for ref in zincir:
            cli, model, efor = ref_coz(ref)
            if cli == haric or (araclar and cli not in araclar):
                continue
            if (cli, model) in denenen:
                dolu = True
                continue
            m = _bul(v.env, cli, model)
            if tazele and not hazir and m and (cli != "opencode" or m["havuz"] == "opencode-go"):
                _kota_tazele(v, [cli])  # yalnız sıradakine bakılır: ilk uygun modelden sonrası beklenmez
            d, ne = durum_bak(ref, v)
            halka = {"ref": ref, "cli": cli, "model": model, "efor": efor, "ad": m["ad"] if m else model}
            if d in ("hazir", "bilinmiyor"):
                hazir.append(halka)
                continue
            if not hazir:  # seçilenden sonrakilerin kotası şimdi okunmadı; not yalnız seçimi açıklar
                notlar.append(f"{halka['ad']} atlandı: {ne}")
            if d in ("kota", "engel"):
                dolu = True
                an = v.kota.acilis(m) if d == "kota" else None
                if an and _taze(v, _arac(v, cli).get("kota_an")):
                    acilis.append((an, halka["ad"]))
                else:
                    belirsiz.append(halka)  # bilgi eski ya da eksik: başka yol kalmazsa yine denenir
        if hazir:
            if k != kademe:
                notlar.append(f"{KADEMELER[kademe][0]} kademesinin kotaları dolu, geçici olarak {KADEMELER[k][0].lower()} kademe kullanılıyor")
            return hazir, notlar
        if k == kademe and not dolu:
            break  # neden kota değil (kurulu değil, giriş yok): üst kademeye geçmek çözüm sayılmaz
    if acilis and not belirsiz:
        an, ad = min(acilis)
        notlar.append(f"{HEPSI_DOLU}; ilk açılacak {ad}, {_saat(an)}")
    return belirsiz, notlar


def cli_icin(kademe: str, cli: str, root: Path | None, now: str) -> tuple[str | None, str | None]:
    """Hedef CLI belli iken kademenin o CLI'deki modeli: (model, efor). Tabloda yoksa dökümdeki aday, o da yoksa ya da
    kullanıcı bu kademenin önerisini reddettiyse (None, None) = CLI'nin varsayılanı."""
    a = ayar()
    for ref in a["kademeler"].get(kademe) or []:
        c, model, efor = ref_coz(ref)
        if c == cli:
            return model, efor
    v = _veri(root, now)
    if not v.env.get("araclar"):
        return None, None
    veri = v.kota, v.kullanilan, v.simdi
    if not a["kademeler"].get(kademe) and not _ilk_zincir(kademe, v.env, *veri, a):
        return None, None
    m = next((m for m in adaylar(v.env, kademe, *veri) if m["cli"] == cli), None)
    return ref_coz(_ref(m, KADEMELER[kademe][2]))[1:] if m else (None, None)


# ---------------------------------------------------------------- ölçüm


def olcum(root: Path | None, now: str, *, gun: int = 30, satirlar: list[dict] | None = None, env: dict | None = None
          ) -> dict | None:
    """Son dönemin devredilen işleri: kaçı hangi kademede, kaçı kısa iş ve kısa işler hafif modelde koşsaydı fark ne olurdu.
    Bedel API liste fiyatıyla tahmindir (abonelikte para değil kota payı). Kayıt yoksa None."""
    env = envanter() if env is None else env
    satirlar = _satirlar(root) if satirlar is None else satirlar
    sinir = _iso(_epoch(now) - gun * _GUN)
    fiyat = {m["id"]: (m["girdi"], m["cikti"]) for m in _modeller(env) if m.get("cikti")}
    liste = model_tara.oku("fiyat").get("modeller") or {}

    def ucret(tok: list, f) -> float:
        g, onb, yaz_ = tok[0], tok[3], tok[4]
        return ((g + 0.1 * onb + 1.25 * yaz_) * f[0] + (tok[1] + tok[2]) * f[1]) / 1e6

    isler: dict[str, dict] = {}
    for r in satirlar:
        if r.get("t") != "adim" or r.get("k") != "devir" or r["ts"] < sinir:
            continue
        f = fiyat.get(r.get("m")) or (model_tara.fiyat_bul(liste, r.get("m") or "") or [None, None])[:2]
        i = isler.setdefault(str(r.get("o")), {"n": 0, "cikti": 0, "usd": 0.0, "tok": [0] * 5, "agir": 0.0, "bilinmez": False})
        tok = [int(x or 0) for x in r.get("tok") or [0] * 5]
        i["n"] += r.get("n", 0)
        i["cikti"] += tok[1] + tok[2]
        i["tok"] = [x + y for x, y in zip(i["tok"], tok)]
        if f and f[1]:
            i["usd"] += ucret(tok, f)
            i["agir"] = max(i["agir"], f[1])
        else:
            i["bilinmez"] = True
    if not isler:
        return None
    say = {k: 0 for k in KADEMELER}
    for i in isler.values():
        k = kademe_bul({"cikti": i["agir"]})
        if k:
            say[k] += 1
    ucuz = min((m for m in _modeller(env) if kademe_bul(m) == "hafif" and not m.get("eski") and m["cli"] != "opencode"),
               key=lambda m: m["cikti"], default=None)
    zincir = (ayar()["kademeler"].get("hafif") or [None])[0]
    hafif = (_bul(env, *ref_coz(zincir)[:2]) if zincir else None) or ucuz
    kisa = [i for i in isler.values() if i["agir"] > C.get("model_hafif_usd") and not i["bilinmez"]
            and i["n"] <= C.get("model_kisa_adim") and i["cikti"] <= C.get("model_kisa_cikti")]
    d = {"gun": gun, "is": len(isler), "kademe": say, "usd": round(sum(i["usd"] for i in isler.values()), 2),
         "kisa": len(kisa), "kisa_usd": round(sum(i["usd"] for i in kisa), 2), "kisa_hafif_usd": None}
    if hafif and hafif.get("cikti"):
        d["kisa_hafif_usd"] = round(sum(ucret(i["tok"], (hafif["girdi"], hafif["cikti"])) for i in kisa), 2)
    return d


def olcum_metni(d: dict) -> str:
    s = (f"son {d['gun']} günde {d['is']} devredilen iş: hafif {d['kademe']['hafif']}, orta {d['kademe']['orta']}, güçlü "
         f"{d['kademe']['guclu']}; toplam yaklaşık ${d['usd']:.2f} (API liste fiyatıyla)")
    if d["kisa"] and d["kisa_hafif_usd"] is not None:
        s += (f". {d['kisa']} tanesi kısa işti: ${d['kisa_usd']:.2f} yerine hafif modelde yaklaşık "
              f"${d['kisa_hafif_usd']:.2f} tutardı")
    return s


def _sohbet_notu(satirlar: list[dict], env: dict, kota: Kota, simdi: float) -> str | None:
    """Ana sohbetlerin çoğu güçlü modelde ve o havuz sık doluyorsa tek satırlık bilgi (uygulanmaz, yalnız söylenir)."""
    sinir, say = _iso(simdi - C.get("model_kota_gun") * _GUN), {}
    kimlik = {m["id"]: m for m in _modeller(env)}
    for r in satirlar:
        m = kimlik.get(r.get("m"))
        if r.get("t") == "adim" and r.get("k") == "oturum" and r.get("r") == "kok" and r["ts"] >= sinir and m:
            x = say.setdefault(m["havuz"], [0, 0, m])
            x[0] += r.get("n", 0)
            if kademe_bul(m) == "guclu":
                x[1] += r.get("n", 0)
                x[2] = m
    for havuz, (n, agir, m) in say.items():
        orta = next((d for d in _modeller(env) if d["cli"] == m["cli"] and d["havuz"] == havuz and kademe_bul(d) == "orta"
                     and d.get("takma", True) and not d.get("eski")), None)
        if n >= 20 and agir / n >= 0.6 and kademe_bul(m) == "guclu" and kota.sik(m) and orta:
            return (f"sohbetlerinizin %{100 * agir / n:.0f}'i {m['ad']} ile ve {havuz} kotası sık doluyor; gündelik işlerde "
                    f"{orta['ad']} seçmek kotayı uzatır (sohbette `/model`)")
    return None


# ---------------------------------------------------------------- görünüm


def durum(root: Path | None, now: str) -> dict:
    """`bellek model` ve Telegram için tek görünüm."""
    v = _veri(root, now)
    _kota_tazele(v, list(v.env.get("araclar") or {}))
    a, env, simdi, satirlar, kota = v.a, v.env, v.simdi, v.satirlar, v.kota
    kademeler = []
    for ad, (baslik, ne, _) in KADEMELER.items():
        zincir = []
        for ref in a["kademeler"].get(ad) or []:
            cli, model, efor = ref_coz(ref)
            d, not_ = durum_bak(ref, v)
            zincir.append({"ref": ref, "cli": cli, "model": model, "efor": efor, "durum": d, "not": not_,
                           "ad": (_bul(env, cli, model) or {}).get("ad") or model})
        kademeler.append({"ad": ad, "baslik": baslik, "aciklama": ne, "zincir": zincir,
                          "simdi": next(iter(_coz(ad, v)[0]), None)})  # kota yüzünden geçici olarak başka model olabilir
    araclar = [{"ad": c, "durum": x.get("durum"), "surum": x.get("surum"), "model_sayisi": len(x.get("modeller") or []),
                "kota": x.get("kota") or [], **({"hata": x["hata"]} if x.get("hata") else {})}
               for c, x in (env.get("araclar") or {}).items()]
    bilgi = [f"{x['ad']} girişi yok: aracı bir kez açıp giriş yapın" for x in araclar if x["durum"] == GIRIS]
    bilgi += [f"{x['ad']} taranamadı: {x['hata']}" for x in araclar if x.get("hata")]
    bilgi += [n for n in (env.get("fiyat_hatasi"), _sohbet_notu(satirlar, env, kota, simdi), _zamanli_notu()) if n]
    zaman = env.get("zaman")
    return {"surum": 1, "kuruldu": kuruldu(a), "kademeler": kademeler, "araclar": araclar,
            "tarama": {"zaman": zaman, "yas_saat": round((simdi - _epoch(zaman)) / 3600, 1) if zaman else None,
                       "acik": os.environ.get(TARA_ENV, "").strip() != "0"},
            "oneriler": oneriler(root, now, a=a, env=env, satirlar=satirlar), "geri_var": bool(a["gecmis"]),
            "bilgi": bilgi, "olcum": olcum(root, now, satirlar=satirlar, env=env)}


def _zamanli_notu() -> str | None:
    from . import zamanla
    adlar = [ad for ad, i in zamanla.yukle().items() if isinstance(i, dict) and not i.get("model") and not i.get("kademe")]
    if not adlar:
        return None
    return (f"{len(adlar)} zamanlanmış iş aracın varsayılan modelinde koşuyor ({', '.join(sorted(adlar)[:4])}); kademeye bağlamak "
            "için: `bellek zamanla kademe <ad> --kademe hafif`")


def liste(root: Path | None, now: str, kademe: str | None = None) -> list[dict]:
    """Seçilebilir modeller; önerilenler önce."""
    env, simdi, satirlar = envanter(), _epoch(now), _satirlar(root)
    kota, kullanilan = Kota(env, satirlar, simdi), _kullanilan(satirlar, simdi)
    onde = {m["model"] for k in KADEMELER for m in (adaylar(env, k, kota, kullanilan, simdi) if env.get("araclar") else [])}
    out = []
    for m in _modeller(env):
        k = kademe_bul(m)
        if kademe and k != kademe:
            continue
        out.append({"ref": _ref(m, KADEMELER[k or "orta"][2]), "ad": m["ad"], "cli": m["cli"], "havuz": m["havuz"], "kademe": k,
                    "girdi": m["girdi"], "cikti": m["cikti"], "eforlar": m["eforlar"], "onerilir": m["model"] in onde})
    sira = [*KADEMELER, None]
    return sorted(out, key=lambda x: (not x["onerilir"], sira.index(x["kademe"]), CLILER.index(x["cli"]), x["cikti"] or 0, x["ad"]))


# ---------------------------------------------------------------- dönemli tarama ve haber


def tara(root: Path | None, now: str, **kw) -> dict:
    """Dökümü yeniler, kotaları istatistik günlüğüne ekler, bekleyen önerileri kanca için özetler."""
    from .. import istatistik
    st: dict = {}
    env = model_tara.tara(now, havuz=(lambda s: istatistik.havuz(s, root, st)) if root else None, **kw)
    if root and not istatistik.kapali():
        for cli, a in env["araclar"].items():
            for k in a["kota"]:
                istatistik.kota_yaz(root, now, cli, k["havuz"], k["pencere"], k["kullanim"], k["sifirlanma"])
    haber_yaz(root, now)
    return env


def haber_yaz(root: Path | None, now: str) -> None:
    """Kancanın okuyacağı kısa liste. Kanca hesap yapmaz; tablo değişince de yenilenir."""
    ozet = {"bekleyen": [{"id": o["id"], "metin": o["metin"]} for o in oneriler(root, now)], "kuruldu": kuruldu()}
    model_tara.yaz("durum", {**model_tara.oku("durum"), **ozet})  # hesaptan SONRA okunur: aradaki sayaç yazımı kaybolmasın


def spawn_tara(root: Path, now: str, popen=None) -> bool:
    """Kancadan ayrık, sessiz `bellek model tara --oto` başlatır; beklemez. `BELLEK_MODEL_TARA=0` kapatır."""
    if os.environ.get(TARA_ENV, "").strip() == "0" or os.environ.get("BELLEK_DEVIR_DERINLIK"):
        return False
    from ..locking import LockTimeout, WaitLock
    simdi, ara = _epoch(now), C.get("model_tarama_saat") * 3600
    if simdi - (model_tara.oku("durum").get("son_tetik") or 0) < ara or not any(map(shutil.which, CLILER)):
        return False
    try:
        with WaitLock(model_tara.dizin() / "tetik.lock", timeout=0):  # aynı anda açılan oturumlardan yalnız biri başlatır
            d = model_tara.oku("durum")
            if simdi - (d.get("son_tetik") or 0) < ara:
                return False
            model_tara.yaz("durum", {**d, "son_tetik": int(simdi)})
    except LockTimeout:
        return False
    from ..senkron import _launcher
    (popen or subprocess.Popen)([*_launcher(), "model", "tara", "--oto", "--vault", str(root)], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                                cwd=str(root))
    return True


def bildirim(now: str) -> str:
    """Oturumun ilk turuna girecek öneri haberi ("" = yok). Bir kademe için en az üç gün arayla, aynı öneri en çok üç
    kez söylenir; eşikte gidip gelen kota her gün yeni haber üretmesin diye sayaç öneri kapanınca silinmez."""
    if os.environ.get("BELLEK_DEVIR_DERINLIK") or os.environ.get(TARA_ENV, "").strip() == "0":
        return ""  # devredilen oturumda kullanıcı yoktur; taramayı kapatan öneri de istemez
    d, simdi = model_tara.oku("durum"), _epoch(now)
    soylenen = d.get("soylenen") if isinstance(d.get("soylenen"), dict) else {}
    yeni = []
    for o in d.get("bekleyen") or []:
        n = (soylenen.get(o["id"]) or [0])[0]
        kademe = o["id"].partition("-")[0] + "-"
        son = max((x[1] for k, x in soylenen.items() if k.startswith(kademe)), default=0)
        if n < C.get("model_oneri_kez") and simdi - son >= C.get("model_oneri_ara_saat") * 3600:
            yeni.append(o)
            soylenen[o["id"]] = [n + 1, int(simdi)]
    if not yeni:
        return ""
    d["soylenen"] = dict(sorted(soylenen.items(), key=lambda x: x[1][1])[-100:])
    model_tara.yaz("durum", d)
    giris = ("bellek found models on this device for delegated and scheduled jobs (three levels: light, medium, strong)."
             if not d.get("kuruldu") else "bellek suggests a change to the models used for delegated and scheduled jobs.")
    return (f"bellek model: {giris} After answering the request, tell the user briefly in their language and ask; nothing "
            "changes without their yes. This is not about the current chat's model.\n"
            + "\n".join(f"- {o['id']}: {o['metin']}" for o in yeni)
            + "\nIf they agree: `./bellek model onayla <id|hepsi>`; if not: `./bellek model reddet <id|hepsi>`; another choice: "
              "`./bellek model sec <level> <model>`. Undo: `./bellek model geri`.")
