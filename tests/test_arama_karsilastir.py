"""Arama karşılaştırma aracı: aynı sonuçta başarı, bozulmuş örnekte gerileme, geçersiz karşılaştırma."""

import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bellek import vektor
from scripts import arama_karsilastir as K


def case(got, recall5=1.0, rr=1.0, status="disabled", **leaks):
    row = {"got": list(got), "recall5": recall5, "rr": rr, "wrong_first": False, "vector_status": status}
    row.update({k: leaks.get(k, []) for k in K.LEAKS})
    return row


def synthetic(vector=False, status="disabled"):
    cases = {"p1": case(["a", "x"], status=status), "p2": case(["y", "b"], rr=0.5, status=status),
             "n1": case([], recall5=None, rr=None, status=status)}
    rec = {"format": K.FORMAT, "version": "t", "data": "d", "vector": vector, "notes": 3, "paths": {}, "cases": {}}
    for mode in K.PATHS:
        rec["cases"][mode] = copy.deepcopy(cases)
        rec["paths"][mode] = summarize(rec["cases"][mode])
    return rec


def summarize(cases):
    rows = [dict(v, id=k, band="b", irrelevant=0) for k, v in cases.items()]
    return K.path_summary(rows)


def refresh(rec):
    for mode in K.PATHS:
        rec["paths"][mode] = summarize(rec["cases"][mode])
    return rec


class CompareTest(unittest.TestCase):
    def test_identical_runs_pass(self):
        a = synthetic()
        res = K.compare(a, copy.deepcopy(a))
        self.assertEqual((res["code"], res["worse"], res["metric_drops"], res["invalid"]), (0, [], [], []))
        self.assertIn("GERİLEME YOK", K.render(res))

    def test_corrupted_copy_is_detected(self):
        a = synthetic()
        corruptions = {
            "doğru kayıt geriledi": lambda c: c["p1"].update(got=["x", "a"], rr=0.5),
            "Recall@5 düştü": lambda c: c["p1"].update(got=["x"], recall5=0.0, rr=0.0),
            "yanıtsız sorgu sonuç döndürdü": lambda c: c["n1"].update(got=["z"]),
            "foreign sızıntısı": lambda c: c["p2"].update(foreign=["y"]),
        }
        for reason, corrupt in corruptions.items():
            with self.subTest(reason=reason):
                b = copy.deepcopy(a)
                corrupt(b["cases"]["strict"])
                res = K.compare(a, refresh(b))
                self.assertEqual(res["code"], 1)
                self.assertIn({"path": "strict", "id": next(w["id"] for w in res["worse"]), "reason": reason},
                              res["worse"])
                self.assertTrue(res["metric_drops"])
                self.assertIn("GERİLEME VAR", K.render(res))

    def test_improvement_is_not_regression(self):
        a = synthetic()
        b = copy.deepcopy(a)
        b["cases"]["explicit"]["p2"].update(got=["b", "y"], rr=1.0)
        res = K.compare(a, refresh(b))
        self.assertEqual((res["code"], res["better"]), (0, [{"path": "explicit", "id": "p2"}]))

    def test_tolerance_applies_to_totals_not_cases(self):
        a = synthetic()
        b = copy.deepcopy(a)
        b["cases"]["prompt"]["p1"].update(got=["x", "a"], rr=0.5)
        res = K.compare(a, refresh(b), tolerance=1.0)
        self.assertEqual((res["code"], res["metric_drops"]), (1, []))

    def test_invalid_comparisons(self):
        a = synthetic()
        b = copy.deepcopy(a)
        b["data"] = "other"
        self.assertEqual(K.compare(a, b)["code"], 2)
        self.assertEqual(K.compare(a, synthetic(vector=True, status="ok"))["code"], 2)
        ok = synthetic(vector=True, status="ok")
        fell = synthetic(vector=True, status="ok")
        fell["cases"]["strict"]["p1"]["vector_status"] = "unavailable"
        refresh(fell)
        res = K.compare(ok, fell)
        self.assertEqual(res["code"], 2)
        self.assertIn("sonra kaydında 1 sözcüksel geri düşüş", " ".join(res["invalid"]))
        self.assertEqual(K.compare(ok, copy.deepcopy(ok))["code"], 0)

    def test_vector_summary_separates_valid_responses(self):
        rows = [{"vector_status": s} for s in ("ok", "ok", "empty", "starting", "unavailable", "timeout", "disabled",
                                                "as_of", "skipped")]
        v = K.vector_summary(rows)
        self.assertEqual((v["requests"], v["valid"], v["ok"], v["empty"], v["fallback"]), (6, 3, 2, 1, 3))

    def test_cli_exit_codes(self):
        a = synthetic()
        b = copy.deepcopy(a)
        b["cases"]["strict"]["n1"]["got"] = ["z"]
        refresh(b)
        with tempfile.TemporaryDirectory() as d:
            pa, pb = Path(d) / "a.json", Path(d) / "b.json"
            pa.write_text(json.dumps(a), encoding="utf-8", newline="")
            pb.write_text(json.dumps(b), encoding="utf-8", newline="")
            with redirect_stdout(io.StringIO()):
                self.assertEqual(K.main(["karsilastir", str(pa), str(pa)]), 0)
                self.assertEqual(K.main(["karsilastir", str(pa), str(pb)]), 1)
            out = io.StringIO()
            with redirect_stdout(out):
                K.main(["karsilastir", str(pa), str(pb), "--json"])
            self.assertEqual(json.loads(out.getvalue())["worse"][0]["id"], "n1")


