"""S-74 denetim D: kanca/kurulum/kenar düzeltmelerinin regresyon testleri."""
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import tomllib
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bellek import openchamber, vault as V
from bellek.edge import advisor, openchamber_api, serve
from bellek.hosts import devir, hook, install
from .helpers import assert_mode


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        p = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        p.start()
        self.addCleanup(p.stop)
        self.root = self.home / "v"
        V.init_vault(self.root)


class GateBuyukYuk(Base):
    def run_main(self, ev, argv_extra=()):
        old_in, old_out = sys.stdin, sys.stdout
        sys.stdin, sys.stdout = io.StringIO(ev if isinstance(ev, str) else json.dumps(ev)), io.StringIO()
        try:
            with mock.patch("sys.stderr", io.StringIO()):
                hook.main(["--host", "claude", "--vault", str(self.root), *argv_extra])
            return sys.stdout.getvalue()
        finally:
            sys.stdin, sys.stdout = old_in, old_out

    def ev(self, n):
        return {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(self.root), "tool_name": "Write",
                "tool_input": {"file_path": str(self.root / "notes" / "x.md"), "content": "a" * n}}

    def test_kucuk_ve_1_2mb_yazma_reddedilir(self):
        self.assertIn('"deny"', self.run_main(self.ev(100)))
        self.assertIn('"deny"', self.run_main(self.ev(1_200_000)))

    def test_cozulemeyen_yuk_pretooluse_ise_ret(self):
        raw = json.dumps(self.ev(50))[:-20]  # kesik JSON
        self.assertIn('"deny"', self.run_main(raw))
        self.assertIn('"deny"', self.run_main("[1,2]", ["--event", "PreToolUse"]))

    def test_cozulemeyen_yuk_okuma_araci_gecer(self):
        raw = '{"hook_event_name":"PreToolUse","tool_name":"Read","tool_input":{"file_pa'
        self.assertNotIn("deny", self.run_main(raw))

    def test_diger_olay_bozuk_yukte_acik_kalir(self):
        self.assertEqual(self.run_main('{"hook_event_name":"Stop"'), "{}")


class SudoKapisi(Base):
    def test_izinli_yonlendirme_sudo_denetimini_atlatmaz(self):
        p = {"hook_event_name": "PreToolUse", "session_id": "s", "cwd": str(self.home), "tool_name": "Bash",
             "tool_input": {"command": "echo pw | sudo -S true 2>/tmp/err.log"}}
        out = hook.handle("claude", self.root, p, None, "2026-11-17T10:00:00Z")
        self.assertIn('"deny"', out)


class McpAdlari(unittest.TestCase):
    def test_opencode_sunucu_arac_adi_kapiya_girer(self):
        ti = {"path": "/v/notes/x.md", "content": "x"}
        self.assertTrue(hook.is_write_tool("filesystem_write_file", ti))
        self.assertFalse(hook.is_write_tool("filesystem_read_file", ti))
        self.assertFalse(hook.is_write_tool("todowrite", {"todos": []}))


