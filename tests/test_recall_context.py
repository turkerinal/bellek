"""Sözcüksel aramada konu etiketleri, ölçüler ve diller arası karşılıklar."""

import unittest
from unittest.mock import patch

from bellek import constants, recall, textnorm
from bellek.retrieval.terms import matched_units, query_parts, requested_units

from .helpers import NOW, VaultCase, draft


class QueryParts(unittest.TestCase):
    def test_ambiguous_context_uses_normal_search(self):
        for query in ("sıcaklık (fırın)", "ölçüm sensör(kabin)", "(yalnız başlık)",
                      "yaz saati (bina (ofis))", "https://example.org/sayfa"):
            with self.subTest(query=query):
                self.assertEqual(query_parts(query), (set(), set()))

    def test_subject_not_counted_twice(self):
        subject, topic = query_parts("Terazi için terazi bakım takvimi")
        self.assertEqual(subject, textnorm.term_set("Terazi"))
        self.assertEqual(topic, textnorm.term_set("bakım takvimi"))

    def test_only_measure_immediately_after_number(self):
        for question, title in (("Kaç saat kaldı?", "12 saatlik vardiya"),
                                ("How many pages?", "20 pages")):
            with self.subTest(question=question):
                self.assertTrue(matched_units(title, requested_units(question)))
        self.assertFalse(matched_units("8 üretim hattı saat başı durur", requested_units("kaç saat")))
        self.assertFalse(requested_units("Vardiya saat ücreti"))


class ContextRetrieval(VaultCase):
    def search(self, query, mode="strict"):
        return recall.search(self.root, query, scope="global", now=NOW, log=False,
                             vector=False, explain=True, mode=mode)

    def test_context_alone_does_not_answer_question(self):
        self.w(draft("Bakır ada iskelesi cuma günleri kapalı."))
        for mode in ("strict", "explicit"):
            result = self.search("Meteoroloji tahmin çizelgesi (Bakır Ada)", mode)
            self.assertEqual(result.hits, [])
            self.assertEqual(result.reason, "below_threshold")
            self.assertEqual(result.omitted_threshold, 1)
            self.assertTrue(self.search("Bakır ada", mode).hits)

    def test_partial_subject_requires_independent_evidence(self):
        self.w(draft("Mor istasyon pil sıcaklığı ölçülüyor."))
        self.assertFalse(self.search("Kabin sıcaklığı çizelgesi (Mor Kuzey)").hits)
        self.assertTrue(self.search("Pil sıcaklığı çizelgesi (Mor Kuzey)").hits)

    def test_rare_subject_cannot_open_explicit_gate(self):
        self.w(draft("Zümrüt serisinin ekranı yenilendi."))
        self.assertFalse(self.search("Zümrüt: seyahat rezervasyonu", "explicit").hits)

    def test_subject_can_be_combined_with_translation(self):
        self.w(draft("Pusula bütçesi yıllık olarak belirlendi."))
        for query in ("Pusula: annual budget", "Pusula için annual budget", "annual budget (Pusula)"):
            hit = self.search(query).hits[0]
            self.assertIn("yakin_anlam", hit.explain)
            self.assertEqual(hit.explain["subject_mult"], constants.get("subject_mult"))

    def test_subject_priority_across_two_topics(self):
        self.w(draft("Turuncu fatura kesim günü salı."),
               draft("Turuncu teslimat perşembe yapılacak."),
               draft("Gri fatura kesim günü cuma."))
        query = "Turuncu: fatura kesim günü ve teslimat"
        hits = self.search(query).hits
        self.assertEqual(sum(h.text.startswith("Turuncu") for h in hits[:2]), 2)
        with patch.dict(constants.CONSTANTS["subject_mult"], value=1.0):
            self.assertIn("Gri", self.search(query).hits[1].text)

    def test_numeric_answer_outranks_unrelated_measure(self):
        self.w(draft("Rulo 30 metre uzunluğunda ve sarı renkli olarak sipariş edildi."),
               draft("Rulo 8 adet alındı."))
        result = self.search("Rulo: kaç metre alındı?")
        self.assertIn("30 metre", result.hits[0].text)
        self.assertEqual(result.hits[0].explain["units"], textnorm.terms("metre"))
        self.assertNotIn("units", result.hits[1].explain)

    def test_query_does_not_use_inaccessible_notes(self):
        writes = self.w(draft("Pusula yıllık bütçesi belirlendi.", extra={"visibility": "private"}),
                        draft("Pusula proje bütçesi haftalık hesaplanır.", scope="kuzey"))
        self.assertEqual([r.status for r in writes], ["written", "written"])
        for mode in ("strict", "explicit"):
            self.assertFalse(self.search("Pusula: annual budget", mode).hits)
