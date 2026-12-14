"""S-48 bellek yetki: dar sudo yetkisi. Şifre saklanmaz; sınır sudoers, kapı erken RET + iz."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, yetki
from bellek.hosts import hook

from .helpers import NOW, VaultCase, assert_mode

ALL = list(yetki.CATALOG)


class Cfg(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-yetki-"))
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)


class Sudoers(unittest.TestCase):
    def test_exact_commands_no_wildcards(self):
        txt = yetki.sudoers_text(ALL, "kullanici")
        self.assertIn("kullanici ALL=(root) NOPASSWD: BELLEK_YETKI", txt)
        self.assertIn("/usr/bin/paccache -rk1,", txt)
        self.assertIn(f'{yetki.WRAP_DIR}/yetim-paketler ""', txt, "argümansız betik argüman almamalı")
        body = "\n".join(l for l in txt.splitlines() if not l.startswith("#"))
        self.assertNotIn("*", body)
        self.assertNotIn("ALL ALL", body)

    def test_rejects_bad_user_and_names(self):
        for bad in ("root", "ALL", "a b", "x,y", "x\nALL ALL=(ALL) ALL", ""):
            with self.assertRaises(yetki.YetkiError, msg=bad):
                yetki.sudoers_text(ALL, bad)
        with self.assertRaises(yetki.YetkiError):
            yetki.sudoers_text(["olmayan"], "kullanici")
        with self.assertRaises(yetki.YetkiError):
            yetki.sudoers_text([], "kullanici")

    def test_unsafe_catalog_argument_rejected(self):
        for argv in (["/usr/bin/pacman", "-S", "*"], ["/usr/bin/x", "a,b"], ["/usr/bin/x", "a=b"], ["rel", "-x"],
                     ["/usr/bin/x", "a b"], ["/usr/bin/x", "a\\b"], ["/usr/bin/x", "a:b"]):
            with mock.patch.dict(yetki.CATALOG, {"kotu": {"argv": argv, "aciklama": "-"}}):
                with self.assertRaises(yetki.YetkiError, msg=argv):
                    yetki.sudoers_text(["kotu"], "kullanici")

    def test_catalog_has_no_root_code_paths(self):
        # Paket kurma (-S/-U kancalar), systemctl (birim dosyası), kabuk ve editörler root kodu çalıştırır.
        for n, e in yetki.CATALOG.items():
            argv = e["argv"]
            self.assertNotIn(Path(argv[0]).name, {"sh", "bash", "systemctl", "vi", "vim", "nano", "tee", "cp", "env"}, n)
            if Path(argv[0]).name == "pacman":
                self.assertFalse({"-S", "-U", "-Syu", "--config", "--hookdir"} & set(argv), n)

    def test_visudo_accepts_generated_file(self):
        visudo = shutil.which("visudo") or ("/usr/bin/visudo" if Path("/usr/bin/visudo").exists() else None)
        if not visudo:
            self.skipTest("visudo yok")
        with tempfile.NamedTemporaryFile("w", suffix=".sudoers", delete=False) as f:
            f.write(yetki.sudoers_text(ALL, "kullanici"))
        try:
            r = subprocess.run([visudo, "-cf", f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            os.unlink(f.name)

    @unittest.skipUnless(__import__("sys").platform == "linux", "yetki yalnız Linux (bash -n, sudoers)")
    def test_install_script_is_valid_and_checks_first(self):
        s = yetki.install_script(ALL, "kullanici")
        r = subprocess.run(["sh", "-n"], input=s, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertLess(s.index("visudo -cf"), s.index(yetki.SUDOERS_PATH + "\n"), "önce denetim, sonra yerleştirme")
        self.assertIn("-m 0440", s)
        self.assertIn("<<'BELLEK_YETKI_EOF'", s, "heredoc tırnaklı: genişletme yok")
        self.assertIn('[ "$(id -u)" = 0 ]', s)

    def test_no_password_anywhere(self):
        s = yetki.install_script(ALL, "kullanici")
        for w in ("--stdin", "ASKPASS", "passwd", "PASSWORD"):
            self.assertNotIn(w, s)
        self.assertNotRegex(s, r"sudo\s+-\w*[SA]", "sudo'ya şifre besleme yok (pacman -S sarmalayıcıda, sudo'da değil)")


class Check(unittest.TestCase):
    ON = ["paket-onbellek", "yetim-paketler"]

    def deny(self, s, allowed=None):
        return yetki.check(s, self.ON if allowed is None else allowed)[0] is not None

    def test_password_feeding_always_denied(self):
        for s in ("echo pw | sudo -S pacman -Syu", "sudo -nS ls", "sudo --stdin ls", "SUDO_ASKPASS=/x sudo -A ls",
                  "sudo --askpass ls", "export SUDO_ASKPASS=/tmp/p", 'sh -lc "echo p | sudo -S x"',
                  "sudo -u root -S id"):
            self.assertTrue(self.deny(s, []), s)
            self.assertTrue(self.deny(s), s)

    def test_disabled_does_not_restrict_plain_sudo(self):
        for s in ("sudo pacman -Syu", "sudo rm -rf /tmp/x", "ls -la", "pseudo -S x"):
            self.assertFalse(self.deny(s, []), s)

    def test_enabled_allows_exact_actions_only(self):
        ok = ("sudo -n /usr/bin/paccache -rk1", "sudo paccache -rk1", f"sudo {yetki.WRAP_DIR}/yetim-paketler",
              "sudo -l", "sudo -n -l /usr/bin/paccache -rk1", "sudo -k", "./bellek yetki calistir paket-onbellek",
              'git commit -m "sudo -S desteği yasak"', 'echo "sudo kullanma"', "sudo paccache -rk1  # sudo notu",
              "ls && sudo paccache -rk1")
        for s in ok:
            self.assertFalse(self.deny(s), s)
        bad = ("sudo pacman -Syu", "sudo paccache -rk0", "sudo paccache -rk1 -v", "sudo -u root /usr/bin/paccache -rk1",
               "sudo -E /usr/bin/paccache -rk1", 'bash -c "sudo rm -rf /"', "eval 'sudo rm x'",
               'echo "$(sudo cat /etc/shadow)"', "ls; sudo /usr/bin/paccache -rk1 && sudo rm x",
               "/tmp/paccache -rk1 | sudo tee /etc/x", f"sudo {yetki.WRAP_DIR}/yetim-paketler extra",
               "sudo ./paccache -rk1", "sudo -s", "sudo -i")
        for s in bad:
            self.assertTrue(self.deny(s), s)

    def test_sudo_as_plain_argument_is_not_a_call(self):
        # Canlı yanlış pozitif (2026-11-14): `./bellek write … --tag sudo` reddedildi.
        real = ('cd /v; ./bellek write --kind decision --text "yetki \'bellek yetki\' ile; yoksa ! sudo önerilir." '
                '--quote "sana sudo yetkisi veriyorum" --authored-by user --tag sudo --tag root')
        for s in (real, "grep -rn sudo bellek/", "which sudo", "pacman -Qi sudo", "man sudo", "echo sudo",
                  "git log --grep sudo", "rg 'sudo -S' tests/"):
            self.assertFalse(self.deny(s), s)

    def test_hidden_calls_are_found(self):
        for s in ("echo `sudo rm x`", "timeout -s KILL 5 sudo rm x", "find . -exec sudo rm {} \\;",
                  "ls | xargs sudo rm", "bash <<EOF\nsudo rm x\nEOF", "env A=1 sudo rm x", "nohup sudo rm x &",
                  "x=$(echo $(sudo id))", "doas sudo rm x"):
            self.assertTrue(self.deny(s), s)
        for s in ("echo `sudo -S x`", "ls | xargs sudo -S rm", "timeout 5 sudo -A x", "sudo -u root -nS x",
                  "sudo --askpass=x y"):
            self.assertTrue(self.deny(s, []), s)

    def test_matched_names_reported(self):
        self.assertEqual(yetki.check("sudo paccache -rk1", self.ON), (None, ["paket-onbellek"]))

    def test_obfuscated_assignment_alias_cmdsubst_denied_and_harmless_allowed(self):
        w = "su" + "do"
        for s in (
            f"S={w}; $S /usr/bin/paccache -rk1",
            f'S="{w}"; $S /usr/bin/paccache -rk1',
            f"export S={w}; ${{S}} /usr/bin/paccache -rk1",
            f"alias s={w}\ns /usr/bin/paccache -rk1",
            f"alias s='{w} -n'; s /usr/bin/paccache -rk1",
            f"$(echo {w}) /usr/bin/paccache -rk1",
            f"`echo {w}` /usr/bin/paccache -rk1",
            f"S={w}; $S pacman -Syu",
        ):
            reason, _ = yetki.check(s, self.ON, direct_ok=False)
            self.assertIsNotNone(reason, f"expected deny: {s}")
        # Harmless commands mentioning the word must stay allowed (return None)
        for ok in (
            f"grep {w} file",
            f'git commit -m "fix {w} gate"',
            f"echo {w}",
        ):
            reason, _ = yetki.check(ok, self.ON, direct_ok=False)
            self.assertIsNone(reason, f"expected allow: {ok}")



class Plan(Cfg):
    def test_kur_writes_config_and_private_script(self):
        with mock.patch.object(yetki.sys, "platform", "linux"), mock.patch.object(yetki, "available", return_value=True):
            r = yetki.plan_install(["paket-onbellek"], "kullanici", self.tmp / "kur.sh")
        self.assertEqual(yetki.enabled(), ["paket-onbellek"])
        p = Path(r["betik"])
        assert_mode(self, p, 0o600)
        import hashlib
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), r["sha256"])
        cfg = json.loads(yetki.config_file().read_text(encoding="utf-8"))
        self.assertNotIn("sifre", json.dumps(cfg))

    def test_kur_refuses_missing_command(self):
        with mock.patch.object(yetki.sys, "platform", "linux"), mock.patch.object(yetki, "available", return_value=False):
            with self.assertRaises(yetki.YetkiError):
                yetki.plan_install(["paket-onbellek"], "kullanici", self.tmp / "kur.sh")
        self.assertEqual(yetki.enabled(), [])

    def test_non_linux_refused(self):
        with mock.patch.object(yetki.sys, "platform", "darwin"):
            with self.assertRaises(yetki.YetkiError):
                yetki.plan_install(None, "kullanici", self.tmp / "kur.sh")

    def test_kaldir_clears_config(self):
        yetki._save_enabled(["paket-onbellek"])
        r = yetki.plan_uninstall(self.tmp / "kaldir.sh")
        self.assertEqual(yetki.enabled(), [])
        self.assertIn(f"rm -f {yetki.SUDOERS_PATH}", Path(r["betik"]).read_text(encoding="utf-8"))

    def test_unknown_names_in_config_ignored(self):
        yetki._save_enabled(["paket-onbellek", "rm-rf-kok"])
        self.assertEqual(yetki.enabled(), ["paket-onbellek"])


NEDEN = "pacman önbelleği 25 GB ölçüldü; eski sürümler silinince ~15 GB boşalır"


class Run(VaultCase):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")})
        self.env.start()
        self.onay = mock.patch.object(yetki, "onay_required", return_value=True)
        self.onay.start()

    def tearDown(self):
        self.onay.stop()
        self.env.stop()
        super().tearDown()

    def ok(self, *_, **__):
        return True

    def test_disabled_action_never_runs(self):
        with mock.patch.object(yetki.subprocess, "run") as run:
            with self.assertRaises(yetki.YetkiError):
                yetki.run("paket-onbellek", self.root, NOW, NEDEN, ask=self.ok)
            with self.assertRaises(yetki.YetkiError):
                yetki.run("olmayan", self.root, NOW, NEDEN, ask=self.ok)
        run.assert_not_called()

    def test_runs_non_interactive_and_logs(self):
        yetki._save_enabled(["paket-onbellek"])
        with mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            self.assertEqual(yetki.run("paket-onbellek", self.root, NOW, NEDEN, ask=self.ok), 0)
        argv = run.call_args.args[0]
        self.assertEqual(argv, ["sudo", "-n", "/usr/bin/paccache", "-rk1"])
        self.assertEqual(run.call_args.kwargs.get("stdin"), subprocess.DEVNULL, "şifre istemi asla beklenmez")
        rows = [r for r in audit.iter_log(self.root) if r.get("op") == "yetki"]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["id"], rows[0]["rc"], rows[0]["via"], rows[0]["onay"]),
                         ("yetki:paket-onbellek", 0, "calistir", "onaylandi"))
        self.assertEqual(rows[0]["neden"], NEDEN)

    def test_missing_sudoers_explained(self):
        yetki._save_enabled(["paket-onbellek"])
        with mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)), \
                mock.patch.object(yetki, "sudo_allows", return_value=False):
            with self.assertRaisesRegex(yetki.YetkiError, "sudoers"):
                yetki.run("paket-onbellek", self.root, NOW, NEDEN, ask=self.ok)


class Onay(Run):
    def test_reason_required_and_concrete(self):
        yetki._save_enabled(["paket-onbellek"])
        asked = mock.Mock(return_value=True)
        with mock.patch.object(yetki.subprocess, "run") as run:
            for bad in (None, "", "gerekli", "temizlik lazım", "x " * 3):
                with self.assertRaisesRegex(yetki.YetkiError, "gerekçe", msg=bad):
                    yetki.run("paket-onbellek", self.root, NOW, bad, ask=asked)
        run.assert_not_called()
        asked.assert_not_called()

    def test_rejection_stops_and_is_logged(self):
        yetki._save_enabled(["paket-onbellek"])
        with mock.patch.object(yetki.subprocess, "run") as run:
            with self.assertRaisesRegex(yetki.YetkiError, "onaylamadı"):
                yetki.run("paket-onbellek", self.root, NOW, NEDEN, ask=lambda *_, **__: False)
        run.assert_not_called()
        rows = [r for r in audit.iter_log(self.root) if r.get("op") == "yetki"]
        self.assertEqual((rows[-1]["onay"], rows[-1]["rc"]), ("reddedildi", None))

    def test_no_prompt_when_policy_says_off(self):
        yetki._save_enabled(["paket-onbellek"])
        self.onay.stop()
        with mock.patch.object(yetki, "onay_required", return_value=False), \
                mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            asked = mock.Mock()
            self.assertEqual(yetki.run("paket-onbellek", self.root, NOW, NEDEN, ask=asked), 0)
            asked.assert_not_called()
        self.onay.start()

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root altında kullanıcı dosyası da root'a aittir")
    def test_policy_file_trust(self):
        f = self.tmp / "pol.json"
        f.write_text(json.dumps({"onay": "yok"}), encoding="utf-8", newline="")
        os.chmod(f, 0o644)
        # Kullanıcıya ait dosya (testi root çalıştırmıyor): güvenilmez → onay gerekir.
        self.onay.stop()
        try:
            self.assertTrue(yetki.onay_required(str(f)))
            self.assertTrue(yetki.onay_required(str(self.tmp / "yok.json")))
            with mock.patch.object(yetki.os, "stat", return_value=mock.Mock(st_uid=0, st_mode=0o100644)):
                self.assertFalse(yetki.onay_required(str(f)))
                f.write_text(json.dumps({"onay": "her-seferinde"}), encoding="utf-8", newline="")
                self.assertTrue(yetki.onay_required(str(f)))
                f.write_text("{bozuk", encoding="utf-8", newline="")
                self.assertTrue(yetki.onay_required(str(f)))
            with mock.patch.object(yetki.os, "stat", return_value=mock.Mock(st_uid=0, st_mode=0o100666)):
                f.write_text(json.dumps({"onay": "yok"}), encoding="utf-8", newline="")
                self.assertTrue(yetki.onay_required(str(f)), "herkesin yazabildiği dosyaya güvenilmez")
        finally:
            self.onay.start()

    def test_dialog_uses_absolute_tool_and_shows_reason(self):
        calls = []

        def fake(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(poll=lambda: 0, stdout=None)
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}), \
                mock.patch.object(yetki.os, "access", return_value=True), \
                mock.patch.object(yetki.subprocess, "Popen", side_effect=fake):
            self.assertTrue(yetki.ask_user("paket-onbellek", "önbellek <script> 25 GB & büyüyor"))
        cmd = calls[0]
        self.assertTrue(cmd[0].startswith("/usr/bin/"), "PATH'teki sahte araç değil")
        body = " ".join(cmd)
        self.assertIn("/usr/bin/paccache -rk1", body)
        self.assertIn("Geri alınabilir mi", body)
        self.assertNotIn("<script>", body, "zengin metin olarak yorumlanmasın")

    def test_dialog_no_or_timeout_is_rejection(self):
        with mock.patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1"}), \
                mock.patch.object(yetki.os, "access", return_value=True):
            with mock.patch.object(yetki.subprocess, "Popen", return_value=mock.Mock(poll=lambda: 1, stdout=None)):
                self.assertFalse(yetki.ask_user("paket-onbellek", NEDEN))
            acik = mock.Mock(poll=lambda: None, stdout=None)
            with mock.patch.object(yetki.subprocess, "Popen", return_value=acik):
                self.assertFalse(yetki.ask_user("paket-onbellek", NEDEN, timeout=-5))
            acik.terminate.assert_called_once()  # süresi dolan pencere ekranda kalmaz

    def test_no_channel_refuses(self):
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "DISPLAY")}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(yetki, "_human_tty", return_value=False):
            with self.assertRaisesRegex(yetki.YetkiError, "onay alınamadı"):
                yetki.ask_user("paket-onbellek", NEDEN)

    def test_install_script_writes_root_policy(self):
        s = yetki.install_script(["paket-onbellek"], "kullanici")
        self.assertIn(yetki.POLICY_PATH, s)
        self.assertIn('"onay": "her-seferinde"', s)
        self.assertIn(f"chown root:root {yetki.POLICY_PATH}.tmp", s)
        self.assertIn('"onay": "yok"', yetki.install_script(["paket-onbellek"], "kullanici", onay=False))
        self.assertIn(yetki.POLICY_PATH, yetki.uninstall_script())


class HookGate(Run):
    def pre(self, cmd):
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                                                "tool_input": {"command": cmd}, "cwd": str(self.root)}, None, NOW)
        return json.loads(out) if out.strip() else {}

    def decision(self, cmd):
        return (self.pre(cmd).get("hookSpecificOutput") or {}).get("permissionDecision")

    def test_password_feed_denied_without_config(self):
        d = self.pre("echo gizli | sudo -S pacman -Syu")
        self.assertEqual(d["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("bellek yetki", d["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertNotEqual(self.decision("sudo pacman -Syu"), "deny", "yetki kapalıyken düz sudo kısıtlanmaz")

    def test_direct_sudo_denied_while_approval_on(self):
        yetki._save_enabled(["paket-onbellek"])
        d = self.pre("sudo -n paccache -rk1")
        self.assertEqual(d["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertIn("calistir", d["hookSpecificOutput"]["permissionDecisionReason"])
        self.assertNotEqual(self.decision(f'./bellek yetki calistir paket-onbellek --neden "{NEDEN}"'), "deny")
        self.assertNotEqual(self.decision("sudo -l"), "deny")

    def test_enabled_allowlist_and_audit_when_approval_off(self):
        yetki._save_enabled(["paket-onbellek"])
        self.onay.stop()
        with mock.patch.object(yetki, "onay_required", return_value=False):
            self.assertEqual(self.decision("sudo pacman -Syu"), "deny")
            self.assertNotEqual(self.decision("sudo -n paccache -rk1"), "deny")
        self.onay.start()
        ops = [(r["op"], r["id"]) for r in audit.iter_log(self.root)]
        self.assertIn(("gate", "gate:sudo"), ops)
        self.assertIn(("yetki", "yetki:paket-onbellek"), ops)

    def test_vault_write_message_wins(self):
        yetki._save_enabled(["paket-onbellek"])
        d = self.pre("sudo rm notes/x.md")
        self.assertIn("protected", d["hookSpecificOutput"]["permissionDecisionReason"])

    def test_gate_failure_is_fail_open(self):
        with mock.patch.object(yetki, "check", side_effect=RuntimeError("x")):
            self.assertNotEqual(self.decision("sudo pacman -Syu"), "deny")
