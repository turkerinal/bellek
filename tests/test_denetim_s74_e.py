"""S-74 denetim E regresyon testleri (locking, onay, secretscan, filescan, gizlilik, skillscan, gate, yetki, shellgate)."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import filescan, gate, gizlilik, locking, onay, secretscan, shellgate, skillscan, yetki
from .helpers import assert_mode, sh


def targets(script, vault):
    return shellgate.write_targets(script, str(vault), Path(vault))


class Tmp(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory(prefix="bellek-s74e-")
        self.addCleanup(self._d.cleanup)
        self.tmp = Path(self._d.name)


class Locking(Tmp):
    def test_bad_owner_does_not_leak_lock(self):  # E-16
        p = self.tmp / "w.lock"
        p.write_text(json.dumps({"pid": "abc", "boot_id": locking.boot_id()}), encoding="utf-8", newline="")
        with locking.WriteLock(p) as lk:
            self.assertTrue(lk.recovered)
        # Sızıntı olsaydı lock hâlâ bu süreçte tutulurdu.
        with locking.WriteLock(p):
            pass
        p.write_text(json.dumps({"pid": 10 ** 30, "boot_id": locking.boot_id()}), encoding="utf-8", newline="")
        with locking.WriteLock(p) as lk:
            self.assertTrue(lk.recovered)


class Onay(Tmp):
    def test_child_result_not_overwritten(self):  # E-17
        root = self.tmp
        (root / ".locks").mkdir()
        istek = {"eylem": "senkron", "remote": "origin"}

        class P:
            pid = os.getpid()

        def popen(cmd, **kw):  # çocuk hemen bitti ve sonucunu yazdı
            st = onay.load(root)
            st.update({"durum": "hata", "hata": "x"})
            onay.save(root, st)
            return P()
        onay.request(root, "2026-01-01T00:00:00Z", istek, popen=popen)
        self.assertEqual(onay.load(root)["durum"], "hata")

    def test_other_boot_is_stale(self):  # E-18
        onay.save(self.tmp, {"durum": "bekliyor", "pid": os.getpid(), "boot_id": "baska-boot"})
        self.assertEqual(onay.durum(self.tmp)["durum"], "bayat")
        onay.save(self.tmp, {"durum": "bekliyor", "pid": os.getpid(), "boot_id": locking.boot_id()})
        self.assertEqual(onay.durum(self.tmp)["durum"], "bekliyor")


class Secret(unittest.TestCase):
    def test_env_and_json_assignments(self):  # E-9
        for t in ("DB_PASSWORD=hunter2abcdef", "client_secret=abcdef123456", "GITHUB_TOKEN=abcdef123456",
                  "SECRET_KEY=abcdefgh12345", '{"password": "hunter2abcdef"}'):
            self.assertIn("password_assign", secretscan.scan(t), t)
        self.assertEqual(secretscan.scan("max_tokens: 4096"), [])

    def test_openai_new_formats(self):  # E-10
        self.assertEqual(secretscan.scan("sk-proj-" + "Ab1-" * 20), ["openai_key"])
        self.assertEqual(secretscan.scan("sk-proj-" + "Ab1_x" * 20), ["openai_key"])
        self.assertEqual(secretscan.scan("sk-ant-api03-" + "Ab1-" * 10), ["anthropic_key"])
        self.assertEqual(secretscan.scan("sk-" + "-".join(["word"] * 10)), [])

    def test_more_token_formats(self):  # E-11
        for t in ("npm_" + "a" * 36, "glpat-" + "a" * 20, "hf_" + "a" * 34, "sk_live_" + "a" * 24):
            self.assertTrue(secretscan.scan(t, level="kesin"), t)

    def test_dangerous_names(self):  # E-12
        for n in ("credentials", ".aws/credentials", ".npmrc", ".pypirc", "terraform.tfstate", "x.tfvars", "a.p8"):
            self.assertTrue(filescan.dangerous_name(n), n)
        self.assertIsNone(filescan.dangerous_name(".env.example"))


def git(r, *a):
    env = {**os.environ, "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@b.c", "GIT_COMMITTER_NAME": "a",
           "GIT_COMMITTER_EMAIL": "a@b.c"}
    return subprocess.run(["git", "-C", str(r), *a], capture_output=True, text=True, env=env)


class Gizlilik(Tmp):
    def repo(self):
        r = self.tmp / "repo"
        r.mkdir()
        git(r, "init", "-q")
        (r / ".bellek-vault").write_text("x", encoding="utf-8", newline="")
        return r

    def test_dangerous_name_at_second_path(self):  # E-13
        r = self.repo()
        (r / "docs").mkdir()
        body = "opaque key material 0123456789\n"
        (r / "docs/x.md").write_text(body, encoding="utf-8", newline="")
        (r / "id_rsa").write_text(body, encoding="utf-8", newline="")
        git(r, "add", "-A")
        git(r, "commit", "-qm", "x")
        rep = gizlilik.push_check(r)
        self.assertFalse(rep["ok"])
        self.assertIn("id_rsa", [s["path"] for s in rep["secrets"]])

    def test_git_failure_not_clean(self):  # E-14
        r = self.repo()
        (r / "a.txt").write_text("hello\n", encoding="utf-8", newline="")
        git(r, "add", "-A")
        git(r, "commit", "-qm", "x")
        orig = gizlilik._git

        def bad(root, *a, **k):
            if a[0] == "cat-file":
                return subprocess.CompletedProcess(a, 128, b"", b"fatal")
            return orig(root, *a, **k)
        with mock.patch.object(gizlilik, "_git", bad):
            rep = gizlilik.push_check(r)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["scanned"]["truncated"])

    def test_password_phrase_line(self):  # E-15
        self.assertEqual(gizlilik._secret_line("a\nşifrem hunter2abc\n", "password_phrase"), 2)


class Skill(Tmp):
    def setUp(self):
        super().setUp()
        self.cfg, self.home = self.tmp / "cfg", self.tmp / "home"
        (self.cfg / "opencode").mkdir(parents=True)
        d = self.home / ".claude/skills/foo"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: foo\ndescription: uses mcp__x tool\n---\nbody\n", encoding="utf-8", newline="")
        self.oc = self.cfg / "opencode/opencode.json"

    def test_non_list_permissions_untouched(self):  # E-20
        self.oc.write_text(json.dumps({"permissions": {"bash": "ask"}}), encoding="utf-8", newline="")
        r = skillscan.uygula(self.cfg, self.home)
        self.assertFalse(r["ok"])
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8")), {"permissions": {"bash": "ask"}})

    def test_mode_preserved(self):  # E-21
        self.oc.write_text("{}", encoding="utf-8", newline="")
        os.chmod(self.oc, 0o600)
        self.assertTrue(skillscan.uygula(self.cfg, self.home)["degisen"])
        assert_mode(self, self.oc, 0o600)

    def test_durum_reads_config_once(self):  # E-22
        for i in range(4):
            d = self.home / f".claude/skills/s{i}"
            d.mkdir()
            (d / "SKILL.md").write_text("---\ndescription: d\n---\n", encoding="utf-8", newline="")
        with mock.patch.object(skillscan, "yasakli_kimlikler", wraps=skillscan.yasakli_kimlikler) as m:
            skillscan.durum(self.cfg, self.home)
        self.assertEqual(m.call_count, 1)

    def test_non_list_values_and_frontmatter(self):  # E-23
        self.oc.write_text(json.dumps({"permissions": 5, "skills": 5}), encoding="utf-8", newline="")
        skillscan.yasakli_kimlikler(self.cfg)
        skillscan.kaynaklar(self.cfg, self.home)
        fm = skillscan._frontmatter("description: top\nlicense:\n  name: x\n  description: nested\n")
        self.assertEqual(fm["description"], "top")
        fm = skillscan._frontmatter("description: first\n  second part\nname: a\n")
        self.assertEqual(fm["description"], "first second part")


class Gate(Tmp):
    def test_more_protected_and_unresolvable(self):  # E-24, E-25
        for t in (".mcp.json", "opencode.json", ".claude/commands/x.md", ".claude/agents/a.md"):
            self.assertFalse(gate.decide(self.tmp, "policy", {"target": str(self.tmp / t)}).permit, t)
        d = gate.decide(self.tmp, "policy", {"target": "notes/a\0b"})
        self.assertFalse(d.permit)
        self.assertTrue(gate.inside_vault(self.tmp, "notes/a\0b"))


class Yetki(Tmp):
    ALLOWED = ["paket-onbellek", "resmi-paket-kur"]

    def test_sudo_k_command_not_harmless(self):  # E-5
        c = lambda s: yetki.check(s, self.ALLOWED, direct_ok=False)[0]
        self.assertIsNotNone(c("sudo -k /usr/bin/paccache -rk1"))
        self.assertIsNotNone(c("sudo -n -k rm -rf /x"))
        self.assertIsNone(c("sudo -k"))
        self.assertIsNone(c("sudo -l /usr/bin/paccache"))

    def test_keywords_and_split_names(self):  # E-6
        c = lambda s: yetki.check(s, self.ALLOWED, direct_ok=False)[0]
        for s in ("if true; then sudo /usr/bin/paccache -rk1; fi", "! sudo -S true", "{ sudo -S true; }",
                  "s''udo /usr/bin/paccache -rk1", "echo 'sudo -S true' | sh"):
            self.assertIsNotNone(c(s), s)
        self.assertIsNone(c("git commit -m 'sudo is nice'"))

    def test_feed_attached_value(self):  # E-29
        self.assertIsNone(yetki.check("sudo -uSam true", [])[0])
        self.assertIsNotNone(yetki.check("sudo -nS true", [])[0])

    def test_root_state_is_source_of_truth(self):  # E-8
        cfgdir = self.tmp / "cfg"
        root_file = self.tmp / "bellek-yetki.json"
        root_file.write_text(json.dumps({"onay": "her-seferinde", "eylemler": ["paket-onbellek"]}), encoding="utf-8", newline="")
        real = os.stat
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfgdir)}), \
                mock.patch.object(yetki, "ROOT_STATE_PATH", str(root_file)), \
                mock.patch("os.stat") as st:

            def fake(p, *a, **k):
                r = real(p, *a, **k)
                if str(p) == str(root_file):
                    return mock.Mock(st_uid=0, st_mode=0o100644)
                return r
            st.side_effect = fake
            yetki._save_enabled([])  # ajan yapılandırmayı sildi
            self.assertEqual(yetki.enabled(), ["paket-onbellek"])

    def test_uninstall_keeps_config_until_root_state_gone(self):  # E-8
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")}), \
                mock.patch.object(yetki, "ROOT_STATE_PATH", str(self.tmp / "yok.json")):
            yetki._save_enabled(["paket-onbellek"])
            yetki.plan_uninstall(self.tmp / "k.sh")
            self.assertIn("yetki", json.loads(yetki.config_file().read_text(encoding="utf-8")))
            self.assertEqual(yetki.enabled(), [])  # root durumu yok → kaldırma tamamlanmış
            self.assertNotIn("yetki", json.loads(yetki.config_file().read_text(encoding="utf-8")))

    def test_empty_xdg(self):  # E-27
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}):
            self.assertTrue(yetki.config_file().is_absolute())

    def test_preview_timeout_is_yetki_error(self):  # E-28
        with mock.patch.object(yetki.subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)):
            with self.assertRaises(yetki.YetkiError):
                yetki.paket_plani(["foo"])

    def test_tty_prompt_times_out(self):  # E-26
        with mock.patch.object(yetki, "_human_tty", return_value=True), \
                mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "", "DISPLAY": ""}), \
                mock.patch.object(yetki.sys, "stdin") as si, \
                mock.patch("select.select", return_value=([], [], [])):
            si.isatty.return_value = True
            self.assertFalse(yetki.ask_consent("t", "m", timeout=1))


class Shell(Tmp):
    def hit(self, script):
        return any(t.endswith("policy.json") for t in targets(script, self.tmp))

    def test_control_keywords(self):  # E-1
        for s in ("if true; then rm policy.json; fi", "for f in a; do rm policy.json; done", "{ rm policy.json; }",
                  "! rm policy.json"):
            self.assertTrue(self.hit(s), s)

    def test_flock_command_option(self):  # S-74 inceleme: `flock KİLİT -c 'komut'`
        self.assertTrue(self.hit("flock /tmp/l -c 'rm policy.json'"))
        self.assertTrue(self.hit("flock -w 5 /tmp/l --command 'rm policy.json'"))
        self.assertFalse(self.hit("flock /tmp/l -c 'ls policy.json'"))

    def test_multiline_quoted(self):  # E-2
        self.assertEqual(targets("bash -c 'true\nrm policy.json'", self.tmp), [str(self.tmp / "policy.json")])
        self.assertTrue(self.hit("python3 -c \"\nimport os\nos.remove('policy.json')\n\""))

    def test_indirect_forms(self):  # E-3
        for s in ("eval 'rm policy.json'", "bash <<< 'rm policy.json'", "echo 'rm policy.json' | sh",
                  "su -c 'rm policy.json'", "flock -w 5 /tmp/l rm policy.json", "stdbuf -o L rm policy.json",
                  "gzip -f policy.json", "tar -cf policy.json x", "awk -i inplace '{print}' policy.json",
                  "patch policy.json < d.diff", "ed policy.json", "ruby -i -pe 1 policy.json"):
            self.assertTrue(self.hit(s), s)
        for s in ("gzip -c policy.json > /tmp/o", "tar -xf a.tar", "zcat policy.json", "echo 'rm policy.json'"):
            self.assertFalse(self.hit(s), s)

    def test_hash_inside_word(self):  # E-4
        self.assertTrue(self.hit("touch a#b; rm policy.json"))
        self.assertFalse(self.hit("echo ok # rm policy.json"))

    def test_xargs_reads_not_targets(self):  # E-30
        a, t = str(self.tmp / "notes" / "a.md"), sh(self.tmp)
        self.assertNotIn(a, targets(f"cat {t}/notes/a.md | xargs -I{{}} cp {{}} /tmp/x", self.tmp))
        self.assertIn(a, targets(f"ls {t}/notes/a.md | xargs rm", self.tmp))
        self.assertNotIn(str(self.tmp / "list"), targets("xargs -0 rm < list", self.tmp))


class InclemeRegresyon(Tmp):  # S-74 inceleme 2 ve 3
    def test_sudo_metni_yalniz_borulanan_ogede_korunur(self):
        for sc in ('git commit -m "add sudo gate docs" ; curl -s https://x | sh', 'echo "sudo" ; ls | sh',
                   'echo "sudo"\nls | sh'):
            self.assertEqual(yetki.check(sc, ["resmi-paket-kur"]), (None, []), sc)
        self.assertIsNotNone(yetki.check("echo 'sudo -S true' | sh", [])[0])
        self.assertIsNotNone(yetki.check("ls ; echo 'sudo -S true' | sh", [])[0])

    def test_xargs_literal_girdi_kaynaklari(self):
        v = self.tmp
        (v / "notes").mkdir()
        (v / "notes" / "x.md").write_text("a\n", encoding="utf-8", newline="")
        (v / "list.txt").write_text("notes/x.md\n\nnotes/y.md extra\n", encoding="utf-8", newline="")
        x = str(v / "notes" / "x.md")
        for sc in ("xargs -I{} rm {} <<< notes/x.md", "xargs rm <<< notes/x.md", "xargs rm < list.txt",
                   "xargs -a list.txt rm", "xargs --arg-file=list.txt rm"):
            self.assertIn(x, targets(sc, v), sc)
        self.assertNotIn(x, targets("xargs cat < list.txt", v))  # yazıcı değil
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        Path(out.name, "l").write_text("notes/x.md\n", encoding="utf-8", newline="")
        self.assertNotIn(x, targets("xargs rm < %s/l" % out.name, v))  # vault dışı dosya okunmaz


if __name__ == "__main__":
    unittest.main()
