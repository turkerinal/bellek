"""Tam ifadeler, sayısal birimler ve benzer başlıklı kısa notlar için karşı örnekler."""

from unittest.mock import patch

from bellek import constants, recall, textnorm
from .helpers import NOW, VaultCase, draft


class Precision(VaultCase):
    def rows(self, *texts):
        writes = self.w(*(draft(t) for t in texts))
        self.assertEqual([r.status for r in writes], ["written"] * len(texts))

    def find(self, query, mode="strict", **kwargs):
        result = recall.search(self.root, query, now=NOW, scope="global", mode=mode, explain=True,
                               vector=False, log=False, **kwargs)
        self.assertEqual(result.candidates, len(result.hits) + result.omitted_budget + result.omitted_threshold)
        return result

    def test_complete_phrase_can_match_one_word(self):
        self.rows("Timezone UTC olarak kaydedildi.", "Saat pili bitti.", "Dilimi büyük seçtim.")
        for mode in ("strict", "explicit"):
            first = self.find("SAAT DİLİMİ", mode).hits[0]
            self.assertIn("Timezone", first.text)
            self.assertEqual(first.explain["gate"], "phrase")

    def test_alternatives_can_share_first_term(self):
        self.rows("Yazı karakteri Garamond seçildi.", "Yazı kısa tutulacak.")
        self.assertEqual([h.text for h in self.find("yazı tipi").hits], ["Yazı karakteri Garamond seçildi."])

    def test_phrase_does_not_relax_other_questions(self):
        self.rows("Timezone UTC olarak kaydedildi.")
        for query in ("dilimi saat", "saat ve dilimi", "saat dilimi arızası", "saat"):
            with self.subTest(query=query):
                self.assertFalse(self.find(query).hits)

    def test_phrase_alternative_requires_every_part(self):
        self.rows("Yetkili sürücü belgesi yenilendi.", "Sürücü bekliyor.", "Belge onaylandı.")
        result = self.find("ehliyet")
        self.assertEqual([h.text for h in result.hits], ["Yetkili sürücü belgesi yenilendi."])

    def test_units_require_number_next_to_unit(self):
        self.rows("Kanyon 42 km uzunluğunda.", "Kanyon km işareti yenilendi.", "Kanyon 42 metre genişliğinde.")
        hits = self.find("Kanyon kaç kilometre?").hits
        self.assertEqual([h.text for h in hits], ["Kanyon 42 km uzunluğunda."])
        self.assertEqual(hits[0].explain["units"], textnorm.terms("kilometre"))

    def test_capacity_does_not_match_furniture(self):
        self.rows("Zümrüt salonuna 18 koltuk eklendi.", "Zümrüt koltuk rengi lacivert.")
        hits = self.find("Zümrüt: kaç kişilik salon?").hits
        self.assertEqual([h.text for h in hits], ["Zümrüt salonuna 18 koltuk eklendi."])

    def test_derived_duration_still_matches(self):
        self.rows("Gölge vardiyası 12 saatlik.")
        self.assertTrue(self.find("Gölge kaç saat?").hits)

    def test_named_field_suppresses_siblings_only_in_automatic_search(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı salı.",
                  "Opal vardiya başlangıcı perşembe.")
        query = "Safir vardiya başlangıcı"
        result = self.find(query)
        self.assertEqual(len(result.hits), 1)
        self.assertIn("Safir", result.hits[0].text)
        self.assertEqual(result.omitted_threshold, 2)
        self.assertEqual(len(self.find(query, mode="explicit").hits), 3)
        self.assertEqual(len(self.find("vardiya başlangıcı").hits), 3)
        with patch.dict(constants.CONSTANTS["series_min_names"], value=4):
            self.assertEqual(len(self.find(query).hits), 3)

    def test_two_names_and_distinct_evidence_are_preserved(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı salı.",
                  "Opal vardiya başlangıcı perşembe.")
        hits = self.find("Safir ve Yakut vardiya başlangıcı").hits
        self.assertEqual({h.text.split()[0] for h in hits}, {"Safir", "Yakut"})
        hits = self.find("Safir vardiya başlangıcı perşembe").hits
        self.assertTrue({"Safir", "Opal"} <= {h.text.split()[0] for h in hits})

    def test_answer_referring_to_named_subject_is_kept(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı Safir ile ortak.",
                  "Opal vardiya başlangıcı perşembe.")
        result = self.find("Safir vardiya başlangıcı pazartesi")
        self.assertEqual({h.text.split()[0] for h in result.hits}, {"Safir", "Yakut"})

    def test_repeated_names_do_not_form_a_series(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı salı.",
                  "Yakut vardiya başlangıcı perşembe.")
        self.assertEqual(len(self.find("Safir vardiya başlangıcı").hits), 3)

    def test_excluded_answer_cannot_hide_another_note(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı salı.",
                  "Opal vardiya başlangıcı perşembe.")
        query = "Safir vardiya başlangıcı"
        first = self.find(query).hits[0].id
        self.assertEqual(len(self.find(query, exclude_ids={first}).hits), 2)

    def test_nontrivial_body_is_kept(self):
        self.rows("Safir vardiya başlangıcı pazartesi.", "Yakut vardiya başlangıcı salı.",
                  "Opal vardiya başlangıcı perşembe.")
        # Dört notta yinelenen alan arama eşiğini tek başına geçebilsin.
        self.rows("Motor filtreleri değişti.", "Bilet numarası kaydedildi.", "Kiler kapısı kapalı.")
        row, = self.w(draft("Elmas vardiya başlangıcı cuma.", body="Teslimat notları ayrıca saklanır."))
        self.assertEqual(row.status, "written")
        self.assertIn(row.id, {h.id for h in self.find("Safir vardiya başlangıcı").hits})
