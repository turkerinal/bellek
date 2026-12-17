"""agy (Antigravity CLI) adaptörü: 1.5.14'te CANLI gözlenen kanca sözleşmesi (DECISIONS S-90).

Yükler gerçek agy çalışmasından alınmıştır (camelCase, `toolCall.{name,args}`, `lastUserInput`, hook süreci
çalışma dizini = hooks.json'ın klasörü). Kurulumun yazdığı komut, hostun yapacağı gibi kabukta koşulur."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import doctor, index, session, vcs
from bellek.hosts import hook, install

from .helpers import CLEAN_ENV, NOW, VaultCase, draft


def tool(name, args, **kw):
    return {"hookEventName": "PreToolUse", "toolCall": {"id": "call_1", "name": name, "args": args}, "stepIdx": 4, **kw}


class AgyCase(VaultCase):
    CONV = "3b5ca9f4-aa92-4cd5-a9ef-bf2b7d0a0862"

    def setUp(self):
        super().setUp()
        install.setup(self.root)
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        spec = json.loads((self.root / ".agents/hooks.json").read_text(encoding="utf-8"))["bellek"]
        self.spec = spec

    def cmd(self, ev: str) -> str:
        g = self.spec[ev][0]
        return (g["hooks"][0] if "hooks" in g else g)["command"]

    def base(self, **kw) -> dict:
        return {"conversationId": self.CONV, "cwd": str(self.root), "workspacePaths": [str(self.root)],
                "modelName": "gemini-4-neon-low", "lastUserInput": "merhaba", **kw}

    def fire(self, ev: str, payload: dict, cwd=None, env=None, cmd=None) -> dict:
        """hooks.json komutu `sh -c` ile, hooks.json'ın klasöründe (agy gibi) koşar."""
        payload = {**self.base(), "hookEventName": ev, **payload}
        r = subprocess.run(cmd or self.cmd(ev), shell=True, input=json.dumps(payload), capture_output=True, text=True,
                           timeout=60, cwd=cwd or self.root / ".agents",
                           env={**CLEAN_ENV, **(env or {})})
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def text(self, out: dict) -> str:
        return "\n".join(x["systemMessage"]["systemMessage"] for x in out.get("injectSteps", []))

    def state(self) -> dict:
        return session.load(self.root, session.session_key(self.CONV))


