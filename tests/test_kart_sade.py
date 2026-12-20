"""Kart sadeleştirme: ilgili iş süzgeci, yaşlı geçmiş, hedef bütçe ve kurallar için büyüme."""
import unittest
from unittest import mock

from bellek import constants as C
from bellek import index, inject, vault

from .helpers import NOW, VaultCase, draft
from .test_cihaz_kart import is_, sahte_cihaz

BUGUN = NOW[:10]  # 2026-11-12
ESKI_YAZIM = "2026-10-20T00:00:00Z"  # `card_task_soon_days` dışında açılmış işler


def isler_bolumu(text: str) -> str:
    if "## " + inject.SECTION_TITLES["Açık işler"] not in text:
        return ""
    return text.split("## " + inject.SECTION_TITLES["Açık işler"], 1)[1].split("\n## ", 1)[0]


class Isler(VaultCase):
    def setUp(self):
        super().setUp()
        with sahte_cihaz():
            self.w(is_("Proje vadesiz işi", scope="projx"),
                   is_("Global vadesiz iş"),
                   is_("Global gecikmiş iş", due="2026-11-01"),
                   is_("Global yakın iş", due="2026-11-16"),
                   is_("Global uzak iş", due="2026-12-30"),
                   is_("Başka cihazın gecikmiş işi", cihaz="cihaz-ornek-b", due="2026-11-02"),
                   is_("Bu cihazın vadesiz işi", cihaz="cihaz-ornek-a"), now=ESKI_YAZIM)

    def card(self, scope="projx", **kw):
        with sahte_cihaz():
            return inject.build_card(self.root, scope, now=NOW, short_ids=False, **kw)

    def test_proje_kartinda_yalniz_ilgili_isler(self):
        card = self.card()
        sec = isler_bolumu(card.text)
        for t in ("Proje vadesiz işi", "Global gecikmiş iş", "Global yakın iş", "Bu cihazın vadesiz işi"):
            self.assertIn(t, sec)
        self.assertIn("overdue", sec)
        for t in ("Global vadesiz iş", "Global uzak iş", "Başka cihazın gecikmiş işi"):
            self.assertNotIn(t, card.text)
        self.assertIn(inject.OTHER_TASKS_LINE.format(
            n=3, baska=f" (1 assigned to other devices, 1 open over {C.get('card_stale_task_days')}d)"), card.text)
        self.assertIn("`./bellek task list`", card.text)
        # Muhasebe: gizlenen işler candidates = returned + omitted dengesinde sayılır.
        self.assertEqual(card.candidates, card.returned + card.omitted_budget)

    def test_global_kartta_yalniz_acil_ve_yeni_isler(self):
        # Kasa kökü global kapsamdır ve işlerin çoğu globaldir: "kapsamın kendi işi" orada süzgeci boşa çıkarıyordu.
        with sahte_cihaz():
            self.w(is_("Global yeni vadesiz iş"), now=NOW)
        sec = isler_bolumu(self.card("global").text)
        for t in ("Global gecikmiş iş", "Global yakın iş", "Bu cihazın vadesiz işi", "Global yeni vadesiz iş"):
            self.assertIn(t, sec)
        for t in ("Global vadesiz iş\n", "Global uzak iş", "Başka cihazın gecikmiş işi", "Proje vadesiz işi"):
            self.assertNotIn(t, sec)
        self.assertIn(inject.OTHER_TASKS_LINE.format(
            n=3, baska=f" (1 assigned to other devices, 1 open over {C.get('card_stale_task_days')}d)"), sec)

    def test_gizlenen_bayat_isler_sayilir(self):
        # "still current?" işareti gizlenen işte görünmez; temizlik hatırlatması sayı satırında kalır.
        n = C.get("card_stale_task_days")
        with sahte_cihaz():
            self.w(is_("Çok eski vadesiz iş"), now="2026-09-01T00:00:00Z")
        sec = isler_bolumu(self.card("global").text)
        self.assertIn(inject.OTHER_TASKS_LINE.format(
            n=4, baska=f" (1 assigned to other devices, 2 open over {n}d)"), sec)

    def test_butceye_sigmayan_is_tek_sayi_satirinda(self):
        with sahte_cihaz():
            self.w(*[is_(f"Acil iş {i}: " + "ayrıntı " * 30, due="2026-11-13") for i in range(30)], now=ESKI_YAZIM)
        card = self.card("global")
        sec = isler_bolumu(card.text)
        self.assertEqual(sec.count("not shown"), 1, sec)
        self.assertNotIn("more records not shown", sec)
        self.assertIn("`./bellek task list`", sec)
        self.assertEqual(card.candidates, card.returned + card.omitted_budget)

    def test_devredilen_oturumda_is_satiri_yok(self):
        text = self.card(acik_isler=False).text
        self.assertNotIn("Other open tasks", text)
        self.assertEqual(isler_bolumu(text), "")

    def test_acil_is_baski_altinda_karti_buyutur(self):
        long_rule = " ".join(["kural"] * 40)
        self.w(*[draft(f"Tercih {i}: {long_rule}", kind="preference") for i in range(22)], now=NOW)
        card = self.card()
        self.assertEqual(card.urgent_omitted, [])
        self.assertEqual(card.rules_omitted, [])
        self.assertIn("Global gecikmiş iş", card.text)
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))


