import contextlib
import io
import json
import unittest
from unittest import mock

from bellek import soru
from bellek.hosts import devir

BLOK = 'Özet.\n\n```bellek-soru\n{"sorular": [{"soru": "Hangisi?", "secenekler": ["A", "B"]}]}\n```\n'
SORULAR = [{"soru": "Hangisi?", "secenekler": ["A", "B"], "coklu": False}]


class SoruTest(unittest.TestCase):
    def test_ayikla(self):
        self.assertEqual(soru.ayikla(BLOK), ("Özet.", SORULAR))

    def test_bozuk_ya_da_sonda_olmayan_blok_metin_kalir(self):
        for m in (BLOK + "devamı var", "```bellek-soru\n{bozuk}\n```",
                  '```bellek-soru\n{"sorular": [{"soru": ""}]}\n```'):
            self.assertEqual(soru.ayikla(m), (m, []))

    def test_cerceve_yonergeyi_tasir_aracsizda_tasimaz(self):
        self.assertIn("bellek-soru", devir.framed("iş", "claude", "codex", "oku"))
        self.assertIn("bellek-soru", devir.framed("iş", "claude", "codex", "yaz"))
        self.assertNotIn("bellek-soru", devir.framed("iş", "claude", "codex", "aracsiz"))

    def test_cli(self):
        from bellek.cli import main
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(BLOK)), contextlib.redirect_stdout(out):
            self.assertEqual(main(["soru", "ayikla"]), 0)
        self.assertEqual(json.loads(out.getvalue()), {"metin": "Özet.", "sorular": SORULAR})


if __name__ == "__main__":
    unittest.main()
