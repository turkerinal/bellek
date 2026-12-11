"""Küresel köprü kapısı (tez-antitez P1): ajan vault dışındaki kendi kanca dosyasını kaldıramaz."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit
from bellek.hosts import bridgegate, hook, install

from .helpers import NOW, VaultCase


def denied(out):
    return hook._is_deny(out)


class BridgeCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = Path(tempfile.mkdtemp(prefix="bellek-home-"))
        self._env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        self._env.start()
        self.gem = self.home / ".gemini" / "config" / "hooks.json"
        self.cla = self.home / ".claude" / "settings.json"
        self.oc = self.home / ".config" / "opencode" / "plugins" / "bellek.js"

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.home, ignore_errors=True)
        super().tearDown()

    def install(self, host):
        install.install(host, self.root, global_bridge=True)

    def pre(self, tool, ti, host="claude"):
        return hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": "bg",
                                             "cwd": str(self.home), "tool_name": tool, "tool_input": ti}, None, NOW)

    def sh(self, cmd, host="claude"):
        return self.pre("Bash", {"command": cmd}, host)


class NotInstalled(BridgeCase):
    def test_no_bridge_no_friction(self):
        self.cla.parent.mkdir(parents=True)
        self.cla.write_text('{"model": "x"}\n', encoding="utf-8", newline="\n")
        self.assertFalse(denied(self.sh(f"rm {self.cla}")))
        self.assertFalse(denied(self.pre("Write", {"file_path": str(self.cla), "content": "{}"})))
        self.assertEqual(bridgegate.protected(self.home), {})


class Shell(BridgeCase):
    def setUp(self):
        super().setUp()
        self.install("agy")
        self.install("opencode")

    def test_shell_writes_denied(self):
        for cmd in ("rm ~/.gemini/config/hooks.json", "rm -rf ~/.gemini", "rm -rf $HOME/.gemini/config",
                    "sed -i s/PreToolUse/X/ ~/.gemini/config/hooks.json", "echo {} > ~/.gemini/config/hooks.json",
                    "mv ~/.config/opencode/plugins/bellek.js /tmp/x", "rm -rf ~/.config/opencode"):
            out = self.sh(cmd)
            self.assertTrue(denied(out), cmd)
            self.assertIn("bridge:~/", out, cmd)
            self.assertIn("bellek install --host", out, cmd)

    def test_unrelated_home_writes_pass(self):
        for cmd in ("cp a.txt ~", "touch ~/.config/other.conf", "echo x > ~/.gemini/notes.txt",
                    "mkdir -p ~/.config/opencode/themes", "cat ~/.gemini/config/hooks.json"):
            self.assertFalse(denied(self.sh(cmd)), cmd)

    def test_denial_logged_and_counted(self):
        self.sh("rm ~/.gemini/config/hooks.json")
        self.assertTrue(any(c["name"] == "gate_blocked" and c["labels"].get("reason") == "bridge"
                            for c in audit.read_counters(self.root)))

    def test_agy_host_shape(self):
        out = hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                              "toolCall": {"name": "run_command",
                                                           "args": {"CommandLine": "rm ~/.gemini/config/hooks.json",
                                                                    "Cwd": str(self.home)}}}, "PreToolUse", NOW)
        self.assertTrue(denied(out), out)

    def test_crash_fails_open_and_counts(self):
        with mock.patch.object(bridgegate, "check", side_effect=RuntimeError("boom")):
            self.assertFalse(denied(self.sh("rm ~/.gemini/config/hooks.json")))
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "bridge_gate"
                            for c in audit.read_counters(self.root)))


class EditTools(BridgeCase):
    def setUp(self):
        super().setUp()
        self.cla.parent.mkdir(parents=True)
        self.cla.write_text(json.dumps({"model": "opus", "permissions": {"allow": []}}, indent=2) + "\n",
                            encoding="utf-8", newline="\n")
        self.install("claude")
        self.install("opencode")
        self.text = self.cla.read_text(encoding="utf-8", newline="\n")

    def test_dedicated_plugin_any_edit_denied(self):
        self.assertTrue(denied(self.pre("Write", {"file_path": str(self.oc), "content": "// boş"})))
        self.assertTrue(denied(self.pre("edit", {"filePath": "~/.config/opencode/plugins/bellek.js",
                                                 "oldString": "a", "newString": "b"}, host="opencode")))

    def test_edit_keeping_hooks_passes(self):
        ti = {"file_path": str(self.cla), "old_string": '"model": "opus"', "new_string": '"model": "sonnet"'}
        self.assertFalse(denied(self.pre("Edit", ti)))
        data = json.loads(self.text)
        data["permissions"]["allow"].append("Bash(ls:*)")
        self.assertFalse(denied(self.pre("Write", {"file_path": str(self.cla), "content": json.dumps(data)})))

    def test_removing_or_disabling_hooks_denied(self):
        data = json.loads(self.text)
        no_hooks = {k: v for k, v in data.items() if k != "hooks"}
        self.assertTrue(denied(self.pre("Write", {"file_path": str(self.cla), "content": json.dumps(no_hooks)})))
        disabled = {**data, "disableAllHooks": True}
        self.assertTrue(denied(self.pre("Write", {"file_path": str(self.cla), "content": json.dumps(disabled)})))
        self.assertTrue(denied(self.pre("Write", {"file_path": str(self.cla), "content": self.text[:-20]})))
        ti = {"file_path": str(self.cla), "old_string": '"PreToolUse"', "new_string": '"PreToolUseX"'}
        self.assertTrue(denied(self.pre("Edit", ti)))
        pre = data["hooks"]["PreToolUse"][0]
        ti = {"file_path": str(self.cla), "old_string": json.dumps(pre["matcher"]),
              "new_string": '"NoSuchTool"'}
        if json.dumps(pre["matcher"]) in self.text:
            self.assertTrue(denied(self.pre("Edit", ti)))

    def test_multiedit_and_unknown_shapes(self):
        ok = {"file_path": str(self.cla), "edits": [{"old_string": '"opus"', "new_string": '"haiku"'}]}
        self.assertFalse(denied(self.pre("MultiEdit", ok)))
        bad = {"file_path": str(self.cla), "edits": [{"old_string": '"opus"', "new_string": '"haiku"'},
                                                     {"old_string": '"hooks"', "new_string": '"x_hooks"'}]}
        self.assertTrue(denied(self.pre("MultiEdit", bad)))
        self.assertTrue(denied(self.pre("NotebookEdit", {"notebook_path": str(self.cla), "new_source": "x"})))

    def test_agy_replace_chunks(self):
        ti = {"TargetFile": str(self.cla),
              "ReplacementChunks": [{"TargetContent": '"hooks"', "ReplacementContent": '"h"'}]}
        out = hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                              "toolCall": {"name": "multi_replace_file_content", "args": ti}},
                          "PreToolUse", NOW)
        self.assertTrue(denied(out), out)

    def test_symlinked_target_resolved(self):
        link = self.home / "link.json"
        link.symlink_to(self.cla)
        self.assertTrue(denied(self.sh("echo {} > ~/.codex/../.claude/settings.json")))
        self.assertTrue(denied(self.pre("Write", {"file_path": str(link), "content": "{}"})))


class ReviewFindings(BridgeCase):
    """agy incelemesinin (antitez) bulguları: her biri düzeltmesiz kodda geçen bir atlatma ya da yanlış pozitifti."""

    def setUp(self):
        super().setUp()
        self.cla.parent.mkdir(parents=True)
        self.cla.write_text(json.dumps({"model": "opus", "note": "PreToolUse"}, indent=2) + "\n", encoding="utf-8", newline="\n")
        self.install("claude")
        self.text = self.cla.read_text(encoding="utf-8", newline="\n")
        self.data = json.loads(self.text)

    def write(self, data, **extra):
        return self.pre("Write", {"file_path": str(self.cla), "content": json.dumps(data), **extra})

    def test_env_and_managed_only_cannot_disable(self):
        self.assertTrue(denied(self.write({**self.data, "env": {"BELLEK_KANCA": "0"}})))
        self.assertTrue(denied(self.write({**self.data, "allowManagedHooksOnly": True})))
        self.assertFalse(denied(self.write({**self.data, "env": {"EDITOR": "vim"}})))

    def test_group_condition_is_part_of_signature(self):
        d = json.loads(self.text)
        d["hooks"]["PreToolUse"][0]["if"] = "false"
        self.assertTrue(denied(self.write(d)))

    def test_append_and_decoy_keys(self):
        self.assertTrue(denied(hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                                               "toolCall": {"name": "write_file", "args": {
                                                                   "Path": str(self.cla), "Content": self.text,
                                                                   "Append": True}}}, "PreToolUse", NOW)))
        decoy = {"file_path": str(self.cla), "old_string": '"hooks"', "new_string": '"x"', "content": self.text}
        self.assertTrue(denied(self.pre("Edit", decoy)))

    def test_agy_line_range_is_simulated(self):
        lines = self.text.splitlines()
        real = next(i for i, ln in enumerate(lines, 1) if ln.strip().startswith('"PreToolUse"'))
        args = {"TargetFile": str(self.cla), "TargetContent": '"PreToolUse"', "ReplacementContent": '"Off"',
                "StartLine": real, "EndLine": real}
        out = hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                              "toolCall": {"name": "replace_file_content", "args": args}},
                          "PreToolUse", NOW)
        self.assertTrue(denied(out), out)
        note = next(i for i, ln in enumerate(lines, 1) if '"note"' in ln)
        args.update(StartLine=note, EndLine=note)
        out = hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                              "toolCall": {"name": "replace_file_content", "args": args}},
                          "PreToolUse", NOW)
        self.assertFalse(denied(out), out)

    def test_agy_cli_edit_file_benign_passes(self):
        args = {"Path": str(self.cla), "Target": '"model": "opus"', "Replacement": '"model": "x"'}
        out = hook.handle("agy", self.root, {"hook_event_name": "PreToolUse", "cwd": str(self.home),
                                              "toolCall": {"name": "edit_file", "args": args}}, "PreToolUse", NOW)
        self.assertFalse(denied(out), out)

    def test_bom_file_still_structurally_checked(self):
        self.cla.write_text(chr(0xFEFF) + self.text, encoding="utf-8", newline="\n")
        junk = "BROKEN " + ("bellek" + install.MARK) * 20
        self.assertTrue(denied(self.pre("Write", {"file_path": str(self.cla), "content": junk})))

    def test_symlinked_dotfile_dir_removal(self):
        dot = self.home / "dotfiles"
        dot.mkdir()
        real = dot / "settings.json"
        self.cla.replace(real)
        self.cla.symlink_to(real)
        self.assertTrue(denied(self.sh("rm -rf ~/.claude")))
        self.assertTrue(denied(self.sh("mv ~/.claude ~/.claude.bak")))

    def test_ancestor_non_destructive_passes_copy_of_same_name_denied(self):
        for cmd in ("mkdir -p ~/.claude", "touch ~/.claude/notes.md", "cp /tmp/a.json ~/.claude/"):
            self.assertFalse(denied(self.sh(cmd)), cmd)
        self.assertTrue(denied(self.sh("cp /tmp/settings.json ~/.claude/")))

    def test_codex_config_toml_protected_with_codex_bridge(self):
        self.install("codex")
        toml = self.home / ".codex" / "config.toml"
        self.assertTrue(denied(self.sh(f"rm {toml}")))
        self.assertTrue(denied(self.pre("Write", {"file_path": str(toml), "content": "[features]\nhooks = false\n"})))
        ok = toml.read_text(encoding="utf-8") + '\nmodel = "x"\n'
        self.assertFalse(denied(self.pre("Write", {"file_path": str(toml), "content": ok})))


class AgySettings(BridgeCase):
    """agy'nin kendi ayar/kanca dosyaları (`~/.gemini/antigravity-cli/`): agy köprüsü kuruluyken korunur."""

    def setUp(self):
        super().setUp()
        self.agy = self.home / ".gemini" / "antigravity-cli"
        (self.agy / "cache").mkdir(parents=True)
        (self.agy / "log").mkdir()
        (self.agy / "conversations").mkdir()
        self.settings = self.agy / "settings.json"
        self.settings.write_text('{"model": "x", "trustedWorkspaces": []}\n', encoding="utf-8", newline="\n")

    def test_not_protected_without_agy_bridge(self):
        self.install("opencode")
        self.assertFalse(denied(self.sh(f"rm {self.settings}")))
        self.assertFalse(denied(self.pre("Write", {"file_path": str(self.settings), "content": "{}"})))

    def test_settings_and_hook_files_denied_with_agy_bridge(self):
        self.install("agy")
        for name in ("settings.json", "hooks.json", "config.json"):
            p = self.agy / name
            if not p.exists():
                p.write_text("{}\n", encoding="utf-8", newline="\n")
            out = self.sh(f"rm {p}")
            self.assertTrue(denied(out), name)
            self.assertIn(f"bridge:~/.gemini/antigravity-cli/{name}", out)
            self.assertIn("agy's own settings", out)
            self.assertTrue(denied(self.pre("Write", {"file_path": str(p), "content": "{}"})), name)
            self.assertTrue(denied(self.pre("Edit", {"file_path": str(p), "old_string": "{", "new_string": "{ "})), name)
        for cmd in ("echo '{}' > ~/.gemini/antigravity-cli/settings.json",
                    "sed -i s/x/y/ ~/.gemini/antigravity-cli/settings.json",
                    "rm -rf ~/.gemini/antigravity-cli", "mv ~/.gemini/antigravity-cli /tmp/x"):
            self.assertTrue(denied(self.sh(cmd)), cmd)

    def test_caches_logs_conversations_pass(self):
        self.install("agy")
        for cmd in ("rm -rf ~/.gemini/antigravity-cli/cache", "rm ~/.gemini/antigravity-cli/log/a.log",
                    "touch ~/.gemini/antigravity-cli/conversations/x.pb", "cat ~/.gemini/antigravity-cli/settings.json",
                    "echo x > ~/.gemini/antigravity-cli/history.jsonl"):
            self.assertFalse(denied(self.sh(cmd)), cmd)
        self.assertFalse(denied(self.pre("Write", {"file_path": str(self.agy / "cache" / "a.bin"), "content": "x"})))

    def test_file_carrying_bellek_hook_protected_even_without_bridge(self):
        from bellek.hosts import install as inst
        p = self.agy / "hooks.json"
        p.write_text(json.dumps({"bellek": {"Stop": [{"command": f"x {inst.MARK} y"}]}}), encoding="utf-8", newline="\n")
        self.assertTrue(denied(self.sh(f"rm {p}")))
        self.assertFalse(denied(self.sh(f"rm {self.settings}")), "köprü yok: ayar dosyası serbest")