class Gecmis(VaultCase):
    def test_tavan_ve_yas_suzgeci(self):
        for i in range(5):
            self.w(draft(f"Yeni karar {i}", kind="decision"), now=f"2026-11-0{i + 5}T00:00:00Z")
        for i in range(4):
            self.w(draft(f"Oturum {i}", kind="episode"), now=f"2026-11-0{i + 5}T00:00:00Z")
        card = inject.build_card(self.root, "global", now=NOW, short_ids=False)
        self.assertEqual(card.sections["Son kararlar"]["returned"], C.get("card_recent_decisions"))
        self.assertEqual(card.sections["Son oturumlar"]["returned"], C.get("card_recent_episodes"))
        self.assertIn("Yeni karar 4", card.text)
        self.assertNotIn("Yeni karar 1", card.text)

    def test_eski_gecmisten_yalniz_en_yenisi(self):
        for i in range(3):
            self.w(draft(f"Eski karar {i}", kind="decision"), now=f"2026-09-0{i + 1}T00:00:00Z")
        self.w(draft("Eski oturum", kind="episode"), now="2026-08-01T00:00:00Z")
        card = inject.build_card(self.root, "global", now=NOW, short_ids=False)
        self.assertIn("Eski karar 2", card.text, "bölümün en yenisi yaşından bağımsız kalır")
        self.assertNotIn("Eski karar 1", card.text)
        self.assertIn("Eski oturum", card.text)
        self.assertEqual(card.candidates, card.returned + card.omitted_budget)