class Kurulum(Base):
    def test_uninstall_deny_kurallarini_ve_kullanici_allow_u_korur(self):
        s = self.root / ".claude" / "settings.json"
        s.parent.mkdir(parents=True, exist_ok=True)
        s.write_text(json.dumps({"permissions": {"deny": ["Bash(rm -rf *)"], "allow": ["mcp__bellek_x"]}}), encoding="utf-8", newline="")
        install.install("claude", self.root, portable=True)
        perms = json.loads(s.read_text(encoding="utf-8"))["permissions"]
        self.assertIn("mcp__bellek_x", perms["allow"])
        install.install("claude", self.root, portable=True, uninstall=True)
        perms = json.loads(s.read_text(encoding="utf-8"))["permissions"]
        self.assertEqual(perms["deny"], ["Bash(rm -rf *)"])
        self.assertEqual(perms["allow"], ["mcp__bellek_x"])

    def test_uninstall_olmayan_dosyayi_yaratmaz(self):
        v = self.home / "bos"
        v.mkdir()
        install.install("claude", v, portable=True, uninstall=True)
        install.install("agy", v, portable=True, uninstall=True)
        self.assertFalse((v / ".claude").exists())
        self.assertFalse((v / ".agents").exists())

    def test_codex_features_tablosu_cogalmaz(self):
        c = self.root / ".codex"
        c.mkdir()
        (c / "config.toml").write_text("[features]\nfoo = true\n\n[other]\nx = 1\n", encoding="utf-8", newline="")
        install.install("codex", self.root, portable=True)
        t = tomllib.loads((c / "config.toml").read_text(encoding="utf-8"))
        self.assertTrue(t["features"]["hooks"] and t["features"]["foo"] and t["other"]["x"] == 1)
        before = (c / "config.toml").read_text(encoding="utf-8")
        install.install("codex", self.root, portable=True)
        self.assertEqual((c / "config.toml").read_text(encoding="utf-8"), before)
        (c / "config.toml").write_text("[features]\nhooks = false\n", encoding="utf-8", newline="")
        install.install("codex", self.root, portable=True)
        self.assertIs(tomllib.loads((c / "config.toml").read_text(encoding="utf-8"))["features"]["hooks"], True)

    def test_codex_features_satir_ici_ve_noktali(self):  # S-74 inceleme 4
        f = install._codex_features
        cases = {
            'features = { hooks = true }\nm = "x"\n': True,
            "features = { hooks = false, a = 1 }\n": True,
            "features = { a = 1 }\n[x]\ny = 1\n": True,
            "features = {}\n": True,
            "features.hooks = false # c\nm = 1\n": True,
            "features.hooks = true\n": True,
            "features.other = 1\n[t]\na = 1\n": True,
        }
        for txt in cases:
            out = f(txt)
            self.assertIs(tomllib.loads(out)["features"]["hooks"], True, txt)
        self.assertEqual(f('features = { hooks = true }\nm = "x"\n'), 'features = { hooks = true }\nm = "x"\n')
        self.assertEqual(f("features.hooks = true\n"), "features.hooks = true\n")
        self.assertEqual(tomllib.loads(f("features = { a = 1 }\n"))["features"]["a"], 1)

    def test_bozuk_json_acik_iletiyle_durur_dosya_degismez(self):
        s = self.root / ".claude" / "settings.json"
        s.parent.mkdir(parents=True, exist_ok=True)
        s.write_text('{ // yorum\n "a": 1 }', encoding="utf-8", newline="")
        with self.assertRaisesRegex(ValueError, "geçerli JSON değil"):
            install.install("claude", self.root, portable=True)
        self.assertEqual(s.read_text(encoding="utf-8"), '{ // yorum\n "a": 1 }')

    def test_opencode_eklentisi_secilen_yorumlayiciyi_kullanir(self):
        install.install("opencode", self.root, portable=True, python="/usr/bin/python3.12")
        self.assertIn('|| "/usr/bin/python3.12"', (self.root / ".opencode/plugins/bellek.js").read_text(encoding="utf-8"))

    def test_sembolik_bag_korunur(self):
        real = self.home / "dot.json"
        real.write_text("{}", encoding="utf-8", newline="")
        link = self.home / "link.json"
        link.symlink_to(real)
        install._write(link, '{"a": 1}')
        self.assertTrue(link.is_symlink())
        self.assertEqual(real.read_text(encoding="utf-8"), '{"a": 1}')

    def test_embed_kopya_hatasinda_motor_yerinde_kalir(self):
        install.embed(self.root)
        with mock.patch("shutil.copytree", side_effect=OSError("disk dolu")):
            with self.assertRaises(OSError):
                install.embed(self.root)
        self.assertTrue((self.root / ".bellek/motor/VERSION").is_file())
        self.assertFalse((self.root / ".bellek/motor.new").exists())

    def test_update_zaman_asimi_geri_alir(self):
        install.embed(self.root)
        with mock.patch.object(install, "rollback", return_value={}) as rb, \
                mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("x", 60)):
            r = install.update(self.root, install.REPO)
        self.assertEqual(r["status"], "rolled_back")
        rb.assert_called_once()


class Stop(Base):
    def test_stop_blocked_sonrasi_tur_sonu_commit_yapilir(self):
        install.setup(self.root, hosts=("claude",))
        subprocess.run(["git", "-C", str(self.root), "init", "-q"])
        sess = {"hook_event_name": "Stop", "session_id": "s1", "cwd": str(self.root)}
        with mock.patch.object(hook.vcs, "commit") as com, mock.patch.object(hook, "_otomatik_senkron"):
            hook.handle("claude", self.root, {**sess, "hook_event_name": "SessionStart"}, None, "2026-11-17T10:00:00Z")
            hook.handle("claude", self.root, {**sess, "hook_event_name": "PostToolUse", "tool_name": "Edit",
                                              "tool_input": {"file_path": "/x/a.py"}}, None, "2026-11-17T10:00:01Z")
            hook.handle("claude", self.root, sess, None, "2026-11-17T10:00:02Z")  # engeller
            com.reset_mock()
            hook.handle("claude", self.root, sess, None, "2026-11-17T10:00:03Z")
            com.assert_called()

    def test_sessionend_gorunum_hatasi_commit_i_engellemez(self):
        sess = {"session_id": "s2", "cwd": str(self.root)}
        with mock.patch.object(hook.views, "build", side_effect=RuntimeError("x")), \
                mock.patch.object(hook.vcs, "commit") as com, mock.patch.object(hook, "_otomatik_senkron"):
            hook.handle("claude", self.root, {**sess, "hook_event_name": "SessionEnd"}, None, "2026-11-17T10:00:00Z")
            com.assert_called()

    def test_gece_turu_hatasi_karti_dusurmez(self):
        with mock.patch("bellek.night.maybe_run", side_effect=RuntimeError("x")), \
                mock.patch("sys.stderr", io.StringIO()):
            out = hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s3",
                                                    "cwd": str(self.root)}, None, "2026-11-17T10:00:00Z")
        self.assertIn("additionalContext", out)


