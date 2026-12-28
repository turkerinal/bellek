import os
import time
import unittest
from unittest.mock import patch

from bellek import kutu_oturum as ko
from bellek.hosts import hook
from .helpers import NOW, VaultCase


class Kancalar(VaultCase):
    def test_dort_arac_tur_baslangici_ve_bitisi(self):
        for host in ko.ARACLAR:
            with self.subTest(host=host):
                p = dict(session_id=host, prompt="Telegram test", cwd=str(self.root))
                if host == "agy":
                    p = dict(conversationId=host, lastUserInput="Telegram test",
                             workspacePaths=[str(self.root)], invocationNum=0)
                hook.handle(host, self.root, p, "PreInvocation" if host == "agy" else "UserPromptSubmit", NOW)
                r, = [v for v in ko.topla(self.root) if v["arac"] == host]
                self.assertFalse(r["bitti"])
                self.assertEqual(r["konular"], ["telegram", "test"])
                hook.handle(host, self.root, p, "Stop", NOW)
                r, = [v for v in ko.topla(self.root) if v["arac"] == host]
                self.assertTrue(r["bitti"])


class Ozet(unittest.TestCase):
    def test_devir_ve_gizlilik(self):
        st = {"host": "agy"}
        with patch.dict(os.environ, BELLEK_DEVIR_DERINLIK="1"):
            ko.baslat(st, "bir görev")
        self.assertNotIn("kutu_tur", st)
        ko.baslat(st, "[bellek handoff: x → agy] iş")
        self.assertNotIn("kutu_tur", st)
        ko.baslat(st, "Telegram test\nCookie: gizli")
        ko.etkinlik(st, True, "Testler geçti.\nözel dosya satırı")
        tur = st["kutu_tur"]
        self.assertFalse(ko.etkinlik({"kutu_tur": {"son": int(time.time())}}), "sık araç çağrısı dosya yazdırmaz")
        self.assertTrue(ko.etkinlik({"kutu_tur": {"son": int(time.time()) - 31}}))
        self.assertEqual(tur["yanit"], "Testler geçti")
        self.assertNotIn("özel", str(tur))
        self.assertNotIn("gizli", str(tur))
        self.assertFalse(ko.etkinlik(st))

    def test_gec_alinan_kutu(self):
        r = dict(id="123456abcdef", arac="claude", bas=10, son=90, konular=["bot", "özel"])
        v = dict(oturum_t=100, oturumlar=[None, r, r])
        for t, acik, durum in [(120, True, "çalışıyor"), (120, False, "bilinmiyor"), (900, True, "bilinmiyor")]:
            row, = ko.oku(v, t, acik, 660)["oturumlar"]
            self.assertEqual(row["durum"], durum)
            self.assertEqual(row["baslik"], "bot")
        self.assertEqual(ko.oku({}, 120, True, 660), {})
        self.assertEqual(ko.oku(v, 50, True, 660), {})
