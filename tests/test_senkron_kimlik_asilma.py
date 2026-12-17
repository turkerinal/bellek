"""Senkron uzak çağrısında kimlik yardımcısı asılırsa: zaman aşımı, TÜM süreç grubunun öldürülmesi ve anlaşılır ileti.

Gerçek ~/.gitconfig'e, gh'ye, anahtarlığa ve vault'a DOKUNULMAZ: HOME/USERPROFILE/GIT_CONFIG_GLOBAL geçici dizine
yönlendirilir; "uzak" yerel bir HTTP sunucusudur (401 → git kimlik yardımcısını çağırır). Sahte yardımcı PID'ini
yazıp uyur: zaman aşımından sonra yaşamadığı PID ile doğrulanır.
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from bellek import senkron, vault, vcs

from .helpers import NOW

IDENT = ("-c", "user.name=test", "-c", "user.email=test@localhost")


class _Auth401(BaseHTTPRequestHandler):
    """Kök isteğe 401: git kimlik yardımcısından kullanıcı/parola ister."""

    def do_GET(self):  # noqa: N802 — http.server API
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="bellek-test"')
        self.end_headers()

    def log_message(self, *args):
        pass


def pid_alive(pid: int) -> bool:
    """PID yaşıyor mu (zombi sayılmaz)? Windows'ta os.kill(pid, 0) süreci SONLANDIRIR: OpenProcess kullanılır."""
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        try:
            code = ctypes.c_ulong()
            return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259  # STILL_ACTIVE
        finally:
            k.CloseHandle(h)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:  # zombi yaşıyor sayılmaz (henüz toplanmamış olabilir)
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return stat.rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class KimlikAsilma(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-kimlik-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.pidfile = self.tmp / "helper.pid"
        self.envfile = self.tmp / "helper.env.json"
        helper = self.tmp / "hanging_helper.py"
        self.termfile = self.tmp / "helper.sigterm"
        helper.write_text(
            "import json, os, signal, sys, time\n"
            "def _term(*_):\n"
            f"    open({str(self.termfile)!r}, 'w', encoding='utf-8').write('1')\n"
            "    sys.exit(0)\n"
            "if hasattr(signal, 'SIGTERM'):\n"
            "    signal.signal(signal.SIGTERM, _term)\n"
            f"open({str(self.pidfile)!r}, 'w', encoding='utf-8').write(str(os.getpid()))\n"
            "keys = ('GIT_TERMINAL_PROMPT', 'GCM_INTERACTIVE')\n"
            f"open({str(self.envfile)!r}, 'w', encoding='utf-8').write("
            "json.dumps({k: os.environ.get(k) for k in keys}))\n"
            "time.sleep(60)\n",
            encoding="utf-8", newline="\n")
        cfg = self.home / ".gitconfig"
        cfg.write_text(f'[credential]\n\thelper = !"{sys.executable}" "{helper}"\n',
                       encoding="utf-8", newline="\n")
        self.srv = HTTPServer(("127.0.0.1", 0), _Auth401)
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self._env = mock.patch.dict(os.environ, {
            "HOME": str(self.home), "USERPROFILE": str(self.home), "GIT_CONFIG_GLOBAL": str(cfg),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0"})
        self._env.start()
        self.addCleanup(self._env.stop)
        # S-151: kasa senkronu ayarı gerçek ev dizininden okur (GIT_CONFIG_GLOBAL/HOME yok sayılır).
        ev = mock.patch.object(vcs, "gercek_ev", return_value=str(self.home))
        ev.start()
        self.addCleanup(ev.stop)
        for key in ("GIT_ASKPASS", "SSH_ASKPASS", "GCM_INTERACTIVE", "XDG_CONFIG_HOME",
                    "http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
            os.environ.pop(key, None)  # patch.dict çıkışta geri koyar
        self.root = vault.init_vault(self.tmp / "v")
        vcs.init(self.root, NOW)
        subprocess.run(["git", *IDENT, "-C", str(self.root), "remote", "add", "origin",
                        f"http://127.0.0.1:{self.srv.server_address[1]}/repo.git"], check=True)
        self.addCleanup(self._kill_helper)

    def _kill_helper(self):
        try:
            pid = int(self.pidfile.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return
        if pid_alive(pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass

    def helper_pid(self) -> int:
        self.assertTrue(self.pidfile.exists(), "sahte kimlik yardımcısı hiç çağrılmadı")
        return int(self.pidfile.read_text(encoding="utf-8").strip())

    def assert_dead(self, pid: int, timeout: float = 5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not pid_alive(pid):
                return
            time.sleep(0.05)
        self.fail(f"süreç {pid} hâlâ yaşıyor: zaman aşımında süreç grubu öldürülmedi (öksüz kaldı)")

    def _gercek_sure(self):
        """Üretimdeki gibi: ağ bütçesi git sınırından (vcs.TIMEOUT) büyük, zaman aşımı sınırı == vcs.TIMEOUT.
        (Bütçe sınırı kısaltırsa bu erteleme sayılır; ayrı testte.)"""
        return mock.patch.multiple(vcs, TIMEOUT=2), mock.patch.object(senkron, "NETWORK_TIMEOUT", 10.0)

    def test_fetch_timeout_message_env_and_group_kill(self):
        a, b = self._gercek_sure()
        with a, b:
            t0 = time.monotonic()
            with self.assertRaises(senkron.SyncError) as ctx:
                senkron.run(self.root, NOW, kontrol=True)
            gecen = time.monotonic() - t0
        msg = str(ctx.exception)
        self.assertIn("fetch zaman aşımı (origin)", msg)
        self.assertIn("kimlik yardımcısı", msg)
        self.assertIn("anahtarlık", msg)
        self.assertLess(gecen, 15, f"zaman aşımı bütçesi aşıldı: {gecen:.1f} sn")
        self.assert_dead(self.helper_pid())
        env = json.loads(self.envfile.read_text(encoding="utf-8"))
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(env["GCM_INTERACTIVE"], "never")

    def test_timeout_is_recorded_and_counted(self):
        pre = vcs.guarded_paths(self.root)
        senkron.otomatik_yaz(self.root, True)
        vcs.commit(self.root, NOW, "test: otomatik senkron onayı",
                   trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))
        a, b = self._gercek_sure()
        with a, b:
            with self.assertRaises(senkron.SyncError) as ctx:
                senkron.run_auto(self.root, NOW)
        self.assertIn("fetch zaman aşımı (origin)", str(ctx.exception))
        st = senkron.load_state(self.root)
        self.assertEqual(st.get("art_arda_hata"), 1, "zaman aşımı hata olarak SAYILMALI")
        self.assertIn("fetch zaman aşımı", st["son"]["hata"])
        self.assertIn("fetch zaman aşımı", senkron.durum(self.root, NOW)["son"]["hata"])
        self.assert_dead(self.helper_pid())

    @unittest.skipIf(os.name == "nt", "POSIX sinyalleri")
    def test_timeout_sends_sigterm_before_sigkill(self):
        """git SIGKILL'de ref/index .lock artığı bırakıp sonraki senkronu kilitleyebilir: grup önce SIGTERM almalı."""
        a, b = self._gercek_sure()
        with a, b:
            with self.assertRaises(senkron.SyncError):
                senkron.run(self.root, NOW, kontrol=True)
        self.assertTrue(self.termfile.exists(), "zaman aşımında süreç grubu SIGTERM almadı (doğrudan SIGKILL)")
        self.assert_dead(self.helper_pid())

    def test_budget_cut_timeout_is_deferred_not_failure(self):
        """Kanca bütçesi git sınırını kısalttıysa zaman aşımı arıza değil erteleme (vcs._run ile aynı anlam)."""
        with vcs.budget(1.0):
            with self.assertRaises(vcs.Deferred):
                senkron._git_net(self.root, "fetch", "--no-tags", "origin", timeout=10)
        self.assert_dead(self.helper_pid())
