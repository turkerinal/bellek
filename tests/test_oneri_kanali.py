"""0.65.0 öneri kanalı: `proposals approve|reject --kanal telegram --kimlik N` etkileşimsiz İNSAN kanalıdır.

Öldürücü: CLI'deki ajan ortamı denetimi kaldırılırsa `test_agent_env_rejected_*` kırmızı; kabuk kapısındaki
`proposal_decision` kuralı kaldırılırsa `HookBlocksProposalDecision` kırmızı; kaynak referansı değişirse
`test_channel_accepted_*` kırmızı.
"""

import argparse
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from bellek import audit, cli, index, night, shellgate, yetki
from bellek.hosts import hook

from .helpers import NOW, ONAY_ANI, VaultCase, draft, merge_proposal

BASE = "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."
MID = "Sunucu yedeği her gece restic ile alınır."  # Jaccard 0,625: orta kademe → öneri
CLEAN = {k: "" for k in cli.AGENT_ENV}


def denied(out):
    return json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


class ProposalChannel(VaultCase):
    def setUp(self):
        super().setUp()
        self.a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        merge_proposal(self.root, self.a, b)  # S-177: gece turu artık merge önerisi üretmez
        (meta, _), = night.list_proposals(self.root)
        self.pid = meta["id"]
        self.ancestor = None

    def run_cli(self, op, env, kanal="telegram", kimlik="123456"):
        args = argparse.Namespace(vault=str(self.root), op=op, id=self.pid, reason=None, cmd="proposals", json=False,
                                  session="", kanal=kanal, kimlik=kimlik, all=False)
        err = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch.object(cli.context, "find_vault", return_value=self.root), \
                mock.patch.object(cli.context, "_agent_ancestor", return_value=self.ancestor), \
                mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch.object(cli.context, "utcnow", return_value=ONAY_ANI), \
                mock.patch.object(cli.context, "_autocommit"), redirect_stdout(io.StringIO()), redirect_stderr(err):
            return cli.cmd_proposals(args), err.getvalue()

    def _decisions(self):
        conn = index.connect(self.root)
        try:
            return [dict(r) for r in conn.execute("SELECT id, action, target FROM notes_meta WHERE action IS NOT NULL")]
        finally:
            conn.close()

    def _states(self):
        conn = index.connect(self.root)
        try:
            return index.validity(conn)
        finally:
            conn.close()

    def test_channel_accepted_for_non_agent_env_approve(self):
        code, err = self.run_cli("approve", CLEAN)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._states()[self.a], "archived")
        self.assertEqual(night.list_proposals(self.root), [])
        dec, = [d for d in self._decisions() if d["target"] == self.pid]
        text = next(self.root.glob(f"notes/**/{dec['id']}.md")).read_text(encoding="utf-8")
        self.assertIn(f"telegram:123456:proposal:{self.pid}", text)
        self.assertIn("\"authored_by\": \"user\"", text)
        names = [c["name"] for c in audit.read_counters(self.root)]
        self.assertIn("proposal_decided", names)

    def test_approve_when_target_already_archived_closes_proposal(self):
        # Kullanıcı eski kaydı önce elle arşivlediyse onay hedefi zaten uygulanmıştır: kapı reddetmez, öneri kapanır.
        from bellek import vault
        self.w(vault.Draft(kind="decision", text="eski kayıt elle arşivlendi", source={"type": "tool", "ref": "t"},
                           extra={"action": "archive", "target": self.a, "reason_code": "x"}),
               now="2026-11-12T15:00:00Z")
        self.assertEqual(self._states()[self.a], "archived")
        code, err = self.run_cli("approve", CLEAN)
        self.assertEqual(code, 0, err)
        self.assertEqual(night.list_proposals(self.root), [])
        self.assertTrue([d for d in self._decisions() if d["target"] == self.pid])

    def test_approve_with_one_target_still_active_and_mismatch_rejected(self):
        # Hedef hâlâ aktif ama kanıt değişmişse (kayıt düzenlendi) kapı eskisi gibi reddeder.
        with mock.patch.object(night, "gate_check", return_value=(False, "evidence_mismatch:x")):
            code, err = self.run_cli("approve", CLEAN)
        self.assertEqual(code, 1)
        self.assertIn("evidence_mismatch", err)
        self.assertEqual(len(night.list_proposals(self.root)), 1)

    def test_channel_reject_keeps_record(self):
        code, err = self.run_cli("reject", CLEAN)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._states()[self.a], "active")
        self.assertEqual(night.list_proposals(self.root), [])

    def test_agent_env_rejected_for_each_marker(self):
        for k in cli.AGENT_ENV:
            code, err = self.run_cli("approve", {**CLEAN, k: "1"})
            self.assertEqual(code, 1, k)
            self.assertIn("ajan", err)
        self.assertEqual(len(night.list_proposals(self.root)), 1)
        self.assertEqual(self._states()[self.a], "active")
        reasons = [c["labels"].get("reason") for c in audit.read_counters(self.root) if c["name"] == "gate_blocked"]
        self.assertIn("proposal_channel_agent", reasons)

    def test_agent_ancestor_rejected_even_with_clean_env(self):
        self.ancestor = "opencode"
        code, err = self.run_cli("approve", CLEAN)
        self.assertEqual(code, 1)
        self.assertIn("ajan", err)
        self.assertEqual(len(night.list_proposals(self.root)), 1)

    def test_ancestor_probe_sees_this_process_chain(self):
        # Test koşucusunun kendisi bir ajan altında olabilir ya da olmayabilir: yalnız tip ve çökmeme sözleşmesi.
        r = cli._agent_ancestor()
        self.assertTrue(r is None or isinstance(r, str))

    def test_ancestor_probe_matches_agent_names(self):
        fake = {"comm": "opencode\n", "cmdline": b"/usr/bin/opencode\0serve\0", "stat": "10 (opencode) S 1 0"}
        def read_text(self_, *a, **k):
            return fake[self_.name]
        def read_bytes(self_):
            return fake["cmdline"]
        with mock.patch.object(cli.os, "getppid", return_value=10), \
                mock.patch.object(cli.context.Path, "read_text", read_text), mock.patch.object(cli.context.Path, "read_bytes", read_bytes):
            self.assertEqual(cli._agent_ancestor(), "opencode")
        fake.update(comm="python3\n", cmdline=b"/usr/bin/python3\0-m\0yonlendirici\0", stat="10 (python3) S 1 0")
        with mock.patch.object(cli.os, "getppid", return_value=10), \
                mock.patch.object(cli.context.Path, "read_text", read_text), mock.patch.object(cli.context.Path, "read_bytes", read_bytes):
            self.assertIsNone(cli._agent_ancestor())

    def test_identity_must_be_numeric(self):
        for kimlik in ("", None, "abc", "12; rm"):
            code, _ = self.run_cli("approve", CLEAN, kimlik=kimlik)
            self.assertEqual(code, 2, kimlik)
        self.assertEqual(len(night.list_proposals(self.root)), 1)

    def test_without_channel_non_interactive_still_blocked(self):
        with mock.patch("bellek.yetki.ask_consent", side_effect=yetki.YetkiError("kanal yok")):
            code, err = self.run_cli("approve", CLEAN, kanal=None, kimlik=None)
        self.assertEqual(code, 1)
        self.assertEqual(len(night.list_proposals(self.root)), 1)

    def test_agent_request_is_asked_to_the_user(self):
        """S-144: ajan ister, kullanıcı tek dokunuşla karar verir; ret hiçbir şeyi değiştirmez."""
        with mock.patch("bellek.yetki.ask_consent", return_value=False) as ask:
            code, _ = self.run_cli("approve", {**CLEAN, "CLAUDECODE": "1"}, kanal=None, kimlik=None)
        self.assertEqual(code, 1)
        self.assertEqual(ask.call_args.kwargs["baglam"], {"tur": "oneri", "oneri": self.pid})
        self.assertIn(self.pid, ask.call_args[0][1])
        self.assertEqual(self._states()[self.a], "active")
        with mock.patch("bellek.yetki.ask_consent", return_value=True):
            code, err = self.run_cli("approve", {**CLEAN, "CLAUDECODE": "1"}, kanal=None, kimlik=None)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._states()[self.a], "archived")

    def test_list_json_has_summary_lines(self):
        args = argparse.Namespace(vault=str(self.root), op="list", id=None, reason=None, cmd="proposals", json=True,
                                  session="", kanal=None, kimlik=None, all=False)
        out = io.StringIO()
        with mock.patch.object(cli.context, "find_vault", return_value=self.root), redirect_stdout(out):
            self.assertEqual(cli.cmd_proposals(args), 0)
        item, = json.loads(out.getvalue())
        self.assertEqual(item["id"], self.pid)
        self.assertTrue(any(s.startswith("eski:") for s in item["ozet"]), item["ozet"])

    def test_parser_accepts_channel_flags(self):
        ns = cli.build_parser().parse_args(["proposals", "approve", "x", "--kanal", "telegram", "--kimlik", "5"])
        self.assertEqual((ns.kanal, ns.kimlik), ("telegram", "5"))


