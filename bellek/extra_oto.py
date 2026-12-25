"""Yüklü ek paketlerin kendiliğinden güncellenmesi (0.96.0).

Mevcut parçalar kullanılır: katalog `extra.hazirla` ile çekilir, paket `extra.kur`un kopyaladığı dosyalardan
oluşur. Bu modül yalnız karar ve güvenli uygulamadır; tetik ayrık süreçtedir (bellek-servis turu), kancada
ASLA çalışmaz.

Kurallar:
- Yalnız `bellek extra kur` ile kurulmuş (kayıtta sürümü olan) paketler; kayıtsız klasörlere dokunulmaz.
- Katalogdaki kararlı `X.Y.Z` sürümü kurulu olandan SAYISAL olarak büyükse güncellenir; eşit, eski, ön sürüm
  (`1.2.0-rc1`) ve bozuk sürüm yok sayılır.
- Hedefte `.git` varsa (geliştirme kopyası) hiçbir şey yazılmaz.
- Önce yalnız ezilecek dosyaların yedeği alınır; kopyalama ya da doğrulama düşerse yedekten geri dönülür.
- Hedefi çalışma klasörü olan etkin systemd kullanıcı servisi yeniden başlatılır ve doğrulanır; açılmazsa dosyalar
  ve servis önceki sürüme döner. Telegram yönlendiricide süren işlerin izleme durumu (`durum.json`) okunabilir
  değilse güncelleme ertelenir.
- Yalnız resmi katalogdan (S-184); başka geliştiricinin paketi haber verilir, kurulması onay ister.
- Ağ yoksa sessizce atlanır. Başarı ve başarısızlık sürüm başına bir kez haber verilir (`mesajlar`).
- Kapatma: `guncelleme.json` içinde `"extra_otomatik": false`, `BELLEK_EXTRA=0` ya da `BELLEK_GUNCELLEME=0`.
"""

from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import _io, extra, guncelleme

