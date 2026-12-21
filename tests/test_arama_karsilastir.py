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


def case(got, recall5=1.0, rr=1.0, status="disabled", as_of=False, **leaks):
    row = {"got": list(got), "recall5": recall5, "rr": rr, "wrong_first": False, "vector_status": status,
           "as_of": as_of}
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


class FakeClock:
    """Gerçek beklemesiz saat: `sleep` saati ilerletir."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, s):
        self.now += s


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
        self.assertIn("sonra kaydında strict: 1/3 vakada sözcüksel geri düşüş", " ".join(res["invalid"]))
        self.assertEqual(K.compare(ok, copy.deepcopy(ok))["code"], 0)

    def test_missing_vector_requests_are_invalid(self):
        ok = synthetic(vector=True, status="ok")
        partial = copy.deepcopy(ok)  # bir yolda bir vakanın isteği kayboldu, özetler yeniden hesaplandı
        partial["cases"]["explicit"]["p2"]["vector_status"] = "disabled"
        res = K.compare(ok, refresh(partial))
        self.assertEqual(res["code"], 2)
        self.assertIn("sonra kaydında explicit: 1/3 vakada vektör isteği yok (disabled 1), ölçüm eksik", res["invalid"])
        full = copy.deepcopy(ok)  # vektör açık görünüyor ama hiçbir istek yapılmamış: 3/3 → 0/0
        for mode in K.PATHS:
            for c in full["cases"][mode].values():
                c["vector_status"] = "disabled"
        res = K.compare(ok, refresh(full))
        self.assertEqual(res["code"], 2)
        self.assertEqual(len([p for p in res["invalid"] if "vektör isteği yok" in p]), 3)
        self.assertIn("KARŞILAŞTIRMA GEÇERSİZ", K.render(res))
        skipped = copy.deepcopy(ok)
        skipped["cases"]["prompt"]["n1"]["vector_status"] = "skipped"
        self.assertEqual(K.compare(refresh(skipped), ok)["code"], 2)

    def test_historical_view_is_a_legitimate_exception(self):
        a = synthetic(vector=True, status="ok")
        for rec in (a,):
            for mode in ("strict", "explicit"):
                rec["cases"][mode]["h1"] = case(["c"], status="as_of", as_of=True)
            refresh(rec)
        self.assertEqual(K.coverage(a), [])
        self.assertEqual(K.compare(a, copy.deepcopy(a))["code"], 0)
        b = copy.deepcopy(a)
        b["cases"]["strict"]["h1"]["vector_status"] = "ok"
        self.assertIn("strict: 1 geçmiş görünüm vakasında beklenmeyen vektör durumu", K.coverage(refresh(b)))

    def test_vector_off_record_must_not_use_vector(self):
        a = synthetic()
        b = copy.deepcopy(a)
        b["cases"]["strict"]["p1"]["vector_status"] = "ok"
        res = K.compare(a, refresh(b))
        self.assertEqual(res["code"], 2)
        self.assertIn("sonra kaydında strict: vektör kapalı kayıtta 1 vakada vektör durumu (ok 1)", res["invalid"])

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


class ServerCleanupTest(unittest.TestCase):
    """Vektörlü kaydın sunucu yaşam döngüsü; gerçek bekleme ve ağ yok."""

    def test_server_is_stopped_when_measurement_fails(self):
        root = Path(tempfile.gettempdir())
        with mock.patch.object(K, "start_server") as start, mock.patch.object(K, "wait_ready", return_value={}), \
                mock.patch.object(K, "stop_server") as stop:
            with self.assertRaises(ValueError):
                K.with_server(root, True, 1, lambda: (_ for _ in ()).throw(ValueError("ölçüm hatası")))
            start.assert_called_once_with(root)
            stop.assert_called_once_with(root)
            start.reset_mock()
            stop.reset_mock()
            self.assertEqual(K.with_server(root, False, 1, lambda: 7), (None, 7))
            start.assert_not_called()
            stop.assert_not_called()

    def test_failed_spawn_stops_immediately_without_quit(self):
        clock = FakeClock()
        with tempfile.TemporaryDirectory() as d:
            from bellek import vault
            root = vault.init_vault(Path(d) / "v")
            with mock.patch.object(vektor, "load_config", return_value={"python": "x"}), \
                    mock.patch.object(vektor, "enabled", return_value=True), \
                    mock.patch.object(vektor, "spawn", return_value=False) as spawn, \
                    mock.patch.object(vektor, "request") as req, mock.patch.object(K, "time", clock):
                with self.assertRaisesRegex(RuntimeError, "başlatılamadı"):
                    K.with_server(root, True, 900, lambda: self.fail("ölçüm koşmamalı"))
        spawn.assert_called_once()
        req.assert_not_called()  # stat de quit de yok
        self.assertEqual(clock.now, 0)

    def test_timeout_after_real_start_quits_server(self):
        clock = FakeClock()
        requests = []

        def request(r, q, t):
            requests.append(q["op"])
            if q["op"] == "quit" and requests.count("quit") == 2:
                return {"ok": True}  # ikinci kapatma denemesinde sunucu dinliyor
            return None
        with tempfile.TemporaryDirectory() as d:
            from bellek import vault
            root = vault.init_vault(Path(d) / "v")
            with mock.patch.object(vektor, "load_config", return_value={"python": "x"}), \
                    mock.patch.object(vektor, "enabled", return_value=True), \
                    mock.patch.object(vektor, "spawn", return_value=True) as spawn, \
                    mock.patch.object(vektor, "request", side_effect=request), mock.patch.object(K, "time", clock):
                with self.assertRaisesRegex(RuntimeError, "2 sn içinde 0 kaydı gömmedi"):
                    K.with_server(root, True, 2, lambda: self.fail("ölçüm koşmamalı"))
        spawn.assert_called_once()
        self.assertEqual(requests.count("stat"), 4)  # 2 sn, 0,5 sn arayla
        self.assertEqual(requests.count("quit"), 2)
        self.assertLess(clock.now, 10)

    def test_no_quit_loop_when_server_never_started(self):
        clock = FakeClock()
        with mock.patch.object(vektor, "load_config", return_value=None), \
                mock.patch.object(vektor, "request") as req, mock.patch.object(vektor, "spawn") as spawn, \
                mock.patch.object(K, "time", clock):
            with self.assertRaisesRegex(RuntimeError, "kurulu"):
                K.with_server(Path(tempfile.gettempdir()), True, 900, lambda: None)
        req.assert_not_called()
        spawn.assert_not_called()
        self.assertEqual(clock.now, 0)

    def test_stop_server_gives_up_after_wait(self):
        clock = FakeClock()
        with mock.patch.object(vektor, "request", return_value=None) as req, mock.patch.object(K, "time", clock):
            self.assertFalse(K.stop_server(Path(tempfile.gettempdir()), wait=3))
        self.assertEqual(req.call_count, 7)  # 0; 0,5; ... 3,0 sn
        self.assertEqual(clock.now, 3.0)

    def test_vector_run_refuses_without_install(self):
        with mock.patch.object(vektor, "load_config", return_value=None), mock.patch.object(vektor, "spawn") as sp:
            with self.assertRaisesRegex(RuntimeError, "kurulu"):
                K.start_server(Path(tempfile.gettempdir()))
        sp.assert_not_called()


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

    def test_counts_follow_holdout6_rules(self):
        for mode in K.PATHS:
            s = self.rec["paths"][mode]
            self.assertEqual(s["n"], len(self.rec["cases"][mode]))
            self.assertEqual(s["negative_returned"], sum(bool(c["got"]) for c in self.rec["cases"][mode].values()
                                                         if c["recall5"] is None))
        self.assertEqual((self.rec["paths"]["strict"]["positive"], self.rec["paths"]["strict"]["negative"]), (350, 150))

if __name__ == "__main__":
    unittest.main()
