"""Ortak araç bağlayıcı: ev koruması altındaki hedef sarmalanır, öteki hedefler bugünkü gibi bağlanır."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests

from .arac_bagla import TEMEL, bagla, temel_araclar
from .helpers import CLEAN_ENV


@unittest.skipIf(sys.platform == "win32", "POSIX kabuğu ve sembolik bağ")
class AracBagla(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.tmp = Path(d.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()

    def _arac(self, dizin: str) -> Path:
        """Argümanlarını satır satır yazıp 7 ile çıkan sahte araç."""
        p = self.tmp / dizin / "arac"
        p.parent.mkdir(parents=True)
        p.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\nexit 7\n', encoding="utf-8", newline="")
        p.chmod(0o755)
        return p

    def test_korunan_hedef_sarmalanir_arguman_ve_cikis_kodu_korunur(self):
        hedef = self._arac("ev/it's $HOME `x`/.claude")
        with mock.patch.object(tests, "_KORUNAN", (str(hedef.parent),)):
            with self.assertRaises(tests.GercekEveYazma):
                (self.bin / "dogrudan").symlink_to(hedef)  # koruma yerinde: bağ hâlâ yasak
            bagla(self.bin, "arac", str(hedef))
        self.assertFalse((self.bin / "arac").is_symlink())
        r = subprocess.run([str(self.bin / "arac"), "a b", "", "$HOME", "it's"], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (7, "a b\n\n$HOME\nit's\n"), r.stderr)

    def test_oteki_hedef_baglanir_var_olan_ve_eksik_arac_atlanir(self):
        hedef = self._arac("sistem")
        bagla(self.bin, "arac", str(hedef))
        self.assertEqual(os.readlink(self.bin / "arac"), str(hedef))
        bagla(self.bin, "arac", "/baska")
        bagla(self.bin, "yok", None)
        self.assertEqual(os.readlink(self.bin / "arac"), str(hedef))
        self.assertFalse(os.path.lexists(self.bin / "yok"))

    def test_temel_araclar_calisir_ve_ozel_hedef_kullanilir(self):
        temel_araclar(self.bin, python3=sys.executable)
        self.assertLessEqual({p.name for p in self.bin.iterdir()}, set(TEMEL))
        self.assertEqual(os.readlink(self.bin / "python3"), os.path.abspath(sys.executable))
        r = subprocess.run(["sh", "-c", "exit 3"], env={**CLEAN_ENV, "PATH": str(self.bin)})
        self.assertEqual(r.returncode, 3)


if __name__ == "__main__":
    unittest.main()
