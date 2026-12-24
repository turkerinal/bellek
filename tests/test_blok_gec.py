"""S-192: blok yalnız teslim edilebilecek kayıt için seçilir; teslim edilen sonuç ve muhasebe değişmez."""

from __future__ import annotations

import json
import re
import unittest
from unittest import mock

from bellek import recall, textnorm

from .helpers import NOW, VaultCase, draft

ADLAR = ("kiraz", "vişne", "erik", "armut", "ayva", "incir", "nar", "dut")


class GecBlok(VaultCase):
    def setUp(self):
        super().setUp()
        self.ids = [x.id for x in self.w(*(
            draft(f"Zeplin raporu {a} bahçesinde bekler.",
                  body=f"## Giriş\n\n{a} hakkında genel not.\n\n## Ayrıntı\n\nZeplin raporu {a} dolabında, ikinci rafta.")
            for a in ADLAR))]
        # Sorgu sözcükleri kasada seyrek kalsın: her kayıtta geçen sözcük tek başına eşiği geçmez.
        self.w(*(draft(f"Dolgu{i} kaydı{i} başka{i} konu{i}.") for i in range(60)))

    def ara(self, vektor=None, **kw):
        with mock.patch.object(recall.vektor, "search", return_value=vektor), \
                mock.patch.object(recall, "best_block", wraps=recall.best_block) as bb:
            res = recall.search(self.root, "zeplin raporu", scope="global", now=NOW, vector=vektor is not None, **kw)
        return res, bb.call_count

    def test_only_delivered_hits_pick_a_block(self):
        res, n = self.ara(limit=3)
        self.assertEqual((res.returned, n), (3, 3))
        self.assertEqual((res.candidates, res.omitted_budget), (len(ADLAR), len(ADLAR) - 3))
        for h in res.hits:
            self.assertTrue(h.block_heading.endswith("Ayrıntı"), h.block_heading)
            self.assertIn("ikinci rafta", h.block)

    def test_zero_limit_and_small_budget_keep_the_count(self):
        for kw in (dict(limit=0), dict(limit=5, budget=1), dict(limit=5, budget=250), dict(limit=50, budget=99999)):
            res, _ = self.ara(**kw)
            self.assertEqual(res.returned + res.omitted_budget + res.omitted_threshold, len(ADLAR), kw)

    def test_hit_moved_up_by_vector_keeps_its_block(self):
        lex, _ = self.ara(limit=50, budget=99999)
        son = lex.hits[-1].id
        res, _ = self.ara([(son, 0.9)])
        h = next(h for h in res.hits if h.id == son)
        self.assertEqual(h.origin, "both")
        self.assertEqual((h.block, h.block_heading), (lex.hits[-1].block, lex.hits[-1].block_heading))
        self.assertTrue(h.block)

    def test_temporary_source_never_leaves(self):
        res, _ = self.ara([(self.ids[0], 0.9)], explain=True)
        self.assertNotIn("_kaynak", json.dumps(res.as_dict()))
        for h in res.hits:
            self.assertNotIn("_kaynak", h.__dict__)


class TekSatir(unittest.TestCase):
    def test_no_printable_character_is_a_break(self):
        kirici = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]")
        self.assertEqual([c for c in map(chr, range(0x3000)) if kirici.match(c) and c.isprintable()], [])
        self.assertEqual(textnorm.one_line("a \n b"), "a b")
        self.assertEqual(textnorm.one_line("a\tb  c"), "a\tb  c")


if __name__ == "__main__":
    unittest.main()