class Butce(VaultCase):
    DEVIR = ("# Devir kartı\n\n## 2026-11-12 son durum\n\n" + "Yapılan iş ve sıradaki adım ayrıntısı. " * 40
             + "\n\n## 2026-11-01 eski\n\neski kart\n")

    def pinned(self, name, body):
        d = self.root / "pinned"
        d.mkdir(exist_ok=True)
        (d / name).write_text(body, encoding="utf-8", newline="")

    def test_hedef_butce_ve_sabitler(self):
        self.assertLessEqual(C.get("card_target_chars"), C.get("card_budget_chars"))
        self.assertTrue(4000 <= C.get("card_target_chars") <= 5000)

    def test_olagan_kasa_hedefte_kalir(self):
        self.w(*[draft(f"Tercih {i}: kısa ve net yanıt ver, örnek {i}.", kind="preference") for i in range(8)],
               *[draft(f"Karar {i}: " + "ayrıntı " * 20, kind="decision") for i in range(6)],
               *[draft(f"Oturum {i}: " + "olay " * 30, kind="episode") for i in range(6)], now=NOW)
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertLessEqual(len(card.text), C.get("card_target_chars"))
        self.assertEqual(card.rules_omitted, [])

    def test_kural_kaybi_yok_kart_tavana_kadar_buyur(self):
        long_rule = " ".join(["kural"] * 30)
        prefs = self.w(*[draft(f"Tercih {i}: {long_rule}", kind="preference") for i in range(25)], now=NOW)
        self.w(*[draft(f"Karar {i}: " + "ayrıntı " * 20, kind="decision") for i in range(6)], now=NOW)
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertEqual(card.rules_omitted, [])
        self.assertTrue({p.id for p in prefs} <= {i for i, _ in card.items})
        self.assertGreater(len(card.text), C.get("card_target_chars"))
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        self.assertGreaterEqual(card.sections["Son kararlar"]["returned"], 1, "geçmiş tabanı korunur")

    def test_devir_karti_hedef_butcede_kisalmaz(self):
        self.pinned("devir.md", self.DEVIR)
        self.w(draft("Kısa yanıt ver.", kind="preference"), now=NOW)
        index.rebuild(self.root, NOW)

        def doc_line(card):
            return next(ln for ln in card.text.splitlines() if ln.startswith("- [doc:"))

        hedef = inject.build_card(self.root, "global", now=NOW)
        tavan = inject.build_card(self.root, "global", now=NOW, budget=C.get("card_budget_chars"))
        self.assertEqual(doc_line(hedef), doc_line(tavan))
        self.assertIn("2026-11-12 son durum", doc_line(hedef))

    def test_acik_butce_buyumez(self):
        self.w(*[draft(f"Tercih {i}: " + "kural " * 30, kind="preference") for i in range(25)], now=NOW)
        card = inject.build_card(self.root, "global", now=NOW, budget=2000)
        self.assertLessEqual(len(card.text), 2000)
        self.assertTrue(card.rules_omitted, "açık bütçe (ekonomik mod) tavanı korur; taşan kural ilk mesajla gelir")

    def test_buyume_dongusu_veriyi_tek_kez_toplar(self):
        long_rule = " ".join(["kural"] * 30)
        self.w(*[draft(f"Tercih {i}: {long_rule}", kind="preference") for i in range(25)],
               *[draft(f"Karar {i}: " + "ayrıntı " * 20, kind="decision") for i in range(4)], now=NOW)
        with mock.patch.object(inject, "_prepare_card_data", wraps=inject._prepare_card_data) as prep, \
                mock.patch.object(index, "validity", wraps=index.validity) as val:
            card = inject.build_card(self.root, "global", now=NOW)
        self.assertGreater(len(card.text), C.get("card_target_chars"))
        self.assertEqual(prep.call_count, 1)
        self.assertEqual(val.call_count, 1)
        # Büyüme sonucu tek seferlik eşdeğer bütçeyle byte-aynı olmalı.
        b = min(C.get("card_target_chars"), C.get("card_budget_chars"))
        while b < len(card.text):
            b = min(C.get("card_budget_chars"), b + C.get("card_grow_step_chars"))
        ref = inject.build_card(self.root, "global", now=NOW, budget=b)
        self.assertEqual(card.text, ref.text)

    def test_agy_kural_tekrari_yalniz_dogrulaninca_kalkar(self):
        vault.ensure_agents(self.root)
        gem = self.root / "GEMINI.md"
        # GEMINI.md yokken kurallar kuyrukta kalır.
        if gem.exists():
            gem.unlink()
        self.assertIn(vault.PROJE_GIT, inject.card_rules(self.root, "global", str(self.root), "agy"))
        # GEMINI.md var ama @AGENTS.md içermiyorsa kurallar kalır.
        gem.write_text("# sadece not\n", encoding="utf-8", newline="")
        self.assertIn(vault.PROJE_GIT, inject.card_rules(self.root, "global", str(self.root), "agy"))
        # GEMINI.md @AGENTS.md içeriyor ve AGENTS.md 3 kuralı taşıyor + cwd kasa içinde: tekrar kalkar.
        gem.write_text("@AGENTS.md\n", encoding="utf-8", newline="")
        kisa = inject.card_rules(self.root, "global", str(self.root), "agy")
        self.assertNotIn(vault.PROJE_GIT, kisa)
        self.assertNotIn(vault.KULLANICI_KOMUT, kisa)
        self.assertNotIn(vault.LANGUAGE_RULE, kisa)
        # Kasa dışı cwd'de kurallar kalır.
        self.assertIn(vault.PROJE_GIT, inject.card_rules(self.root, "global", str(self.root.parent), "agy"))
        # AGENTS.md içinden bir kural silinirse belirsiz/eksik sayılır, kurallar kalır.
        agents = self.root / "AGENTS.md"
        agents.write_text(agents.read_text(encoding="utf-8").replace(vault.KULLANICI_KOMUT, ""), encoding="utf-8", newline="")
        self.assertIn(vault.PROJE_GIT, inject.card_rules(self.root, "global", str(self.root), "agy"))


if __name__ == "__main__":
    unittest.main()
