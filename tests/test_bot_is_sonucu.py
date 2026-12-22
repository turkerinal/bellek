"""Botun ilettiği iş sonucu ve izin yanıtı iletilerine tur başı kayıt eki konmaz (telegram-yonlendirici).

Yalnız iletinin BAŞINDAKİ tam işaret sayılır: kullanıcı ifadeyi anar ya da bir sonucu alıntılarsa ek sürer."""

import json
import unittest
from unittest import mock

from bellek import session
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

# telegram-yonlendirici bot.py `_is_sonucu_ilet` ile birebir.
ISARET = "[İŞ SONUCU — bunu bot iletti, kullanıcı yazmadı]"
SONUC = (ISARET + "\nOturum: kuvars işi (ses_x)\nTur sonucu: succeeded\n\nKuvars kalibrasyonu bitti.\n\n"
         "[Kullanıcıya kısa özetle bildir; kullanıcıdan beklenen bir şey varsa açıkça söyle.]")
# telegram-yonlendirici cli_oturum.py `_agy_kos` ile birebir. Kayıtla eşleşen sözcük, aramanın gerçekten atlandığını gösterir.
IZIN = "[İZİN YANITI — bunu bot iletti]"
DEVAM = "Kullanıcı istediğin izni verdi. Kaldığın yerden devam et."


class BotIsSonucu(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Kuvars kalibrasyonu gözlemevinde yapılır."))

    def turn(self, prompt, sid, host="opencode"):
        if host == "agy":
            self.adim = getattr(self, "adim", 0) + 1
            hook.handle(host, self.root, {"hookEventName": "PreInvocation", "conversationId": sid, "invocationNum": 0,
                                          "initialNumSteps": self.adim, "lastUserInput": prompt,
                                          "workspacePaths": [str(self.root)]}, None, NOW)
            return ""
        out = hook.handle(host, self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid,
                                            "prompt": prompt, "cwd": str(self.root)}, None, NOW)
        return json.loads(out or "{}").get("hookSpecificOutput", {}).get("additionalContext", "")

    def test_bot_result_gets_no_records(self):
        for i, host in enumerate(("opencode", "claude")):
            self.assertNotIn("gözlemevinde", self.turn(SONUC, f"s{i}", host), host)

    def test_suppressed_record_still_comes_with_next_user_message(self):
        self.turn(SONUC, "s")
        self.assertIn("gözlemevinde", self.turn("kuvars kalibrasyonu nerede", "s"))

    def test_bot_result_is_still_kept_as_session_prompt(self):
        self.turn(SONUC, "s")
        st = session.load(self.root, session.session_key("s"))
        self.assertIn(ISARET, st["prompts"][-1])

    def test_user_messages_keep_records(self):
        for i, p in enumerate((
                "kuvars kalibrasyonu nerede",
                "Şu ne demek: " + SONUC,
                "> " + SONUC,
                "\n" + SONUC,
                ISARET + " yazısını gördüm, kuvars kalibrasyonu ne oldu?",
                "[İŞ SONUCU] kuvars kalibrasyonu",
        )):
            self.assertIn("gözlemevinde", self.turn(p, f"u{i}"), p[:40])

    def test_marked_permission_reply_is_not_searched(self):
        for i, host in enumerate(("agy", "opencode", "claude", "codex")):
            with self.subTest(host=host), mock.patch.object(hook.inject, "prompt_context", wraps=hook.inject.prompt_context) as ara:
                self.turn(IZIN + "\n" + DEVAM, f"i{i}", host)
                self.assertEqual(ara.call_count, 0)
                self.turn("kuvars kalibrasyonu nerede", f"i{i}", host)
                self.assertEqual(ara.call_count, 1, "sonraki kullanıcı iletisi aranır")
        self.assertNotIn("gözlemevinde", self.turn(f"{IZIN}\nkuvars kalibrasyonu", "k"))

    def test_unmarked_or_misplaced_permission_reply_is_searched(self):
        for i, p in enumerate((
                DEVAM,  # eski bot: işaretsiz, motor sözcükten tahmin etmez
                "kuvars " + IZIN + "\n" + DEVAM,
                "> " + IZIN + "\n" + DEVAM,
                "\n" + IZIN + "\n" + DEVAM,
                IZIN + " " + DEVAM,
                IZIN[:-1] + "\n" + DEVAM,
                "[İZİN YANITI]\n" + DEVAM,
        )):
            with self.subTest(p=p[:40]), mock.patch.object(hook.inject, "prompt_context", wraps=hook.inject.prompt_context) as ara:
                self.turn(p, f"m{i}")
                self.assertEqual(ara.call_count, 1)


if __name__ == "__main__":
    unittest.main()
