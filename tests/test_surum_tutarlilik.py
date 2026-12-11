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


class TestLisansAtif(unittest.TestCase):
    """AGPL-3.0 + 7(b): atıf satırı --version çıktısında, NOTICE'ta ve iki README'de aynı olmalı."""

    def test_version_ciktisi_ilk_satir_surum_ikinci_satir_atif(self):
        import contextlib, io
        from bellek import cli
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), self.assertRaises(SystemExit):
            cli.build_parser().parse_args(["--version"])
        self.assertEqual(buf.getvalue().splitlines(), [f"bellek {bellek.__version__}", bellek.ATIF])

    def test_atif_notice_ve_readme_lerde(self):
        self.assertIn(bellek.ATIF, (ROOT / "NOTICE").read_text(encoding="utf-8"))
        for f in ("README.md", "README.tr.md"):
            self.assertIn("Based on bellek \u2014 https://github.com/turkerinal/bellek", (ROOT / f).read_text(encoding="utf-8"), f)

    def test_lisans_agpl(self):
        self.assertIn("GNU AFFERO GENERAL PUBLIC LICENSE", (ROOT / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn('license = {text = "AGPL-3.0-or-later"}', (ROOT / "pyproject.toml").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
