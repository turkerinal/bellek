"""Kaynak deposu Windows'ta (core.autocrlf=true) da LF ile çıkmalı: fixture bayt özetleri ve vault'a kopyalanan
motor dosyaları satır sonuna bağlıdır."""
import unittest
from pathlib import Path

KOK = Path(__file__).resolve().parents[1]


class KaynakEolTest(unittest.TestCase):
    def test_gitattributes_lf_zorlar(self):
        satirlar = [s.split() for s in (KOK / ".gitattributes").read_text(encoding="utf-8").splitlines()
                    if s.strip() and not s.lstrip().startswith("#")]
        self.assertIn(["*", "text=auto", "eol=lf"], satirlar)

    def test_fixture_dosyalari_lf(self):
        for f in (KOK / "tests" / "fixtures").glob("*.json"):
            self.assertNotIn(b"\r\n", f.read_bytes(), f.name)


if __name__ == "__main__":
    unittest.main()
