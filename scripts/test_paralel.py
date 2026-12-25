#!/usr/bin/env python3
"""Test takımını ayrı süreçlerde paralel koşar; seri `python3 -m unittest discover -t . -s tests` ile aynı testler.

Her birim (bir test modülü ya da ağır modülün bir sınıfı) yeni bir süreçte, kendi HOME, XDG_RUNTIME_DIR ve TMPDIR
diziniyle çalışır. HOME `/tmp` altında açılmaz: geçici dizindeki kasa başka davranır (tests/test_gecici_temizlik.py).

Test sessizce kaybolmaz. Önce ayrı bir süreç bütün testleri keşfeder; koşan testler bu listeyle karşılaştırılır.
Eksik, fazla, yinelenen ya da sonuçsuz test, çöken ya da süresi dolan işçi ve içe aktarma hatası koşuyu düşürür.

Kullanım: python3 scripts/test_paralel.py [-j N] [--kok AĞAÇ] [--seri] [--sonuc DOSYA] [modül ...]
Çıkış: 0 hepsi geçti, 1 düşen/eksik/çöken var, 2 kullanım hatası, 130 kesildi (Ctrl-C).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from collections import Counter
from pathlib import Path

VARSAYILAN_ISCI = 8
ZAMAN_ASIMI = 900
# Ağırlık sırası: sonuç birden çok kez bildirilirse (alt testler) en kötüsü kalır.
SONUCLAR = ("ok", "beklenen-düşüş", "atlandı", "beklenmeyen-başarı", "düştü", "hata")
GECEN = {"ok", "beklenen-düşüş", "atlandı"}
# En uzun modüller, uzundan kısaya (ölçüldü, 2026-12-25). Önce başlar ve sınıflara bölünür.
AGIR_MODULLER = tuple("tests.test_" + ad for ad in (
    "kurulum_uctan_uca", "derleme", "adapters", "holdout6", "guard", "senkron_dalli", "arama_karsilastir",
    "kanca_hizli", "devir", "onbellek", "cli", "history", "s167", "agy", "layout", "senkron", "gece",
    "devir_worktree", "otosenkron", "uzak_onay", "platform_io"))
# Yükten yanlış düşen sınıflar: ötekiler bittikten sonra, yalnız birbirleriyle koşar. OpenCode eklentisi her kancayı 6 sn
# sonra bırakır; 12 işçide bir kancanın 0,2 sn'lik işi 2,6 sn işlemci sırası bekledi. test_step_handoff ardışık ~30 kanca
# çalıştırır ve 90 sn sınırını aştı; kart testi boş kart aldı.
SAKIN_ISCI = 2
YALNIZ_SINIFLAR = ("tests.test_adapters.NodeAdapters", "tests.test_onbellek.OpenCodePluginEntries")
# İşçinin komut satırında yol yoktur (`python -m unittest` gibi): `bellek devret --durdur` süreci komut satırında CLI
# adını arayarak tanır; "claude" geçen bir yol, işçiyi kendi testine öldürtüyordu. Görev ortamdan gelir, hemen silinir.
ISCI_KODU = """import os
p, g = os.environ.pop("BELLEK_PARALEL_BETIK"), {"__name__": "bellek_test_paralel"}
exec(compile(open(p, encoding="utf-8").read(), p, "exec"), g)
raise SystemExit(g["_isci"](os.environ.pop("BELLEK_PARALEL_GOREV")))"""


# --- İşçi süreç -------------------------------------------------------------------------------------------------------

class _Yukleyici(unittest.TestLoader):
    """Her testi geldiği modülle işaretler: başka modülden alınan sınıfın kimliği iki modülde de aynıdır."""

    def loadTestsFromModule(self, module, *args, **kw):
        suite = super().loadTestsFromModule(module, *args, **kw)
        for t in _duz(suite):
            t._tp_modul = module.__name__
        return suite


def _duz(suite):
    for t in suite:
        if isinstance(t, unittest.TestSuite):
            yield from _duz(t)
        else:
            yield t


def _sinif(t) -> str:
    return f"{type(t).__module__}.{type(t).__qualname__}"


def _yukle(desen: str = "test*.py"):
    suite = _Yukleyici().discover("tests", pattern=desen, top_level_dir=".")
    for t in _duz(suite):
        if not hasattr(t, "_tp_modul"):  # içe aktarma hatası ya da modül düzeyi SkipTest: adı modülün adıdır
            t._tp_modul = t._testMethodName
    return suite


def _isci(gorev_yolu: str) -> int:
    gorev = json.loads(Path(gorev_yolu).read_text(encoding="utf-8"))
    os.chdir(gorev["kok"])
    sys.path[0] = gorev["kok"]  # `python -m unittest` gibi: ağacın kökü
    akis = open(gorev["olay"], "a", encoding="utf-8", buffering=1)

    def yaz(**olay):
        akis.write(json.dumps(olay, ensure_ascii=True) + "\n")

    modul, sinif = gorev.get("modul"), gorev.get("sinif")
    suite = _yukle(modul.rpartition(".")[2] + ".py" if modul else "test*.py")
    if modul:
        suite = unittest.TestSuite(t for t in _duz(suite) if t._tp_modul == modul and sinif in (None, _sinif(t)))
    testler = list(_duz(suite))
    for no, t in enumerate(testler):
        t._tp_no = no
    yaz(tur="liste", testler=[[t._tp_modul, _sinif(t), t.id()] for t in testler])
    if gorev["kesif"]:
        yaz(tur="bitti")
        return 0
    del testler

    class Kayit(unittest.TextTestResult):
        def _bildir(self, test, sonuc, metin=""):
            test = getattr(test, "test_case", test)  # alt test -> asıl test
            no = getattr(test, "_tp_no", None)
            yaz(tur="sonuc", no=no, ad=test.id(), sonuc=sonuc, metin=metin)

        def startTest(self, test):
            yaz(tur="basla", no=test._tp_no, zaman=time.time())
            super().startTest(test)

        def stopTest(self, test):
            super().stopTest(test)
            yaz(tur="son", no=test._tp_no, zaman=time.time())

        def addSuccess(self, test):
            super().addSuccess(test)
            self._bildir(test, "ok")

        def addFailure(self, test, err):
            super().addFailure(test, err)
            self._bildir(test, "düştü", self.failures[-1][1])

        def addError(self, test, err):
            super().addError(test, err)
            self._bildir(test, "hata", self.errors[-1][1])

        def addSkip(self, test, reason):
            super().addSkip(test, reason)
            self._bildir(test, "atlandı", str(reason))

        def addExpectedFailure(self, test, err):
            super().addExpectedFailure(test, err)
            self._bildir(test, "beklenen-düşüş")

        def addUnexpectedSuccess(self, test):
            super().addUnexpectedSuccess(test)
            self._bildir(test, "beklenmeyen-başarı")

        def addSubTest(self, test, subtest, err):
            super().addSubTest(test, subtest, err)
            if err is not None:
                dustu = issubclass(err[0], test.failureException)
                kayit = self.failures if dustu else self.errors
                self._bildir(test, "düştü" if dustu else "hata", f"{subtest}\n{kayit[-1][1]}")

    unittest.TextTestRunner(verbosity=0, resultclass=Kayit, warnings=None if sys.warnoptions else "default").run(suite)
    yaz(tur="bitti")
    return 0


# --- Yönetici ---------------------------------------------------------------------------------------------------------

def _sil(yol: Path) -> bool:
    """Dizini siler; test yazma iznini kaldırmışsa geri açıp yeniden dener. Kalan varsa False."""
    for _ in range(3):
        shutil.rmtree(yol, ignore_errors=True)
        if not os.path.lexists(yol):
            return True
        for kok, _dizinler, _dosyalar in os.walk(yol):
            try:
                os.chmod(kok, 0o700)
            except OSError:
                pass
        time.sleep(0.1)
    return False


class _Birim:
    """Bir işçi sürecin işi: tek modül, modülün tek sınıfı ya da (modul=None) bütün takım."""

    def __init__(self, ad, modul=None, sinif=None, beklenen=(), kesif=False):
        self.ad, self.modul, self.sinif, self.kesif = ad, modul, sinif, kesif
        self.beklenen = list(beklenen)  # [modül, sınıf, kimlik]
        self.surec = None
        self.sure = 0.0

    def baslat(self, kok: Path, gecici: Path, ev: Path, no: int):
        self.dizin, self.ev = gecici / str(no), ev / str(no)
        tmp, xdg = self.dizin / "t", self.dizin / "x"
        for d in (self.dizin, self.ev, tmp, xdg):
            d.mkdir(mode=0o700)
        self.olay, self.gunluk = self.dizin / "olay.jsonl", self.dizin / "gunluk.txt"
        gorev = self.dizin / "gorev.json"
        gorev.write_text(json.dumps({"kok": str(kok), "modul": self.modul, "sinif": self.sinif, "kesif": self.kesif,
                                     "olay": str(self.olay)}), encoding="utf-8")
        cevre = {**os.environ, "HOME": str(self.ev), "XDG_RUNTIME_DIR": str(xdg), "TMPDIR": str(tmp),
                 "BELLEK_PARALEL_BETIK": str(Path(__file__).resolve()), "BELLEK_PARALEL_GOREV": str(gorev)}
        if os.name == "nt":
            cevre.update(USERPROFILE=str(self.ev), TEMP=str(tmp), TMP=str(tmp))
        self.basladi = time.monotonic()
        with open(self.gunluk, "wb") as g:
            self.surec = subprocess.Popen([sys.executable, "-B", "-c", ISCI_KODU], cwd=kok, env=cevre,
                                          stdin=subprocess.DEVNULL, stdout=g, stderr=g, start_new_session=True)

    def durdur(self):
        """İşçiyi ve onun süreç grubundaki alt süreçleri öldürür."""
        if self.surec is None or self.surec.poll() is not None:
            return
        try:
            if os.name == "nt":
                self.surec.kill()
            else:
                os.killpg(self.surec.pid, signal.SIGKILL)  # yeni oturum: grup kimliği = işçinin PID'i
        except ProcessLookupError:
            pass
        self.surec.wait()

    def olaylar(self) -> list:
        out = []
        if self.olay.exists():
            for satir in self.olay.read_text(encoding="utf-8").splitlines():
                try:
                    out.append(json.loads(satir))
                except ValueError:  # çöken işçinin yarım satırı
                    pass
        return out

    def gunluk_sonu(self, satir=60) -> str:
        return "\n".join(self.gunluk.read_text(encoding="utf-8", errors="replace").splitlines()[-satir:])


def _degerlendir(birim: _Birim, asildi: bool):
    """(satırlar, sorunlar): satır = [modül, kimlik, sonuç, neden, süre]; sorun = koşuyu düşüren metin."""
    olaylar, sorunlar = birim.olaylar(), []
    liste = next((o["testler"] for o in olaylar if o["tur"] == "liste"), None)
    bitti = any(o["tur"] == "bitti" for o in olaylar)
    durum, metinler, bas, son, tutucu, kosan = {}, {}, {}, {}, [], Counter()
    for o in olaylar:
        no = o.get("no")
        if o["tur"] == "basla":
            kosan[no] += 1
            bas[no] = o["zaman"]
        elif o["tur"] == "son":
            son[no] = o["zaman"]
        elif o["tur"] == "sonuc" and no is None:  # setUpClass/setUpModule/tearDown... testin kendisi değil
            tutucu.append(o)
        elif o["tur"] == "sonuc":
            durum[no] = max(durum.get(no, "ok"), o["sonuc"], key=SONUCLAR.index)
            if o["metin"]:
                metinler.setdefault(no, []).append(o["metin"])

    def ad(no):
        return liste[no][2] if liste and no is not None else "?"

    if asildi or birim.surec.returncode != 0 or not bitti:
        suren = [ad(no) for no in kosan if no not in son]
        neden = "süresi doldu, durduruldu" if asildi else f"çöktü ya da yarıda kaldı (çıkış {birim.surec.returncode})"
        sorunlar.append(f"İŞÇİ {birim.ad}: {neden}; o anda koşan: {', '.join(suren) or '-'}\n{birim.gunluk_sonu()}")
    for o in tutucu:
        if o["sonuc"] != "atlandı":
            sorunlar.append(f"HATA {o['ad']}\n{o['metin']}")

    beklenen = Counter(tuple(b) for b in birim.beklenen)
    bulunan = Counter(tuple(b) for b in liste or ())
    satirlar = []
    for (modul, _s, kimlik), n in (beklenen - bulunan).items():
        sorunlar.append(f"EKSİK {kimlik} [{modul}]: keşifte vardı, işçide yüklenmedi ({n})")
        satirlar += [[modul, kimlik, "eksik", "", 0.0]] * n
    for (modul, _s, kimlik), n in (bulunan - beklenen).items():
        sorunlar.append(f"FAZLA {kimlik} [{modul}]: keşifte yoktu ya da yinelendi ({n})")
    for no, (modul, sinif, kimlik) in enumerate(liste or ()):
        sonuc, neden = durum.get(no), "\n".join(metinler.get(no, ()))
        if not kosan[no]:
            # setUpClass/setUpModule atladıysa ya da düştüyse unittest testleri hiç başlatmaz: sonuç oradan gelir.
            o = next((o for o in tutucu if o["ad"] in (f"setUpClass ({sinif})", f"setUpModule ({modul})")), None)
            if o:
                sonuc, neden = o["sonuc"], o["metin"]
            else:
                sonuc = "eksik"
                sorunlar.append(f"EKSİK {kimlik} [{modul}]: koşmadı")
        elif kosan[no] > 1:
            sorunlar.append(f"YİNELENEN {kimlik} [{modul}]: {kosan[no]} kez koştu")
        elif sonuc is None:
            sonuc = "sonuçsuz"
            sorunlar.append(f"SONUÇSUZ {kimlik} [{modul}]")
        if kosan[no] and sonuc not in GECEN and sonuc != "sonuçsuz":
            sorunlar.append(f"{sonuc.upper()} {kimlik} [{modul}]\n{neden}")
        satirlar.append([modul, kimlik, sonuc, neden if sonuc == "atlandı" else "",
                         max(0.0, son.get(no, 0) - bas.get(no, 0)) if no in son else 0.0])
    return satirlar, sorunlar


def _planla(testler: list, kok: Path) -> tuple:
    """(paralel, yalnız) birim listeleri. Ağır modüller önce ve sınıf sınıf, ötekiler dosya boyuna göre büyükten
    küçüğe: uzun iş sona kalıp işçileri boşta bekletmesin. Liste eskirse yalnız süre uzar, sonuç değişmez."""
    birimler: dict = {}
    for t in testler:
        modul, sinif, _kimlik = t
        ayri = modul in AGIR_MODULLER or sinif in YALNIZ_SINIFLAR
        anahtar = (modul, sinif if ayri else None)
        if anahtar not in birimler:
            birimler[anahtar] = _Birim(sinif if ayri else modul, *anahtar)
        birimler[anahtar].beklenen.append(t)

    def sira(b):
        dosya = kok / (b.modul.replace(".", "/") + ".py")
        agir = AGIR_MODULLER.index(b.modul) if b.modul in AGIR_MODULLER else len(AGIR_MODULLER)
        return agir, -(dosya.stat().st_size if dosya.exists() else 0), b.ad

    sirali = sorted(birimler.values(), key=sira)
    yalniz = [b for b in sirali if b.sinif in YALNIZ_SINIFLAR]
    return [b for b in sirali if b.sinif not in YALNIZ_SINIFLAR], yalniz


def _kos(birimler: list, isci: int, zaman_asimi: float, kok: Path, gecici: Path, ev: Path, bitince) -> None:
    """Birimleri en çok `isci` süreçle koşar. Her çıkışta (Ctrl-C dahil) kendi işçilerini durdurur."""
    bekleyen, suren = list(birimler), []
    try:
        while bekleyen or suren:
            while bekleyen and len(suren) < isci:
                b = bekleyen.pop(0)
                _kos.no += 1
                suren.append(b)
                b.baslat(kok, gecici, ev, _kos.no)
            for b in list(suren):
                asildi = b.surec.poll() is None and time.monotonic() - b.basladi > zaman_asimi
                if asildi:
                    b.durdur()
                elif b.surec.returncode is None:
                    continue
                b.sure = time.monotonic() - b.basladi
                suren.remove(b)
                bitince(b, asildi)
                for d in (b.dizin, b.ev):
                    if not _sil(d):
                        print(f"uyarı: geçici dizin silinemedi: {d}", file=sys.stderr)
            time.sleep(0.02)
    finally:
        for b in suren:
            b.durdur()


_kos.no = 0


def _ev_koku(istenen) -> Path:
    """HOME'ların üst dizini. Geçici dizindeyse durur; `--ev-koku` ile açıkça istenmişse yalnız uyarır."""
    ust = Path(istenen) if istenen else Path.home() / ".cache"
    ust.mkdir(parents=True, exist_ok=True)
    ust = ust.resolve()
    gecici = {"/tmp", "/var/tmp", "/dev/shm", tempfile.gettempdir()}
    if os.name != "nt" and any(ust.is_relative_to(Path(g).resolve()) for g in gecici):
        metin = f"HOME geçici dizin altında ({ust}); bellek testlerinden bir bölümü yanlış düşer"
        print(f"{'uyarı' if istenen else 'HATA'}: {metin}. --ev-koku ile başka dizin verin.", file=sys.stderr)
        if not istenen:
            raise SystemExit(2)
    return Path(tempfile.mkdtemp(prefix="bellek-paralel-", dir=ust))


