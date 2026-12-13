"""macOS (APFS/HFS+) adın Unicode biçimine duyarsızdır: NFD yazılmış vault yolu ya da korumalı yol kapıyı
atlamamalı. Linux'ta NFC ve NFD iki ayrı addır; vault dışı kararı değişmez."""
import shutil
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from bellek import gate, vault

AD = "Çalışma kasası"  # NFC


def nfd(s: str) -> str:
    return unicodedata.normalize("NFD", s)


class UnicodeKapiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-test-"))
        self.root = vault.init_vault(self.tmp / AD)
        self.assertNotEqual(nfd(str(self.root)), str(self.root))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_macos_nfd_vault_yolu_korunur(self):
        hedef = nfd(str(self.root)) + "/policy.json"
        with mock.patch.object(gate, "_PLATFORM", "darwin"):
            self.assertTrue(gate.inside_vault(self.root, hedef))
            self.assertFalse(gate.decide(self.root, "policy", {"target": hedef}).permit)
            self.assertTrue(gate.decide(self.root, "policy", {"target": str(self.tmp / "baska.md")}).permit)

    def test_linux_nfd_ayri_ad(self):
        hedef = nfd(str(self.root)) + "/policy.json"
        with mock.patch.object(gate, "_PLATFORM", "linux"), mock.patch.object(gate, "case_insensitive_fs",
                                                                              return_value=False):
            self.assertFalse(gate.inside_vault(self.root, hedef))

    def test_nfd_goreli_korumali_yol(self):
        self.assertTrue(gate._matches(nfd("notlar/çalışma.md"), ["notlar/çalışma.md"]))
        self.assertTrue(gate._matches("notlar/çalışma.md", [nfd("notlar/çalışma.md")]))


if __name__ == "__main__":
    unittest.main()
