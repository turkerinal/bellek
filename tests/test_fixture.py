"""Ö10: fixture koşar, tabanı tutar ve her eşik değiştiğinde İLGİLİ bant kırmızıya döner.

Öldürücü testler: bir sabit bozulunca bant yeşil kalıyorsa ya eşik ölü ya fixture kör.
"""

import shutil
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

from bellek import constants as C
from bellek import fixture as F


@contextmanager
def patched(**vals):
    old = {k: C.CONSTANTS[k]["value"] for k in vals}
    try:
        for k, v in vals.items():
            C.CONSTANTS[k]["value"] = v
        yield
    finally:
        for k, v in old.items():
            C.CONSTANTS[k]["value"] = v


class FixtureRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        F.verify_manifest()
        cls.corpus = F.load("tr_corpus.json")
        cls.cases = F.load("tr_cases.json")["cases"]

    def run_fixture(self):
        d = Path(tempfile.mkdtemp(prefix="bellek-fx-"))
        try:
            km = F.build(d / "v", self.corpus)
            return F.run_cases(d / "v", self.cases, km, self.corpus["now"])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_coverage_and_baseline(self):
        F.check_coverage(self.cases)
        res = self.run_fixture()
        base = F.load("baseline.json")
        self.assertGreaterEqual(res["recall5"], base["recall5"], res["failed"])
        self.assertGreaterEqual(res["mrr"], base["mrr"], res["failed"])

    def test_build_carries_tags_and_lesson_fields(self):
        """S-76: holdout v2 korpusu yazma anı etiketlerini ve ders alanlarını taşır; etiket aramada eşleşir."""
        from bellek import recall
        corpus = {"version": 1, "now": "2026-11-12T12:00:00Z", "projects": {}, "sources": {}, "common_suffix": "",
                  "filler": {"count": 0, "seed": 1, "words_per_note": 1, "vocab": "x"},
                  "notes": [{"key": "a", "kind": "preference", "text": "Sabahları filtre kahve içerim.",
                             "tags": ["kafein"]},
                            {"key": "b", "kind": "lesson", "text": "Testi geçince bırakma.",
                             "pattern": "geçince bırakmak", "why_wrong": "hata gizlenir"}]}
        d = Path(tempfile.mkdtemp(prefix="bellek-fx-"))
        try:
            km = F.build(d / "v", corpus)
            self.assertEqual(set(km), {"a", "b"})
            hits = recall.search(d / "v", "kafein", scope="global", now=corpus["now"], log=False).hits
            self.assertEqual([h.id for h in hits], [km["a"]])
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_empty_set_is_error(self):  # A2
        with self.assertRaises(F.FixtureError) as cm:
            F.check_coverage([])
        self.assertEqual(cm.exception.code, F.EXIT_EMPTY_SET)
        with self.assertRaises(F.FixtureError) as cm:
            F.check_coverage([c for c in self.cases if c["band"] != "stale"])
        self.assertEqual(cm.exception.code, F.EXIT_EMPTY_BAND)

    def assertBandRed(self, band, **consts):
        with patched(**consts):
            res = self.run_fixture()
        self.assertLess(res["bands"][band]["recall5"], 1.0, f"{consts} değişince {band} hâlâ yeşil — eşik ölü ya da fixture kör")

    def test_kill_single_term_common(self):
        self.assertBandRed("single_term_common", single_term_max_df_ratio=1.0)

    def test_kill_multi_term_shared(self):
        self.assertBandRed("multi_term_shared", min_shared_cap=1)

    def test_kill_boost(self):
        self.assertBandRed("boost_scale", boost_due_task=0.0)

    def test_kill_stale_mult(self):
        self.assertBandRed("stale", stale_score_mult=1.0, missing_score_mult=1.0)

    def test_kill_g_single(self):
        self.assertBandRed("single_term_rare", g_single=10.0)

    def test_kill_block_floor(self):
        self.assertBandRed("passage_coverage", block_floor=1.01)

    def test_kill_explicit_threshold(self):
        self.assertBandRed("explicit_single_shared", explicit_term_r_idf=0.0, single_term_max_df_ratio=1.0)

    def test_kill_title_boost(self):
        self.assertBandRed("title_salience", title_weight=0.0)

    def test_kill_recall_dup(self):
        self.assertBandRed("recall_dup", dup_jaccard=1.01)

    def test_kill_echo_window(self):
        with patched(echo_window_seconds=-1):
            with self.assertRaises(F.FixtureError):
                self.run_fixture()


if __name__ == "__main__":
    unittest.main()