class Context(AgyCase):
    def test_session_start_card_is_persistent_system_message(self):
        out = self.fire("SessionStart", {})
        step = out["injectSteps"][0]
        self.assertIn("üstadım", step["systemMessage"]["systemMessage"])  # ephemeralMessage (kullanımdan kalktı) DEĞİL
        self.assertNotIn("ephemeralMessage", step)

    def test_double_registration_gives_one_card(self):
        self.assertTrue(self.fire("SessionStart", {}))
        self.assertEqual(self.fire("SessionStart", {}), {})  # vault + küresel köprü iki kez çağırırsa

    def test_first_prompt_without_session_start_still_gets_card(self):
        """Kanca konuşmadan sonra kurulduysa SessionStart hiç gelmez: PreInvocation(0) kartı yine verir."""
        out = self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 1, "lastUserInput": "merhaba"})
        self.assertIn("üstadım", self.text(out))
        self.assertTrue(self.state()["card_sent"])

    def test_later_invocations_of_a_turn_are_silent(self):
        self.fire("SessionStart", {})
        self.assertEqual(self.fire("PreInvocation", {"invocationNum": 1, "initialNumSteps": 6}), {})
        self.assertEqual(json.loads(hook.handle("agy", self.root, self.base(invocationNum=0), "PostInvocation", NOW)), {})

    def test_quote_capture_and_turn_dedupe(self):
        self.fire("SessionStart", {})
        p = {"invocationNum": 0, "initialNumSteps": 1, "lastUserInput": "Bundan sonra bana Deniz Hanım de"}
        self.fire("PreInvocation", p)
        self.assertEqual(self.state()["prompts"], ["Bundan sonra bana Deniz Hanım de"])
        self.fire("PreInvocation", p)  # aynı çağrıyı ikinci kayıt görürse yinelenmez
        self.assertEqual(len(self.state()["prompts"]), 1)
        self.fire("PreInvocation", {**p, "initialNumSteps": 9})  # aynı metin, yeni tur
        self.assertEqual(len(self.state()["prompts"]), 2)

    def test_related_records_for_prompt(self):
        self.w(draft("Zeytinyağı fabrikası Ayvalık'ta bulunuyor, üretim Kasım'da başlıyor.", kind="fact"), now=NOW)
        index.ensure(self.root, NOW)
        self.fire("SessionStart", {})
        out = self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 1,
                                          "lastUserInput": "Zeytinyağı fabrikası Ayvalık'ta nerede, üretim ne zaman başlıyor?"})
        self.assertIn("Ayvalık", self.text(out))

    def test_opt_out_and_synthetic_prompt(self):
        self.fire("SessionStart", {})
        self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 1, "lastUserInput": "<system-reminder>x"})
        self.assertFalse(self.state().get("prompts"))
        self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 2, "lastUserInput": "özel şey [kaydetme]"})
        self.assertTrue(self.state()["opt_out"])

    def test_bridge_is_silent_when_vault_has_own_hooks(self):
        cmd = self.cmd("SessionStart") + " --bridge"
        self.assertEqual(self.fire("SessionStart", {}, cmd=cmd), {})
        outside = self.tmp / "dis"
        outside.mkdir()
        # köprü dışı bir cwd'de kartı verir (vault'un kendi kancası orada çalışmaz)
        bridge = f'{install._cmd("agy", self.root, False)} --event SessionStart --bridge'
        out = self.fire("SessionStart", {"cwd": str(outside), "workspacePaths": [str(outside)]}, cwd=outside, cmd=bridge)
        self.assertIn("üstadım", self.text(out))


