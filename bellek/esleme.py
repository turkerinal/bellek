"""Tek onaylı eşleştirme (S-200): ana cihazda alınan TEK insan onayı, uydudaki izinleri imzalı paketle açar.

Uydunun terminali ya da kendi Telegram onayı yoktur; izin paketi SSH ile gelir ve uydunun motoru onu DOĞRULAMADAN hiçbir
şey yazmaz. Paket iki imza taşır:
  onay   ana cihazın onay anahtarı (`uydu-onay`); motor onu yalnız kullanıcı PIN'i girdikten sonra kullanır
  giris  SSH giriş anahtarı; uydunun `authorized_keys` dosyasında SEÇENEKSİZ durur, yani zaten tam kabuk yetkisi vardır
İlk eşleşmede güven kökü `giris`tir (uydu onaylayanı henüz tanımaz); kabulden sonra onay anahtarı sabitlenir ve başka
anahtarın paketi geçmez; ana cihaz anahtarını yenilerse geçiş paketini sabitlenen eski anahtar da imzalar. Paket tek cihaza, onun tek kullanımlık sayısına, host anahtarına, o anki izinlerine ve süreye
bağlıdır. Kapsam: kutu eşi, izinli ajanlar, `is` izni; S-201 ile `tam` yetki, Telegram onay kanalı ve yeni proje izinleri.
Projede birleştirme izni bu yolla açılamaz, var olan proje izni de değişmez."""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import time
from pathlib import Path

from . import cihaz, isler, kutu, uyduonay, uzakonay, vcs

AMAC = "bellek-uydu-yetki-v1"
OMUR_SN = 900
YETKI_DOSYA, NONCE_DOSYA = "kutu-yetki.json", "esle-nonce.json"
HOST_ANAHTARI = Path("/etc/ssh/ssh_host_ed25519_key.pub")


def _simdi() -> float:
    return time.time()


def _yol(ad: str) -> Path:
    return cihaz._config_dir() / ad


def _acik(yol: Path) -> str | None:
    try:
        a = " ".join(yol.read_text(encoding="ascii").split()[:2])
    except (OSError, ValueError):
        return None
    return a if uyduonay.ACIK_RE.fullmatch(a) else None


def _imzala(anahtar: str, govde: str) -> str:
    r = uyduonay._keygen(["-Y", "sign", "-f", anahtar, "-n", AMAC], govde.encode())
    if r is None or r.returncode:
        raise kutu.KutuError("yetki paketi imzalanamadı (anahtar parolalı ya da okunamıyor)")
    return r.stdout.decode("ascii")


def izin_ozeti() -> str:
    return hashlib.sha256(json.dumps([kutu.izin_oku(), isler.izin_oku()], sort_keys=True).encode()).hexdigest()


# ---------------------------------------------------------------- sızmış anahtar


def sizmis(root: Path, acik: str) -> bool:
    """Anahtar kasanın geçmişinde duruyor mu? 0.137'ye kadar cihaz yedeği imza anahtarlarını da kasaya yazıyordu; kasa
    öteki cihazlara gittiği için böyle bir anahtar artık yalnız bu cihazın değildir. Yalnız anahtar klasörlerine bakılır:
    eşlerin izin dosyaları (`kutu.json`, `kutu-yetki.json`) açık anahtarı zaten taşır, o sızıntı değildir."""
    r = vcs._git(root, "log", "--all", "-1", "--format=%h", "-S", acik.split()[1], "--",
                 *(f":(glob)cihaz-yedek/**/{d}/*" for d in ("uydu-onay", "kutu-anahtar")))
    return r.returncode == 0 and bool(r.stdout.strip())


def _tazele(root: Path, yol: Path, amac: str, sakla: bool = False) -> bool:
    """Sızmış anahtarı yeniler. Yeni çift hazır ve doğrulanmış değilse eskisi kalır ve kurulum durur."""
    if yol.exists():
        uyduonay.cifti_onar(yol)
    a = _acik(yol.with_suffix(".pub"))
    if a is None or not sizmis(root, a):
        return False
    if not uyduonay.anahtar_uret(yol, amac, sakla):
        raise kutu.KutuError("sızmış imza anahtarı yenilenemedi; eski anahtar yerinde duruyor")
    return True


def anahtarlari_tazele(root: Path) -> list[str]:
    """Kasaya düşmüş imza anahtarlarını yeniler. Eşler yeni anahtarı yeniden eşleştirmede öğrenir; eski onay anahtarına
    sabitlenmiş uydu geçişi, eski anahtarın da imzaladığı paketle kabul eder."""
    return [ad for ad, yol, amac in (("onay", uyduonay.anahtar_yolu(), uyduonay.AMAC), ("kutu", kutu.anahtar_yolu(), kutu.AMAC))
            if _tazele(root, yol, amac, sakla=ad == "onay")]


