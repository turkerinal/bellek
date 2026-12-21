"""Oturum açılışında başlatılıp hâlâ hazırlanan vektör sunucusunu gerçek erişim sorunundan ayır."""

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import recall, vektor
from tests.helpers import NOW, VaultCase, draft

LINUX = sys.platform.startswith("linux")


class StartingStatusTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.nid = self.w(draft("Kutup araştırmasında buzul kalınlığı ölçüldü."))[0].id
        self.run_dir = Path(tempfile.mkdtemp(prefix="bellek-run-"))
        os.chmod(self.run_dir, 0o700)
        self.start_patch(mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "1", "XDG_RUNTIME_DIR": str(self.run_dir)}))
        self.start_patch(mock.patch.object(vektor, "load_config", return_value={"python": "/x/python"}))
        self.connect = self.start_patch(mock.patch.object(vektor, "connect", return_value=None))
        self.popen = self.start_patch(mock.patch("subprocess.Popen"))
        self.lock = vektor._spawn_lock(self.root)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.run_dir, ignore_errors=True)
        super().tearDown()

    def start_patch(self, patch):
        self.addCleanup(patch.stop)
        return patch.start()

    def search(self, **kw):
        return recall.search(self.root, "buzul kalınlığı", scope="global", now=NOW, log=False, **kw)

    def record(self, content, age=0.0):
        self.lock.write_text(content, encoding="utf-8", newline="")
        t = time.time() - age
        os.utime(self.lock, (t, t))

    def test_spawn_records_server_pid(self):
        self.popen.return_value = mock.Mock(pid=4242)
        self.assertTrue(vektor.spawn(self.root, {"python": "/x/python"}))
        self.assertEqual(self.lock.read_text(encoding="utf-8").split(), [str(os.getpid()), "4242"])

    def test_this_call_starts_server(self):
        self.popen.return_value = mock.Mock(pid=4242)
        res = self.search()
        self.assertEqual((res.vector_status, res.vector_fallback), ("starting", True))
        self.assertEqual([h.id for h in res.hits], [self.nid])
        self.assertEqual(self.popen.call_count, 1)

    def test_server_started_by_hook_still_preparing(self):
        self.record("111 4242")
        with mock.patch.object(vektor, "_sunucu_sureci", return_value=True) as alive:
            res = self.search()
        self.assertEqual((res.vector_status, res.vector_fallback), ("starting", True))
        alive.assert_called_once_with(4242, self.root)
        self.popen.assert_not_called()  # ikinci sunucu açılmaz

    def test_fresh_spawn_file_alone_is_not_evidence(self):
        for content in ("111", "", "111 abc", "111 0", f"111 {os.getpid()}"):
            self.record(content)
            with mock.patch.object(vektor, "_sunucu_sureci", return_value=True):
                self.assertEqual(self.search().vector_status, "unavailable", content)
        self.popen.assert_not_called()

    def test_out_of_range_pid_keeps_lexical_result(self):
        for content in ("123 99999999999999999", "123 4294967296", "123 -5", "123 ٣٤"):
            self.record(content)
            res = self.search()
            self.assertEqual((res.vector_status, res.vector_fallback), ("unavailable", True), content)
            self.assertEqual([h.id for h in res.hits], [self.nid])
        self.assertFalse(vektor._sunucu_sureci(99999999999999999, self.root))
        with mock.patch.object(vektor, "pid_alive", side_effect=OverflowError):
            self.assertFalse(vektor._sunucu_sureci(4242, self.root))
        with mock.patch.object(vektor, "_spawn_lock", side_effect=RuntimeError("x")):
            self.assertFalse(vektor.starting(self.root))

    def test_failed_start_dead_process(self):
        self.record("111 4242")
        with mock.patch.object(vektor, "pid_alive", return_value=False):
            res = self.search()
        self.assertEqual((res.vector_status, res.vector_fallback), ("unavailable", True))
        self.popen.assert_not_called()

    def test_stale_spawn_record_with_live_process(self):
        self.record("111 4242", age=vektor.STARTING_S + 5)
        with mock.patch.object(vektor, "_sunucu_sureci", return_value=True) as alive:
            res = self.search()
        # Kayıt eski: yeniden başlatma denenir; bu çağrı başlattığı için `starting`.
        self.assertEqual(res.vector_status, "starting")
        self.assertEqual(self.popen.call_count, 1)
        alive.assert_not_called()
        # Yeniden başlatma başarısız olur ve eski süreç takılı kalırsa erişim sorunu.
        self.popen.reset_mock()
        self.record("111 4242", age=vektor.STARTING_S + 5)
        self.popen.side_effect = OSError
        with mock.patch.object(vektor, "_sunucu_sureci", return_value=True):
            self.assertEqual(self.search().vector_status, "unavailable")

    def test_unresponsive_process_times_out_without_starting_check(self):
        self.record("111 4242")
        sock = mock.Mock()
        sock.recv.side_effect = TimeoutError
        self.connect.return_value = (sock, None)
        with mock.patch.object(vektor, "starting") as st:
            res = self.search()
        self.assertEqual((res.vector_status, res.vector_fallback), ("timeout", True))
        st.assert_not_called()
        self.popen.assert_not_called()

    def test_vector_off_never_checks_or_starts(self):
        self.record("111 4242")
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "0"}), \
                mock.patch.object(vektor, "starting") as st, mock.patch.object(vektor, "load_config", return_value=None):
            res = recall.search(self.root, "buzul kalınlığı", scope="global", now=NOW, log=False)
            forced = self.search(vector=True)
            off = self.search(vector=False)
        for r in (res, forced, off):
            self.assertEqual((r.vector_status, r.vector_fallback), ("disabled", False))
        st.assert_not_called()
        self.connect.assert_not_called()
        self.popen.assert_not_called()

    def test_valid_reply_ignores_spawn_record(self):
        self.record("111 4242")
        sock = mock.Mock()
        sock.recv.return_value = b'{"hits":[]}\n'
        self.connect.return_value = (sock, None)
        with mock.patch.object(vektor, "starting") as st:
            self.assertEqual(self.search().vector_status, "empty")
        st.assert_not_called()


class ServerProcessTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-iki-kasa-"))
        self.a, self.b = self.tmp / "a", self.tmp / "b"
        self.a.mkdir()
        self.b.mkdir()
        self.procs = []

    def tearDown(self):
        import shutil
        for p in self.procs:
            p.kill()
            p.wait()
            if p.stdout:
                p.stdout.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # Alt süreç hazır olunca bir satır yazar; komut satırı /proc'ta ancak exec sonrasında görünür. Sabit bekleme yok.
    _SLEEPER = "import sys, time; print('hazir', flush=True); time.sleep(30)"

    def spawn_ready(self, argv):
        p = subprocess.Popen(argv, stdout=subprocess.PIPE, text=True, encoding="utf-8")
        self.procs.append(p)
        self.assertEqual(p.stdout.readline().strip(), "hazir")
        return p

    def serve(self, vault=None, *extra):
        argv = [sys.executable, "-c", self._SLEEPER, "vektor", "serve", *extra]
        if vault is not None:
            argv += ["--vault", str(vault.resolve())]
        return self.spawn_ready(argv)

    @unittest.skipUnless(LINUX, "komut satırı denetimi /proc ister")
    def test_only_this_vaults_live_serve_process_counts(self):
        mine = self.serve(self.a)
        other_vault = self.serve(self.b)
        no_vault = self.serve()
        plain = self.spawn_ready([sys.executable, "-c", self._SLEEPER])
        self.assertTrue(vektor._sunucu_sureci(mine.pid, self.a))
        self.assertFalse(vektor._sunucu_sureci(other_vault.pid, self.a))  # başka kasanın sunucusu
        self.assertTrue(vektor._sunucu_sureci(other_vault.pid, self.b))
        self.assertFalse(vektor._sunucu_sureci(no_vault.pid, self.a))
        self.assertFalse(vektor._sunucu_sureci(plain.pid, self.a))  # yeniden kullanılmış kimlik: başka bir süreç
        mine.kill()
        mine.wait()
        self.assertFalse(vektor._sunucu_sureci(mine.pid, self.a))

    @unittest.skipUnless(LINUX, "komut satırı denetimi /proc ister")
    def test_empty_command_line_is_not_evidence(self):
        p = self.serve(self.a)
        real = Path.read_bytes
        with mock.patch.object(Path, "read_bytes", lambda self_: b"" if self_.name == "cmdline" else real(self_)):
            self.assertFalse(vektor._sunucu_sureci(p.pid, self.a))
        self.assertTrue(vektor._sunucu_sureci(p.pid, self.a))

    @unittest.skipUnless(LINUX, "komut satırı denetimi /proc ister")
    def test_second_vault_with_first_vaults_pid_is_not_starting(self):
        first = self.serve(self.a)
        run = self.tmp / "run"
        run.mkdir(mode=0o700)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(run)}):
            lock = vektor._spawn_lock(self.b)
            lock.write_text(f"1 {first.pid}", encoding="utf-8", newline="")
            self.assertFalse(vektor.starting(self.b))
            lock_a = vektor._spawn_lock(self.a)
            lock_a.write_text(f"1 {first.pid}", encoding="utf-8", newline="")
            self.assertTrue(vektor.starting(self.a))

if __name__ == "__main__":
    unittest.main()
