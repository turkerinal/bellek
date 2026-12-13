"""Test dosyalarında aynı adlı sınıf ya da aynı sınıfta aynı adlı yöntem olmasın.

Python ikinci tanımı sessizce birincinin üstüne yazar: birincinin testleri hiç koşmaz ve kırmızı olsalar bile takım
yeşil görünür (test_platform_io.py'de üç test böyle gizli kalmıştı, biri kırmızıydı).
"""

import ast
import unittest
from collections import Counter
from pathlib import Path

TESTS = Path(__file__).resolve().parent


class TestAdlariTekil(unittest.TestCase):
    def test_sinif_ve_yontem_adlari_tekil(self):
        sorun = []
        for p in sorted(TESTS.rglob("*.py")):
            agac = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            siniflar = [n for n in agac.body if isinstance(n, ast.ClassDef)]
            for ad, n in Counter(c.name for c in siniflar).items():
                if n > 1:
                    sorun.append(f"{p.relative_to(TESTS)}: sınıf {ad} {n} kez")
            for c in siniflar:
                yontem = [f.name for f in c.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
                for ad, n in Counter(yontem).items():
                    if n > 1:
                        sorun.append(f"{p.relative_to(TESTS)}: {c.name}.{ad} {n} kez")
        self.assertEqual(sorun, [])