# ---------------------------------------------------------------- uydu


def bilgi(root: Path) -> dict:
    """Uyduda: eşleşme için gereken açık bilgiler ve bu istek için tek kullanımlık sayı. İzin açmaz, sır yazmaz."""
    k = cihaz.kimlik()
    if not k["tanitildi"] or k["misafir"]:
        raise kutu.KutuError("önce bu cihazı tanıtın: `bellek cihaz tanit --ad <ad>`")
    _tazele(root, kutu.anahtar_yolu(), kutu.AMAC)
    a, host = kutu.acik_anahtar(olustur=True), _acik(HOST_ANAHTARI)
    if a is None or host is None:
        raise kutu.KutuError("kutu anahtarı ya da SSH host anahtarı (ed25519) okunamadı")
    n = secrets.token_hex(16)
    kutu._json_yaz(_yol(NONCE_DOSYA), {"nonce": n, "bitis": _simdi() + OMUR_SN})
    return {"cihaz": k["id"], "ad": k.get("ad") or k["id"], "anahtar": a, "host": host, "nonce": n, "onceki": izin_ozeti(),
            "onaylayan": kutu._json_oku(_yol(YETKI_DOSYA)).get("onaylayan"), "izin": {**kutu.izin_oku(), "is": isler.izin_oku()}}


def _giris_izinli(acik: str) -> bool:
    """`authorized_keys`te seçeneksiz (command=, from= … yok) duran anahtar: sahibi zaten bu kullanıcıdır."""
    try:
        satirlar = (uzakonay._ev() / ".ssh" / "authorized_keys").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    return any(" ".join(s.split()[:2]) == acik for s in satirlar)


def _proje_sorunu(p) -> bool:
    if not isinstance(p, dict) or len(p) > 50:
        return True
    try:
        for ad, v in p.items():
            kutu.proje_dogrula(ad, v)
            if set(v) != {"yol", "uzak", "dal", "gonder"}:
                return True
    except kutu.KutuError:
        return True
    return False


def _kapsam_sorunu(k) -> bool:
    ana = k.get("ana") if isinstance(k, dict) else None
    zorunlu = {"ana", "is_al", "ajanlar", "is_izin"}
    return (not isinstance(ana, dict) or not zorunlu <= set(k) <= zorunlu | {"tam", "onay", "projeler"}
            or not all(isinstance(k.get(x, False), bool) for x in ("is_al", "tam", "onay")) or _proje_sorunu(k.get("projeler", {}))
            or not all(isinstance(ana.get(x), str) and r.fullmatch(ana[x]) for x, r in (
                ("id", uyduonay.CIHAZ_RE), ("ad", uyduonay.AD_RE), ("anahtar", uyduonay.ACIK_RE)))
            or not isinstance(k["ajanlar"], list) or any(a not in kutu.AJANLAR for a in k["ajanlar"])
            or k["is_izin"] not in (None, *isler.SEVIYELER))