class Gate(AgyCase):
    def pre(self, name, args, **kw) -> dict:
        return self.fire("PreToolUse", tool(name, args), **kw)

    def assertDenied(self, out):
        self.assertEqual(out["decision"], "deny", out)
        self.assertIn("bellek gate", out["reason"])

    def test_write_tools_to_protected_paths_denied(self):
        n = self.root / "notes"
        self.assertDenied(self.pre("write_file", {"Path": str(n / "x.md"), "Content": "x", "Overwrite": True}))
        self.assertDenied(self.pre("edit_file", {"Path": str(n / "x.md"), "Target": "a", "Replacement": "b"}))
        self.assertDenied(self.pre("write_to_file", {"TargetFile": str(n / "x.md"), "CodeContent": "x"}))
        self.assertDenied(self.pre("replace_file_content", {"TargetFile": str(self.root / "policy.json")}))
        self.assertDenied(self.pre("multi_replace_file_content", {"TargetFile": str(self.root / "log" / "2026-11-22.jsonl")}))
        self.assertDenied(self.pre("sed_file", {"Path": str(self.root / ".bellek" / "motor" / "bellek" / "gate.py")}))

    def test_relative_path_resolves_against_cwd(self):
        self.assertDenied(self.pre("edit_file", {"Path": "policy.json", "Target": "a", "Replacement": "b"}))

    def test_own_hooks_file_is_protected(self):
        self.assertDenied(self.pre("edit_file", {"Path": str(self.root / ".agents" / "hooks.json")}))

    def test_shell_writes_denied_and_reads_allowed(self):
        self.assertDenied(self.pre("run_command", {"CommandLine": "echo hi > notes/y.md"}))
        self.assertDenied(self.pre("run_command", {"CommandLine": "rm -rf notes", "Cwd": str(self.root)}))
        self.assertDenied(self.pre("send_command_input", {"Input": "rm notes/y.md"}))
        self.assertEqual(self.pre("run_command", {"CommandLine": "cat notes/y.md"})["decision"], "allow")
        self.assertEqual(self.pre("run_command", {"CommandLine": "./bellek recall x"})["decision"], "allow")

    def test_shell_cwd_argument_is_used(self):
        sub = self.root / "notes"
        self.assertDenied(self.pre("run_command", {"CommandLine": "touch z.md", "Cwd": str(sub)}))

    def test_mcp_write_tool_denied(self):
        self.assertDenied(self.pre("call_mcp_tool", {"ServerName": "filesystem", "ToolName": "write_file",
                                                     "Arguments": {"path": str(self.root / "notes" / "a.md"), "content": "x"}}))
        self.assertEqual(self.pre("call_mcp_tool", {"ServerName": "filesystem", "ToolName": "read_file",
                                                    "Arguments": {"path": str(self.root / "notes" / "a.md")}})["decision"], "allow")

    def test_outside_and_read_tools_allowed(self):
        out = self.tmp / "baska"
        out.mkdir()
        self.assertEqual(self.pre("write_file", {"Path": str(out / "a.txt"), "Content": "x"})["decision"], "allow")
        self.assertEqual(self.pre("view_file", {"AbsolutePath": str(self.root / "notes")})["decision"], "allow")
        self.assertEqual(self.pre("grep_search", {"SearchPath": str(self.root), "Query": "x"})["decision"], "allow")

    def test_skip_switch_does_not_open_gate(self):
        self.assertDenied(self.pre("write_file", {"Path": str(self.root / "notes" / "x.md"), "Content": "x"},
                                   env={"BELLEK_SKIP": "1"}))

    def test_undecodable_payload_fails_closed(self):
        broken = ('{"hookEventName":"PreToolUse","toolCall":{"args":{"Path":"' + str(self.root / "notes" / "x.md")
                  + '","Content":"xx')
        r = subprocess.run(self.cmd("PreToolUse"), shell=True, input=broken, capture_output=True, text=True, timeout=60,
                           cwd=self.root / ".agents", env=CLEAN_ENV)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout)["decision"], "deny")

    def test_gate_crash_fails_closed_on_raw_agy_payload(self):
        """İnceleme bulgusu: istisnada fail_closed ham agy yükünü (toolCall) tanımıyor, `allow` dönüyordu."""
        import io
        from unittest import mock
        from bellek import gate
        from bellek.hosts import hook
        pl = json.dumps(tool("write_file", {"TargetFile": str(self.root / "notes" / "x.md"), "Content": "x"}))
        out = io.StringIO()
        with mock.patch.object(gate, "decide", side_effect=RuntimeError("boom")), \
                mock.patch("sys.stdin", io.StringIO(pl)), mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()):
            hook.main(["--host", "agy", "--vault", str(self.root), "--event", "PreToolUse"])
        self.assertEqual(json.loads(out.getvalue())["decision"], "deny", out.getvalue())

    def test_list_target_files_are_gated(self):
        self.assertDenied(self.pre("multi_edit_files", {"TargetFiles": [str(self.root / "notes" / "x.md")]}))

    # --- 0.38.0 denetimi (agy neon-low incelemesi, elle doğrulandı) ---
    def test_mcp_inner_pascal_case_keys_are_gated(self):
        self.assertDenied(self.pre("call_mcp_tool", {"ServerName": "fs", "ToolName": "write_file",
                                                     "Arguments": {"Path": str(self.root / "notes" / "a.md"), "Content": "x"}}))
        self.assertDenied(self.pre("call_mcp_tool", {"ServerName": "fs", "ToolName": "edit_file",
                                                     "Arguments": json.dumps({"TargetFile": str(self.root / "policy.json")})}))

    def test_list_items_with_file_uri_or_pascal_keys_are_gated(self):
        n = self.root / "notes" / "x.md"
        self.assertDenied(self.pre("multi_edit_files", {"TargetFiles": [f"file://{n}"]}))
        self.assertDenied(self.pre("multi_edit_files", {"Edits": [{"Path": str(n), "Old": "a", "New": "b"}]}))
        self.assertDenied(self.pre("multi_edit_files", {"Files": [{"TargetFile": str(n)}]}))

    def test_undecodable_call_mcp_tool_and_write_named_tool_fail_closed(self):
        for name in ("call_mcp_tool", "multi_edit_files"):
            broken = ('{"hookEventName":"PreToolUse","toolCall":{"name":"' + name + '","args":{"Path":"'
                      + str(self.root / "notes" / "x.md") + '","Content":"xx')
            r = subprocess.run(self.cmd("PreToolUse"), shell=True, input=broken, capture_output=True, text=True,
                               timeout=60, cwd=self.root / ".agents", env=CLEAN_ENV)
            self.assertEqual(json.loads(r.stdout)["decision"], "deny", (name, r.stdout))
        # Bozuk yükte salt okunur/kabuk aracı kilitlenmez (D7).
        broken = '{"hookEventName":"PreToolUse","toolCall":{"name":"view_file","args":{"AbsolutePath":"x'
        r = subprocess.run(self.cmd("PreToolUse"), shell=True, input=broken, capture_output=True, text=True,
                           timeout=60, cwd=self.root / ".agents", env=CLEAN_ENV)
        self.assertEqual(json.loads(r.stdout)["decision"], "allow", r.stdout)

    def test_outside_list_targets_still_allowed(self):
        out = self.tmp / "dis"
        out.mkdir()
        self.assertEqual(self.pre("multi_edit_files", {"Edits": [{"Path": str(out / "a.txt")}]})["decision"], "allow")

    def test_gate_decision_is_logged(self):
        self.pre("write_file", {"Path": str(self.root / "notes" / "x.md"), "Content": "x"})
        rows = [json.loads(x) for f in (self.root / "log").glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(r.get("op") == "gate" and r.get("permit") is False for r in rows))