SEMVER = re.compile(r"^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
TELEGRAM_PAKET = "telegram-yonlendirici"
AZAMI_DENEME = 3
YENIDEN_DENEME_SN = 3600
YENIDEN_BASLAT_BEKLEME_SN = 3


def _sayilar(s):
    m = SEMVER.match(s) if isinstance(s, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


def etkin() -> bool:
    """Varsayılan AÇIK. `extra_otomatik: false`, `BELLEK_EXTRA=0` ya da `BELLEK_GUNCELLEME=0` kapatır."""
    if os.environ.get("BELLEK_EXTRA", "").strip() == "0" or os.environ.get("BELLEK_GUNCELLEME", "").strip() == "0":
        return False
    try:
        d = json.loads(guncelleme._ayar_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not (isinstance(d, dict) and d.get("extra_otomatik") is False)


def _durum_yolu(root: Path) -> Path:
    return extra._dizin(root) / "oto.json"


def _durum(root: Path) -> dict:
    try:
        d = json.loads(_durum_yolu(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _calis(args, timeout=30):
    import subprocess
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, f"{type(e).__name__}"
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def _birim_dizini() -> Path:
    return Path.home() / ".config" / "systemd" / "user"


def _servisler(hedef: Path, birim_dizini: Path) -> list[str]:
    """Çalışma klasörü hedefin içinde olan kullanıcı servisleri."""
    out = []
    hedef = hedef.resolve()
    try:
        yollar = sorted(birim_dizini.glob("*.service"))
    except OSError:
        return out
    for y in yollar:
        try:
            for satir in y.read_text(encoding="utf-8", errors="replace").splitlines():
                if satir.strip().startswith("WorkingDirectory="):
                    w = Path(satir.split("=", 1)[1].strip().lstrip("-~")).resolve()
                    if w == hedef or hedef in w.parents:
                        out.append(y.name)
                    break
        except OSError:
            continue
    return out


def _telegram_durum_hazir() -> tuple[bool, str]:
    """Yönlendiricinin iş izleme durumu diskte okunabilir mi? (Yoksa süren iş de yoktur.)"""
    v = os.environ.get("YONLENDIRICI_DURUM_DIZINI")
    if v and os.path.isabs(v):
        d = Path(v)
    else:
        s = os.environ.get("XDG_STATE_HOME", "")
        d = (Path(s) if s and os.path.isabs(s) else Path.home() / ".local" / "state") / "telegram-yonlendirici"
    p = d / "durum.json"
    if not p.exists():
        return True, ""
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, "iş izleme durumu (durum.json) okunamadı"
    return (isinstance(v, dict), "" if isinstance(v, dict) else "iş izleme durumu bozuk")


def _dosyalar(kok: Path) -> list[Path]:
    out = []
    for p in sorted(kok.rglob("*")):
        rel = p.relative_to(kok)
        if ".git" in rel.parts or p.is_symlink() or not p.is_file():
            continue
        out.append(rel)
    return out


def _geri_al(hedef: Path, yedek: Path, eskiler: list[Path], yeniler: list[Path]) -> bool:
    ok = True
    for rel in eskiler:
        try:
            shutil.copyfile(yedek / rel, hedef / rel)
        except OSError:
            ok = False
    for rel in yeniler:
        try:
            (hedef / rel).unlink(missing_ok=True)
        except OSError:
            ok = False
    return ok


def _uygula(root: Path, ad: str, kaynak: Path, hedef: Path, eski_surum: str) -> tuple[bool, str, list, list, Path]:
    """Dosyaları yedekleyip kopyalar ve doğrular. Dönüş: (ok, neden, eskiler, yeniler, yedek). Hatada GERİ ALINMIŞTIR."""
    rels = _dosyalar(kaynak)
    if not rels:
        return False, "paket klasörü boş", [], [], Path()
    yedek = extra._dizin(root) / "yedek" / ad
    if yedek.exists():
        _io.rmtree(yedek)
    eskiler = [r for r in rels if (hedef / r).is_file()]
    yeniler = [r for r in rels if r not in eskiler]
    try:
        for rel in eskiler:
            (yedek / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(hedef / rel, yedek / rel)
        (yedek / ".surum").write_text(eski_surum + "\n", encoding="utf-8", newline="")
    except OSError as e:
        return False, f"yedek alınamadı ({type(e).__name__})", [], [], yedek
    try:
        for rel in rels:
            (hedef / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(kaynak / rel, hedef / rel)
        bozuk = [str(r) for r in rels if not filecmp.cmp(kaynak / r, hedef / r, shallow=False)]
        if bozuk:
            raise OSError(f"doğrulama düştü: {bozuk[0]}")
    except OSError as e:
        gerial = _geri_al(hedef, yedek, eskiler, yeniler)
        return False, f"kopyalanamadı ({type(e).__name__}); " + ("önceki sürüm geri yüklendi" if gerial
                                                                else "GERİ ALMA da tamamlanamadı, yedek: " + str(yedek)), \
            eskiler, yeniler, yedek
    return True, "", eskiler, yeniler, yedek


def _servis_yenile(birimler, calis, bekle, zorla: bool = False) -> tuple[bool, str]:
    """`zorla` (geri alma): servis yeni sürümle düşmüş olsa da önceki sürümle yeniden başlatılır."""
    for b in birimler:
        rc, _ = calis(["systemctl", "--user", "is-active", b], 30)
        if rc != 0 and not zorla:
            continue  # etkin değilse yeniden başlatılmaz
        rc, out = calis(["systemctl", "--user", "restart", b], 120)
        if rc != 0:
            return False, f"{b} yeniden başlatılamadı"
        for _ in range(2):
            bekle(YENIDEN_BASLAT_BEKLEME_SN)
            rc, out = calis(["systemctl", "--user", "is-active", b], 30)
            if rc != 0 or out.strip() != "active":
                return False, f"{b} yeni sürümle açılmadı ({out.strip()[:40] or 'durum yok'})"
    return True, ""


def calistir(root: Path, now: str, *, birim_dizini: Path | None = None, calis=None, bekle=time.sleep,
             simdi_saat: float | None = None) -> dict:
    """Bir tur. Dönüş: {durum, guncellenen[], basarisiz[], atlanan[], mesajlar[]}. Hiçbir zaman istisna fırlatmaz."""
    root = Path(root)
    calis = calis or _calis
    birim_dizini = Path(birim_dizini) if birim_dizini else _birim_dizini()
    saat = time.time() if simdi_saat is None else simdi_saat
    out = {"durum": "tamam", "guncellenen": [], "basarisiz": [], "atlanan": [], "mesajlar": []}
    if not etkin():
        out["durum"] = "kapali"
        return out
    try:
        kayitlar = {a: k for a, k in extra.kurulu_kayitlar(root).items()
                    if _sayilar(k.get("surum")) and Path(k["hedef"]).is_dir()}
        if not kayitlar:
            out["durum"] = "kurulu_yok"
            return out
        d = extra.hazirla(root, now, max_yas_saat=0)
        k = extra.katalog(root)
        if d.get("neden") == "ulaşılamadı" or k is None:
            out["durum"] = "ag_yok"  # sessiz: sonraki turda yeniden denenir
            return out
        durum = _durum(root)
        for ad, kayit in kayitlar.items():
            _paket(root, ad, kayit, k, durum, out, birim_dizini, calis, bekle, saat)
        try:
            extra._yaz(_durum_yolu(root), durum)
        except OSError:
            pass
    except Exception as e:  # noqa: BLE001 — arka plan işi çağıranı düşürmez; görünür uyarı
        out["durum"] = "hata"
        out["basarisiz"].append({"ad": "-", "neden": f"beklenmeyen hata: {type(e).__name__}"})
    return out


def _paket(root, ad, kayit, k, durum, out, birim_dizini, calis, bekle, saat) -> None:
    p = extra.bul(k.get("paketler") or [], ad)
    if p is None:
        return
    yeni, eski = p.get("surum"), kayit["surum"]
    if _sayilar(yeni) is None or _sayilar(yeni) <= _sayilar(eski):
        return
    if not extra.resmi() or kayit.get("kaynak"):
        # S-184: başka geliştiricinin deposundan gelen paket onaysız yenilenmez; sürüm başına bir kez haber verilir.
        out["atlanan"].append({"ad": ad, "neden": "kaynak resmi bellek-extra değil; onayınız gerekir"})
        if durum.setdefault("bildirilen", {}).get(ad) != yeni:
            durum["bildirilen"][ad] = yeni
            out["mesajlar"].append(f"Ek paketin yeni sürümü var: {ad} {eski} → {yeni}. Kaynağı resmi değil; kendiliğinden "
                                   f"kurulmadı. Onaylarsanız: ./bellek extra kur {ad} --guncelle")
        return
    hedef = Path(kayit["hedef"])
    if (hedef / ".git").exists():
        out["atlanan"].append({"ad": ad, "neden": "geliştirme kopyası (.git var); üzerine yazılmaz"})
        return
    h = durum.setdefault("hata", {}).get(ad)
    if h and h.get("surum") == yeni and (int(h.get("deneme", 0)) >= AZAMI_DENEME or saat < float(h.get("sonraki", 0))):
        return
    kaynak = (extra._depo(root) / p["yol"]).resolve()
    try:
        kaynak.relative_to(extra._depo(root).resolve())
    except ValueError:
        return
    if not kaynak.is_dir():
        return
    birimler = _servisler(hedef, birim_dizini)
    if ad == TELEGRAM_PAKET:
        hazir, neden = _telegram_durum_hazir()
        if not hazir:
            out["atlanan"].append({"ad": ad, "neden": f"ertelendi: {neden}; sonraki turda yeniden denenir"})
            return
    ok, neden, eskiler, yeniler, yedek = _uygula(root, ad, kaynak, hedef, eski)
    servis = ""
    if ok and birimler:
        sok, sneden = _servis_yenile(birimler, calis, bekle)
        if sok:
            servis = "yeniden başlatıldı"
        else:
            gerial = _geri_al(hedef, yedek, eskiler, yeniler)
            ac, _ = _servis_yenile(birimler, calis, bekle, zorla=True)  # önceki sürümle yeniden aç
            ok, neden = False, (f"{sneden}; " + ("önceki sürüm geri yüklendi" if gerial else "geri alma tamamlanamadı")
                                + ("" if ac else "; servis önceki sürümle de açılmadı, elle bakılmalı"))
    if ok:
        try:
            kk = extra.kurulu_kayitlar(root)
            extra._yaz(extra._kurulu_yolu(root), {**{a: v for a, v in kk.items()}, ad: {**kk[ad], "surum": yeni}})
        except OSError:
            pass
        durum.get("hata", {}).pop(ad, None)
        out["guncellenen"].append({"ad": ad, "eski": eski, "yeni": yeni, "servis": servis})
        if durum.setdefault("bildirilen", {}).get(ad) != yeni:
            durum["bildirilen"][ad] = yeni
            out["mesajlar"].append(f"Ek paket güncellendi: {ad} {eski} → {yeni}"
                                   + (f" (servis {servis})" if servis else "") + ".")
        from . import web_surucu
        if surucu := web_surucu.guncelleme_notu(root, ad):  # S-195: çalışan sürücü paketle birlikte değişmez
            out["mesajlar"].append(surucu)
        return
    h = durum.setdefault("hata", {}).get(ad) or {}
    deneme = int(h.get("deneme", 0)) + 1 if h.get("surum") == yeni else 1
    ilk = h.get("surum") != yeni
    durum["hata"][ad] = {"surum": yeni, "deneme": deneme, "sonraki": saat + YENIDEN_DENEME_SN, "neden": neden}
    out["basarisiz"].append({"ad": ad, "eski": eski, "yeni": yeni, "neden": neden, "deneme": deneme})
    if ilk:
        out["mesajlar"].append(f"Ek paket güncellemesi BAŞARISIZ: {ad} {eski} → {yeni}: {neden}. "
                               f"En çok {AZAMI_DENEME} kez yeniden denenir.")
