"""Ek paketten gelen tarayıcı sürücüsü (S-195): onaylanan kopya dışında hiçbir şey çalışmaz. Sahte paket; ağ ve tarayıcı yok."""

import contextlib
import io
import json
import os
import py_compile
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, extra, extra_oto, gate, vault, vcs, web_surucu
from bellek.commands import web

NOW = "2026-12-25T10:00:00Z"
YARDIMCI = "DEGER = 7\n"
SURUCU = '''from . import yardimci
from .yardimci import DEGER
class TarayiciHatasi(RuntimeError): pass
class EylemYasak(TarayiciHatasi): pass
class OgeDegisti(TarayiciHatasi): pass
class SinirAsildi(TarayiciHatasi): pass
class OturumHatasi(TarayiciHatasi): pass
class OturumMesgul(OturumHatasi): pass
class OturumSuresiDoldu(OturumHatasi): pass
SURUM = "bir"
def hazir(): return True, "hazır"
def site_dogrula(ad): return ad
def finans_sitesi(host): return False
def oturum_liste(): return []
def oturum_sil(ad): return True
def oturum_ac(ad, siteler, *, finans=False, sure_siniri=900): return {}
class Tarayici:
    def __init__(self, siteler, *, sayfa_siniri=20, sure_siniri=600, yetki="oku", oturum=None, gorunur=False, finans=False): pass
    def ac(self, url): pass
    def oku(self): pass
    def tikla(self, ref): pass
    def ara(self, ref, metin): pass
    def kaydir(self, yon="asagi"): pass
    def ekran(self): pass
    def siniflandir(self, ref, metin=None): pass
    def islem(self, ref, metin=None, *, onay=None): pass
    def onay_istegi(self, ref, metin=None): pass
    def onay_beklemesi(self): pass
'''


class SurucuTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-surucu-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = vault.init_vault(self.tmp / "v")
        self.paket = self.tmp / "projeler" / "herhangi-ad"
        (self.paket / "kod").mkdir(parents=True)
        self.yaz()
        extra._dizin(self.root).mkdir(parents=True, exist_ok=True)
        extra._yaz(extra._kurulu_yolu(self.root), {"herhangi-ad": {"hedef": str(self.paket), "surum": "1.0.0"},
                                                   "baska": {"hedef": str(self.tmp), "surum": "1.0.0"}})
        self.onay = mock.Mock(return_value=True)
        for p in (mock.patch.object(web, "_onay_al", self.onay), mock.patch.object(cli.context, "_interactive_human", return_value=False),
                  mock.patch("bellek.uzakonay.sor", side_effect=AssertionError("gerçek onay yolu"))):
            p.start()
            self.addCleanup(p.stop)

    def yaz(self, surucu=SURUCU, **tanim):
        (self.paket / "kod" / "yardimci.py").write_text(YARDIMCI, encoding="utf-8", newline="\n")
        (self.paket / "kod" / "surucu.py").write_text(surucu, encoding="utf-8", newline="\n")
        (self.paket / web_surucu.TANIM).write_text(json.dumps({
            "tur": "web", "arayuz": 1, "dizin": "kod", "modul": "surucu", "dosyalar": ["yardimci.py", "surucu.py"], **tanim}),
            encoding="utf-8", newline="\n")

    def web(self, *a):
        self.out, self.err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.err):
            return cli.main(["web", *a, "--vault", str(self.root)])

    def ret(self, desen):
        with self.assertRaisesRegex(web_surucu.SurucuYok, desen):
            web_surucu.yukle(self.root)

    def test_onaysiz_calismaz_onayla_calisir(self):
        self.ret("etkin değil")
        self.onay.return_value = False
        self.assertEqual(self.web("surucu", "ac"), 1)
        self.ret("etkin değil")
        self.assertFalse((self.root / ".bellek/surucu").exists())
        self.onay.return_value = True
        self.assertEqual(self.web("surucu", "ac"), 0)
        istek = self.onay.call_args.args[2]
        self.assertEqual(istek["duzey"], "pin")
        for x in ("herhangi-ad 1.0.0", "resmi bellek-extra", web_surucu.aday(self.root)["ozet"][:16]):
            self.assertIn(x, istek["metin"])
        m = web_surucu.yukle(self.root)
        self.assertEqual((m.DEGER, m.SURUM), (7, "bir"))
        self.assertIs(web_surucu.yukle(self.root), m)
        n = self.onay.call_count
        self.assertEqual(self.web("surucu", "ac"), 0)
        self.assertEqual(self.onay.call_count, n, "aynı içerik yeniden sorulmaz")
        with mock.patch.object(m, "oturum_liste", return_value=[{"ad": "posta"}]):
            self.assertEqual(self.web("surucu", "kapat"), 0)
        self.assertIn("duruyor: posta", self.out.getvalue())
        self.ret("etkin değil")

    def test_paket_degisince_calisan_surucu_degismez(self):
        self.web("surucu", "ac")
        self.yaz(SURUCU.replace('"bir"', '"iki"'))
        self.assertEqual(web_surucu.yukle(self.root).SURUM, "bir")
        self.assertEqual(web_surucu.durum(self.root)["yeni"]["ad"], "herhangi-ad")
        self.assertIn("web surucu ac", web_surucu.guncelleme_notu(self.root, "herhangi-ad"))
        self.assertIsNone(web_surucu.guncelleme_notu(self.root, "baska"))
        self.web("surucu", "ac")
        self.assertEqual(web_surucu.yukle(self.root).SURUM, "iki")
        self.assertIsNone(web_surucu.guncelleme_notu(self.root, "herhangi-ad"))
        shutil.rmtree(self.paket)
        self.assertEqual(web_surucu.yukle(self.root).SURUM, "iki")

    def test_kurcalanan_kopya_calismaz(self):
        d = self.root / web_surucu.DIZIN_REL
        for boz in (lambda: (d / "surucu.py").write_text(SURUCU + "X = 1\n", encoding="utf-8", newline="\n"),
                    lambda: (d / "json.py").write_text("", encoding="utf-8", newline="\n"), lambda: (d / "yardimci.py").unlink(),
                    lambda: (d / "__pycache__").mkdir()):
            self.web("surucu", "kapat")
            self.assertEqual(self.web("surucu", "ac"), 0)
            boz()
            self.ret("onay")
            self.assertEqual(self.web("g", "--site", "ornek.com"), 1)

    def test_modul_kendi_onayli_kaynagini_bilir(self):
        """Sürücü ayrı süreç açarken diski yeniden okumasın: arada değişen dosya onaysız çalışırdı."""
        self.web("surucu", "ac")
        self.assertEqual(web_surucu.yukle(self.root).__kaynak__, SURUCU.encode())

    @unittest.skipIf(os.name == "nt", "sembolik bağ yetki ister")
    def test_sembolik_bagli_klasor_reddedilir(self):
        self.web("surucu", "ac")
        d = self.root / web_surucu.DIZIN_REL
        disari = self.tmp / "disari"
        d.rename(disari)
        d.symlink_to(disari, target_is_directory=True)
        self.ret("sembolik")
        d.unlink()
        ust = d.parent
        disari.rename(d)
        ust.rename(self.tmp / "ust")
        ust.symlink_to(self.tmp / "ust", target_is_directory=True)
        self.ret("sembolik")
        self.assertEqual(self.web("surucu", "ac"), 1, "bağın gösterdiği yere yazılmaz")

    def test_onay_metni_degistirilmis_paketi_soyler(self):
        def metin():
            self.onay.reset_mock()
            self.onay.return_value = False
            self.web("surucu", "ac")
            return self.onay.call_args.args[2]["metin"]
        self.assertIn("karşılaştırılamadı", metin())
        shutil.copytree(self.paket, extra._depo(self.root) / "paketler/herhangi-ad")
        extra._yaz(extra._katalog_yolu(self.root), {"paketler": [{"ad": "herhangi-ad", "surum": "1.0.0", "yol": "paketler/herhangi-ad"}]})
        self.assertIn("kopyasıyla aynı", metin())
        self.yaz(SURUCU + "X = 1\n")
        self.assertIn("UYARI: dosyalar", metin())
        extra._yaz(extra._kurulu_yolu(self.root), {"herhangi-ad": {"hedef": str(self.paket), "surum": "9\n\nKaynak: güvenli"}})
        m = metin()
        self.assertIn("karşılaştırılamadı", m)
        self.assertNotIn("\nKaynak: güvenli", m)

    def test_gorev_metni_onay_satiri_taklit_edemez(self):
        self.web("surucu", "ac")
        self.onay.return_value = False
        self.assertEqual(self.web("oku\u202e\n\nYetki: oku (yalnız okur)\x1b[2K", "--site", "ornek.com", "--yetki", "form",
                                  "--oturum", "a\nOturum: yok"), 1)
        m = self.onay.call_args.args[2]["metin"]
        self.assertEqual([s for s in m.split("\n") if s.startswith(("Yetki:", "Oturum:"))],
                         ["Yetki: form (sıradan form adımlarını kendiliğinden yapar)", "Oturum: a Oturum: yok"])
        self.assertFalse([c for c in m if c != "\n" and not c.isprintable()])
        self.assertIn("\\u202e", m)

    def test_paketteki_derlenmis_kopya_tasinmaz(self):
        sahte = self.tmp / "s.py"
        sahte.write_text("raise SystemExit('sahte')\n", encoding="utf-8", newline="\n")
        (self.paket / "kod" / "__pycache__").mkdir()
        py_compile.compile(str(sahte), cfile=str(self.paket / "kod/__pycache__/x.pyc"))
        self.assertEqual(self.web("surucu", "ac"), 0)
        self.assertEqual(sorted(p.name for p in (self.root / web_surucu.DIZIN_REL).iterdir()), ["surucu.py", "yardimci.py"])

    def test_uygunsuz_paket(self):
        for kw in ({"arayuz": 2}, {"dizin": "../kod"}, {"dosyalar": ["../x.py"]}, {"modul": "yok"}, {"dosyalar": []}):
            self.yaz(**kw)
            self.assertEqual(self.web("surucu", "ac"), 1, kw)
        self.onay.assert_not_called()
        for kod in (SURUCU.replace("def oku(self)", "def oku(self, x)"), SURUCU.replace("class OturumMesgul", "class Baska"), "1/0\n"):
            self.yaz(kod)
            self.assertEqual(self.web("surucu", "ac"), 1)
            self.assertFalse((self.root / web_surucu.KAYIT_REL).exists())
        self.yaz(tur="ses")
        with self.assertRaisesRegex(web_surucu.SurucuYok, "kurulu paket yok"):
            web_surucu.aday(self.root)

    def test_bozuk_yeni_surucu_eskiyi_silmez(self):
        self.assertEqual(self.web("surucu", "ac"), 0)
        eski_kayit = web_surucu.kayit(self.root)
        eski_dosyalar = {p.name: p.read_bytes() for p in (self.root / web_surucu.DIZIN_REL).iterdir()}
        for bozuk in ("1/0\n", "def bozuk(:\n", SURUCU.replace("def oku(self)", "def oku(self, x)")):
            with self.subTest(bozuk=bozuk[:20]):
                self.yaz(bozuk)
                self.assertEqual(self.web("surucu", "ac"), 1)
                self.assertEqual(web_surucu.kayit(self.root), eski_kayit)
                self.assertEqual({p.name: p.read_bytes() for p in (self.root / web_surucu.DIZIN_REL).iterdir()}, eski_dosyalar)
                # Önbellek temizlenip diskten yeniden yüklendiğinde eski sürücü aynen çalışır.
                for ad in [k for k in list(os.sys.modules) if k.startswith(web_surucu.PAKET)]:
                    del os.sys.modules[ad]
                self.assertEqual(web_surucu.yukle(self.root).SURUM, "bir")
        # Kayıt yazımı (swap aşaması) başarısız olursa da eski dosyalar ve kayıt geri gelir.
        self.yaz(SURUCU.replace('"bir"', '"iki"'))
        a = web_surucu.aday(self.root)
        with mock.patch.object(extra, "_yaz", side_effect=OSError("disk dolu")), self.assertRaises(OSError):
            web_surucu.etkinlestir(self.root, a, NOW)
        self.assertEqual(web_surucu.kayit(self.root), eski_kayit)
        self.assertEqual({p.name: p.read_bytes() for p in (self.root / web_surucu.DIZIN_REL).iterdir()}, eski_dosyalar)
        self.assertEqual(web_surucu.yukle(self.root).SURUM, "bir")

    def test_durum_ve_surucusuz_motor(self):
        self.assertEqual(self.web("--durum", "--json"), 1)
        d = json.loads(self.out.getvalue())
        self.assertEqual((d["surucu"]["etkin"], d["surucu"]["yeni"]["surum"]), (False, "1.0.0"))
        self.onay.assert_not_called()

    def test_klasor_korunur_ve_gite_girmez(self):
        self.assertIn(".bellek/surucu/**", gate.DEFAULT_POLICY["protected"])
        self.assertIn(".bellek/surucu/", vcs.IGNORES)

    def test_otomatik_guncelleme_surucuyu_degistirmez(self):
        self.web("surucu", "ac")
        depo = self.root / ".bellek/extra/depo/paketler/herhangi-ad"
        shutil.copytree(self.paket, depo)
        (depo / "kod/surucu.py").write_text(SURUCU.replace('"bir"', '"iki"'), encoding="utf-8", newline="\n")
        out, durum = {"atlanan": [], "guncellenen": [], "basarisiz": [], "mesajlar": []}, {}
        k = {"paketler": [{"ad": "herhangi-ad", "surum": "1.1.0", "yol": "paketler/herhangi-ad"}]}
        with mock.patch.object(extra, "_depo", return_value=self.root / ".bellek/extra/depo"), \
                mock.patch.object(extra, "resmi", return_value=True):
            extra_oto._paket(self.root, "herhangi-ad", extra.kurulu_kayitlar(self.root)["herhangi-ad"], k, durum, out,
                             self.tmp / "birim", mock.Mock(return_value=(0, "")), lambda s: None, 0.0)
        self.assertEqual(out["guncellenen"][0]["yeni"], "1.1.0")
        self.assertTrue(any("web surucu ac" in x for x in out["mesajlar"]), out)
        self.assertEqual(web_surucu.yukle(self.root).SURUM, "bir")


if __name__ == "__main__":
    unittest.main()
