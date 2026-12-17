"""Yanıt dili (2026-12-07): kullanıcının yanıt dili tercihi kartın EN ÜSTÜNDE tek satır.

Ölçüm: tercih kartın uzun gövdesinde tek satırken İngilizce soruda model soru dilini yansıtıyordu (~7/12).
Kaynak sırası: `prefs.json` `reply_language` (açık ayar) > yanıt dilini belirten etkin tercih/ders kaydı
(attribute ya da etiket `reply-language` / `yanit-dili`). Dile özgü değildir.
"""

import json
import subprocess
import sys
import unittest

from bellek import inject, session, vault, views
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

LESSON = {"pattern": "p", "why_wrong": "w"}


def _card(root, scope="global"):
    return inject.build_card(root, scope, now=NOW, record_omitted=False).text


class ReplyLanguageLine(VaultCase):
    def test_no_preference_no_line(self):
        self.w(draft("Prefers short answers.", kind="preference"))
        text = _card(self.root)
        self.assertTrue(text.startswith("bellek memory card:"))
        self.assertNotIn("Reply language:", text)

    def test_tagged_lesson_goes_to_top_line(self):
        self.w(draft("Kısa yanıt tercih edilir.", kind="preference"),
               draft("Kullanıcıya yanıtlar her zaman Türkçe yazılır.", kind="lesson",
                     extra={**LESSON, "tags": ["dil", "yanıt-dili"]}))
        text = _card(self.root)
        first = text.splitlines()[0]
        self.assertTrue(first.startswith("Reply language: "), first)
        self.assertIn("Kullanıcıya yanıtlar her zaman Türkçe yazılır.", first)
        self.assertIn("(user preference [@", first)
        self.assertTrue(first.endswith("use it even when the message is in another language."), first)
        self.assertEqual(text.count("Reply language:"), 1)
        self.assertEqual(text.splitlines()[1].split(":")[0], "bellek memory card")

    def test_full_text_in_header_is_not_repeated_or_counted_missing(self):  # S-153
        metin = "Kullanıcıya yanıtlar her zaman Türkçe yazılır."
        rec = self.w(draft(metin, kind="lesson", extra={**LESSON, "tags": ["yanıt-dili"]}),
                     draft("Testler yeşil olmadan yayın yok.", kind="lesson", extra=LESSON))[0]
        card = inject.build_card(self.root, "global", now=NOW, record_omitted=False)
        self.assertEqual(card.text.count(metin), 1)
        self.assertIn("Testler yeşil olmadan", card.text)
        self.assertEqual(card.sections["Kurallar ve dersler"], {"returned": 1, "omitted": 0})
        self.assertIn(rec.id, [i for i, _ in card.items])
        self.assertEqual(card.candidates, len(card.items) + card.omitted_budget)

    def test_clipped_or_prefs_line_keeps_the_record_in_its_section(self):  # S-153
        uzun = "Yanıtlar Türkçe yazılır " + "ve teknik terimler korunur " * 9 + "SONSÖZ."
        self.w(draft(uzun, kind="lesson", extra={**LESSON, "tags": ["yanıt-dili"]}))
        card = inject.build_card(self.root, "global", now=NOW, record_omitted=False)
        self.assertNotIn("SONSÖZ", card.text.splitlines()[0])
        self.assertEqual(card.sections["Kurallar ve dersler"]["returned"], 1)
        views.save_prefs(self.root, reply_language="Turkish")
        card = inject.build_card(self.root, "global", now=NOW, record_omitted=False)
        self.assertEqual(card.sections["Kurallar ve dersler"]["returned"], 1)

    def test_attribute_marker_and_english_tag(self):
        self.w(draft("Always answer in German.", kind="preference", entity="user", attribute="reply_language"))
        self.assertIn("Always answer in German.", _card(self.root).splitlines()[0])

    def test_english_tag(self):
        self.w(draft("Réponds toujours en français.", kind="preference", extra={"tags": ["Reply-Language"]}))
        self.assertIn("Réponds toujours en français.", _card(self.root).splitlines()[0])

    def test_unrelated_language_words_do_not_trigger(self):
        # Muhafazakâr: yalnız işaretli kayıt; metinde "dil"/"language" geçmesi yetmez.
        self.w(draft("Records are written in the user's language.", kind="lesson",
                     extra={**LESSON, "tags": ["dil", "language", "reply"]}))
        self.assertNotIn("Reply language:", _card(self.root))

    def test_superseded_or_disputed_record_ignored(self):
        r = self.w(draft("Answer in Spanish.", kind="preference", extra={"tags": ["reply-language"]}))[0]
        self.assertIn("Reply language:", _card(self.root))
        self.w(draft("yanlış", kind="decision", extra={"action": "dispute", "target": r.id, "reason_code": "wrong"}))
        self.assertNotIn("Reply language:", _card(self.root))

    def test_prefs_setting_wins_and_names_language(self):
        self.w(draft("Kullanıcıya yanıtlar her zaman Türkçe yazılır.", kind="lesson",
                     extra={**LESSON, "tags": ["yanıt-dili"]}))
        views.save_prefs(self.root, reply_language="Turkish")
        first = _card(self.root).splitlines()[0]
        self.assertTrue(first.startswith("Reply language: Turkish (user preference [@"), first)
        self.assertNotIn("Kullanıcıya", first)

    def test_prefs_setting_without_record(self):
        views.save_prefs(self.root, reply_language="Deutsch")
        first = _card(self.root).splitlines()[0]
        self.assertEqual(first, "Reply language: Deutsch (user preference); "
                                "use it even when the message is in another language.")

    def test_prefs_validation_and_clear(self):
        for bad in ("", "a\nb", "x" * 41):
            with self.assertRaises(ValueError, msg=repr(bad)):
                views.save_prefs(self.root, reply_language=bad)
        views.save_prefs(self.root, reply_language="Turkish")
        self.assertEqual(views.load_prefs(self.root)["reply_language"], "Turkish")
        views.save_prefs(self.root, mode="ekonomik")
        self.assertEqual(views.load_prefs(self.root)["reply_language"], "Turkish", "mod değişimi korur")
        views.save_prefs(self.root, reply_language="off")
        self.assertIsNone(views.load_prefs(self.root)["reply_language"])
        self.assertNotIn("reply_language", json.loads((self.root / "prefs.json").read_text(encoding="utf-8")))

    def test_cli_prefs_reply_language(self):
        run = lambda *a: subprocess.run([sys.executable, "-m", "bellek", *a, "--vault", str(self.root)],
                                        capture_output=True, text=True)
        r = run("prefs", "--reply-language", "Turkish", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(views.load_prefs(self.root)["reply_language"], "Turkish")
        r = run("prefs", "--reply-language", "off")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIsNone(views.load_prefs(self.root)["reply_language"])

    def test_hook_card_byte_identical_across_sessions_with_line(self):
        self.w(draft("Kullanıcıya yanıtlar her zaman Türkçe yazılır.", kind="lesson",
                     extra={**LESSON, "tags": ["yanıt-dili"]}))
        outs = []
        for sid in ("s-1", "s-2"):
            out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": sid,
                                                               "cwd": str(self.root)}, None, NOW))
            c = out["hookSpecificOutput"]["additionalContext"]
            outs.append(c[: -len(inject.session_block(session.session_key(sid)))])
            self.assertIn("Reply language:", c.splitlines()[0])
        self.assertEqual(outs[0], outs[1])

    def test_line_within_budget(self):
        self.w(draft("Kullanıcıya yanıtlar her zaman Türkçe yazılır.", kind="lesson",
                     extra={**LESSON, "tags": ["yanıt-dili"]}))
        c = inject.build_card(self.root, "global", budget=1000, now=NOW, record_omitted=False)
        self.assertIn("Reply language:", c.text)
        self.assertLessEqual(len(c.text), 1000)


class LanguageRule(unittest.TestCase):
    def test_rule_points_to_card_top_line(self):
        self.assertIn("Reply in the user's preferred reply language (card top line) or, without one, "
                      "in the user's language.", vault.LANGUAGE_RULE)
        self.assertIn(vault.LANGUAGE_RULE, vault.AGENTS_BLOCK)


if __name__ == "__main__":
    unittest.main()