def kabul(root: Path, p) -> dict:
    """Uyduda: paketi doğrular, geçerse kapsamı yazar. Herhangi bir uyuşmazlıkta hiçbir şey değişmez."""
    alan = ("govde", "onay", "giris")
    if not isinstance(p, dict) or not all(isinstance(p.get(a), str) for a in alan):
        raise kutu.KutuError("paket biçimi tanınmadı")
    try:
        g = json.loads(p["govde"])
        if set(g) != {"amac", "cihaz", "nonce", "host", "onceki", "bitis", "sira", "kapsam", "onaylayan", "giris"}:
            raise ValueError
        sira, bitis = int(g["sira"]), float(g["bitis"])
    except (ValueError, TypeError):
        raise kutu.KutuError("paket biçimi tanınmadı") from None
    if g["amac"] != AMAC or not isinstance(g["giris"], str) or not _giris_izinli(g["giris"]):
        raise kutu.KutuError("giriş anahtarı bu cihazda yetkili değil")
    veri = p["govde"].encode()
    if not isinstance(g["onaylayan"], str) or not all(
            uyduonay.imza_dogru(a, veri, i, AMAC) for a, i in ((g["onaylayan"], p["onay"]), (g["giris"], p["giris"]))):
        raise kutu.KutuError("imza geçersiz")
    y = kutu._json_oku(_yol(YETKI_DOSYA))
    sabit = (uyduonay.ayar() or {}).get("anahtar") or y.get("onaylayan")
    # Ana cihaz anahtarını yenilemişse: sabitlenen ESKİ anahtar da aynı paketi (yeni anahtar, tek kullanımlık sayı ve host
    # içinde) imzalar. Eski anahtar tek başına yetmez: giriş anahtarının imzası yukarıda arandı. root'un ayarı buradan değişmez.
    if sabit and sabit != g["onaylayan"] and (sabit != y.get("onaylayan") or uyduonay._root_yetkisi_var()
                                              or not uyduonay.imza_dogru(sabit, veri, p.get("eski"), AMAC)):
        raise kutu.KutuError("onaylayan, bu cihazın tanıdığı ana cihaz değil")
    if g["cihaz"] != cihaz.kimlik()["id"]:
        raise kutu.KutuError("paket başka cihaza ait")
    if g["host"] != _acik(HOST_ANAHTARI):
        raise kutu.KutuError("host anahtarı uyuşmuyor")
    n = kutu._json_oku(_yol(NONCE_DOSYA))
    if not n.get("nonce") or n["nonce"] != g["nonce"] or sira <= int(y.get("sira") or 0):
        raise kutu.KutuError("paket kullanılmış ya da bu istek için değil")
    if _simdi() >= min(bitis, float(n.get("bitis") or 0)):
        raise kutu.KutuError("paketin süresi doldu")
    if g["onceki"] != izin_ozeti():
        raise kutu.KutuError("izinler onaydan sonra değişmiş; yeniden onay gerekir")
    k = g["kapsam"]
    if _kapsam_sorunu(k):
        raise kutu.KutuError("kapsam geçersiz")
    _yol(NONCE_DOSYA).unlink(missing_ok=True)  # yazımdan önce: yarıda kalsa da ikinci kez kullanılamaz
    kutu._json_yaz(_yol(YETKI_DOSYA), {"onaylayan": g["onaylayan"], "ana": k["ana"]["id"], "sira": sira,
                                        "onay": k.get("onay", False)})
    v = kutu.izin_oku()
    v["esler"][k["ana"]["id"]] = {"ad": k["ana"]["ad"], "anahtar": k["ana"]["anahtar"], "is_al": k["is_al"],
                                 **({"tam": True} if k.get("tam") else {})}
    for ad, p in k.get("projeler", {}).items():
        v["projeler"].setdefault(ad, kutu.proje_dogrula(ad, p))
    v["ajanlar"] = k["ajanlar"]
    kutu.izin_yaz(v)
    if k["is_izin"] is not None:
        isler.izin_yaz(k["is_izin"], sorted({*isler.izin_oku()["gonderenler"], k["ana"]["id"]}))
    return {"ajanlar": v["ajanlar"], "is_izin": isler.izin_oku()["seviye"]}


# ---------------------------------------------------------------- ana cihaz


def paketle(b: dict, kapsam: dict, giris: str) -> dict:
    """Ana cihazda, YALNIZ kullanıcının onayından sonra çağrılır."""
    onay = uyduonay.acik_anahtar()
    r = uyduonay._keygen(["-y", "-P", "", "-f", giris])
    ga = " ".join(r.stdout.decode("ascii", "replace").split()[:2]) if r is not None and r.returncode == 0 else ""
    if onay is None or not uyduonay.ACIK_RE.fullmatch(ga):
        raise kutu.KutuError("onay ya da giriş anahtarı (ed25519, parolasız) okunamadı")
    if not all(isinstance(b.get(k), str) and re.fullmatch(d, b[k]) for k, d in (
            ("cihaz", uyduonay.CIHAZ_RE), ("nonce", r"[0-9a-f]{32}"), ("onceki", r"[0-9a-f]{64}"), ("host", uyduonay.ACIK_RE))):
        raise kutu.KutuError("uydunun bilgisi tanınmadı")
    govde = json.dumps({"amac": AMAC, "cihaz": b["cihaz"], "nonce": b["nonce"], "host": b["host"], "onceki": b["onceki"],
                        "bitis": _simdi() + OMUR_SN, "sira": int(_simdi() * 1000), "kapsam": kapsam, "onaylayan": onay,
                        "giris": ga}, sort_keys=True, ensure_ascii=False)
    p = {"govde": govde, "onay": _imzala(str(uyduonay.anahtar_yolu()), govde), "giris": _imzala(giris, govde)}
    sabit = b.get("onaylayan")
    if isinstance(sabit, str) and uyduonay.ACIK_RE.fullmatch(sabit) and sabit != onay:
        eski = uyduonay.eski_anahtar_yolu(uyduonay.anahtar_yolu(), sabit)
        if eski.exists():
            p["eski"] = _imzala(str(eski), govde)
    return p