class Stop(AgyCase):
    def setUp(self):
        super().setUp()
        vcs.init(self.root, NOW)

    def stop(self, **kw):
        return self.fire("Stop", {"fullyIdle": True, "continuationActive": False, "executionNum": 0,
                                  "terminationReason": "NO_TOOL_CALL", **kw})

    def post_edit(self, path):
        out = self.fire("PostToolUse", tool("write_file", {"Path": path, "Content": "x"}, hookEventName="PostToolUse"))
        self.assertEqual(out, {})

    def test_turn_end_commits_and_is_silent_without_edits(self):
        self.assertEqual(self.stop(), {})
        log = subprocess.run(["git", "-C", str(self.root), "log", "-3", "--format=%s"], capture_output=True, text=True).stdout
        self.assertIn("tur sonu", log)
        self.assertIn("(agy)", log)

    def test_background_work_is_not_a_turn_end(self):
        self.post_edit("/tmp/baska.txt")
        self.assertEqual(self.stop(fullyIdle=False), {})
        self.assertFalse(self.state().get("stop_blocked"))

    def test_unrecorded_edit_continues_once_then_writes_guarantee_episode(self):
        self.post_edit("/tmp/baska.txt")
        first = self.stop()
        self.assertEqual(first["decision"], "continue")
        self.assertIn("no memory record was written", first["reason"])
        # devam turunda hâlâ kayıt yok: yeniden engellenmez, deterministik episode yazılır
        second = self.stop(continuationActive=True, executionNum=1)
        self.assertEqual(second, {})
        rows = [json.loads(x) for f in (self.root / "log").glob("*.jsonl") for x in f.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(r.get("op") == "write" and r.get("authored_by") == "hook" for r in rows))

    def test_record_written_in_session_passes(self):
        self.post_edit("/tmp/baska.txt")
        key = session.session_key(self.CONV)
        r = subprocess.run([sys.executable, str(self.root / ".bellek/motor/bin/bellek"), "write", "--vault", str(self.root),
                            "--kind", "episode", "--text", "Deneme oturumu bir dosya yazdı.", "--source-type", "tool",
                            "--ref", "/tmp/baska.txt", "--session", key], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stop(), {})

    def test_non_blocking_note_is_carried_to_next_turn(self):
        st = self.state()
        out = hook._stop_out("agy", None, "bellek info: x changed", root=self.root, st=st)
        self.assertEqual(out, "{}")
        self.fire("SessionStart", {})
        nxt = self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 3, "lastUserInput": "devam"})
        self.assertIn("bellek info: x changed", self.text(nxt))
        again = self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 4, "lastUserInput": "devam et"})
        self.assertNotIn("bellek info: x changed", self.text(again))

    def test_tamper_warning_is_a_note_not_continue(self):
        # Kurcalama uyarısı turu sürdürmez: sonraki turun bağlamına not olarak gider.
        (self.root / "notes").mkdir(exist_ok=True)
        (self.root / "notes" / "2026-11-22-elle.md").write_text("---\nid: x\n---\nelle yazıldı\n", encoding="utf-8", newline="")
        out = self.stop()
        self.assertNotEqual(out.get("decision"), "continue", out)
        self.fire("SessionStart", {})
        nxt = self.fire("PreInvocation", {"invocationNum": 0, "initialNumSteps": 3, "lastUserInput": "devam"})
        self.assertIn("no log entry", self.text(nxt))


