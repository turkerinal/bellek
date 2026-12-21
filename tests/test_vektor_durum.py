"""Vektör aramasında geçerli bir boş yanıt ile sözcüksel geri dönüşü ayır."""

import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from bellek import audit, cli, fixture, inject, recall, vektor
from tests.helpers import NOW, VaultCase, draft


class VectorStatusTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.nid = self.w(draft("Kutup araştırmasında buzul kalınlığı ölçüldü."))[0].id
        self.query = "buzul kalınlığı"
        self.start_patch(mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "1"}))
        self.start_patch(mock.patch.object(vektor, "load_config", return_value={"enabled": True}))
        self.connect = self.start_patch(mock.patch.object(vektor, "connect", return_value=None))
        self.spawn = self.start_patch(mock.patch.object(vektor, "spawn", return_value=True))

    def start_patch(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def search(self, **kw):
        return recall.search(self.root, self.query, scope="global", now=NOW, log=False, **kw)

    def reply(self, data):
        sock = mock.Mock()
        sock.recv.return_value = data
        self.connect.return_value = (sock, None)
        return sock

    def counters(self):
        return [r["labels"] for r in audit.read_counters(self.root) if r["name"] == "vector_fallback"]

    def test_cold_start_preserves_lexical_result_and_log_false(self):
        base = self.search(vector=False)
        self.assertEqual([h.id for h in base.hits], [self.nid])
        for started, status in [(True, "starting"), (False, "unavailable")]:
            self.spawn.return_value = started
            result = self.search()
            self.assertEqual((result.vector_status, result.vector_fallback), (status, True))
            self.assertEqual((result.reason, result.hits), (base.reason, base.hits))
        self.assertEqual(self.counters(), [])

    def test_timeout_preserves_hits_and_closes_connection(self):
        sock = self.reply(b"")
        sock.recv.side_effect = TimeoutError
        res = self.search()
        self.assertEqual([h.id for h in res.hits], [self.nid])
        self.assertEqual((res.vector_status, res.vector_fallback), ("timeout", True))
        sock.close.assert_called_once()
        self.connect.side_effect = TimeoutError
        self.assertEqual(self.search().vector_status, "timeout")
        self.assertIsNone(vektor.request(self.root, {"op": "ping"}, 0.1))
        self.spawn.assert_not_called()

    def test_valid_responses_even_if_lexical_result_already_first(self):
        for hits, status in [([], "empty"), ([[self.nid, 0.9]], "ok")]:
            self.reply((json.dumps({"hits": hits}) + "\n").encode())
            res = self.search()
            self.assertEqual([h.id for h in res.hits], [self.nid])
            self.assertEqual(res.as_dict()["vector_status"], status)
            self.assertFalse(res.as_dict()["vector_fallback"])
        self.spawn.assert_not_called()

    def test_invalid_response_does_not_count_as_empty(self):
        mixed = json.dumps({"hits": [[self.nid, 0.9], None]}).encode()
        for data in (b"bad", b"[]", b'{"error":"server"}', b'{"hits":[null]}', b'{"hits":[["other",0.8]]}', mixed):
            self.reply(data + b"\n")
            res = self.search()
            self.assertEqual((res.vector_status, res.vector_fallback), ("invalid_response", True))
            self.assertEqual([h.id for h in res.hits], [self.nid])
        self.spawn.assert_not_called()

    def test_forced_vector_without_config_is_not_a_server_failure(self):
        with mock.patch.object(vektor, "load_config", return_value=None):
            res = recall.search(self.root, self.query, scope="global", now=NOW, vector=True)
        self.assertEqual((res.vector_status, res.vector_fallback), ("disabled", False))
        self.assertEqual([hit.id for hit in res.hits], [self.nid])
        self.assertEqual(self.counters(), [])
        self.connect.assert_not_called()
        self.spawn.assert_not_called()

    def test_forced_vector_respects_temporary_vault_opt_in(self):
        cases = [{"id": "i", "query": self.query, "expected": ["ice"], "band": "a"}]
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR": ""}):
            report = fixture.run_cases(self.root, cases, {"ice": self.nid}, NOW, vector=True)
        self.assertEqual(report["vector_status_counts"], {"disabled": 1})
        self.assertEqual(report["vector_fallbacks"], 0)
        self.connect.assert_not_called()
        self.spawn.assert_not_called()

    def test_intentional_skips_never_warn(self):
        for opts, status in [({"vector": False}, "disabled"), ({"as_of": NOW}, "as_of"),
                             ({"exclude_ids": {self.nid}}, "skipped")]:
            result = self.search(**opts)
            self.assertEqual((result.vector_status, result.vector_fallback), (status, False))
        _, stats = inject.prompt_context(self.root, "tamam", "global", now=NOW, session="s", turn_id="1")
        self.assertEqual((stats["vector_status"], stats["vector_fallback"]), ("skipped", False))
        self.connect.assert_not_called()
        self.spawn.assert_not_called()

    def test_hook_counts_only_fallback_without_prompt_or_warning_in_context(self):
        self.connect.side_effect = TimeoutError
        text, stats = inject.prompt_context(self.root, self.query, "global", now=NOW, session="s", turn_id="1")
        self.assertEqual((stats["vector_status"], stats["vector_fallback"]), ("timeout", True))
        self.connect.side_effect = None
        self.reply(b'{"hits":[]}\n')
        other, stats = inject.prompt_context(self.root, self.query, "global", now=NOW, session="t", turn_id="1")
        self.assertEqual((stats["vector_status"], stats["vector_fallback"]), ("empty", False))
        self.assertIn(self.query, text)
        self.assertEqual(text, other)
        self.assertEqual(self.counters(), [{"mode": "strict", "reason": "timeout"}])

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([*args, "--vault", str(self.root)])
        self.assertEqual(code, 0, err.getvalue())
        return out.getvalue(), err.getvalue()

    def test_cli_warning_json_and_status(self):
        out, err = self.run_cli("recall", self.query)
        self.assertIn(self.query, out)
        self.assertIn("başlatılıyor", err)
        self.assertNotIn(self.query, err)
        out, err = self.run_cli("recall", self.query, "--json")
        self.assertEqual(err, "")
        self.assertEqual(json.loads(out)["vector_status"], "starting")
        self.assertTrue(json.loads(out)["vector_fallback"])
        self.reply(b'{"hits":[]}\n')
        out, err = self.run_cli("recall", self.query, "--explain")
        self.assertIn("vektör empty", out)
        self.assertEqual(err, "")
        _, err = self.run_cli("recall", self.query, "--no-vector")
        self.assertEqual(err, "")
        out, _ = self.run_cli("status", "--json")
        self.assertEqual(json.loads(out)["counters"]["vector_fallback"], 2)

    def test_fixture_counts_responses_independently_of_recall(self):
        sock = self.reply(b"")
        sock.recv.side_effect = [TimeoutError, b'{"hits":[]}\n']
        cases = [{"id": str(i), "query": self.query, "expected": ["ice"], "band": "a"} for i in range(2)]
        report = fixture.run_cases(self.root, cases, {"ice": self.nid}, NOW, vector=True)
        self.assertEqual(report["recall5"], 1)
        self.assertEqual(report["vector_status_counts"], {"timeout": 1, "empty": 1})
        self.assertEqual(report["vector_fallbacks"], 1)
        self.assertEqual(self.counters(), [])