class Devir(unittest.TestCase):
    def test_kimlik_degiskenleri_gecer_oturum_isaretleri_atilir(self):
        env = {"CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_OAUTH_TOKEN": "t",
               "CLAUDE_CODE_USE_BEDROCK": "1", "OPENCODE": "1", "OPENCODE_SESSION_ID": "s",
               "OPENCODE_CONFIG": "/c", "OPENCODE_CONFIG_CONTENT": "{}", "PATH": "/usr/bin"}
        with mock.patch.dict(os.environ, env, clear=True):
            e = devir.child_env("claude", "opencode", "oku")
        for k in ("CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "OPENCODE_CONFIG"):
            self.assertIn(k, e)
        for k in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "OPENCODE", "OPENCODE_SESSION_ID"):
            self.assertNotIn(k, e)
        self.assertEqual(json.loads(e["OPENCODE_CONFIG_CONTENT"]), devir.OPENCODE_READ_CONFIG)

    def test_zaman_asiminda_grup_oldurulur(self):
        with self.assertRaises(subprocess.TimeoutExpired):
            devir._run_group([sys.executable, "-c", "import time;time.sleep(30)"], ".", dict(os.environ), 1)


class Kenar(Base):
    def test_origin_bozuksa_ret(self):
        self.assertFalse(serve.origin_ok("http://[::1"))
        self.assertTrue(serve.origin_ok("http://localhost:3000"))

    def test_kimliksiz_istek_sayaci_kisitlanir(self):
        serve._THROTTLE.clear()
        with mock.patch.object(serve.audit, "count") as c:
            for _ in range(5):
                serve._count_throttled(self.root, "serve_auth")
        self.assertEqual(c.call_count, 1)

    def test_advisor_null_icerik_cokmez(self):
        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                b = json.dumps({"choices": [{"message": {"content": None}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass
        s = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        with mock.patch.dict(os.environ, {"K": "x"}):
            r = advisor.advise("c", ["q"], {"base_url": f"http://127.0.0.1:{s.server_port}/v1", "model": "m", "api_key_env": "K"})
        self.assertEqual(r["status"], "unparsed")

    def test_advisor_xdg_bos_gorelli_yol_vermez(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}):
            self.assertTrue(advisor.config_path().is_absolute())

    def test_ayar_ucu_zaman_asimi_kapali_sayilmaz(self):
        import socket
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(5)
        self.addCleanup(srv.close)
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            self.assertNotEqual(openchamber_api.put_settings(srv.getsockname()[1], {"a": 1}), "kapali")
        with mock.patch("urllib.request.urlopen", side_effect=ConnectionRefusedError()):
            self.assertEqual(openchamber_api.put_settings(9, {"a": 1}), "kapali")

    def test_kucuk_pencerede_ise_yaramaz_oneri_verilmez(self):
        d = {"kurulu": True, "warming": "off", "warming_interval": None, "warming_minutes": 60, "compaction_auto": True,
             "compaction_buffer": None, "compaction_keep_tokens": None, "pencereler": [32768],
             "araclar": {k: v[0] for k, v in openchamber.ONERILEN.items()}, "port": None}
        self.assertEqual([b for b in openchamber.bulgular(d) if b["anahtar"] == "compaction.keep.tokens"], [])

    def test_uygula_dosya_izni_korunur_ve_yedek_budanir(self):
        cfg = self.home / "cfg"
        (cfg / "openchamber").mkdir(parents=True)
        p = cfg / "openchamber" / "settings.json"
        p.write_text(json.dumps({"agentMemoryToolEnabled": True}), encoding="utf-8", newline="")
        p.chmod(0o600)
        for i in range(5):
            (cfg / "openchamber" / f"settings.json.bellek-yedek-2020010{i}-000000").write_text("{}", encoding="utf-8", newline="")
        r = openchamber.uygula(cfg)
        self.assertEqual(r["yol"], "dosya")
        assert_mode(self, p, 0o600)
        self.assertLessEqual(len(list((cfg / "openchamber").glob("settings.json.bellek-yedek-*"))), 3)


if __name__ == "__main__":
    unittest.main()