class HookBlocksProposalDecision(VaultCase):
    def pre(self, cmd):
        return hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "pk",
                                                 "cwd": str(self.root), "tool_name": "Bash",
                                                 "tool_input": {"command": cmd}}, None, NOW)

    def test_agent_shell_channel_impersonation_denied(self):
        for cmd in ("env -u OPENCODE -u CLAUDECODE ./bellek proposals approve dup-x --kanal telegram --kimlik 1",
                    "python3 -m bellek pro'posals' appr\\ove dup-x --kanal tele'gram' --kimlik 1",
                    "bash -c \"bellek proposals approve x --kanal telegram --kimlik 1\"",
                    "bellek proposals \\\n  approve x --kanal telegram", "bellek proposals approve x --kan=telegram --kimlik 1"):
            out = self.pre(cmd)
            self.assertTrue(denied(out), cmd)
            self.assertIn("kullanıcı", json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"])

    def test_plain_decision_reaches_the_cli_that_asks_the_user(self):
        self.assertFalse(denied(self.pre("./bellek proposals approve dup-x")))

    def test_read_only_proposal_commands_pass(self):
        for cmd in ("./bellek proposals list --json", "./bellek proposals show dup-x", "grep approve README.md"):
            self.assertEqual(json.loads(self.pre(cmd)), {}, cmd)

    def test_detector_unit(self):
        self.assertTrue(shellgate.proposal_decision("bellek proposals approve x --kanal telegram"))
        self.assertFalse(shellgate.proposal_decision("bellek proposals approve x"))
        self.assertFalse(shellgate.proposal_decision("bellek proposals list"))
        self.assertFalse(shellgate.proposal_decision(None))
