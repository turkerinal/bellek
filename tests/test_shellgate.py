"""0.7.2 kabuk kapısı (S-46): korumalı vault yoluna Bash ile yazma PreToolUse'da reddedilir.

Öldürücü: `hook._pre_tool`'daki kabuk dalı kaldırılırsa `HookShellGate` kırmızı; `shellgate`'teki her
sezgi (yönlendirme, yazan komut, cd, alt kabuk, heredoc, yorumlayıcı kodu, git) kendi testinde kırmızı.
Canlı tetik (2026-11-14): auto mode'da `touch log/x.tmp` ve `echo … > notes/x.md` hiçbir kapıya takılmadan geçti.
"""

import json
import os
import subprocess
import unittest
from pathlib import Path

from bellek import audit, shellgate
from bellek.hosts import hook, install

from .helpers import NOW, VaultCase, sh


def denied(out):
    return json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision") == "deny"


class Targets(VaultCase):
    def t(self, cmd, cwd=None):
        return shellgate.write_targets(cmd, str(cwd or self.root), self.root)

    def hit(self, cmd, rel, cwd=None):
        want = str(self.root / rel)
        got = self.t(cmd, cwd)
        self.assertIn(want, got, f"{cmd!r} → {got}")

    def none_in_vault(self, cmd):
        got = [x for x in self.t(cmd) if x.startswith(str(self.root))]
        self.assertEqual(got, [], cmd)

    def test_redirections(self):
        self.hit("echo x > notes/a.md", "notes/a.md")
        self.hit("echo x >>log/a.jsonl", "log/a.jsonl")
        self.hit("echo x &> current/a", "current/a")
        self.hit("echo x 2> log/err", "log/err")
        self.hit("echo x >| policy.json", "policy.json")

    def test_fd_duplication_and_quoted_text_not_targets(self):
        self.none_in_vault("echo x 2>&1 >/dev/null")
        self.none_in_vault("echo 'a > notes/b'")
        self.none_in_vault("cat notes/a.md | grep x")

    def test_write_commands(self):
        for cmd, rel in [("touch log/x.tmp", "log/x.tmp"), ("rm -f notes/a.md", "notes/a.md"),
                         ("mv notes/a.md /tmp/a", "notes/a.md"), ("cp /tmp/a notes/b.md", "notes/b.md"),
                         ("ln -s /tmp/a notes/c", "notes/c"), ("tee -a log/x", "log/x"),
                         ("truncate -s 0 log/x", "log/x"), ("chmod 600 policy.json", "policy.json"),
                         ("mkdir -p notes/x", "notes/x"), ("cp -t notes/ /tmp/a", "notes"),
                         ("dd if=/dev/zero of=.git/x", ".git/x"), ("sort -o log/s x", "log/s"),
                         ("curl -o notes/d https://x", "notes/d"), ("rsync -a /tmp/x/ notes/", "notes")]:
            self.hit(cmd, rel)

    def test_copy_out_of_protected_is_read(self):
        self.none_in_vault("cp notes/a.md /tmp/a")

    def test_sed_in_place_only(self):
        self.hit("sed -i 's/a/b/' policy.json", "policy.json")
        self.hit("sed -i.bak -e 's/a/b/' AGENTS.md", "AGENTS.md")
        self.hit("sed --in-place 's/a/b/' log/x", "log/x")
        self.none_in_vault("sed -n 1p policy.json")
        self.hit("perl -pi -e 's/a/b/' notes/a.md", "notes/a.md")

    def test_wrappers_and_env_prefix(self):
        self.hit("sudo -u root tee log/x", "log/x")
        self.hit("A=1 env B=2 timeout 5 rm notes/a", "notes/a")
        self.hit("nohup nice -n 5 touch log/y", "log/y")

    def test_cd_changes_base(self):
        self.hit("cd notes && touch a.md", "notes/a.md")
        self.hit("cd /tmp; cd " + sh(self.root) + "; rm log/x", "log/x")
        self.none_in_vault("cd /tmp && touch notes/a.md")

    def test_glob_expanded_against_vault(self):
        self.hit("rm -rf *", "notes")
        (self.root / "notes" / "q.md").write_text("x", encoding="utf-8", newline="")
        self.hit("rm notes/*.md", "notes/q.md")

    def test_nested_shells_and_substitutions(self):
        self.hit("bash -c 'echo x >> log/y'", "log/y")
        self.hit("sh -lc \"rm notes/a\"", "notes/a")
        self.hit("echo $(rm -f notes/q)", "notes/q")
        self.hit("echo `touch log/q`", "log/q")

    def test_heredoc_body_is_not_command_but_interpreter_code_is(self):
        got = self.t("cat > notes/z <<EOF\nmerhaba > notes/yy\nEOF")
        self.assertIn(str(self.root / "notes/z"), got)
        self.assertNotIn(str(self.root / "notes/yy"), got)
        self.hit("python3 - <<'PY'\nopen('notes/k','w').write('x')\nPY", "notes/k")
        self.hit("bash <<EOF\nrm log/x\nEOF", "log/x")

    def test_interpreter_inline_code(self):
        self.hit("python3 -c \"open('log/a.jsonl','a').write('')\"", "log/a.jsonl")
        self.hit("python3 -c \"import pathlib; pathlib.Path('notes/x.md').write_text('y')\"", "notes/x.md")
        self.hit("node -e \"require('fs').writeFileSync('policy.json','{}')\"", "policy.json")
        self.none_in_vault("python3 -c \"print(open('notes/a.md').read())\"")

    def test_find_and_xargs(self):
        self.hit("find notes -name '*.md' -delete", "notes")
        self.hit("find log -type f -exec rm {} +", "log")
        self.none_in_vault("find notes -name '*.md'")
        self.hit("ls notes | xargs rm", "notes")

    def test_git_in_vault_repo(self):
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        for cmd in ("git add -A", "git commit -m x", "git checkout -- notes", "git reset --hard",
                    "git stash", "git clean -fd", "git branch -D x", "git config user.name y", "git push",
                    "git remote add o https://e/x", "git remote set-url origin u", "git remote remove o"):
            self.assertTrue(any(f"{os.sep}.git{os.sep}" in x for x in self.t(cmd)), cmd)
        for cmd in ("git status", "git log -1", "git diff", "git show HEAD", "git branch", "git tag",
                    "git config --get user.name", "git remote -v", "git remote", "git remote get-url origin",
                    "git remote show origin"):  # S-81: okuma (eskiden yanlış RET)
            self.none_in_vault(cmd)

    def test_git_in_other_repo_inside_vault_dir_not_vault(self):
        sub = self.root / ".bellek" / "kaynak"
        sub.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "init", "-q", str(sub)], check=True)
        self.none_in_vault("git -C .bellek/kaynak commit -m x")
        self.none_in_vault(f"cd {sh(sub)} && git add -A")

    def test_unresolved_variable_is_not_guessed(self):
        self.none_in_vault("rm $X/notes/a")

    def test_unknown_cd_makes_relative_paths_unknown_not_vault(self):
        # Canlı yanlış pozitif (2026-11-14): `cd $S && sed -i … .opencode/plugins/x.js` vault yolu sanıldı.
        self.none_in_vault("cd $S && sed -i 's/a/b/' .opencode/plugins/probe.js")
        self.hit("cd $S && rm " + sh(self.root) + "/notes/a", "notes/a")  # mutlak yol yine denetlenir

    def test_assigned_variables_are_tracked(self):
        self.none_in_vault("S=/tmp/x; cd $S && touch notes/a")
        self.hit(f"V={sh(self.root)}; echo x > $V/log/y", "log/y")
        self.hit(f"export V={sh(self.root)}/notes && rm ${{V}}/a", "notes/a")
        self.hit(f"cd /tmp && D={sh(self.root)} && cd $D && touch log/z", "log/z")

    def test_command_text_shapes(self):
        self.assertEqual(shellgate.command_text({"command": "ls"}), "ls")
        self.assertEqual(shellgate.command_text({"command": ["bash", "-lc", "touch a"]}), "touch a")
        self.assertEqual(shellgate.command_text({"command": ["touch", "a b"]}), "touch 'a b'")
        self.assertIsNone(shellgate.command_text({"x": 1}))
        self.assertIsNone(shellgate.command_text("bozuk"))

    def test_unbalanced_quote_still_analysed(self):
        self.hit("echo 'x > notes/a; touch log/b", "log/b")

    def test_variable_command_word_expanded_and_unresolvable_fail_closed(self):
        self.hit(f"R=rm; $R -rf {sh(self.root)}/notes", "notes")
        self.hit(f"A=sh; $A -c 'rm -rf {sh(self.root)}/notes'", "notes")
        self.hit(f"P=python3; $P -c \"open('{sh(self.root)}/notes/a.md','w').write('x')\"", "notes/a.md")
        self.hit(f"E=env; R=rm; $E $R -rf {sh(self.root)}/notes", "notes")
        self.hit(f"$UNKNOWN -rf {sh(self.root)}/notes", "notes")
        self.hit(f"$(echo rm) -rf {sh(self.root)}/notes", "notes")
        self.hit(f"`echo rm` -rf {sh(self.root)}/notes", "notes")
        # Harmless commands stay allowed (no protected targets)
        self.none_in_vault("echo $HOME")
        self.none_in_vault("for f in *; do echo $f; done")