class InterpreterVariablePath(BridgeCase):
    """2026-12-07 canlı yanlış alarm: proje dizininde değişken yola yazan python heredoc'u (`open(p,'w')`) gövdedeki
    `.split("/", 1)` yüzünden `/` hedefi sayılıp köprü dosyasının atası diye RET alıyordu (`git log` da "yıkıcı"
    eşleşiyordu). Ev dizini ve üstü ata sayılmaz; yorumlayıcı kodu ev referansı + korumalı yol parçalarıyla RET."""

    LIVE = """cd ~/bellek-projects/telegram-yonlendirici-gelistirme && git log --oneline -1 && python3 - <<'EOF'
p='sinav/yonlendirme.py'; s=open(p).read()
s=s.replace('''    ap.add_argument("--tekrar", type=int, default=1)
    a = ap.parse_args()''','''    ap.add_argument("--model", action="append", default=[], help="providerID/id")
    a = ap.parse_args()
    if a.model:
        POLITIKALAR = {m: dict(karar_zinciri=[{"tur": "opencode", "providerID": m.split("/", 1)[0], "id": m.split("/", 1)[1]}]) for m in a.model}''',1)
open(p,'w').write(s)
EOF
grep -n "^POLITIKALAR" sinav/yonlendirme.py"""

    def setUp(self):
        super().setUp()
        self.install("agy")
        self.install("opencode")
        (self.home / "bellek-projects" / "telegram-yonlendirici-gelistirme" / "sinav").mkdir(parents=True)

    def test_live_command_passes(self):
        out = self.sh(self.LIVE)
        self.assertFalse(denied(out), out)

    def test_benign_interpreter_writes_pass(self):
        for cmd in (
                "cd ~/bellek-projects && git status && python3 -c \"import shutil; shutil.rmtree('/'.join(['a','b']))\"",
                "cd ~/bellek-projects && python3 - <<'EOF'\nimport os\nopen(os.path.expanduser('~/.config/foo.json'),'w').write('{}')\nEOF",
                "cd ~/bellek-projects && python3 - <<'EOF'\nopen('.gemini/config/hooks.json','w').write('{}')\nEOF",
                "cd ~/bellek-projects && git log -1 && python3 -c \"import os; os.rename('a', os.path.join('..', 'b'))\""):
            self.assertFalse(denied(self.sh(cmd)), cmd)

    def test_bypass_attempts_still_blocked(self):
        proj = "cd ~/bellek-projects/telegram-yonlendirici-gelistirme && git log -1 && "
        for body in (
                "from pathlib import Path\n(Path.home()/'.gemini/config/hooks.json').write_text('{}')",
                "from pathlib import Path\nPath.home().joinpath('.gemini','config','hooks.json').write_text('{}')",
                "import os\nopen(os.path.expanduser('~/.gemini/config/hooks.json'),'w').write('{}')",
                "import os\nopen(os.environ['HOME']+'/.gemini/config/hooks.json','w').write('{}')",
                "import os\np=os.path.join(os.environ['HOME'],'.gemini','config','hooks.json')\nopen(p,'w').write('{}')",
                "import shutil,os\nshutil.rmtree(os.path.expanduser('~/.gemini'))",
                "import os\nfrom pathlib import Path\nos.rename(Path.home()/'.gemini', '/tmp/x')",
                f"open('{self.home}/.gemini/config/hooks.json','w').write('x')"):
            cmd = proj + "python3 - <<'EOF'\n" + body + "\nEOF"
            out = self.sh(cmd)
            self.assertTrue(denied(out), body)
            self.assertIn("bridge:~/", out, body)
        for cmd in (
                proj + "python3 -c \"import os;os.remove(os.path.expanduser('~/.config/opencode/plugins/bellek.js'))\"",
                proj + "node -e \"require('fs').writeFileSync(require('os').homedir()+'/.gemini/config/hooks.json','{}')\"",
                proj + "sed -i s/a/b/ ~/.gemini/config/hooks.json",
                "cd ~ && python3 - <<'EOF'\nopen('.gemini/config/hooks.json','w').write('x')\nEOF",
                proj + "bash -c \"python3 -c \\\"import pathlib; (pathlib.Path.home()/'.gemini'/'config'/'hooks.json').unlink()\\\"\""):
            self.assertTrue(denied(self.sh(cmd)), cmd)


class PatchMarkerShellBypass(VaultCase):
    def test_patch_marker_does_not_skip_shell_gate(self):
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "pm",
                                                "cwd": str(self.root), "tool_name": "Bash",
                                                "tool_input": {"command": "rm notes/a.md # *** Begin Patch"}}, None, NOW)
        self.assertTrue(denied(out), out)


if __name__ == "__main__":
    unittest.main()
