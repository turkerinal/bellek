"""Botun asistana ilettiği iş sonucu iletisine tur başı kayıt eki konmaz (telegram-yonlendirici).

Yalnız iletinin BAŞINDAKİ tam işaret sayılır: kullanıcı ifadeyi anar ya da bir sonucu alıntılarsa ek sürer."""

import json
import unittest

from bellek import session
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

# telegram-yonlendirici bot.py `_is_sonucu_ilet` ile birebir.
ISARET = "[İŞ SONUCU — bunu bot iletti, kullanıcı yazmadı]"
SONUC = (ISARET + "\nOturum: kuvars işi (ses_x)\nTur sonucu: succeeded\n\nKuvars kalibrasyonu bitti.\n\n"
         "[Kullanıcıya kısa özetle bildir; kullanıcıdan beklenen bir şey varsa açıkça söyle.]")


class BotIsSonucu(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Kuvars kalibrasyonu gözlemevinde yapılır."))

    def turn(self, prompt, sid, host="opencode"):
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


if __name__ == "__main__":
    unittest.main()
