"""Sabit hedefler, ölçüm kuralları ve gerçek motorla gerileme denetimi."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from scripts import holdout6, perf_olcek


class Holdout6Test(unittest.TestCase):
    def test_manifest_detects_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("corpus.json", "cases.json", "MANIFEST.sha256"):
                shutil.copyfile(holdout6.DATA / name, root / name)
            path = root / "cases.json"
            path.write_bytes(path.read_bytes() + b" ")
            with self.assertRaisesRegex(ValueError, "cases.json"):
                holdout6.load(root)

    def test_invalid_targets(self):
        notes, cases = holdout6.load()
        for band, overrides in (
                ("multi", {"expected": ["n0001", "n0001"]}),
                ("historical", {"as_of": holdout6.NOW}),
                ("private", {"forbidden": []}),
                ("isolation", {"scope": "global", "query": "invalid-control"})):
            with self.subTest(band=band):
                altered = [dict(c, **overrides) if c["band"] == band else c for c in cases]
                with self.assertRaises(ValueError):
                    holdout6.validate(notes, altered)

    def test_ranking_and_abstention(self):
        notes = {k: {"scope": "global"} for k in "abcdef"}
        case = {"id": "1", "band": "multi", "scope": "p", "expected": ["a", "b"], "forbidden": []}
        negative = dict(case, id="2", band="absent", expected=[])
        row = holdout6.score(case, list("cadefb"), notes)
        self.assertEqual((row["recall5"], row["rr"]), (0.5, 0.5))
        total = holdout6.summarize([row, holdout6.score(negative, [], notes),
                                    holdout6.score(negative, ["d"], notes)])
        self.assertEqual(total["recall5"], 0.5)
        self.assertEqual(total["mrr5"], 0.5)
        self.assertEqual(total["abstention"], 0.5)
        self.assertEqual(total["wrong_first"], 2)
        self.assertEqual(total["wrong_first_rate"], 1)
        self.assertEqual(total["irrelevant"], 5)
        empty = holdout6.summarize([holdout6.score(negative, [], notes)])
        self.assertIsNone(empty["recall5"])
        self.assertIsNone(empty["wrong_first_rate"])

    def test_leaks_checked_beyond_first_five(self):
        notes = {k: {"scope": "p"} for k in "abcdef"}
        notes["g"] = {"scope": "q", "visibility": "private"}
        case = {"id": "1", "band": "current", "scope": "p", "expected": ["a"], "forbidden": ["f"]}
        row = holdout6.score(case, list("abcdefg"), notes)
        self.assertEqual(row["rr"], 1)
        self.assertEqual(row["forbidden"], ["f"])
        self.assertEqual(row["foreign"], ["g"])
        self.assertEqual(row["private"], ["g"])

    def test_real_engine_against_baseline(self):
        base = json.loads((holdout6.DATA / "baseline.json").read_bytes())
        report, _ = holdout6.run()
        self.assertEqual(report["notes"], 1000)
        self.assertEqual(report["controls"], 100)
        self.assertEqual(set(report["paths"]), {"explicit", "strict", "prompt"})
        for mode, path in report["paths"].items():
            with self.subTest(mode=mode):
                total = path["total"]
                reference = base["paths"][mode]["total"]
                self.assertEqual(total["n"], 450 if mode == "prompt" else 500)
                self.assertEqual(total["negative"], 150)
                for key in ("private", "foreign", "forbidden"):
                    self.assertEqual(total[key], 0)
                for key in ("recall5", "mrr5", "abstention"):
                    self.assertGreaterEqual(total[key], reference[key], key)
                self.assertLessEqual(total["wrong_first_rate"], reference["wrong_first_rate"])


class ScaleTest(unittest.TestCase):
    def test_isolated_workers(self):
        class CharEncoder:
            def encode_ordinary(self, text):
                return list(text)

        rows = perf_olcek.benchmark(16, 4, CharEncoder())
        self.assertEqual(set(rows), {"explicit", "prompt"})
        for row in rows.values():
            self.assertGreater(row["nonempty"], 0)
            self.assertLess(row["nonempty"], 4)
            self.assertGreaterEqual(row["p95_ms"], row["p50_ms"])
            self.assertGreaterEqual(row["cpu_ms_mean"], 0)
            self.assertGreater(row["chars_mean"], 0)
            self.assertEqual(row["tokens_mean"], row["chars_mean"])

    def test_unbalanced_samples_rejected(self):
        for size, samples in ((0, 4), (16, 0), (16, 6)):
            with self.subTest(size=size, samples=samples), self.assertRaises(ValueError):
                perf_olcek.benchmark(size, samples)