class RealEngineTest(unittest.TestCase):
    """Gerçek motorla Holdout6, vektör kapalı: ağ ya da sunucu kullanılmaz."""

    @classmethod
    def setUpClass(cls):
        with mock.patch.object(vektor, "connect") as conn, mock.patch.object(vektor, "spawn") as sp:
            cls.rec = K.run(vector=False)
        cls.connect_calls, cls.spawn_calls = conn.call_count, sp.call_count

    def test_offline_and_disabled(self):
        self.assertEqual((self.connect_calls, self.spawn_calls), (0, 0))
        for s in self.rec["paths"].values():
            self.assertEqual(s["vector"]["requests"], 0)
        self.assertEqual(self.rec["notes"], 1000)

    def test_same_run_passes_and_corrupted_run_fails(self):
        self.assertEqual(K.compare(self.rec, copy.deepcopy(self.rec))["code"], 0)
        bad = copy.deepcopy(self.rec)
        strict = bad["cases"]["strict"]
        cid = next(k for k, v in sorted(strict.items()) if v["rr"] == 1.0 and len(v["got"]) > 1)
        row = strict[cid]
        row["got"] = row["got"][1:] + row["got"][:1]
        row["rr"], row["recall5"] = 0.0, 0.0
        res = K.compare(self.rec, refresh(bad))
        self.assertEqual(res["code"], 1)
        self.assertEqual(res["worse"], [{"path": "strict", "id": cid, "reason": "Recall@5 düştü"}])

    def test_vector_run_refuses_without_install(self):
        with mock.patch.object(vektor, "load_config", return_value=None), mock.patch.object(vektor, "spawn") as sp:
            with self.assertRaisesRegex(RuntimeError, "kurulu"):
                K.wait_for_server(Path(tempfile.gettempdir()), 1)
        sp.assert_not_called()

    def test_counts_follow_holdout6_rules(self):
        for mode in K.PATHS:
            s = self.rec["paths"][mode]
            self.assertEqual(s["n"], len(self.rec["cases"][mode]))
            self.assertEqual(s["negative_returned"], sum(bool(c["got"]) for c in self.rec["cases"][mode].values()
                                                         if c["recall5"] is None))
        self.assertEqual((self.rec["paths"]["strict"]["positive"], self.rec["paths"]["strict"]["negative"]), (350, 150))

if __name__ == "__main__":
    unittest.main()