def _yaz_sonuc(yol: str, satirlar: list) -> None:
    metin = []
    for modul, kimlik, sonuc, neden, _sure in satirlar:
        ek = "" if kimlik.startswith(modul + ".") else f" [{modul}]"
        metin.append("\t".join((kimlik + ek, sonuc, " ".join(neden.split()))).rstrip("\t"))
    Path(yol).write_text("\n".join(sorted(metin)) + "\n", encoding="utf-8")


def _yonet(a, gecici: Path, ev: Path) -> int:
    kok, basla = Path(a.kok).resolve(), time.monotonic()
    kesif = _Birim("keşif", kesif=True)
    durum = {}
    _kos([kesif], 1, a.zaman_asimi, kok, gecici, ev,
         lambda b, asildi: durum.update(asildi=asildi, olaylar=b.olaylar(), gunluk=b.gunluk_sonu()))
    if durum["asildi"] or kesif.surec.returncode or not any(o["tur"] == "bitti" for o in durum["olaylar"]):
        print(f"HATA: test keşfi tamamlanmadı (çıkış {kesif.surec.returncode})\n{durum['gunluk']}")
        return 1
    testler = next(o["testler"] for o in durum["olaylar"] if o["tur"] == "liste")
    if a.modul:
        istenen = {m if m.startswith("tests.") else f"tests.{m}" for m in a.modul}
        yok = istenen - {t[0] for t in testler}
        if yok:
            print(f"HATA: modül yok: {', '.join(sorted(yok))}")
            return 2
        testler = [t for t in testler if t[0] in istenen]
    if not testler:
        print("HATA: hiç test bulunmadı")
        return 1

    if a.seri:
        birimler, yalniz, isci = [_Birim("seri", beklenen=testler)], [], 1
    else:
        (birimler, yalniz), isci = _planla(testler, kok), a.j
    satirlar, sorunlar = [], []

    def bitince(b, asildi):
        s, p = _degerlendir(b, asildi)
        satirlar.extend(s)
        sorunlar.extend(p)
        for x in p:
            print(f"{'=' * 70}\n{x}", flush=True)

    asim = float("inf") if a.seri else a.zaman_asimi
    _kos(birimler, isci, asim, kok, gecici, ev, bitince)
    _kos(yalniz, min(SAKIN_ISCI, isci), asim, kok, gecici, ev, bitince)
    birimler = birimler + yalniz

    # Son denetim bütün koşu üzerinden: bir birim plana hiç girmemişse de görünür.
    fark = Counter((t[0], t[2]) for t in testler)
    fark.subtract(Counter((s[0], s[1]) for s in satirlar))
    for (modul, kimlik), n in fark.items():
        if n:
            sorunlar.append(f"{'EKSİK' if n > 0 else 'YİNELENEN'} {kimlik} [{modul}]: keşif ile koşu farkı {n}")
            print(f"{'=' * 70}\n{sorunlar[-1]}")

    if a.sonuc:
        _yaz_sonuc(a.sonuc, satirlar)
    if a.ayrinti:
        for b in sorted(birimler, key=lambda b: -b.sure)[:20]:
            print(f"{b.sure:7.1f} sn  {b.ad}")
        for modul, kimlik, _s, _n, sure in sorted(satirlar, key=lambda s: -s[4])[:20]:
            print(f"{sure:7.1f} sn  {kimlik}")
    atlanan = Counter(" ".join(s[3].split()) for s in satirlar if s[2] == "atlandı")
    for neden, n in atlanan.most_common():
        print(f"atlandı {n}: {neden or '(neden yok)'}")
    sayim = Counter(s[2] for s in satirlar)
    if sorunlar:
        print("\nDüşüren sorunlar:")
        for x in sorunlar:
            print("  " + x.splitlines()[0])
    print(f"\n{len(testler)} test keşfedildi, {len(satirlar)} sonuç: "
          + ", ".join(f"{sayim[s]} {s}" for s in sorted(sayim, key=lambda s: -sayim[s])))
    print(f"{len(birimler)} birim, {isci} işçi, {time.monotonic() - basla:.1f} sn: {'BAŞARISIZ' if sorunlar else 'OK'}")
    return 1 if sorunlar else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Test takımını ayrı süreçlerde paralel koşar.")
    ap.add_argument("modul", nargs="*", help="yalnız bu modüller (örn. test_cli); verilmezse bütün takım")
    ap.add_argument("-j", type=int, default=min(VARSAYILAN_ISCI, os.cpu_count() or 1), help="işçi sayısı (%(default)s)")
    ap.add_argument("--kok", default=str(Path(__file__).resolve().parent.parent), help="sınanacak ağaç")
    ap.add_argument("--seri", action="store_true", help="tek süreçte, unittest sırasıyla (karşılaştırma için)")
    ap.add_argument("--sonuc", help="test kimliği -> sonuç eşlemesini bu dosyaya yaz")
    ap.add_argument("--zaman-asimi", type=float, default=ZAMAN_ASIMI, help="birim başına saniye (%(default)s)")
    ap.add_argument("--ev-koku", help="geçici HOME dizinlerinin üst dizini (varsayılan ~/.cache)")
    ap.add_argument("-v", "--ayrinti", action="store_true", help="en uzun birimleri de yaz")
    a = ap.parse_args(argv)
    if a.j < 1:
        ap.error("-j en az 1 olmalı")
    if not (Path(a.kok) / "tests").is_dir():
        ap.error(f"tests dizini yok: {a.kok}")
    if a.seri and a.modul:
        ap.error("--seri bütün takımı koşar; modül verilemez")

    def kes(_sig, _frame):
        raise KeyboardInterrupt

    for s in (signal.SIGINT, signal.SIGTERM):
        signal.signal(s, kes)
    gecici = ev = None
    try:
        gecici = Path(tempfile.mkdtemp(prefix="bp-"))  # kısa ad: Unix soket yolu 108 baytı aşamaz
        ev = _ev_koku(a.ev_koku)
        return _yonet(a, gecici, ev)
    except KeyboardInterrupt:
        print("\nkesildi; işçiler durduruldu", file=sys.stderr)
        return 130
    finally:
        for s in (signal.SIGINT, signal.SIGTERM):
            signal.signal(s, signal.SIG_IGN)  # temizlik yarıda kesilmesin
        for d in (gecici, ev):
            if d is not None and not _sil(d):
                print(f"uyarı: geçici dizin silinemedi: {d}", file=sys.stderr)


if __name__ == "__main__":
    sys.exit(main())
