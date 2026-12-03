"""Sürüm tek kaynaktan türer: üç yer aynı olmak zorunda (pyproject, paket, CHANGELOG)."""
import re
import unittest
from pathlib import Path

import bellek

ROOT = Path(__file__).resolve().parent.parent


class TestSurumTutarlilik(unittest.TestCase):
    def test_pyproject_paket_ve_changelog_ayni_surum(self):
        pp = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(encoding="utf-8"), re.M).group(1)
        cl = re.search(r"^## (\d+\.\d+\.\d+)", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), re.M).group(1)
        self.assertEqual(pp, bellek.__version__, "pyproject.toml sürümü bellek/__init__.py ile aynı olmalı")
        self.assertEqual(cl, bellek.__version__, "CHANGELOG.md en üst başlığı bellek/__init__.py ile aynı olmalı")


if __name__ == "__main__":
    unittest.main()
