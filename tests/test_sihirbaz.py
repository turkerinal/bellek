"""İlk kurulum sihirbazı: dil → işletim sistemi tanıma → tek tuşla varsayılanlar."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bellek import sihirbaz
from bellek.companion import COMPANION, companion_for

from .helpers import CLEAN_ENV

REPO = Path(__file__).resolve().parents[1]

TANI = {"os": "Linux", "surum": "Test 1", "mimari": "x86_64", "python": "3.12.0", "git": "2.47.0",
        "git_bash": None, "ajanlar": ["claude"], "vektor": True, "openchamber": False}


def girdi(*satirlar):
    it = iter(satirlar)

    def inp(_prompt=""):
        try:
            return next(it)
        except StopIteration:
            raise EOFError from None
    return inp


class Calistir(unittest.TestCase):
    def run_w(self, *satirlar, env=None, tani=None):
        cikti = []
        s = sihirbaz.calistir(Path("/v"), Path("/p"), inp=girdi(*satirlar), out=cikti.append,
                              env=env or {"LANG": "tr_TR.UTF-8"}, tani=tani or dict(TANI))
        return s, "\n".join(cikti)

    def test_enter_enter_turkce_varsayilanlar(self):
        s, out = self.run_w("", "")
        self.assertEqual((s["dil"], s["dil_adi"]), ("tr", "Türkçe"))
        self.assertEqual({k: s[k] for k in ("vektor", "gece", "global", "git", "openchamber")},
                         {"vektor": True, "gece": True, "global": True, "git": True, "openchamber": False})
        self.assertEqual((s["vault"], s["projeler"]), (Path("/v"), Path("/p")))
        # sıra: önce dil, sonra işletim sistemi, sonra kurulum
        self.assertLess(out.index("1) Dil"), out.index("2) İşletim sistemi"))
        self.assertLess(out.index("2) İşletim sistemi"), out.index("3) Kurulum"))
        self.assertIn("Linux Test 1", out)

    def test_ingilizce_ortamda_oneri_english(self):
        s, out = self.run_w("", "", env={"LANG": "en_US.UTF-8"})
        self.assertEqual(s["dil"], "en")
        self.assertIn("2) Operating system", out)

    def test_baska_dil_adi_kaydedilir_sihirbaz_ingilizce(self):
        s, out = self.run_w("3", "  Deutsch ", "")
        self.assertEqual((s["dil"], s["dil_adi"]), ("Deutsch", "Deutsch"))
        self.assertIn("3) Install", out)

    def test_baska_dilde_turkce_yazilirsa_yerlesik(self):
        s, _ = self.run_w("3", "türkçe", "")
        self.assertEqual(s["dil"], "tr")

    def test_ozellestir_kapatir_ve_yol_degistirir(self):
        s, _ = self.run_w("1", "o", "/baska/v", "", "h", "h", "h", "h", "e")
        self.assertEqual(s["vault"], Path("/baska/v"))
        self.assertEqual(s["projeler"], Path("/p"))
        self.assertEqual([s[k] for k in ("vektor", "gece", "global", "git")], [False, False, False, False])

    def test_ozellestirme_onayi_hayir_iptal(self):
        with self.assertRaises(sihirbaz.Iptal):
            self.run_w("1", "o", "", "", "", "", "", "", "h")

    def test_q_ve_ctrl_d_iptal(self):
        with self.assertRaises(sihirbaz.Iptal):
            self.run_w("1", "q")
        with self.assertRaises(sihirbaz.Iptal):
            self.run_w()  # EOF ilk soruda

    def test_iptal_iletisi_secilen_dilde(self):
        with self.assertRaises(sihirbaz.Iptal) as c:
            self.run_w("2", "q")  # ortam Türkçe, seçilen English
        self.assertIn("setup cancelled", sihirbaz.iptal_metni(c.exception))
        with self.assertRaises(sihirbaz.Iptal) as c:
            self.run_w()  # dil seçilmeden: ortamın dili
        self.assertIn("iptal", sihirbaz.iptal_metni(c.exception, {"LANG": "tr_TR.UTF-8"}))

    def test_bellek_vektor_0_varsayilani_kapatir(self):
        s, _ = self.run_w("", "", env={"LANG": "tr_TR.UTF-8", "BELLEK_VEKTOR": "0"})
        self.assertFalse(s["vektor"])

    def test_windows_vcredist_eksikse_varsayilan_kurar(self):
        t = {**TANI, "os": "Windows", "surum": "11", "vektor": True, "git_bash": False, "vcredist_eksik": True}
        s, out = self.run_w("", "", tani=t)
        self.assertTrue(s["vektor"])
        self.assertTrue(s["vcredist"])
        self.assertIn("Visual C++", out)
        self.assertIn("önce Visual C++ kitaplığı kurulur", out)
        self.assertIn("Git Bash", out)

    def test_windows_vektor_kapatilirsa_vcredist_kurulmaz(self):
        t = {**TANI, "os": "Windows", "surum": "11", "vektor": True, "git_bash": True, "vcredist_eksik": True}
        s, _ = self.run_w("1", "o", "", "", "h", "", "", "", "e", tani=t)
        self.assertFalse(s["vektor"])
        self.assertFalse(s["vcredist"])

    def test_windows_vcredist_varsa_not_yok(self):
        t = {**TANI, "os": "Windows", "surum": "11", "vektor": True, "git_bash": True, "vcredist_eksik": False}
        s, out = self.run_w("", "", tani=t)
        self.assertFalse(s["vcredist"])
        self.assertNotIn("Visual C++", out)

    def test_git_yoksa_git_kapali(self):
        s, out = self.run_w("", "", tani={**TANI, "git": None})
        self.assertFalse(s["git"])
        self.assertIn("git YOK", out)


class Gerekli(unittest.TestCase):
    def ns(self, **kw):
        base = dict(host=None, python=None, no_git=False, projects=None, no_projects=False, no_vektor=False,
                    vektor=False, global_bridge=False, no_gece=False, gece=False, no_openchamber=False, dil=None,
                    json=False, sihirbaz=False, sorusuz=False)
        return argparse.Namespace(**{**base, **kw})

    def test_kurallar(self):
        self.assertTrue(sihirbaz.gerekli(self.ns(), True))
        self.assertFalse(sihirbaz.gerekli(self.ns(), False))  # ajan/terminalsiz: asla
        self.assertFalse(sihirbaz.gerekli(self.ns(global_bridge=True), True))  # bayrak veren bilir
        self.assertFalse(sihirbaz.gerekli(self.ns(dil="tr"), True))
        self.assertFalse(sihirbaz.gerekli(self.ns(sorusuz=True), True))
        self.assertTrue(sihirbaz.gerekli(self.ns(sihirbaz=True, global_bridge=True), False))

    def test_varsayilan_dil(self):
        self.assertEqual(sihirbaz.varsayilan_dil({"LANG": "tr_TR.UTF-8"}), "tr")
        self.assertEqual(sihirbaz.varsayilan_dil({"LANG": "de_DE.UTF-8"}), "en")
        self.assertEqual(sihirbaz.varsayilan_dil({}), "tr")


class Sablon(unittest.TestCase):
    def test_dil_yoksa_eski_sablon(self):
        self.assertEqual(companion_for(None), COMPANION)

    def test_dil_satiri(self):
        self.assertIn("**Türkçe**", companion_for("tr")["Core.md"])
        en = companion_for("Deutsch", "Deutsch")
        self.assertIn("**Deutsch**", en["Core.md"])
        self.assertIn("# Rules", en["Kurallar.md"])
        self.assertEqual(set(en), set(COMPANION))  # dosya adları değişmez


class SetupUctanUca(unittest.TestCase):
    """Gerçek `bellek setup`: yalıtılmış HOME ve cwd (@t4ka), ağ ve gece kapalı."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-sihirbaz-"))
        self.home = self.tmp / "home"
        self.cwd = self.tmp / "cwd"
        self.bindir = self.tmp / "bin"
        for d in (self.home, self.cwd, self.bindir):
            d.mkdir()
        if sys.platform != "win32":
            for tool in ("python3", "sh", "env", "git", "dirname"):
                src = shutil.which(tool)
                if src:
                    (self.bindir / tool).symlink_to(src)
        base = {**CLEAN_ENV, "PATH": f"{self.bindir}{os.pathsep}{CLEAN_ENV['PATH']}"} if sys.platform == "win32" \
            else {"PATH": str(self.bindir)}
        self.env = {**base, "HOME": str(self.home), "USERPROFILE": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_DATA_HOME": str(self.home / ".local/share"),
                    "XDG_CACHE_HOME": str(self.home / ".cache"), "TMPDIR": str(self.tmp),
                    "BELLEK_VEKTOR": "0", "BELLEK_GUNCELLEME": "0", "LANG": "tr_TR.UTF-8"}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_b(self, *a, stdin=None):
        return subprocess.run([sys.executable, str(REPO / "bin/bellek"), *a], input=stdin, capture_output=True,
                              text=True, timeout=180, env=self.env, cwd=str(self.cwd))

    def cfg(self):
        return json.loads((self.home / ".config/bellek/config.json").read_text(encoding="utf-8"))

    def test_sihirbaz_baska_dil_ozellestir(self):
        v = self.home / "bellek"
        # 3=başka dil, Deutsch, c=özelleştir, yollar aynı, vektör/gece/global/git hayır, onay evet
        r = self.run_b("setup", str(v), "--host", "claude", "--sihirbaz", stdin="3\nDeutsch\nc\n\n\nn\nn\nn\nn\ny\n")
        self.assertEqual(r.returncode, 0, r.stdout[-1500:] + r.stderr[-800:])
        self.assertIn("2) Operating system", r.stdout)
        self.assertIn("**Deutsch**", (v / "pinned/Core.md").read_text(encoding="utf-8"))
        self.assertIn("# Rules", (v / "pinned/Kurallar.md").read_text(encoding="utf-8"))
        c = self.cfg()
        self.assertEqual((c["dil"], c["dil_adi"]), ("Deutsch", "Deutsch"))
        self.assertFalse((v / ".git").exists())  # git hayır
        self.assertIn("--no-git ile kapalı", r.stdout)

    def test_sihirbaz_iptal_hicbir_sey_yazmaz(self):
        v = self.home / "bellek"
        r = self.run_b("setup", str(v), "--host", "claude", "--sihirbaz", stdin="1\nq\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("iptal", r.stdout)
        self.assertFalse(v.exists())

    def test_terminalsiz_bayraksiz_sihirbaz_acilmaz(self):
        r = self.run_b("setup", str(self.home / "bellek"), "--host", "claude", "--no-git", "--no-gece", stdin="")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertNotIn("1) Dil", r.stdout)
        self.assertIn("(henüz yok)", (self.home / "bellek/pinned/Core.md").read_text(encoding="utf-8"))

    def test_dil_bayragi_ajan_yolu(self):
        v = self.home / "bellek"
        r = self.run_b("setup", str(v), "--host", "claude", "--no-git", "--no-gece", "--dil", "English")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertIn("**English**", (v / "pinned/Core.md").read_text(encoding="utf-8"))
        self.assertEqual(self.cfg()["dil"], "en")


if __name__ == "__main__":
    unittest.main()