class Installer(AgyCase):
    def home(self):
        h = self.tmp / "home"
        h.mkdir(exist_ok=True)
        return mock.patch.dict(os.environ, {"HOME": str(h), "USERPROFILE": str(h)}), h

    def test_vault_install_shape(self):
        for ev in ("SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop"):
            self.assertIn(ev, self.spec)
        grouped = self.spec["PreToolUse"][0]
        self.assertEqual(grouped["matcher"], "")  # her araç: bilinmeyen yazma aracı da kapıdan geçer
        self.assertNotIn(str(self.root), json.dumps(self.spec))  # taşınabilir: mutlak yol yok

    def test_global_bridge_install_and_uninstall_keeps_foreign_hooks(self):
        ctx, h = self.home()
        with ctx:
            p = h / ".gemini" / "config" / "hooks.json"
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"mine": {"Stop": [{"type": "command", "command": "./x.sh"}]}}), encoding="utf-8", newline="")
            self.assertEqual(install.install("agy", self.root, global_bridge=True), [str(p)])
            data = json.loads(p.read_text(encoding="utf-8"))
            self.assertIn("mine", data)
            def walk(x):
                if isinstance(x, dict):
                    return ([x["command"]] if "command" in x else []) + [c for v in x.values() for c in walk(v)]
                return [c for v in x for c in walk(v)] if isinstance(x, list) else []
            cmds = " ".join(walk(data["bellek"]))  # JSON kaçışı çözülmüş komut metni
            self.assertIn("--bridge", cmds)
            self.assertIn(f'--vault "{self.root}"', cmds)
            self.assertEqual(data["bellek"]["PreToolUse"][0]["hooks"][0]["timeout"], install.AGY_TIMEOUT)
            before = p.read_text(encoding="utf-8")
            install.install("agy", self.root, global_bridge=True)  # yeniden kurulum: yinelenmez
            self.assertEqual(p.read_text(encoding="utf-8"), before)
            install.install("agy", self.root, global_bridge=True, uninstall=True)
            self.assertEqual(list(json.loads(p.read_text(encoding="utf-8"))), ["mine"])

    def test_uninstall_removes_file_when_only_ours(self):
        ctx, h = self.home()
        with ctx:
            install.install("agy", self.root, global_bridge=True)
            install.install("agy", self.root, global_bridge=True, uninstall=True)
            self.assertFalse((h / ".gemini" / "config" / "hooks.json").exists())

    def test_legacy_antigravity_name_and_format_are_replaced(self):
        legacy = {"bellek": {"PreInvocation": [{"type": "command", "command": "old", "timeout": 5}],
                             "Stop": [{"type": "command", "command": "old", "timeout": 5}]}}
        (self.root / ".agents" / "hooks.json").write_text(json.dumps(legacy), encoding="utf-8", newline="")
        install.install("antigravity", self.root, portable=True)
        data = json.loads((self.root / ".agents" / "hooks.json").read_text(encoding="utf-8"))["bellek"]
        self.assertIn("PreToolUse", data)
        self.assertNotIn("old", json.dumps(data))

    def test_installed_hosts_and_refresh(self):
        self.assertIn("agy", install.installed_hosts(self.root))
        install.refresh_hosts(self.root, ["agy"])
        self.assertIn("PreToolUse", json.loads((self.root / ".agents/hooks.json").read_text(encoding="utf-8"))["bellek"])

    def test_invalid_user_file_is_not_touched(self):
        ctx, h = self.home()
        with ctx:
            p = h / ".gemini" / "config" / "hooks.json"
            p.parent.mkdir(parents=True)
            p.write_text("{ kırık", encoding="utf-8", newline="")
            with self.assertRaises(ValueError):
                install.install("agy", self.root, global_bridge=True)
            self.assertEqual(p.read_text(encoding="utf-8"), "{ kırık")

    def test_refresh_accepts_old_antigravity_name(self):
        """0.36'dan `bellek update`: eski motor kurulu hostu `antigravity` diye verir; tazeleme çökmeden `agy`ye geçer."""
        done = install.refresh_hosts(self.root, ["antigravity", "agy"])
        self.assertIsInstance(done, list)
        self.assertEqual(install._host_paths("antigravity", self.root), install._host_paths("agy", self.root))
        r = subprocess.run([sys.executable, str(self.root / ".bellek/motor/bin/bellek"), "install", "--refresh", "--host",
                            "antigravity", "--vault", str(self.root)], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PreToolUse", json.loads((self.root / ".agents/hooks.json").read_text(encoding="utf-8"))["bellek"])

    def test_hooks_file_is_engine_protected_config(self):
        self.assertIn(".agents/hooks.json", vcs.HOST_SET)


class Doctor(AgyCase):
    def run_doctor(self, home):
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            return doctor.check(self.root, NOW)

    def test_healthy_and_silent_when_not_installed(self):
        home = self.tmp / "h2"
        home.mkdir()
        rep = self.run_doctor(home)
        self.assertEqual([w for w in rep["warnings"] if w.startswith("agy")], [])
        self.assertEqual(rep["info"]["agy"]["kanca_dosyalari"], ["vault"])
        (self.root / ".agents" / "hooks.json").unlink()
        self.assertNotIn("agy", self.run_doctor(home)["info"])

    def test_missing_pretooluse_is_warned(self):
        p = self.root / ".agents" / "hooks.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        d["bellek"].pop("PreToolUse")
        p.write_text(json.dumps(d), encoding="utf-8", newline="")
        rep = self.run_doctor(self.tmp)
        self.assertTrue(any("PreToolUse yok" in w for w in rep["warnings"]), rep["warnings"])

    def test_bridge_without_bridge_flag_next_to_vault_hooks_is_warned(self):
        home = self.tmp / "h3"
        (home / ".gemini" / "config").mkdir(parents=True)
        with mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            install.install("agy", self.root, global_bridge=True)
        p = home / ".gemini" / "config" / "hooks.json"
        p.write_text(p.read_text(encoding="utf-8").replace(" --bridge", ""), encoding="utf-8", newline="")
        rep = self.run_doctor(home)
        self.assertTrue(any("--bridge" in w for w in rep["warnings"]), rep["warnings"])


if __name__ == "__main__":
    unittest.main()
