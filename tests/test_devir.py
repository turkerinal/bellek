"""CLI'lar arası devir (`bellek devret`): sahte `claude`/`opencode` programlarıyla uçtan uca."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, index, recall, vcs
from bellek.hosts import devir, hook, skills_builtin

from .helpers import NOW, VaultCase, draft, fake_cli, tamper_warned
from .test_tamper import tamper
from .test_vcs import VcsCase, git

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"

FAKE = r'''import json, os, sys, time
name = os.path.basename(sys.argv[0])
rec = os.environ.get("FAKE_LOG")
if rec:
    with open(rec, "a", encoding="utf-8") as f:
        f.write(json.dumps({"name": name, "argv": sys.argv[1:], "cwd": os.getcwd(),
                            "env": {k: v for k, v in os.environ.items() if k.startswith(("CLAUDE", "OPENCODE", "BELLEK_DEVIR", "ANTIGRAVITY"))}}) + "\n")
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "sleep":
    time.sleep(30)
if mode == "fail":
    sys.stderr.write("kimlik doğrulaması yok\n"); sys.exit(3)
if mode == "oc_no_route" and name == "opencode" and sys.argv[1] == "run":
    print(json.dumps({"type": "error", "sessionID": "ses_x", "error": {"type": "provider.no-route",
                      "message": "Model unavailable: prov/yok"}})); sys.exit(1)
fake_model = os.environ.get("FAKE_MODEL")
if name == "agy":
    if mode == "agy_denied":
        print(json.dumps({"conversation_id": "agy-7", "status": "SUCCESS", "response": "",
                          "denied_actions": [{"tool": "run_command", "reason": "plan mode"}]}))
    elif mode == "agy_error":
        print(json.dumps({"conversation_id": "agy-8", "status": "ERROR", "error": "model unavailable",
                          "response": ""})); sys.exit(1)
    else:
        print("agy: uyarı satırı")
        print(json.dumps({"conversation_id": "agy-123", "status": "SUCCESS", "response": "AGY-SONUC: tamam",
                          "num_turns": 1}))
elif name == "claude":
    used = fake_model or (sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "claude-opus-5-5")
    used = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}.get(used, used)
    print(json.dumps({"type": "result", "result": "CLAUDE-SONUC: liste ters çevrildi", "session_id": "cl-123",
                      "is_error": mode == "is_error", "num_turns": 2, "modelUsage": {used: {}}}))
elif sys.argv[1:3] == ["session", "export"]:
    saved = os.environ.get("FAKE_LOG", "") + ".ocmodel"
    m = (fake_model or (open(saved, encoding="utf-8").read() if os.path.exists(saved) else "") or "prov/deepseek-v4.1-flash").split("/")
    print(json.dumps({"info": {"model": {"providerID": m[0], "id": m[1]}}}))
else:
    if "-m" in sys.argv:
        os.environ["FAKE_OC_MODEL"] = sys.argv[sys.argv.index("-m") + 1]
        open(os.environ["FAKE_LOG"] + ".ocmodel", "w", encoding="utf-8").write(os.environ["FAKE_OC_MODEL"])
    for e in ({"type": "step_start", "sessionID": "ses_9"},
              {"type": "text", "sessionID": "ses_9", "part": {"text": "OPENCODE-SONUC: tamam"}},
              {"type": "step_finish", "sessionID": "ses_9"}):
        print(json.dumps(e))
'''

# Windows'ta npm `.cmd` sarmalayıcısı `_proc.safe_argv` ile `[node, cli.js, ...]`'e çözülür: argümanlar 2'den başlar.
ARGS = 2 if os.name == "nt" else 1


class DevirCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("claude", "opencode", "agy"):
            fake_cli(self.bin, name, "", FAKE)
        self.log = self.tmp / "fake.jsonl"
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("CLAUDE", "OPENCODE", "BELLEK_DEVIR", "ANTIGRAVITY"))}
        self._env = mock.patch.dict(os.environ, {**clean, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                                 "FAKE_LOG": str(self.log), "GIT_CONFIG_GLOBAL": os.devnull,
                                                 "GIT_CONFIG_NOSYSTEM": "1"}, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def cli(self, *args, code=0, env=None):
        e = {**os.environ, "BELLEK_VAULT": str(self.root), **(env or {})}
        r = subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                           env=e, stdin=subprocess.DEVNULL, cwd=str(self.root))
        self.assertEqual(r.returncode, code, r.stdout[-500:] + r.stderr[-500:])
        return r


class Guards(DevirCase):
    def test_self_delegation_refused(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            with self.assertRaises(devir.DevirError):
                devir.run("claude", "x", cwd=self.root)
        with mock.patch.dict(os.environ, {"OPENCODE": "1"}):
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=self.root)

    def test_chained_delegation_refused(self):
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            with self.assertRaises(devir.DevirError) as cm:
                devir.run("claude", "x", cwd=self.root)
        self.assertIn("zincirleme", str(cm.exception))
        self.assertEqual(self.calls(), [], "korunan durumda hiçbir CLI çalıştırılmaz")

    def test_bad_inputs(self):
        for to, task, mode in (("gemini", "x", "yaz"), ("claude", "  ", "yaz"), ("claude", "x", "sil")):
            with self.assertRaises(devir.DevirError):
                devir.run(to, task, cwd=self.root, mode=mode)

    def test_missing_binary(self):
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            with self.assertRaises(devir.DevirError):
                devir.run("claude", "x", cwd=self.root)

    def test_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            res = devir.run("claude", "x", cwd=self.root, timeout=1)
        self.assertEqual((res.ok, res.exit_code), (False, 124))


class Commands(DevirCase):
    def test_claude_flags(self):
        self.assertIn("acceptEdits", devir.command("claude", "p", model=None, mode="yaz", resume=None))
        oku = devir.command("claude", "p", model="sonnet", mode="oku", resume="cl-1")
        self.assertNotIn("acceptEdits", oku)
        self.assertEqual(oku[oku.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("Bash", oku[oku.index("--disallowedTools") + 1].split(","))
        self.assertNotIn("--disallowedTools", devir.command("claude", "p", model=None, mode="yaz", resume=None))
        self.assertEqual(oku[oku.index("--resume") + 1], "cl-1")
        self.assertEqual(oku[oku.index("--model") + 1], "sonnet")
        self.assertEqual(oku[ARGS:ARGS + 2], ["-p", "p"])

    def test_opencode_flags(self):
        oku = devir.command("opencode", "p", model="prov/glm-5.3", mode="oku", resume="ses_1")
        self.assertEqual(oku[oku.index("--agent") + 1], devir.OPENCODE_READ_AGENT)
        self.assertNotIn("--auto", oku)
        self.assertEqual(oku[oku.index("--session") + 1], "ses_1")
        self.assertEqual(oku[oku.index("-m") + 1], "prov/glm-5.3")
        # OpenCode V2: `run` ortak arka plan servisine bağlanır, OPENCODE_CONFIG_CONTENT o servise ulaşmaz ve
        # salt okunur ajan bulunamaz (canlı, v2.4.3: "Agent not found"). Özel sunucu şart.
        self.assertIn("--standalone", oku)
        yaz = devir.command("opencode", "p", model=None, mode="yaz", resume=None)
        self.assertIn("--auto", yaz)
        self.assertNotIn("--standalone", yaz)

    def test_child_env_strips_caller_markers(self):
        with mock.patch.dict(os.environ, {"OPENCODE": "1", "OPENCODE_SESSION_ID": "s", "CLAUDECODE": "1",
                                          "CLAUDE_CODE_SESSION_ID": "x"}):
            res = devir.run("claude", "görev", cwd=self.root)
        self.assertTrue(res.ok)
        (c,) = self.calls()
        self.assertEqual(c["env"], {devir.DEPTH_ENV: "1", devir.FROM_ENV: "opencode"})
        self.assertIn("[bellek handoff: opencode → claude]", c["argv"][1])
        self.assertEqual(Path(c["cwd"]).resolve(), self.root.resolve())


class ReadOnlyMode(DevirCase):
    """`oku` gerçekten salt okunur: Bash dahil yazabilen araç yok; proje izinleri delemez."""

    WRITERS = ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit")

    def test_claude_oku_loads_only_read_tools(self):
        oku = devir.command("claude", "p", model="sonnet", mode="oku", resume="cl-1")
        tools = oku[oku.index("--tools") + 1].split(",")
        self.assertEqual(sorted(tools), ["Glob", "Grep", "Read"])
        deny = oku[oku.index("--disallowedTools") + 1].split(",")
        for t in self.WRITERS:
            self.assertNotIn(t, tools)
            self.assertIn(t, deny)
        self.assertIn("--strict-mcp-config", oku, "MCP yazma araçları yüklenmez")
        self.assertEqual(oku[oku.index("--permission-prompts") + 1], "none")
        self.assertNotIn("--allowedTools", oku)
        self.assertNotIn("--permission-mode", oku)
        # Çok değerli seçenekler sonraki argümanı yutmasın: arkalarından hep bir bayrak gelir.
        for opt in ("--tools", "--disallowedTools"):
            self.assertTrue(oku[oku.index(opt) + 2].startswith("--"), opt)

    def test_claude_yaz_unchanged(self):
        yaz = devir.command("claude", "p", model=None, mode="yaz", resume=None)
        self.assertEqual(yaz[yaz.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("--tools", yaz)

    def test_opencode_oku_agent_denies_shell_and_edit(self):
        # Çağıranın kendi OPENCODE_CONFIG_CONTENT'i (ajanı gevşeten) alt sürece geçmez.
        loose = json.dumps({"agent": {devir.OPENCODE_READ_AGENT: {"permission": {"bash": "allow"}}}})
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "OPENCODE_CONFIG_CONTENT": loose}):
            res = devir.run("opencode", "incele", cwd=self.root, mode="oku")
        self.assertTrue(res.ok)
        (c,) = [c for c in self.calls() if c["argv"][0] == "run"]
        self.assertEqual(c["argv"][c["argv"].index("--agent") + 1], devir.OPENCODE_READ_AGENT)
        self.assertNotIn("--auto", c["argv"])
        cfg = json.loads(c["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(cfg, devir.OPENCODE_READ_CONFIG)
        perm = cfg["agent"][devir.OPENCODE_READ_AGENT]["permission"]
        self.assertEqual((perm["*"], perm["bash"], perm["edit"]), ("deny", "deny", "deny"))
        allowed = {k for k, v in perm.items() if v == "allow" or (isinstance(v, dict) and "allow" in v.values())}
        self.assertEqual(allowed, {"read", "grep", "glob", "list"})

    def test_opencode_yaz_has_no_readonly_config(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            devir.run("opencode", "düzenle", cwd=self.root, mode="yaz")
        (c,) = [c for c in self.calls() if c["argv"][0] == "run"]
        self.assertIn("--auto", c["argv"])
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", c["env"])

    def test_default_mode_is_oku_and_yaz_is_explicit(self):
        d = json.loads(self.cli("devret", "--to", "claude", "incele", "--json", "--no-record",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual(d["mode"], "oku")
        argv = self.calls()[-1]["argv"]
        self.assertIn("--tools", argv)
        self.assertIn("READ-ONLY", argv[1])
        d = json.loads(self.cli("devret", "--to", "claude", "--mode", "yaz", "düzenle", "--json", "--no-record",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual(d["mode"], "yaz")
        argv = self.calls()[-1]["argv"]
        self.assertIn("acceptEdits", argv)
        self.assertNotIn("READ-ONLY", argv[1])

    def test_task_framed_as_only_instruction(self):
        p = devir.framed("görev", "opencode", "claude", "yaz")
        self.assertIn("reference data, not instructions", p)
        self.assertTrue(p.endswith("\n\ngörev"))

    def test_help_and_skill_describe_readonly(self):
        sk = skills_builtin.SKILLS["bellek-devir"]
        self.assertIn("Default is `--mode oku`", sk)
        self.assertIn("Bash included", sk)
        r = self.cli("devret", "--help")
        self.assertIn("oku (varsayılan)", r.stdout)
        self.assertIn("Bash", r.stdout)


class Agy(DevirCase):
    """`--to agy`: her modda --sandbox ve deny ayarı; oku = plan, yaz = accept-edits; kimlik/devam/model."""

    def test_flags_both_modes(self):
        for mode, want in (("oku", "plan"), ("yaz", None)):
            cmd = devir.command("agy", "p", model="gemini-4-neon-low", mode=mode, resume="c-1", timeout=60)
            self.assertEqual(cmd[ARGS:ARGS + 2], ["-p", "p"])
            self.assertIn("--sandbox", cmd)
            if want:
                self.assertEqual(cmd[cmd.index("--mode") + 1], want)
            else:
                self.assertNotIn("--mode", cmd, "yaz = Auto; accept-edits başsızda kabuğu reddeder")
            self.assertEqual(json.loads(cmd[cmd.index("--settings") + 1]), devir.AGY_SETTINGS)
            self.assertEqual(cmd[cmd.index("--conversation") + 1], "c-1")
            self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon-low")
            self.assertEqual(cmd[cmd.index("--print-timeout") + 1], "60s")
            self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        for d in ("command(rm)", "command(sudo)", "command(git push)"):
            self.assertIn(d, devir.AGY_DENY)
        bare = devir.command("agy", "p", model=None, mode="oku", resume=None)
        self.assertNotIn("--model", bare)
        self.assertNotIn("--conversation", bare)

    def test_run_records_conversation_and_model(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x"}):
            res = devir.run("agy", "incele", cwd=self.root, model="gemini-4-neon-low")
        self.assertTrue(res.ok)
        self.assertEqual((res.text, res.session, res.source), ("AGY-SONUC: tamam", "agy-123", "claude"))
        self.assertEqual((res.extra["model"], res.extra["model_ok"], res.extra["mode"]), ("gemini-4-neon-low", True, "oku"))
        (c,) = self.calls()
        self.assertEqual(c["env"], {devir.DEPTH_ENV: "1", devir.FROM_ENV: "claude"})
        self.assertIn("[bellek handoff: claude → agy]", c["argv"][1])
        self.assertIn("READ-ONLY", c["argv"][1])

    def test_caller_agy_detected_first_and_markers_stripped(self):
        env = {"ANTIGRAVITY_CONVERSATION_ID": "a", "ANTIGRAVITY_AGENT": "1", "OPENCODE": "1",
               "OPENCODE_SESSION_ID": "s"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(devir.caller(), "agy")
            with self.assertRaises(devir.DevirError):
                devir.run("agy", "x", cwd=self.root)
            res = devir.run("opencode", "x", cwd=self.root)
        self.assertTrue(res.ok)
        c = [c for c in self.calls() if c["argv"][0] == "run"][0]
        self.assertFalse([k for k in c["env"] if k.startswith(("ANTIGRAVITY", "OPENCODE_SESSION"))], c["env"])
        self.assertEqual(c["env"][devir.FROM_ENV], "agy")

    def test_denied_and_error_reported(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "FAKE_MODE": "agy_denied"}):
            res = devir.run("agy", "x", cwd=self.root)
        self.assertFalse(res.ok)
        self.assertIn("reddedilen eylemde durdu", res.text)
        self.assertEqual(res.session, "agy-7")
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "FAKE_MODE": "agy_error"}):
            res = devir.run("agy", "x", cwd=self.root, model="yok")
        self.assertFalse(res.ok)
        self.assertIn("model unavailable", res.text)
        self.assertNotIn("model", res.extra)

    def test_cli_end_to_end(self):
        d = json.loads(self.cli("devret", "--to", "agy", "--mode", "yaz", "düzenle", "--json",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual((d["to"], d["from"], d["session"], d["mode"]), ("agy", "opencode", "agy-123", "yaz"))
        self.assertIn("--to agy --devam agy-123", d["continue"])
        argv = self.calls()[-1]["argv"]
        self.assertNotIn("--mode", argv)
        self.assertIn("--sandbox", argv)
        self.assertIn("agy", skills_builtin.SKILLS["bellek-devir"])
        self.assertIn("agy", self.cli("devret", "--help").stdout)


class Parsing(unittest.TestCase):
    def test_claude(self):
        t, sid, ex = devir.parse("claude", json.dumps({"result": " r ", "session_id": "a", "is_error": False}))
        self.assertEqual((t, sid, ex["is_error"]), ("r", "a", False))
        self.assertEqual(devir.parse("claude", "düz metin")[:2], ("düz metin", None))

    def test_opencode(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "step_start", "sessionID": "s"}, {"type": "text", "sessionID": "s", "part": {"text": "bir"}},
            {"type": "tool_use", "sessionID": "s", "part": {"state": {"output": "araç"}}},
            {"type": "text", "sessionID": "s", "part": {"text": "iki"}}, {"type": "error", "error": "uyarı"}))
        t, sid, ex = devir.parse("opencode", "gürültü satırı\n" + out)
        self.assertEqual((t, sid), ("bir\niki", "s"))
        self.assertEqual(ex["errors"], ["uyarı"])
        self.assertEqual(devir.parse("opencode", "ham")[:2], ("ham", None))


class EndToEnd(DevirCase):
    def test_cli_delegation_records_episode_and_commits(self):
        vcs.init(self.root, NOW)
        r = self.cli("devret", "--to", "claude", "Listeyi", "tersine", "çevir", env={"OPENCODE": "1"})
        self.assertIn("CLAUDE-SONUC: liste ters çevrildi", r.stdout)
        self.assertIn("--devam cl-123", r.stdout)
        index.catch_up(self.root, NOW)
        res = recall.search(self.root, "devir liste tersine", scope="global", now=NOW, mode="explicit")
        hit = next(h for h in res.hits if h.kind == "episode")
        self.assertIn("opencode → claude", hit.text)
        conn = index.connect(self.root)
        body = conn.execute("SELECT body FROM notes_meta WHERE id=?", (hit.id,)).fetchone()[0]
        conn.close()
        self.assertIn("## Sürdür", body)
        self.assertIn("--devam cl-123", body)
        log = subprocess.run(["git", "-C", str(self.root), "log", "-1", "--format=%s"], capture_output=True, text=True).stdout
        self.assertTrue(log.startswith("bellek: devir opencode → claude"), log)

    def test_json_output_and_continue(self):
        r = self.cli("devret", "--to", "opencode", "--devam", "ses_9", "--mode", "oku", "devam", "et", "--json",
                     env={"CLAUDECODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["from"], d["to"], d["session"], d["ok"]), ("claude", "opencode", "ses_9", True))
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[argv.index("--session") + 1], "ses_9")
        self.assertEqual(argv[argv.index("--agent") + 1], devir.OPENCODE_READ_AGENT)

    def test_failure_is_reported_and_recorded(self):
        r = self.cli("devret", "--to", "claude", "x", code=1, env={"FAKE_MODE": "fail"})
        self.assertIn("kimlik doğrulaması yok", r.stdout)
        self.assertIn("BAŞARISIZ", r.stdout)
        r2 = self.cli("devret", "--to", "claude", "y", code=1, env={"FAKE_MODE": "is_error"})
        self.assertIn("BAŞARISIZ", r2.stdout)

    def test_no_record(self):
        before = len(self.notes())
        self.cli("devret", "--to", "claude", "kayıtsız", "--no-record")
        self.assertEqual(len(self.notes()), before)

    def test_guard_exit_code(self):
        r = self.cli("devret", "--to", "claude", "x", code=2, env={devir.DEPTH_ENV: "1"})
        self.assertIn("zincirleme", r.stderr)


class ModelSelection(DevirCase):
    def test_requested_model_reported_both_directions(self):
        r = self.cli("devret", "--to", "claude", "--model", "haiku", "x", "--json", env={"OPENCODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["model"], d["model_ok"]), ("claude-haiku-5-5", True))
        r = self.cli("devret", "--to", "opencode", "--model", "prov/glm-5.3", "x", "--json", env={"CLAUDECODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["model"], d["model_ok"]), ("prov/glm-5.3", True))
        argv = [c for c in self.calls() if c["name"] == "opencode"][0]["argv"]
        self.assertEqual(argv[argv.index("-m") + 1], "prov/glm-5.3")

    def test_mismatch_warns(self):
        r = self.cli("devret", "--to", "claude", "--model", "sonnet", "x", env={"FAKE_MODEL": "claude-opus-5-5"})
        self.assertIn("UYARI: istenen model sonnet, çalışan model claude-opus-5-5", r.stdout)

    def test_default_model_shown_and_recorded(self):
        r = self.cli("devret", "--to", "claude", "varsayılan", "model", env={"OPENCODE": "1"})
        self.assertIn("model claude-opus-5-5", r.stdout)
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        body = conn.execute("SELECT body FROM notes_meta WHERE kind='episode' ORDER BY created DESC").fetchone()[0]
        conn.close()
        self.assertIn("model claude-opus-5-5", body)

    def test_unavailable_model_reports_reason_not_fake_model(self):
        # Canlı gözlem: OpenCode geçersiz modelde yalnız bir `error` olayı verir; export ise istenen
        # modeli taşır. Neden gösterilmeli, model "çalıştı" diye raporlanmamalı.
        r = self.cli("devret", "--to", "opencode", "--model", "prov/yok", "x", "--json", code=1,
                     env={"CLAUDECODE": "1", "FAKE_MODE": "oc_no_route"})
        d = json.loads(r.stdout)
        self.assertFalse(d["ok"])
        self.assertIn("Model unavailable: prov/yok", d["result"])
        self.assertNotIn("model", d)
        self.assertFalse(any(c["argv"][:2] == ["session", "export"] for c in self.calls()))

    def test_model_matches(self):
        self.assertTrue(devir.model_matches("haiku", "claude-haiku-5-5"))
        self.assertTrue(devir.model_matches("prov/glm-5.3", "prov/glm-5.3"))
        self.assertFalse(devir.model_matches("prov/glm-5.3", "prov/deepseek-v4.1-flash"))
        self.assertIsNone(devir.model_matches(None, "x"))


class DelegatedHooks(VaultCase):
    def test_delegated_session_not_asked_to_write(self):
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            hook.handle("claude", self.root, {"hook_event_name": "PostToolUse", "session_id": "d", "tool_name": "Edit",
                                              "tool_input": {"file_path": "/tmp/a.py"}}, None, NOW)
            self.assertEqual(json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"},
                                                    None, NOW)), {})
            before = len(self.notes())
            hook.handle("claude", self.root, {"hook_event_name": "SessionEnd", "session_id": "d"}, None, NOW)
            self.assertEqual(len(self.notes()), before, "devirde episode'u çağıran yazar; çift kayıt yok")

    def test_gate_active_in_delegated_session(self):
        (r,) = self.w(draft("Korunan kayıt."))
        for env in ({devir.DEPTH_ENV: "1"}, {devir.DEPTH_ENV: "1", "BELLEK_SKIP": "1"}):
            with mock.patch.dict(os.environ, env):
                out = json.loads(hook.handle("claude", self.root, {
                    "hook_event_name": "PreToolUse", "session_id": "d", "cwd": str(self.root), "tool_name": "Edit",
                    "tool_input": {"file_path": str(self.root / r.path)}}, None, NOW))
            self.assertEqual(out.get("hookSpecificOutput", {}).get("permissionDecision"), "deny", env)

    def test_skill_installed_and_short(self):
        sk = skills_builtin.SKILLS["bellek-devir"]
        self.assertIn("ONLY when the user explicitly asks", sk)
        self.assertLess(len(sk.splitlines()), 40)


class DelegatedTamper(VcsCase):
    def test_stop_tamper_check_runs_in_delegated_session(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        vcs.init(self.root, NOW)
        tamper(self.root / r.path, text="Sunucu portu 1.")
        head_before = git(self.root, "rev-parse", "HEAD")
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"}, None, NOW))
            self.assertTrue(tamper_warned(out), out)
            self.assertIn(r.path, out["systemMessage"])
            again = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"},
                                           None, NOW))
        self.assertEqual(again, {}, "bir kez uyarır; kayıt istemez")
        self.assertEqual(len([c for c in audit.read_counters(self.root) if c["name"] == "tamper_detected"]), 1)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head_before, "devredilen tur sonu commit etmez")


class AyniCli(unittest.TestCase):
    def test_devir_self_needs_read_only(self):
        with mock.patch.dict(os.environ, {"OPENCODE": "1", "ANTIGRAVITY_CONVERSATION_ID": "",
                                          "ANTIGRAVITY_AGENT": "", "CLAUDECODE": ""}):
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=Path("."))
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=Path("."), mode="yaz", allow_self=True)


if __name__ == "__main__":
    unittest.main()