class HookShellGate(VaultCase):
    def pre(self, cmd, host="claude", tool="Bash"):
        return hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": "sg",
                                             "cwd": str(self.root), "tool_name": tool,
                                             "tool_input": {"command": cmd}}, None, NOW)

    def test_protected_write_denied_with_guidance(self):
        out = self.pre("echo deneme > notes/izin-testi.md")
        self.assertTrue(denied(out), out)
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("protected:notes/izin-testi.md", reason)
        self.assertIn("./bellek", reason)

    def test_live_auto_mode_bypasses_now_denied(self):
        self.assertTrue(denied(self.pre("touch log/izin-testi.tmp")))
        self.assertTrue(denied(self.pre("python3 -c \"open('log/izin-testi.jsonl','a').write('')\"")))

    def test_codex_shell_tool_list_form(self):
        out = hook.handle("codex", self.root, {"hook_event_name": "PreToolUse", "session_id": "sg",
                                               "cwd": str(self.root), "tool_name": "shell",
                                               "tool_input": {"command": ["bash", "-lc", "rm notes/a.md"]}}, None, NOW)
        self.assertTrue(denied(out), out)

    def automation(self, action, tool="automation.create"):
        return hook.handle("opencode", self.root, {"hook_event_name": "PreToolUse", "session_id": "sg",
                                                   "cwd": str(self.root), "tool_name": tool,
                                                   "tool_input": {"name": "x", "trigger": {"type": "at", "at": "in 1 minute"},
                                                                  "action": action}}, None, NOW)

    def test_codemode_automation_shell_action_gated(self):
        # Code Mode açığı (2026-12-07): `automation.create` kabuk eylemi sonradan modelsiz/kancasız koşar; kurulurken
        # kabuk kapısından geçmezse korumalı vault yolu zamanlanmış işle yazılabiliyordu.
        for tool in ("automation.create", "automation_create"):
            out = self.automation({"type": "shell", "command": "rm -f notes/a.md"}, tool)
            self.assertTrue(denied(out), (tool, out))
        self.assertTrue(denied(self.automation({"type": "shell", "command": "echo x >> log/izin.jsonl"})))

    def test_codemode_automation_harmless_and_other_actions_pass(self):
        self.assertEqual(json.loads(self.automation({"type": "shell", "command": "ls -la"})), {})
        self.assertEqual(json.loads(self.automation({"type": "prompt", "prompt": "rm notes/a.md"})), {})
        self.assertEqual(json.loads(self.automation({"type": "code", "code": "return 1"})), {})

    def test_opencode_plugin_forwards_automation_create(self):
        js = (Path(hook.__file__).parent / "opencode_plugin.js").read_text(encoding="utf-8")
        import re
        src = re.search(r"const GATE_NAME = /(.+)/i", js).group(1)
        self.assertTrue(re.search(src, "automation.create", re.I))

    def test_ordinary_commands_pass_without_log_noise(self):
        before = (self.root / "log").stat().st_mtime_ns, sorted(p.name for p in (self.root / "log").iterdir())
        for cmd in ("ls -la", "./bellek recall x", "cat notes/a.md", "echo x > /tmp/bellek-sg-test",
                    "touch scratch.txt", "git status"):
            self.assertEqual(json.loads(self.pre(cmd)), {}, cmd)
        rows = [r for p in (self.root / "log").glob("*.jsonl") if not p.name.startswith("counters")
                for r in map(json.loads, p.read_text(encoding="utf-8").splitlines()) if r.get("op") == "gate"]
        self.assertEqual(rows, [], "izin verilen kabuk çağrıları günlüğe yazılmamalı")
        self.assertTrue(before)

    def test_denial_logged_and_counted(self):
        self.pre("rm -f policy.json")
        rows = [r for p in (self.root / "log").glob("*.jsonl") if not p.name.startswith("counters")
                for r in map(json.loads, p.read_text(encoding="utf-8").splitlines()) if r.get("op") == "gate"]
        self.assertTrue(rows and rows[-1]["permit"] is False and rows[-1]["id"] == "gate:Bash")
        self.assertTrue(any(c["name"] == "gate_blocked" and c["labels"].get("via") == "shell"
                            for c in audit.read_counters(self.root)))

    def test_analysis_crash_fails_open_and_counts(self):
        from unittest import mock
        with mock.patch.object(shellgate, "write_targets", side_effect=RuntimeError("boom")):
            self.assertEqual(json.loads(self.pre("rm notes/a")), {})
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "shell_gate"
                            for c in audit.read_counters(self.root)))

    def test_codex_apply_patch_still_uses_patch_path(self):
        cmd = "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: src/ok.py\n+x\n*** End Patch\nEOF\n"
        self.assertEqual(json.loads(self.pre(cmd, host="codex")), {})

    def test_claude_matcher_routes_bash(self):
        import re
        m = re.compile(install.CLAUDE_PRE_MATCHER)
        for name in ("Bash", "Edit", "Write", "mcp__fs__write_file"):
            self.assertTrue(m.fullmatch(name), name)
        for name in ("TodoWrite", "Read", "BashOutput"):
            self.assertFalse(m.fullmatch(name), name)

    def test_variable_command_word_denied_and_harmless_allowed(self):
        self.assertTrue(denied(self.pre(f"R=rm; $R -rf {sh(self.root)}/notes")))
        self.assertTrue(denied(self.pre(f"A=sh; $A -c 'rm -rf {sh(self.root)}/notes'")))
        self.assertTrue(denied(self.pre(f"P=python3; $P -c \"open('{sh(self.root)}/notes/a.md','w').write('x')\"")))
        self.assertTrue(denied(self.pre(f"$UNKNOWN -rf {sh(self.root)}/notes")))
        # Harmless commands with variables must stay allowed
        for cmd in ("$PYTHON x.py", "echo $HOME", "for f in *; do echo $f; done"):
            self.assertEqual(json.loads(self.pre(cmd)), {}, cmd)

    def test_vault_root_and_ancestor_destructive_ops_denied_harmless_allowed(self):
        parent = self.root.parent
        sibling = parent / "sibling-proj"
        sibling.mkdir(exist_ok=True)
        for cmd in (
            f"rm -rf {sh(self.root)}",
            f"rmdir {sh(self.root)}",
            f"find {sh(self.root)} -delete",
            f"mv {sh(self.root)} /tmp/elsewhere",
            f"rm -rf {sh(parent)}",
            f"rmdir {sh(parent)}",
            f"mv {sh(parent)} /tmp/elsewhere",
            f"mv -t /tmp/elsewhere {sh(parent)}",
            f"rename 's/a/b/' {sh(parent)}",
            f"find {sh(parent)} -delete",
            f"find {sh(parent)} -exec rm -rf {{}} +",
            f"chmod -R 000 {sh(parent)}",
            f"chown -R root {sh(parent)}",
            f"shred {sh(parent)}",
            f"truncate -s 0 {sh(parent)}",
        ):
            self.assertTrue(denied(self.pre(cmd)), f"expected deny: {cmd}")
        # Harmless ops in parent dir and sibling project must stay allowed
        for cmd in (
            f"cp /tmp/a.txt {sh(parent)}/",
            f"mv /tmp/a.txt {sh(parent)}/",
            f"mv -t {sh(parent)}/ /tmp/a.txt",
            f"touch {sh(parent)}/newfile.txt",
            f"mkdir -p {sh(parent)}/newdir",
            f"rm -rf {sh(sibling)}/tmp.txt",
            f"touch {sh(sibling)}/app.py",
            f"chmod 755 {sh(parent)}",
        ):
            self.assertEqual(json.loads(self.pre(cmd)), {}, f"expected allow: {cmd}")




