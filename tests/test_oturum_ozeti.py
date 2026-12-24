"""Kendiliğinden yazılan oturum özeti: alıntı, gizlilik ve yalnız elle aramada görünme."""

import unittest
from pathlib import Path
from unittest import mock

from bellek import inject, oturumozet, recall, vektor
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

GH = "gh" + "p_" + "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gI3kM5"
ISTEK = "Balkondaki zeytin fidanlarının sulama takvimini hazırla"


class Alinti(unittest.TestCase):
    def test_ilk_ve_son_istek(self):
        self.assertEqual(oturumozet.alintilar([ISTEK, "devam et", "Takvime gübreleme günlerini ekle", "tamam"]),
                         (ISTEK, "Takvime gübreleme günlerini ekle"))

    def test_tek_istek_yinelenmez(self):
        self.assertEqual(oturumozet.alintilar([ISTEK, "evet"]), (ISTEK, ""))

    def test_uygun_mesaj_yoksa_bos(self):
        self.assertEqual(oturumozet.alintilar(["devam et", "tamam", "", "bunu yap"]), ("", ""))
        self.assertEqual(oturumozet.alintilar([]), ("", ""))

    def test_bot_iletisi_atlanir(self):
        bot = hook.BOT_IZIN_ONEKI + "Kullanıcı istediğin izni verdi, kaldığın yerden devam et"
        self.assertEqual(oturumozet.alintilar([bot, ISTEK, bot], hook.BOT_ONEKLERI), (ISTEK, ""))

    def test_sirli_mesajdan_alinti_alinmaz(self):
        self.assertEqual(oturumozet.alintilar([f"Sunucuya {GH} anahtarıyla bağlan", ISTEK]), (ISTEK, ""))

    def test_sir_kesme_sinirinin_otesindeyse_de_alinmaz(self):
        self.assertEqual(oturumozet.alintilar(["sulama takvimi " * 15 + GH]), ("", ""))

    def test_ozel_blok_alintiya_girmez(self):
        for kapanis in ("</private>", ""):
            ilk, _ = oturumozet.alintilar([f"{ISTEK} <private>gizlisöz burada{kapanis}"])
            self.assertIn("zeytin", ilk)
            self.assertNotIn("gizlisöz", ilk)

    def test_uzun_mesaj_kesilir_ev_yolu_kisalir(self):
        ilk, _ = oturumozet.alintilar([f"{Path.home()}/bahce klasörünü düzenle " + "zeytin " * 100])
        self.assertTrue(ilk.startswith("~/bahce"))
        self.assertLessEqual(len(ilk), oturumozet.ILK_AZAMI + 1)


    def test_metin_sinira_sigar(self):
        uzun = [f"/tmp/{'uzun-dosya-adi-' * 4}{i}.py" for i in range(9)]
        text, body = oturumozet.kur("a" * 12, "opencode", uzun, ["zeytin fidanı " * 40, "gübre takvimi ekle " * 40])
        self.assertLessEqual(len(text), 500)
        self.assertIn(" · son: gübre", text)
        self.assertTrue(all(e in body for e in uzun))

    def test_alinti_yoksa_eski_metin(self):
        text, _ = oturumozet.kur("k", "agy", ["/tmp/a.py", "/tmp/b.py"], ["devam et"])
        self.assertEqual(text, "Oturum k (agy): 2 dosya değişti, hafıza kaydı yazılmadı — a.py, b.py")


class YalnizElleArama(VaultCase):
    def oturum(self, sid="z", ist=ISTEK):
        for ev, ek in (("UserPromptSubmit", {"prompt": ist}),
                       ("PostToolUse", {"tool_name": "Edit", "tool_input": {"file_path": "/tmp/x.py"}}), ("SessionEnd", {})):
            hook.handle("claude", self.root, {"hook_event_name": ev, "session_id": sid, **ek}, None, NOW)

    def ara(self, mode, q="zeytin fidanları sulama takvimi"):
        return recall.search(self.root, q, scope="global", now=NOW, mode=mode, log=False).hits

    def test_elle_aramada_bulunur_otomatikte_bulunmaz(self):
        self.oturum()
        (h,) = self.ara("explicit")
        self.assertIn("zeytin", h.text)
        self.assertEqual(h.authored_by, "hook")
        self.assertEqual(self.ara("strict"), [])
        text, _ = inject.prompt_context(self.root, "zeytin fidanları sulama takvimi", "global", now=NOW, session="b", turn_id="1")
        self.assertNotIn("Oturum", text)

    def test_kart_metni_alinti_tasimaz(self):
        self.oturum()
        kart = inject.build_card(self.root, "global").text
        self.assertIn("1 dosya değişti, hafıza kaydı yazılmadı — x.py", kart)
        self.assertNotIn("zeytin", kart)

    def test_baska_kayitlar_otomatikte_kalir(self):
        # Yalnız oturum özeti elenir: ajan kaydı, yazarı boş kayıt ve kancanın öteki kayıtları (devir) aynen gelir.
        self.w(draft("Zeytin fidanları için sulama takvimi haftada iki", kind="episode"),
               draft("Devir: zeytin fidanları sulama takvimi hazırlandı", kind="episode", authored_by="hook",
                     source={"type": "tool", "ref": "bellek-devir:claude:1"}))
        self.assertEqual(len(self.ara("strict")), 2)

    def test_vektor_yolu_da_eler(self):
        self.oturum()
        gorulen = {}

        def sahte(root, q, ids, *a, **k):
            gorulen[len(gorulen)] = list(ids)
            return []
        with mock.patch.object(vektor, "search", sahte):
            for m in ("strict", "explicit"):
                recall.search(self.root, "zeytin", scope="global", now=NOW, mode=m, log=False, vector=True)
        self.assertEqual([len(gorulen.get(i, [])) for i in range(len(gorulen))], [1])  # yalnız elle arama id gönderir


if __name__ == "__main__":
    unittest.main()
