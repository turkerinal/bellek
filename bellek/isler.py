"""Cihazdan cihaza iş (S-135): ortak kasa üzerinden iş verme, karşı cihazda komut çalıştırma, sonucu geri yazma.

Beyin ortak (kasa), beden çok cihazda. Bir cihaz başka bir cihaza iş bırakır; iş kasayla (senkron) gider, hedef
cihaz kendi sırasında çalıştırır, sonucu kasaya yazar; sonuç senkronla geri döner. Her şey git'tedir: kim, kime,
ne, ne zaman, ne çıktı.

Yerleşim (her dosyanın TEK yazarı var: birleşmede çakışma çıkmaz):

    isler/<is-id>/is.json      veren cihaz yazar (bir kez; sonra değişmez)
    isler/<is-id>/sonuc.json   hedef cihaz yazar (durum, çıkış kodu, zamanlar, onay türü)
    isler/<is-id>/cikti.txt    hedef cihaz yazar (komut çıktısı; en çok CIKTI_AZAMI, sırlar [GIZLI])

İş kimliği okunur: `2026-12-13-0043-laptop-testleri-kos` (tarih, saat, hedef cihaz, başlıktan kısa ad). Commit
iletileri de okunurdur: `bellek: duet-web iş verdi → laptop: testleri koş` / `bellek: laptop işi bitirdi ←
duet-web: testleri koş (çıkış 0)`; ikisi de `Bellek-Is: <is-id>` ve `Bellek-Cihaz: <id>` izini taşır.

İki tür iş:
- `komut`: argv listesi (kabuk yok; boru/yönlendirme gerekiyorsa açıkça `bash -c '…'`). Kasa kökünde çalışır.
  İlk sözcük `bellek` ise o cihazın kendi motoru çağrılır.
- `not`: ajana yazılı iş ("notu oku"). Hiçbir şey çalıştırılmaz; hedef cihazın ajanı işi yapar, `bellek is bitir`.

GÜVENLİK. Kasaya yazabilen her şey (öbür cihazlar, kasayı okuyan ajanlar, misafir web oturumları) iş bırakabilir;
komut işi o cihazda kod çalıştırmaktır. Sınırlar:
1. Hedef cihazın YEREL izni (`~/.config/bellek/isler.json`; kasaya girmez, cihaz yedeğine de alınmaz). Varsayılan
   `kapali`: komut işi hiç çalışmaz, yalnız listelenir. `onayli`: her komut insan onayıyla (etkileşimli terminal +
   kullanıcı onayı; ajan da otonom mod da onaylayamaz, otonom modda yalnız BELLEK_GUVENLI sorulmaz).
   `bellek`: izinli gönderenden gelen salt `bellek` bakım komutları (BELLEK_GUVENLI)
   sorusuz, öbürleri onaylı. `serbest`: izinli gönderenden gelen her komut sorusuz. İzni gevşetmek insan onayıdır.
2. Gönderen kasada kayıtlı, çıkarılmamış bir cihaz olmalı ve iş dosyasını ekleyen (ve değiştiren) her commit o
   cihazın `Bellek-Cihaz` izini taşımalı. Bu bir KÖKEN denetimidir, imza değildir: depoya yazabilen biri izi
   taklit edebilir. Asıl sınır gizli depo + 1. maddedeki yerel izindir.
3. Süresi geçen iş çalışmaz (varsayılan 24 saat); her iş en çok bir kez çalışır (sonuç dosyası varsa atlanır);
   zaman aşımı (varsayılan 10 dk) süreci öldürür.
4. Misafir (bulut) cihazda yerel izin kalıcı değildir (her oturum yeni makine): orada komut yalnız ajanın kendi
   kararıyla (`bellek is calistir <id> --onayla`) çalışır ve sonuçta `onay: misafir-ajan` yazar.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DIZIN = "isler"
IS_DOSYA = "is.json"
SONUC_DOSYA = "sonuc.json"
CIKTI_DOSYA = "cikti.txt"
IZIN_DOSYA = "isler.json"
TURLER = ("komut", "not")
SEVIYELER = ("kapali", "onayli", "bellek", "serbest")
VARSAYILAN_SEVIYE = "kapali"
VARSAYILAN_SURE_SAAT = 24
AZAMI_SURE_SAAT = 24 * 14
VARSAYILAN_ZAMAN_ASIMI = 600
AZAMI_ZAMAN_ASIMI = 6 * 3600
SAAT_KAYMASI = timedelta(hours=1)  # cihaz saatleri arasında tanınan kayma
CIKTI_AZAMI = 64 * 1024
BASLIK_AZAMI = 120
METIN_AZAMI = 8000
KOMUT_AZAMI = 4000
IS_TRAILER = "Bellek-Is"
# Durumlar: bekliyor (sonuç yok, süresi geçmedi), suresi_doldu (sonuç yok, süresi geçti), ve sonuç dosyasındaki.
BITTI, HATA, REDDEDILDI, ZAMAN_ASIMI = "bitti", "hata", "reddedildi", "zaman_asimi"
SONUC_DURUMLARI = (BITTI, HATA, REDDEDILDI, ZAMAN_ASIMI)
BEKLIYOR, SURESI_DOLDU = "bekliyor", "suresi_doldu"
# `bellek` seviyesinde sorusuz çalışan motor komutları (tam eşleşme; sonda isteğe bağlı `--json`). Bunlar kasayı
# okur, denetler ya da olağan senkronu yapar; korumalı ayarı değiştiren, silen ya da kuran komut listede yoktur.
BELLEK_GUVENLI = (
    ("--version",), ("status",), ("doctor",), ("gizlilik",), ("sync",), ("sync", "--kontrol"),
    ("cihaz",), ("cihaz", "durum"), ("cihaz", "liste"), ("is", "liste"), ("guncelleme", "durum"),
    ("update", "durum"),  # `guncelleme durum` ile aynı; öteki alt işlemler iki yazımda da listede yok
)

ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{4}-[a-z0-9][a-z0-9._-]{0,80}$")


class IsError(RuntimeError):
    """İş verilemedi / çalıştırılamadı (ileti kullanıcıya gösterilir)."""


# ---------------------------------------------------------------- yerel izin (cihaz düzeyi, kasaya girmez)


def izin_yolu() -> Path:
    from . import cihaz
    return cihaz._config_dir() / IZIN_DOSYA


def izin_oku() -> dict:
    """{"seviye": ..., "gonderenler": [id, ...]}. Dosya yoksa ya da bozuksa en dar: kapali, gönderen yok."""
    try:
        v = json.loads(izin_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        v = {}
    if not isinstance(v, dict):
        v = {}
    sev = v.get("seviye") if v.get("seviye") in SEVIYELER else VARSAYILAN_SEVIYE
    gon = v.get("gonderenler") if isinstance(v.get("gonderenler"), list) else []
    return {"seviye": sev, "gonderenler": sorted({g for g in gon if isinstance(g, str) and g})}


def gevsetir_mi(eski: dict, yeni: dict) -> bool:
    """Yeni izin eskisinden geniş mi (insan onayı gerekir)? Seviye yükselir ya da gönderen eklenirse evet."""
    return (SEVIYELER.index(yeni["seviye"]) > SEVIYELER.index(eski["seviye"])
            or bool(set(yeni["gonderenler"]) - set(eski["gonderenler"])))


def izin_yaz(seviye: str, gonderenler: list[str]) -> dict:
    """Yerel izni atomik yazar (0600). Gevşetiyorsa çağıran insan onayını ALMIŞ olmalı."""
    if seviye not in SEVIYELER:
        raise IsError(f"bilinmeyen izin seviyesi: {seviye!r} ({', '.join(SEVIYELER)})")
    yeni = {"seviye": seviye, "gonderenler": sorted(set(gonderenler))}
    p = izin_yolu()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps({**yeni, "surum": 1}, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                   encoding="utf-8", newline="")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)
    return yeni


# ---------------------------------------------------------------- yardımcılar


def _parse(ts: str | None) -> datetime | None:
    if not isinstance(ts, str):
        return None
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _fmt(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _yaz_metin(p: Path, metin: str) -> None:
    """Atomik yazım; bağlantı izlenmez. İş dizini ortak kasadan gelir: önceden konmuş bir sembolik bağlantı (geçici
    adda ya da hedefte) yazımı kasa dışına taşımasın. Geçici dosya O_EXCL ile açılır (var olan bağlantıyı izlemez),
    `os.replace` hedefteki bağlantının kendisini değiştirir, gösterdiği dosyayı değil."""
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.parent.is_symlink():
        raise IsError(f"iş dizini sembolik bağlantı; yazılmadı: {p.parent.name}")
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fl = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(tmp, fl, 0o644)
    except FileExistsError:
        raise IsError(f"geçici dosya zaten var (bağlantı ya da yarım yazım): {tmp.name}") from None
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(metin.encode("utf-8"))
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def _yaz_json(p: Path, d: dict) -> None:
    _yaz_metin(p, json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def baglanti_var(root: Path, is_id: str) -> bool:
    """İş kutusu, iş dizini ya da içindeki bir girdi sembolik bağlantı mı? (Ortak kasada başka cihaz koyabilir.)"""
    d = is_dizini(root, is_id)
    if (Path(root) / DIZIN).is_symlink() or d.is_symlink():
        return True
    try:
        return any(e.is_symlink() for e in d.iterdir()) if d.is_dir() else False
    except OSError:
        return True


def _oku_json(p: Path) -> dict | None:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v if isinstance(v, dict) else None


def is_dizini(root: Path, is_id: str) -> Path:
    if not isinstance(is_id, str) or not ID_RE.match(is_id):
        raise IsError(f"geçersiz iş kimliği: {is_id!r}")
    return Path(root) / DIZIN / is_id


def rel(is_id: str, dosya: str) -> str:
    return f"{DIZIN}/{is_id}/{dosya}"


def _slug(baslik: str) -> str:
    from . import textnorm
    tr = str.maketrans("çğıöşüÇĞİÖŞÜâîû", "cgiosuCGIOSUaiu")
    return textnorm.slugify(baslik.translate(tr).lower(), 6, 48)


def yeni_id(root: Path, now: str, kime_ad: str, baslik: str) -> str:
    d = _parse(now) or datetime.now(timezone.utc)
    hedef = re.sub(r"[^a-z0-9._-]", "-", (kime_ad or "cihaz").lower())[:24].strip("-.") or "cihaz"
    taban = f"{d:%Y-%m-%d-%H%M}-{hedef}-{_slug(baslik)}"
    cid, n = taban, 2
    while (Path(root) / DIZIN / cid).exists():
        cid, n = f"{taban}-{n}", n + 1
    return cid


def _sure_saat(s) -> int:
    """`--sure`: `12` / `12s` (saat) ya da `3g` / `3d` (gün)."""
    if s is None:
        return VARSAYILAN_SURE_SAAT
    m = re.fullmatch(r"\s*(\d+)\s*([sgdh]?)\s*", str(s).lower())
    if not m:
        raise IsError(f"geçersiz süre: {s!r} (ör. 12, 12s, 3g)")
    n = int(m.group(1)) * (24 if m.group(2) in ("g", "d") else 1)
    if not 1 <= n <= AZAMI_SURE_SAAT:
        raise IsError(f"süre 1 saat ile {AZAMI_SURE_SAAT // 24} gün arasında olmalı")
    return n


# ---------------------------------------------------------------- iş verme


def hedef_bul(root: Path, kime: str) -> dict:
    from . import cihaz
    r = cihaz.bul(root, kime) or cihaz.bul(root, (kime or "").lower())
    if r is None:
        raise IsError(f"hedef cihaz kasada kayıtlı değil: {kime!r} (`bellek cihaz liste`)")
    if r.get("durum") == cihaz.CIKARILDI:
        raise IsError(f"hedef cihaz çıkarılmış: {r.get('ad') or r['id']}")
    return r


def ver(root: Path, now: str, kime: str, baslik: str, *, komut: list[str] | None = None, metin: str | None = None,
        sure=None, zaman_asimi: int | None = None) -> dict:
    """İşi `isler/<id>/is.json`a yazar (commit'i çağıran atar). Dönüş: iş kaydı + `yol`."""
    from . import cihaz, textnorm
    k = cihaz.kimlik()
    if not k["tanitildi"]:
        raise IsError("bu cihaz tanıtılmamış: önce `bellek cihaz tanit --ad <ad>`")
    h = hedef_bul(root, kime)
    if h["id"] == k["id"]:
        raise IsError("iş kendine verilmez; bu cihazda doğrudan çalıştır")
    baslik = textnorm.one_line_row({"text": baslik or ""})["text"].strip() if baslik else ""
    if not baslik:
        raise IsError("işin başlığı gerekir (`--baslik \"testleri koş\"`)")
    if len(baslik) > BASLIK_AZAMI:
        raise IsError(f"başlık en çok {BASLIK_AZAMI} karakter")
    if bool(komut) == bool(metin):
        raise IsError("ya komut (`-- <komut …>`) ya not (`--not \"…\"`) ver; ikisi birden ya da hiçbiri olmaz")
    from . import secretscan
    if komut:
        if not all(isinstance(a, str) and a and "\x00" not in a for a in komut):
            raise IsError("komut boş ya da geçersiz sözcük içeriyor")
        if sum(len(a) + 1 for a in komut) > KOMUT_AZAMI:
            raise IsError(f"komut en çok {KOMUT_AZAMI} karakter")
        if secretscan.redact(" ".join(komut)) != " ".join(komut):
            raise IsError("komutta sır görünüyor; sır değeri iş dosyasına yazılmaz (hedef cihazda ortamdan okut)")
    if metin:
        if len(metin) > METIN_AZAMI:
            raise IsError(f"not en çok {METIN_AZAMI} karakter")
        if secretscan.redact(metin) != metin:
            raise IsError("notta sır görünüyor; sır değeri iş dosyasına yazılmaz")
    za = VARSAYILAN_ZAMAN_ASIMI if zaman_asimi is None else int(zaman_asimi)
    if not 1 <= za <= AZAMI_ZAMAN_ASIMI:
        raise IsError(f"zaman aşımı 1 ile {AZAMI_ZAMAN_ASIMI} saniye arasında olmalı")
    saat = _sure_saat(sure)
    d = _parse(now) or datetime.now(timezone.utc)
    is_id = yeni_id(root, now, h.get("ad") or h["id"], baslik)
    rec = {
        "surum": 1, "id": is_id, "baslik": baslik, "tur": "komut" if komut else "not",
        "kimden": k["id"], "kimden_ad": k.get("ad") or k["id"],
        "kime": h["id"], "kime_ad": h.get("ad") or h["id"],
        "olusturma": _fmt(d), "son": _fmt(d + timedelta(hours=saat)), "zaman_asimi": za,
        **({"komut": list(komut)} if komut else {"metin": metin}),
    }
    _yaz_json(is_dizini(root, is_id) / IS_DOSYA, rec)
    return {**rec, "yol": rel(is_id, IS_DOSYA)}


def commit_iletisi(baslik: str, is_id: str, *, govde: str = "") -> str:
    from . import vcs
    gov = f"\n\n{govde}" if govde else ""
    return f"{baslik}{gov}\n\n{IS_TRAILER}: {is_id}\n{vcs.DEVICE_TRAILER}: {vcs.device_id()}"


# ---------------------------------------------------------------- okuma ve doğrulama


def bicim_gecerli(rec: dict) -> bool:
    """İş kaydının biçimi (listeleme ve kart onu okuyabilsin): elle ya da bozuk yazılmış kayıt düşer.
    Köken, süre ve izin denetimleri `dogrula`dadır; bu yalnız şekil denetimidir."""
    if not all(isinstance(rec.get(k), str) and rec[k] for k in ("id", "baslik", "kimden", "kime")):
        return False
    if rec.get("tur") == "komut":
        return isinstance(rec.get("komut"), list) and bool(rec["komut"]) \
            and all(isinstance(a, str) and a for a in rec["komut"])
    if rec.get("tur") == "not":
        return isinstance(rec.get("metin"), str) and bool(rec["metin"].strip())
    return False


def oku(root: Path, is_id: str) -> dict | None:
    """İş kaydı ve (varsa) sonucu. Biçimi bozuk kayıt None döner: tek bozuk dosya bütün listeyi düşürmesin."""
    d = is_dizini(root, is_id)
    if (Path(root) / DIZIN).is_symlink() or d.is_symlink() or (d / IS_DOSYA).is_symlink():
        return None  # kasa dışını gösteren iş okunmaz (bkz. baglanti_var)
    rec = _oku_json(d / IS_DOSYA)
    if not rec or rec.get("id") != is_id or not bicim_gecerli(rec):
        return None
    son = _oku_json(d / SONUC_DOSYA)
    return {**rec, "sonuc": son if son and son.get("id") == is_id else None}


def durum_of(rec: dict, now: str) -> str:
    s = rec.get("sonuc")
    if s and s.get("durum") in SONUC_DURUMLARI:
        return s["durum"]
    son, n = _parse(rec.get("son")), _parse(now)
    return SURESI_DOLDU if son and n and n > son else BEKLIYOR


def hepsi(root: Path, now: str) -> list[dict]:
    d = Path(root) / DIZIN
    out = []
    for p in sorted(d.iterdir()) if d.is_dir() else []:
        if p.is_dir() and not p.is_symlink() and ID_RE.match(p.name):
            r = oku(root, p.name)
            if r:
                out.append({**r, "durum": durum_of(r, now)})
    return out


def bu_cihaza(rec: dict, k: dict) -> bool:
    return rec.get("kime") == k["id"]


def bekleyenler(root: Path, now: str) -> list[dict]:
    from . import cihaz
    k = cihaz.kimlik()
    return [r for r in hepsi(root, now) if bu_cihaza(r, k) and r["durum"] == BEKLIYOR]


def _izler(root: Path, path: str) -> list[str] | None:
    """Yolu değiştiren commit'lerin `Bellek-Cihaz` izleri (yeniden eskiye). Commit'lenmemişse None."""
    from . import vcs
    if not vcs.is_repo(root):
        return None
    fmt = f"%H%x1f%(trailers:key={vcs.DEVICE_TRAILER},valueonly,separator=%x2C)%x1e"
    r = vcs._git(root, "log", f"--format={fmt}", "--", f":(literal){path}")
    if r.returncode != 0:
        return None
    out = []
    for blk in r.stdout.split("\x1e"):
        blk = blk.strip()
        if not blk:
            continue
        _, _, tr = blk.partition("\x1f")
        out.append(tr.strip())
    return out or None


def dogrula(root: Path, rec: dict, now: str) -> list[str]:
    """Çalıştırmadan önceki denetimler. Boş liste = geçti. (Köken denetimi; imza değil: bkz. modül belgesi.)"""
    from . import cihaz
    sorun = []
    k = cihaz.kimlik()
    if rec.get("kime") != k["id"]:
        sorun.append("iş bu cihaza değil")
    if rec.get("tur") not in TURLER:
        sorun.append(f"bilinmeyen iş türü: {rec.get('tur')!r}")
    if rec.get("tur") == "komut" and not (isinstance(rec.get("komut"), list) and rec["komut"]
                                          and all(isinstance(a, str) and a for a in rec["komut"])):
        sorun.append("komut geçersiz")
    g = cihaz.kayit_oku(root, rec.get("kimden", "")) if isinstance(rec.get("kimden"), str) else None
    if g is None:
        sorun.append(f"gönderen kasada kayıtlı değil: {rec.get('kimden')!r}")
    elif g.get("durum") == cihaz.CIKARILDI:
        sorun.append(f"gönderen çıkarılmış: {g.get('ad') or g['id']}")
    izler = _izler(root, rel(rec["id"], IS_DOSYA))
    if izler is None:
        sorun.append("iş dosyası henüz commit'lenmemiş (köken doğrulanamadı)")
    elif any(i != rec.get("kimden") for i in izler):
        sorun.append("iş dosyasını gönderenden başka bir cihaz yazmış ya da değiştirmiş "
                     f"(izler: {', '.join(sorted(set(izler))) or 'izsiz'})")
    if baglanti_var(root, rec["id"]):
        sorun.append("iş dizininde sembolik bağlantı var (sonuç ya da çıktı kasa dışına yazılabilirdi)")
    if durum_of(rec, now) != BEKLIYOR:
        sorun.append(f"iş bekleyen değil ({durum_of(rec, now)})")
    # Süre: `ver` en çok AZAMI_SURE_SAAT verir. Elle yazılmış kayıtta son tarih yoksa ya da okunamıyorsa iş hiç
    # "süresi geçmiş" sayılmazdı; aşırı uzak bir son tarih de 24 saat sınırını boşa çıkarırdı.
    bas, son = _parse(rec.get("olusturma")), _parse(rec.get("son"))
    if bas is None or son is None or not timedelta(hours=1) <= son - bas <= timedelta(hours=AZAMI_SURE_SAAT):
        sorun.append(f"süre geçersiz (oluşturma ile son arası 1 saat - {AZAMI_SURE_SAAT // 24} gün olmalı)")
    # İleri tarihli oluşturma: `son - olusturma` sınırı tutsa da iş yıllarca "bekliyor" kalır ve süre sınırı boşa
    # çıkardı. Cihaz saatleri arasındaki kayma için SAAT_KAYMASI payı tanınır.
    n = _parse(now)
    if bas is not None and n is not None and bas > n + SAAT_KAYMASI:
        sorun.append("oluşturma zamanı gelecekte (gönderen cihazın saati ileri ya da kayıt elle yazılmış)")
    za = rec.get("zaman_asimi")
    if isinstance(za, bool) or not isinstance(za, int) or not 1 <= za <= AZAMI_ZAMAN_ASIMI:
        sorun.append(f"zaman aşımı geçersiz (1-{AZAMI_ZAMAN_ASIMI} sn)")
    return sorun


def bellek_guvenli(argv: list[str]) -> bool:
    if not argv or argv[0] != "bellek":
        return False
    rest = tuple(argv[1:])
    if rest and rest[-1] == "--json":
        rest = rest[:-1]
    return rest in BELLEK_GUVENLI


def karar(rec: dict, izin: dict, misafir: bool) -> str:
    """Komut işi için ne yapılacağı: "otomatik" (sorusuz çalışır), "onay" (insan ya da misafirde ajan onayı
    gerekir) ya da "kapali" (bu cihazda komut işi kapalı)."""
    if misafir:
        return "onay"
    sev = izin["seviye"]
    if sev == "kapali":
        return "kapali"
    izinli = rec.get("kimden") in izin["gonderenler"]
    if sev == "serbest" and izinli:
        return "otomatik"
    if sev == "bellek" and izinli and bellek_guvenli(rec.get("komut") or []):
        return "otomatik"
    return "onay"


# ---------------------------------------------------------------- çalıştırma ve sonuç


def _argv(rec: dict) -> list[str]:
    argv = list(rec["komut"])
    if argv[0] == "bellek":
        from .senkron import _launcher
        argv = [*_launcher(), *argv[1:]]
    return argv


def _kirp(b: bytes) -> str:
    if len(b) > CIKTI_AZAMI:
        yarim = CIKTI_AZAMI // 2
        b = b[:yarim] + f"\n… [{len(b) - CIKTI_AZAMI} bayt kırpıldı] …\n".encode() + b[-yarim:]
    return b.decode("utf-8", errors="replace")


class _CiktiToplayici:
    """Süreç çıktısını akışla okur, belleğe yalnız baştan ve sondan CIKTI_AZAMI/2'şer bayt alır.

    `communicate()` bütün çıktıyı belleğe toplar: zaman aşımına dek gigabaytlarca yazan bir komut (`yes` gibi)
    hedef cihazın belleğini tüketirdi; kırpma ancak sonra yapılıyordu. Sonuç `_kirp` ile aynı biçimdedir."""

    def __init__(self, akis):
        import threading
        self.bas, self.son, self.toplam = bytearray(), bytearray(), 0
        self._akis = akis
        self._t = threading.Thread(target=self._oku, daemon=True)
        self._t.start()

    def _oku(self) -> None:
        yarim = CIKTI_AZAMI // 2
        try:
            while True:
                parca = self._akis.read(65536)
                if not parca:
                    break
                self.toplam += len(parca)
                if len(self.bas) < yarim:
                    al = yarim - len(self.bas)
                    self.bas += parca[:al]
                    parca = parca[al:]
                if parca:
                    self.son += parca
                    if len(self.son) > yarim:
                        del self.son[:len(self.son) - yarim]
        except (OSError, ValueError):
            pass

    def metin(self, bekle: float = 5.0) -> str:
        self._t.join(bekle)
        if self.toplam <= CIKTI_AZAMI:
            # Hepsi sığdı: baş ve son yan yana tam çıktıdır (son, başın bittiği yerden başlar).
            b = bytes(self.bas) + bytes(self.son)
        else:
            b = bytes(self.bas) + f"\n… [{self.toplam - CIKTI_AZAMI} bayt kırpıldı] …\n".encode() + bytes(self.son)
        return b.decode("utf-8", errors="replace")


def sonuc_yaz(root: Path, now: str, rec: dict, durum: str, *, onay: str, cikis: int | None = None,
              baslangic: str | None = None, cikti: str | None = None, not_: str | None = None) -> dict:
    from . import cihaz, secretscan
    if durum not in SONUC_DURUMLARI:
        raise IsError(f"bilinmeyen sonuç durumu: {durum!r}")
    k = cihaz.kimlik()
    if rec.get("kime") != k["id"]:
        raise IsError("sonucu yalnız hedef cihaz yazar")
    if rec.get("sonuc"):
        raise IsError(f"işin sonucu zaten yazılmış ({rec['sonuc'].get('durum')})")
    d = is_dizini(root, rec["id"])
    if baglanti_var(root, rec["id"]):
        raise IsError("iş dizininde sembolik bağlantı var; sonuç yazılmadı")
    son = {"surum": 1, "id": rec["id"], "durum": durum, "calistiran": k["id"], "calistiran_ad": k.get("ad") or k["id"],
           "onay": onay, "baslangic": baslangic or now, "bitis": now}
    if cikis is not None:
        son["cikis"] = cikis
    if not_:
        son["not"] = secretscan.redact(not_[:METIN_AZAMI])
    yazilan = [rel(rec["id"], SONUC_DOSYA)]
    if cikti is not None:
        _yaz_metin(d / CIKTI_DOSYA, secretscan.redact(cikti))
        son["cikti"] = CIKTI_DOSYA
        yazilan.append(rel(rec["id"], CIKTI_DOSYA))
    _yaz_json(d / SONUC_DOSYA, son)
    return {**son, "yollar": yazilan}


def calistir(root: Path, now_fn, rec: dict, onay: str) -> dict:
    """Komut işini çalıştırır ve sonucu yazar (commit'i çağıran atar). `now_fn`: zaman damgası üreten işlev.
    Çağıran `dogrula` ve `karar`/onayı önceden yapmış olmalı."""
    if rec.get("tur") != "komut":
        raise IsError("yalnız komut işi çalıştırılır; not işini ajan yapar ve `bellek is bitir` ile kapatır")
    bas = now_fn()
    env = {**os.environ, "BELLEK_IS": rec["id"]}
    kw: dict = {"cwd": str(root), "stdin": subprocess.DEVNULL, "stdout": subprocess.PIPE,
                "stderr": subprocess.STDOUT, "env": env}
    if os.name == "posix":
        kw["start_new_session"] = True
    try:
        p = subprocess.Popen(_argv(rec), **kw)
    except OSError as e:
        return sonuc_yaz(root, now_fn(), rec, HATA, onay=onay, baslangic=bas,
                         cikti=f"başlatılamadı: {type(e).__name__}: {e}\n", cikis=None)
    topla = _CiktiToplayici(p.stdout)
    try:
        p.wait(timeout=int(rec.get("zaman_asimi") or VARSAYILAN_ZAMAN_ASIMI))
        durum = BITTI if p.returncode == 0 else HATA
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                p.kill()
        else:
            p.kill()
        p.wait()
        durum = ZAMAN_ASIMI
    cikti = topla.metin()
    try:
        p.stdout.close()
    except OSError:
        pass
    return sonuc_yaz(root, now_fn(), rec, durum, onay=onay, cikis=p.returncode, baslangic=bas, cikti=cikti)


_FIIL = {BITTI: "bitirdi", HATA: "bitiremedi", REDDEDILDI: "reddetti", ZAMAN_ASIMI: "bitiremedi (zaman aşımı)"}


def ver_commit_iletisi(rec: dict) -> str:
    """`bellek: laptop iş verdi → duet-web: testleri koş`"""
    return commit_iletisi(f"bellek: {rec.get('kimden_ad')} iş verdi → {rec.get('kime_ad')}: {rec['baslik']}", rec["id"])


def sonuc_commit_iletisi(rec: dict, son: dict) -> str:
    """`bellek: duet-web işi bitirdi ← laptop: testleri koş (çıkış 0)`"""
    c = f" (çıkış {son['cikis']})" if son.get("cikis") is not None else ""
    return commit_iletisi(f"bellek: {son.get('calistiran_ad') or son.get('calistiran')} işi {_FIIL[son['durum']]} ← "
                          f"{rec.get('kimden_ad') or rec.get('kimden')}: {rec['baslik']}{c}", rec["id"])


def ozet_satiri(r: dict) -> str:
    ne = " ".join(r["komut"]) if r.get("tur") == "komut" else (r.get("metin") or "").splitlines()[0][:80] + " …"
    s = r.get("sonuc") or {}
    c = f" çıkış {s['cikis']}" if s.get("cikis") is not None else ""
    return (f"{r['id']} · {r.get('kimden_ad')} → {r.get('kime_ad')} · {r['durum']}{c} · {r['tur']}: "
            f"{r['baslik']} — {ne}")


def _tek_satir(v, n: int) -> str:
    """Denetim karakterleri ve satır sonları boşluğa, art arda boşluk teke; `n` karakterden uzunsa `…` ile kesilir."""
    t = " ".join("".join(" " if (ord(c) < 32 or 0x7f <= ord(c) < 0xa0 or c in "\u2028\u2029") else c
                         for c in str(v or "")).split())
    return t if len(t) <= n else t[:n - 1].rstrip() + "…"


def kart_satiri(root: Path, now: str) -> str:
    """Oturum kartı için tek satır (İngilizce, kartın dili): bu cihaza bekleyen iş varsa."""
    try:
        b = bekleyenler(root, now)
    except Exception:  # noqa: BLE001 — kart her koşulda kurulur
        return ""
    if not b:
        return ""
    # Başlık ve ad kasaya yazabilen herkesin metnidir: kart her oturumun bağlamına girer, tek satır ve kısa kalsın
    # (elle yazılmış kayıtta `ver`in 120 karakter, tek satır sınırı yoktur).
    adlar = "; ".join(f"{_tek_satir(r['baslik'], BASLIK_AZAMI)} ({r['tur']}, from "
                      f"{_tek_satir(r.get('kimden_ad') or r.get('kimden'), 40)})" for r in b[:3])
    more = f" +{len(b) - 3}" if len(b) > 3 else ""
    return (f"device jobs waiting for this device: {len(b)} — {adlar}{more}. "
            "See `bellek is liste`; run with `bellek is calistir`, close a note job with `bellek is bitir <id>`.")


def otomatik_calistir(root: Path, now_fn) -> list[dict]:
    """Senkron sonrası: bu cihaza bekleyen, yerel izinle SORUSUZ çalışabilen komut işlerini çalıştırır ve her biri
    için motor commit'i atar. Misafirde hiçbir şey çalışmaz. Dönüş: [{id, durum, ...}]"""
    from . import cihaz, vcs
    k = cihaz.kimlik()
    if k["misafir"] or not k["tanitildi"]:
        return []
    izin = izin_oku()
    if izin["seviye"] == "kapali":
        return []
    out = []
    for rec in bekleyenler(root, now_fn()):
        if rec["tur"] != "komut" or karar(rec, izin, False) != "otomatik":
            continue
        if dogrula(root, rec, now_fn()):
            continue
        son = calistir(root, now_fn, rec, "otomatik")
        vcs.commit(root, now_fn(), sonuc_commit_iletisi(rec, son))
        out.append({"id": rec["id"], "baslik": rec["baslik"], "durum": son["durum"], "cikis": son.get("cikis")})
    return out


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


