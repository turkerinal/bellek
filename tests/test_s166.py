"""S-166: her projenin kendi `tmp/` klasörü de atılacak deneme alanıdır; projeler kökü dışı ve tmp dışı değildir."""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import duzey


class ProjeTmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-s166-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.proj = self.tmp / "projeler"
        (self.proj / "app" / "tmp" / "deneme" / ".git").mkdir(parents=True)
        (self.proj / "app" / "src").mkdir(parents=True)
        (self.proj / "wt" / "dal" / "tmp" / "kasa").mkdir(parents=True)
        (self.tmp / "dis" / "tmp" / "x").mkdir(parents=True)
        p = mock.patch("bellek.projects.projects_dir", return_value=self.proj)
        p.start()
        self.addCleanup(p.stop)

    def duzey(self, yol):
        return duzey.silme_duzeyi(str(yol), "ozyinelemeli_silme", self.tmp / "kasa")

    def test_proje_tmp_alti_onaysiz(self):
        self.assertEqual(self.duzey(self.proj / "app" / "tmp" / "deneme"), duzey.ONAYSIZ)
        self.assertEqual(self.duzey(self.proj / "wt" / "dal" / "tmp" / "kasa"), duzey.ONAYSIZ)

    def test_tmp_disi_ve_kok_disi_onayli(self):
        self.assertEqual(self.duzey(self.proj / "app" / "src"), duzey.PIN)
        self.assertEqual(self.duzey(self.proj / "app" / "tmp"), duzey.PIN, "tmp klasörünün kendisi değil, içi")
        self.assertEqual(self.duzey(self.tmp / "dis" / "tmp" / "x"), duzey.PIN)

    @unittest.skipIf(os.name == "nt", "sembolik bağ")
    def test_bagla_disari_cikan_sayilmaz(self):
        (self.proj / "app" / "tmp" / "bag").symlink_to(self.tmp / "dis" / "tmp" / "x")
        self.assertEqual(self.duzey(self.proj / "app" / "tmp" / "bag"), duzey.PIN)


if __name__ == "__main__":
    unittest.main()