class ReadOnlyNotWrites(unittest.TestCase):
    """S-81 yanlış alarmlar (vault kapısı da aynı sezgiyi kullanır): salt okuma komutları yazma sayılmaz; gerçek yazmalar yine yakalanır."""

    def test_find_exec_tar_git_remote(self):
        from bellek import shellgate as S
        import os
        # Windows'ta sürücüsüz POSIX yolu (/srv) Git kurulumunun altıdır ve hedef sayılmaz: sürücülü yol kullanılır.
        K, V = ("C:/srv/kx", Path("C:/srv/vault")) if os.name == "nt" else ("/srv/kx", Path("/srv/vault"))
        hit = lambda c, cwd="/tmp": any(t.startswith(str(Path(K))) for t in S.write_targets(c, cwd, V))
        for c in (f"find {K} -name .git -type f -exec sh -c 'echo \"$1: $(cat \"$1\")\"' _ {{}} \\;",
                  f"find {K} -exec cat {{}} +", f"find {K} -exec grep -l x {{}} \\;",
                  f"tar -C {K} -cf /tmp/a.tar -T /tmp/l", f"tar -tf /tmp/a.tar -C {K}"):
            self.assertFalse(hit(c), c)
        for c in (f"find {K} -exec rm {{}} \\;", f"find {K} -exec sh -c 'rm \"$1\"' _ {{}} \\;",
                  f"find {K} -exec sh -c 'rm -- \"$@\"' _ {{}} +", f"find {K} -exec sed -i s/a/b/ {{}} \\;",
                  f"find {K} -delete", f"tar -C {K} -xf /tmp/a.tar", f"tar -C /tmp -cf {K}/o.tar x"):
            self.assertTrue(hit(c), c)
