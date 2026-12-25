"""scripts/test_paralel.py: düşen, çöken, asılan, yüklenmeyen ya da kaybolan test koşuyu başarısız yapar."""
import importlib.util
import os
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

BETIK = Path(__file__).resolve().parents[1] / "scripts" / "test_paralel.py"
_spec = importlib.util.spec_from_file_location("test_paralel_betigi", BETIK)
P = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P)

GECEN = """
    import unittest
    class Iyi(unittest.TestCase):
        def test_bir(self): pass
        def test_iki(self): pass
"""


class Agac(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory(prefix="tp-")
        self.addCleanup(d.cleanup)
        self.kok = Path(d.name)
        for ad in ("tests", "tmp", "ev"):
            (self.kok / ad).mkdir()
        self.yaz("__init__", "")
        self.yaz("test_iyi", GECEN)

    def yaz(self, ad, metin):
        (self.kok / "tests" / f"{ad}.py").write_text(textwrap.dedent(metin), encoding="utf-8", newline="")

    def komut(self, *ek):
        return [sys.executable, "-B", str(BETIK), "--kok", str(self.kok), "--ev-koku", str(self.kok / "ev"),
                "--sonuc", str(self.kok / "sonuc.txt"), "-j", "2", *ek]

    def cevre(self):
        return {**os.environ, "TMPDIR": str(self.kok / "tmp"), "TEMP": str(self.kok / "tmp"),
                "TMP": str(self.kok / "tmp"), "PYTHONIOENCODING": "utf-8"}

    def kos(self, *ek):
        r = subprocess.run(self.komut(*ek), env=self.cevre(), capture_output=True, text=True, encoding="utf-8",
                           timeout=120)
        self.temiz()
        return r.returncode, r.stdout + r.stderr

    def temiz(self):
        self.assertEqual([*(self.kok / "tmp").iterdir(), *(self.kok / "ev").iterdir()], [], "geçici dizin kaldı")

    def sonuc(self):
        satirlar = (self.kok / "sonuc.txt").read_text(encoding="utf-8").splitlines()
        return {s.split("\t")[0]: s.split("\t")[1] for s in satirlar}


class Kosu(Agac):
    def test_gecen_ve_atlanan_seriyle_ayni(self):
        self.yaz("test_atla", """
            import unittest
            class Sinif(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest("araç yok")
                def test_a(self): pass
            class Yontem(unittest.TestCase):
                @unittest.skip("sonra")
                def test_b(self): pass
                @unittest.expectedFailure
                def test_c(self): self.fail()
        """)
        self.yaz("test_modul_atla", "import unittest\nraise unittest.SkipTest('modül yok')\n")
        self.yaz("test_ortak_sinif", "from tests.test_iyi import Iyi\n")  # aynı kimlik iki modülde koşar
        kod, cikti = self.kos()
        self.assertEqual(kod, 0, cikti)
        for metin in ("atlandı 1: araç yok", "atlandı 1: sonra", "atlandı 1: modül yok", "8 test keşfedildi, 8 sonuç"):
            self.assertIn(metin, cikti)
        paralel = self.sonuc()
        self.assertEqual(paralel["tests.test_iyi.Iyi.test_bir [tests.test_ortak_sinif]"], "ok")
        kod, cikti = self.kos("--seri")
        self.assertEqual(kod, 0, cikti)
        self.assertEqual(self.sonuc(), paralel)

    @unittest.skipUnless(Path("/proc/self/cmdline").exists(), "/proc yok")
    def test_isci_komut_satirinda_yol_yok_ortami_ayri(self):
        self.yaz("test_ortam", """
            import os, pathlib, unittest
            class Ortam(unittest.TestCase):
                def test_a(self):
                    kok = str(pathlib.Path(__file__).parents[1])
                    self.assertNotIn(kok, pathlib.Path("/proc/self/cmdline").read_text(encoding="utf-8"))
                    self.assertEqual([k for k in os.environ if k.startswith("BELLEK_PARALEL")], [])
                    dizinler = [os.environ[k] for k in ("HOME", "XDG_RUNTIME_DIR", "TMPDIR")]
                    for d in dizinler:
                        self.assertEqual((os.listdir(d), os.stat(d).st_mode & 0o777), ([], 0o700))
                    self.assertEqual(len(set(dizinler)), 3)
        """)
        kod, cikti = self.kos()
        self.assertEqual(kod, 0, cikti)

    def test_dusen_test_ve_alt_test(self):
        self.yaz("test_kotu", """
            import unittest
            class Kotu(unittest.TestCase):
                def test_x(self): self.assertEqual(1, 2, "özgün ileti")
                def test_alt(self):
                    for i in range(3):
                        with self.subTest(i=i): self.assertNotEqual(i, 1)
        """)
        kod, cikti = self.kos()
        self.assertEqual(kod, 1)
        self.assertIn("AssertionError: 1 != 2 : özgün ileti", cikti)
        self.assertIn("(i=1)", cikti)
        s = self.sonuc()
        self.assertEqual((s["tests.test_kotu.Kotu.test_x"], s["tests.test_kotu.Kotu.test_alt"]), ("düştü", "düştü"))
        self.assertEqual(s["tests.test_iyi.Iyi.test_bir"], "ok")

    def test_sinif_kurulumu_duserse(self):
        self.yaz("test_kotu", """
            import unittest
            class Kotu(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise OSError("kurulamadı")
                def test_x(self): pass
        """)
        kod, cikti = self.kos()
        self.assertEqual(kod, 1)
        self.assertIn("OSError: kurulamadı", cikti)
        self.assertEqual(self.sonuc()["tests.test_kotu.Kotu.test_x"], "hata")

    def test_ice_aktarma_hatasi(self):
        self.yaz("test_kotu", "import olmayan_modul_xyz\n")
        kod, cikti = self.kos()
        self.assertEqual(kod, 1)
        self.assertIn("No module named 'olmayan_modul_xyz'", cikti)

    def test_coken_isci_cikis_kodu_sifir_olsa_da(self):
        for cikis in (0, 3):
            with self.subTest(cikis=cikis):
                self.yaz("test_kotu", f"""
                    import os, unittest
                    class Kotu(unittest.TestCase):
                        def test_a(self): os._exit({cikis})
                        def test_b(self): pass
                """)
                kod, cikti = self.kos()
                self.assertEqual(kod, 1)
                self.assertIn(f"yarıda kaldı (çıkış {cikis}); o anda koşan: tests.test_kotu.Kotu.test_a", cikti)
                self.assertEqual(self.sonuc()["tests.test_kotu.Kotu.test_b"], "eksik")

    def test_suresi_dolan_isci(self):
        self.yaz("test_kotu", """
            import time, unittest
            class Kotu(unittest.TestCase):
                def test_a(self): time.sleep(100)
        """)
        kod, cikti = self.kos("--zaman-asimi", "4")
        self.assertEqual(kod, 1)
        self.assertIn("süresi doldu, durduruldu; o anda koşan: tests.test_kotu.Kotu.test_a", cikti)

    def test_kesifte_olup_iscide_olmayan_test(self):
        """Yükleme sırasına göre değişen modül: ilk yükleme (keşif) bir test, sonraki (işçi) başka test görür."""
        self.yaz("test_kotu", """
            import pathlib, unittest
            iz = pathlib.Path(__file__).with_name("iz")
            class Kotu(unittest.TestCase):
                def test_a(self): pass
                if iz.exists():
                    def test_yeni(self): pass
                else:
                    def test_kayip(self): pass
            iz.touch()
        """)
        kod, cikti = self.kos()
        self.assertEqual(kod, 1)
        self.assertIn("EKSİK tests.test_kotu.Kotu.test_kayip", cikti)
        self.assertIn("FAZLA tests.test_kotu.Kotu.test_yeni", cikti)
        self.assertEqual(self.sonuc()["tests.test_kotu.Kotu.test_kayip"], "eksik")

    def test_olmayan_modul_ve_bos_takim(self):
        self.assertEqual(self.kos("test_yok")[0], 2)
        (self.kok / "tests" / "test_iyi.py").unlink()
        self.assertEqual(self.kos()[0], 1)

    @unittest.skipIf(os.name == "nt", "POSIX sinyali")
    def test_kesilince_isci_ve_dizinler_kalmaz(self):
        self.yaz("test_uzun", """
            import os, pathlib, subprocess, sys, time, unittest
            class Uzun(unittest.TestCase):
                def test_a(self):
                    alt = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(100)"])
                    p = pathlib.Path(__file__).with_name("pid")
                    p.with_suffix(".y").write_text(f"{os.getpid()} {alt.pid}", encoding="utf-8", newline="")
                    p.with_suffix(".y").rename(p)
                    time.sleep(100)
        """)
        for sinyal in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sinyal=sinyal):
                pid = self.kok / "tests" / "pid"
                pid.unlink(missing_ok=True)
                p = subprocess.Popen(self.komut(), env=self.cevre(), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                self.addCleanup(p.kill)
                son = time.monotonic() + 60
                while not pid.exists() and time.monotonic() < son:
                    time.sleep(0.05)
                pidler = [int(x) for x in pid.read_text(encoding="utf-8").split()]
                p.send_signal(sinyal)
                self.assertEqual(p.wait(60), 130)
                self.temiz()
                for x in pidler:
                    while self.yasiyor(x) and time.monotonic() < son:
                        time.sleep(0.05)
                    self.assertFalse(self.yasiyor(x), x)

    @staticmethod
    def yasiyor(pid) -> bool:
        r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
        return bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")  # zombi: öldü, toplanmadı


class Degerlendirme(unittest.TestCase):
    """Gerçek koşuda kolay üretilemeyen durumlar olay kaydıyla sınanır."""

    T = ["tests.test_m", "tests.test_m.S", "tests.test_m.S.test_a"]

    def sorunlar(self, *olaylar):
        b = SimpleNamespace(ad="m", beklenen=[self.T], surec=SimpleNamespace(returncode=0), gunluk_sonu=lambda: "",
                            olaylar=lambda: [{"tur": "liste", "testler": [self.T]}, *olaylar, {"tur": "bitti"}])
        return [s.split()[0] for s in P._degerlendir(b, False)[1]]

    def test_kosu_kaydi(self):
        kos = [{"tur": "basla", "no": 0, "zaman": 1}, {"tur": "sonuc", "no": 0, "sonuc": "ok", "metin": ""},
               {"tur": "son", "no": 0, "zaman": 2}]
        self.assertEqual(self.sorunlar(*kos), [])
        self.assertEqual(self.sorunlar(*kos, *kos), ["YİNELENEN"])
        self.assertEqual(self.sorunlar(), ["EKSİK"])
        self.assertEqual(self.sorunlar(kos[0], kos[2]), ["SONUÇSUZ"])


class Plan(unittest.TestCase):
    def test_her_test_tek_birimde_ve_listeler_guncel(self):
        kok = BETIK.parents[1]
        moduller = [*P.AGIR_MODULLER, "tests.test_edge"]
        testler = [[m, f"{m}.{s}", f"{m}.{s}.test_x"] for m in moduller for s in "AB"]
        testler += [[c.rpartition(".")[0], c, c + ".test_x"] for c in P.YALNIZ_SINIFLAR]
        paralel, yalniz = P._planla(testler, kok)
        self.assertEqual(sorted(t for b in paralel + yalniz for t in b.beklenen), sorted(testler))
        self.assertEqual([b.sinif for b in yalniz], sorted(P.YALNIZ_SINIFLAR))
        self.assertEqual([b.modul for b in paralel if b.sinif is None], ["tests.test_edge"])
        for m in P.AGIR_MODULLER:
            self.assertTrue((kok / (m.replace(".", "/") + ".py")).is_file(), m)
        for c in P.YALNIZ_SINIFLAR:
            modul, _, ad = c.rpartition(".")
            self.assertIn(f"class {ad}(", (kok / (modul.replace(".", "/") + ".py")).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
