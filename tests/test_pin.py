"""S-144 PIN: root yardımcısı (`pinkok`) sahte yollarla, kullanıcı tarafı (`pin`) süreç içi sahte yardımcıyla sınanır.
sudo çağrılmaz, gerçek PIN oluşturulmaz."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import _io, pin, pinkok

from .uzak_ortam import DOGRU_PIN, pin_kur

YANLIS = "135791"


@unittest.skipUnless(os.name == "posix", "posix")
class Yardimci(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="bellek-pin-")).resolve()
        self.addCleanup(_io.rmtree, self.d, True)
        for ad, v in (("AYAR", str(self.d / "ayar.json")), ("DURUM", str(self.d / "d" / "durum.json")),
                      ("SAHIP", os.getuid()), ("N", 2 ** 4)):
            m = mock.patch.object(pinkok, ad, v)
            m.start()
            self.addCleanup(m.stop)

    def test_dogru_yanlis_ve_sayac(self):
        self.assertEqual(pinkok.dogrula(DOGRU_PIN), {"sonuc": "kurulu_degil"})
        self.assertEqual(pinkok.kur(DOGRU_PIN, False, 1000)["sonuc"], "kuruldu")
        self.assertEqual(pinkok.dogrula(YANLIS, 0), {"sonuc": "yanlis", "kalan": 4})
        self.assertEqual(pinkok.dogrula(DOGRU_PIN, 0), {"sonuc": "dogru"})
        self.assertEqual(pinkok.dogrula(YANLIS, 0)["kalan"], 4)  # doğru giriş sayacı sıfırlar

    def test_kilit_katlanir(self):
        pinkok.kur(DOGRU_PIN, False, 1000)
        t, beklenen = 0.0, 900
        for _ in range(9):
            for _ in range(4):
                self.assertEqual(pinkok.dogrula(YANLIS, t)["sonuc"], "yanlis")
            self.assertEqual(pinkok.dogrula(YANLIS, t), {"sonuc": "kilitli", "bekle_sn": beklenen})
            self.assertEqual(pinkok.dogrula(DOGRU_PIN, t + 1)["sonuc"], "kilitli")  # kilitliyken doğru PIN de geçmez
            t += beklenen
            beklenen = min(86400, beklenen * 2)
        self.assertEqual(beklenen, 86400)

    def test_deneme_dogrulamadan_once_sayilir(self):
        pinkok.kur(DOGRU_PIN, False, 1000)
        with mock.patch.object(pinkok, "_turev", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            pinkok.dogrula(YANLIS, 0)
        self.assertEqual(json.loads(Path(pinkok.DURUM).read_text(encoding="utf-8"))["hata"], 1)

    def test_silinen_sayac_hak_vermez(self):
        pinkok.kur(DOGRU_PIN, False, 1000)
        os.unlink(pinkok.DURUM)
        self.assertEqual(pinkok.dogrula(DOGRU_PIN, 0)["sonuc"], "kilitli")

    def test_zayif_pin_ve_gevsek_dosya(self):
        for z in ("123456", "987654", "111111", "121212", "123123", "12345", "1234567890123", "12a456", "", None):
            self.assertEqual(pinkok.kur(z, False, 1000)["sonuc"], "zayif", z)
        pinkok.kur(DOGRU_PIN, False, 1000)
        os.chmod(pinkok.AYAR, 0o644)
        self.assertEqual(pinkok.dogrula(DOGRU_PIN)["sonuc"], "kurulu_degil")

    def test_calistir_yalniz_acikken_ve_dogru_pinle(self):
        cagri = []
        with mock.patch.object(os, "chdir"), mock.patch.object(os, "dup2"):
            def c(pin_, argv=("true",)):
                return pinkok.calistir({"pin": pin_, "argv": list(argv), "cwd": "/"}, lambda *a: cagri.append(a))
            pinkok.kur(DOGRU_PIN, False, 1000)
            self.assertEqual(c(DOGRU_PIN)["sonuc"], "calistir_kapali")
            pinkok.kur(DOGRU_PIN, True, 1000)
            self.assertEqual(c(YANLIS)["sonuc"], "yanlis")
            self.assertEqual(c(DOGRU_PIN, ["a\0b"])["sonuc"], "gecersiz")
            self.assertEqual(cagri, [])
            c(DOGRU_PIN, ["true", "x y"])
        self.assertEqual(cagri[0][1], ["true", "x y"])
        self.assertTrue(os.path.isabs(cagri[0][0]))
        self.assertNotIn("LD_PRELOAD", cagri[0][2])

    def test_dosya_tek_basina_calisir_ve_rootsuz_reddeder(self):
        r = subprocess.run([sys.executable, "-I", pinkok.__file__, "durum"], capture_output=True, text=True, cwd="/")
        if os.geteuid() != 0:
            self.assertEqual((json.loads(r.stdout), r.returncode), ({"sonuc": "root_gerekli"}, pinkok.CIKIS_RET), r.stderr)


class KullaniciTarafi(unittest.TestCase):
    def test_dogrulayici(self):
        pin_kur(self)
        d = pin.Dogrulayici()
        self.assertEqual([d.dene("12"), d.dene(YANLIS), d.dene(DOGRU_PIN)], ["yanlis", "yanlis", "dogru"])
        d = pin.Dogrulayici()
        self.assertEqual([d.dene(YANLIS) for _ in range(4)], ["yanlis"] * 3 + ["kilitli"])
        self.assertEqual(d.dene(DOGRU_PIN), "kilitli")

    def test_root_calistir_dogrulama_ister_ve_pin_tek_kullanimlik(self):
        pin_kur(self, calistir=True)
        d = pin.Dogrulayici()
        with self.assertRaises(pin.PinError):
            d.root_calistir(["true"], "/")
        d.dene(DOGRU_PIN)
        self.assertEqual(d.root_calistir(["true"], "/"), 0)
        self.assertEqual(self.pin_cagrilari[-1], ["true"])
        with self.assertRaises(pin.PinError):
            d.root_calistir(["true"], "/")

    def test_kurulu_degilken(self):
        with mock.patch.object(pin, "YARDIMCI", "/yok/bellek-pin"):
            self.assertFalse(pin.kurulu())
            with mock.patch.object(pin, "_dokumu_kapat"):
                self.assertEqual(pin.Dogrulayici().dene(DOGRU_PIN), "hata")

    def test_kullaniciya_ait_yardimci_cagrilmaz(self):
        d = Path(tempfile.mkdtemp(prefix="bellek-pin-"))
        self.addCleanup(_io.rmtree, d, True)
        (d / "y").write_text("x", encoding="utf-8", newline="\n")
        if os.geteuid() != 0:
            with mock.patch.object(pin, "YARDIMCI", str(d / "y")):
                self.assertFalse(pin.yardimci_guvenilir())

    def test_sudoers_yalniz_uc_alt_komut(self):
        satir = re.search(r"printf '([^']+)'", pin._KUR).group(1)
        self.assertEqual(satir, "%s ALL=(root) NOPASSWD: %s dogrula, %s durum, %s calistir\\n")


@unittest.skipUnless(sys.platform == "linux", "prctl")
class TestDokum(unittest.TestCase):
    def test_pin_tasiyan_surecin_bellegi_okunamaz(self):
        """Onayı başlatan ajan, doğrulama sürecinin atasıdır: `/proc/<pid>/mem` ve ptrace kapalı olmalı."""
        kod = ("from bellek import pin; import ctypes; pin.Dogrulayici(); "
               "print(ctypes.CDLL(None).prctl(3, 0, 0, 0, 0))")
        r = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, encoding="utf-8",
                           cwd=str(Path(__file__).resolve().parent.parent))
        self.assertEqual(r.stdout.strip(), "0", r.stderr)


if __name__ == "__main__":
    unittest.main()
