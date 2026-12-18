"""Yazım ergonomisi (tez-antitez P2/P3, 2026-12-06): ajan yazımlarının en sık iki reddi.

P2: `--topic` preference/lesson dışı türde reddedilmez, etiket olarak saklanır (CLI katmanı; şema katı kalır).
P3: `source.quote_not_found` iletisine YALNIZ meta bilgi ipucu eklenir; dosyanın metni iletiye hiç girmez.
"""

import json
import subprocess
import sys
from pathlib import Path

from bellek import index
from bellek import constants as C
from unittest import mock

from .helpers import CLEAN_ENV, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


class TopicOnOtherKinds(VaultCase):
    def run_cli(self, *args):
        env = {**CLEAN_ENV, "HOME": str(self.tmp), "USERPROFILE": str(self.tmp)}
        return subprocess.run([sys.executable, str(BIN), *args, "--vault", str(self.root)], capture_output=True,
                              text=True, timeout=60, env=env, stdin=subprocess.DEVNULL, cwd=str(self.root))

    def write(self, *extra, text="Sunucu portu 22 olarak ölçüldü"):
        return self.run_cli("write", "--kind", "fact", "--text", text, "--source-type", "tool",
                            "--ref", "tool:test", *extra)

    def test_fact_with_topic_saved_as_tag_with_stderr_note(self):
        r = self.write("--topic", "agy", "--tag", "port", "--json")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        res = json.loads(r.stdout)  # --json çıktısı bozulmaz: not stderr'dedir
        self.assertEqual(res[0]["status"], "written")
        self.assertIn("--tag agy", r.stderr)
        note = next(p for p in (self.root / "notes").rglob("*.md"))
        txt = note.read_text(encoding="utf-8")
        self.assertIn('"agy"', txt)
        self.assertNotIn('"topic"', txt)

    def test_invalid_slug_still_rejected_and_no_false_note(self):
        r = self.write("--topic", "Büyük Harf")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("etiket", r.stderr)
        self.assertIn("topic", r.stdout + r.stderr)

    def test_rejected_write_prints_no_note(self):
        # S-165: bulunamayan dosya kaynağı artık reddetmez (araç kaynağına düşer); boş --ref hâlâ reddedilir.
        r = self.run_cli("write", "--kind", "fact", "--text", "x kaydı", "--source-type", "tool", "--ref", "",
                         "--topic", "agy")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("etiket", r.stderr)

    def test_tag_and_length_limits_fall_back_to_schema(self):
        r = self.write("--topic", "a" * 41)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("etiket", r.stderr)
        twelve = [x for i in range(12) for x in ("--tag", f"t{i}")]
        r = self.write("--topic", "agy", *twelve)
        self.assertNotEqual(r.returncode, 0)  # 13. etiket sığmaz: konu şemaya gider, şema reddeder
        r = self.write("--topic", "t3", *twelve, text="Port 23 de ölçüldü")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)  # konu zaten etiketlerde: sığar

    def test_noop_prints_no_note(self):
        self.assertEqual(self.write("--topic", "agy").returncode, 0)
        r = self.write("--topic", "agy")
        self.assertEqual(r.returncode, 0)
        self.assertNotIn("etiket", r.stderr)

    def test_preference_topic_unchanged(self):
        r = self.run_cli("write", "--kind", "preference", "--text", "agy varsayılan modeli neon-low olsun",
                         "--source-type", "tool", "--ref", "tool:t", "--topic", "agy")
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertNotIn("etiket", r.stderr)
        txt = next((self.root / "notes").rglob("*.md")).read_text(encoding="utf-8")
        self.assertIn('"topic": "agy"', txt)


class QuoteHint(VaultCase):
    SECRET_LINE = "Gizli devam metni burada ve asla gösterilmez."

    def setUp(self):
        super().setUp()
        (self.root / "k.md").write_text("Sunucu kuruldu ve **port 8080** dinleniyor. " + self.SECRET_LINE + "\n"
                                        "İstanbul ofisinde ölçüldü.\n", encoding="utf-8", newline="")

    def bad(self, quote):
        (r,) = self.w(draft("dosya kaynaklı kayıt", source={"type": "file", "ref": "k.md", "quote": quote}))
        self.assertEqual(r.status, "rejected")
        self.assertIn("quote_not_found", r.reason)
        return r.reason

    def test_divergence_position_uses_only_agent_text(self):
        reason = self.bad("Sunucu kuruldu ve **port 9090** dinleniyor.")
        self.assertIn("the first 25 of", reason)
        self.assertIn("'9090** dinleniyor.'", reason)
        self.assertNotIn("Gizli devam", reason)  # dosya metni iletiye girmez
        self.assertNotIn("8080", reason)

    def test_markdown_and_case_hints(self):
        self.assertIn("markdown", self.bad("port 8080 dinleniyor"))
        self.assertIn("letter case", self.bad("istanbul ofisinde ölçüldü"))

    def test_degenerate_quotes_get_no_false_hint(self):
        for q in ("***", "* *", "\u0301\u0301\u0301"):
            reason = self.bad(q)
            self.assertNotIn("markdown", reason, q)
            self.assertNotIn("letter case", reason, q)

    def test_short_common_prefix_is_not_reported(self):
        reason = self.bad("Sunucu kXXX yanlış devam")  # ortak başlangıç 8 karakter (<12): konum bildirilmez
        self.assertNotIn("the first", reason)
        self.assertIn("no 12-character start", reason)

    def test_nothing_matches(self):
        reason = self.bad("Tamamen başka bir cümle yazıldı")
        self.assertIn("no 12-character start", reason)
        self.assertIn("kelimesi kelimesine", reason)

    def test_size_cap_mentioned(self):
        big = self.root / "big.md"
        big.write_text("a" * 200 + "\nson satır burada duruyor\n", encoding="utf-8", newline="")
        with mock.patch.object(C, "get", side_effect=lambda k: 100 if k == "source_max_bytes" else C.CONSTANTS[k]["value"]):
            (r,) = self.w(draft("dosya kaynaklı büyük", source={"type": "file", "ref": "big.md",
                                                                "quote": "son satır burada duruyor"}))
        self.assertIn("only the first 100 bytes", r.reason)

    def test_hint_failure_keeps_rejection(self):
        with mock.patch.object(index, "quote_hint", side_effect=RuntimeError("x")):
            reason = self.bad("Olmayan bir alıntı metni")
        self.assertNotIn("hint", reason)

    def test_verification_not_loosened(self):
        self.bad("sunucu kuruldu ve **port 8080** dinleniyor.")  # yalnız harf farkı: yine RET


if __name__ == "__main__":
    import unittest
    unittest.main()
