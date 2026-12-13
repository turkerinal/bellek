"""Bakım ve sağlamlık (bulgu 11-14): oturum saklama süresi ve izinler, host yedeklerinin budanması,
kanca zaman bütçesi ve artımlı günlük okuması, bayat git kilidi, süreli oturum kilidi."""

import json
import os
import subprocess
import sys
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from bellek import audit, bakim, constants as C, doctor, night, session, vault, vcs
from bellek.hosts import hook, install
from bellek.locking import LockTimeout, WaitLock

from .helpers import NOW, VaultCase, draft
from .test_vcs import VcsCase, git

POSIX = os.name != "nt"


def run_hook(root, payload, host="claude"):
    return hook.handle(host, root, payload, None, NOW)


def epoch(s: str) -> float:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()


def consts(**kw):
    new = {k: dict(v) for k, v in C.CONSTANTS.items()}
    for k, v in kw.items():
        new[k]["value"] = v
    return mock.patch.dict(C.CONSTANTS, new)


def counters(root, name):
    return [c for c in audit.read_counters(root) if c.get("name") == name]


# ---------------------------------------------------------------- 14: süreli bekleyen kilit

class WaitLockTimeout(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = Path(tempfile.mkdtemp(prefix="bellek-kilit-"))
        self.p = self.d / "x.lock"

    def tearDown(self):
        import shutil
        shutil.rmtree(self.d, ignore_errors=True)

    def test_busy_lock_times_out(self):
        with WaitLock(self.p):
            t = time.monotonic()
            with self.assertRaises(LockTimeout):
                WaitLock(self.p, timeout=0.05).__enter__()
            self.assertLess(time.monotonic() - t, 1.0)
            with self.assertRaises(LockTimeout):
                WaitLock(self.p, timeout=0).__enter__()  # tek deneme
        with WaitLock(self.p, timeout=0):  # bırakılınca hemen alınır
            pass

    def test_lock_timeout_is_oserror(self):
        self.assertTrue(issubclass(LockTimeout, OSError), "mevcut `except OSError` yolları bunu da yakalar")

    @unittest.skipUnless(POSIX, "dosya silme yarışı POSIX'e özgü (Windows açık dosyayı silmez)")
    def test_deleted_lock_file_is_not_shared(self):
        """Tutan süreç kilit dosyasını silip bırakırsa bekleyen, silinen düğümü değil yeni dosyayı kilitler."""
        got = {}
        a = WaitLock(self.p).__enter__()

        def waiter():
            with WaitLock(self.p, timeout=3) as b:
                st = os.fstat(b.fd)
                got["same"] = (st.st_dev, st.st_ino) == (os.stat(self.p).st_dev, os.stat(self.p).st_ino)

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.05)
        self.p.unlink()
        a.__exit__(None, None, None)
        t.join(5)
        self.assertTrue(got.get("same"), "bekleyen yoldaki (yeni) dosyanın kilidini tutmalı")

    @unittest.skipUnless(POSIX, "SIGKILL")
    def test_killed_holder_releases(self):
        code = ("import fcntl,os,sys,time;fd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT,0o600);"
                "fcntl.flock(fd,fcntl.LOCK_EX);print('ok',flush=True);time.sleep(30)")
        pr = subprocess.Popen([sys.executable, "-c", code, str(self.p)], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(pr.stdout.readline().strip(), "ok")
            with self.assertRaises(LockTimeout):
                WaitLock(self.p, timeout=0.05).__enter__()
            pr.kill()
            pr.wait(5)
            with WaitLock(self.p, timeout=2):
                pass  # çekirdek ölen sürecin flock'unu bırakır; bayat kilit dosyası diye bir şey yok
        finally:
            if pr.poll() is None:
                pr.kill()
            pr.stdout.close()


class SessionLockTimeout(VaultCase):
    """Asılı kalmış kanca oturum kilidini tutarken diğer olaylar host'u bekletmez ve veri bozmaz."""

    def hold(self, sid):
        return WaitLock(self.root / ".index" / "sessions" / f"{session.session_key(sid)}.lock")

    def test_prompt_runs_without_lock_and_does_not_save(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "ilk istem burada"})
        with consts(session_lock_timeout_seconds=0.05), self.hold("s1"):
            t = time.monotonic()
            out = run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                                       "prompt": "kilit tutulurken gelen istem"})
            self.assertLess(time.monotonic() - t, 2.0)
        self.assertIsInstance(json.loads(out), dict)
        st = session.load(self.root, session.session_key("s1"))
        self.assertEqual(st["prompts"], ["ilk istem burada"], "kilitsiz durum kaydedilmez (kayıp güncelleme yok)")
        self.assertNotIn(session.NOLOCK, st)
        self.assertTrue(counters(self.root, "lock_timeout"))

    def test_stop_without_lock_never_blocks(self):
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "s2", "tool_name": "Edit",
                             "tool_input": {"file_path": "/tmp/x.py"}})
        with consts(session_lock_timeout_seconds=0.05), self.hold("s2"):
            out = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "s2"}))
        self.assertNotIn("decision", out, "engellendiği kaydedilemeyen kapı her turda engellerdi")
        self.assertFalse(session.load(self.root, session.session_key("s2")).get("stop_blocked"))
        out = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "s2"}))
        self.assertEqual(out.get("decision"), "block", "kilit alınınca kapı olağan çalışır")

    def test_session_start_still_injects(self):
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        with consts(session_lock_timeout_seconds=0.05), self.hold("s3"):
            out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s3"}))
        self.assertIn("üstadım", out["hookSpecificOutput"]["additionalContext"])

    def test_pretooluse_never_takes_lock(self):
        with mock.patch.object(session, "locked", side_effect=AssertionError("kilit")):
            out = json.loads(run_hook(self.root, {"hook_event_name": "PreToolUse", "session_id": "s4", "cwd": str(self.root),
                                                  "tool_name": "Edit", "tool_input": {"file_path": "notes/2026/11/x.md"}}))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


# ---------------------------------------------------------------- 13: zaman bütçesi

class HookBudget(VcsCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "Core.md").write_text("# Core\n", encoding="utf-8", newline="")

    def test_commit_deferred_when_budget_short(self):
        head = git(self.root, "rev-parse", "HEAD")
        with consts(git_write_reserve_seconds=1.0), vcs.budget(0.5):
            res = vcs.commit(self.root, NOW, "x")
        self.assertEqual(res, {"committed": False, "reason": "deferred"})
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head)
        self.assertFalse((self.root / ".git" / "index.lock").exists())
        self.assertTrue(counters(self.root, "commit_deferred"))
        self.assertTrue(vcs.commit(self.root, NOW, "sonra")["committed"], "ertelenen değişiklik sonraki commit'e girer")

    def test_exhausted_budget_spawns_nothing(self):
        with vcs.budget(0), mock.patch.object(vcs.subprocess, "Popen", side_effect=AssertionError("süreç")):
            with self.assertRaises(vcs.Deferred):
                vcs._git(self.root, "status")

    def test_nested_budget_does_not_extend(self):
        with vcs.budget(0.2):
            with vcs.budget(100):
                self.assertLessEqual(vcs.remaining(), 0.2)
        self.assertIsNone(vcs.remaining())

    def test_stop_with_no_budget_defers_and_answers(self):
        head = git(self.root, "rev-parse", "HEAD")
        with consts(hook_budget_seconds=0.0):
            out = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "b1"}))
        self.assertNotIn("decision", out)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head, "commit ertelendi")
        run_hook(self.root, {"hook_event_name": "Stop", "session_id": "b1"})
        self.assertNotEqual(git(self.root, "rev-parse", "HEAD"), head, "sonraki tur commit eder")
        self.assertIn("pinned/Core.md", git(self.root, "ls-files"))

    @unittest.skipUnless(POSIX, "SIGTERM")
    def test_timeout_terminates_child(self):
        cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
        t = time.monotonic()
        with vcs.budget(0.2), self.assertRaises(vcs.Deferred):
            vcs._run(cmd)  # bütçenin kestiği çağrı arıza değil erteleme sayılır
        self.assertLess(time.monotonic() - t, 5)
        with mock.patch.object(vcs, "TIMEOUT", 0.2), self.assertRaises(subprocess.TimeoutExpired):
            vcs._run(cmd)  # bütçe yokken olağan zaman aşımı

    def test_read_only_git_takes_no_optional_lock(self):
        self.assertEqual(vcs._env()["GIT_OPTIONAL_LOCKS"], "0")

    def test_installed_timeouts_cover_budget(self):
        block = install._hooks_block("claude", self.root, portable=True)
        stop = block["Stop"][0]["hooks"][0]["timeout"]
        end = block["SessionEnd"][0]["hooks"][0]["timeout"]
        self.assertLess(C.get("hook_budget_seconds"), stop)
        self.assertLess(C.get("hook_end_budget_seconds"), end)
        self.assertLess(C.get("session_lock_timeout_seconds"), C.get("hook_end_budget_seconds"))


class IncrementalWrites(VaultCase):
    """`_session_writes` artımlı imleçle eski tam taramayla aynı sayıyı verir."""

    def old(self, key, since, strict):
        n = 0
        for row in audit.iter_log(self.root):
            if row.get("op") != "write":
                continue
            if row.get("session") == key:
                n += 1
            elif not strict and not row.get("session") and since and row.get("ts", "") >= since \
                    and row.get("authored_by") != "hook":
                n += 1
        return n

    def row(self, ts, **kw):
        audit.log_event(self.root, ts, {"turn_id": "t", "op": kw.pop("op", "write"), "id": "x", "path": "notes/x.md",
                                        "content_hash": "h", "policy_sha256": "p", **kw})

    def test_matches_full_scan(self):
        key, since = "aaaaaaaaaaaa", "2026-11-12T10:00:00Z"
        self.row("2026-11-11T09:00:00Z", session="")
        self.row("2026-11-12T09:00:00Z", session="")
        self.row("2026-11-12T11:00:00Z", session="")
        self.row("2026-11-12T11:00:00Z", session="", authored_by="hook")
        self.row("2026-11-12T11:30:00Z", session=key)
        self.row("2026-11-12T11:30:00Z", session="bbbbbbbbbbbb")
        self.row("2026-11-13T08:00:00Z", session=key)
        self.row("2026-11-13T08:00:00Z", op="gate", session=key)
        st = {}
        for strict in (False, True):
            self.assertEqual(hook._session_writes(self.root, key, since, strict=strict, st=st),
                             self.old(key, since, strict), strict)
        self.assertEqual(hook._session_writes(self.root, key, None, strict=True, st={}), self.old(key, None, True))

    def test_only_new_bytes_are_read(self):
        key, since = "aaaaaaaaaaaa", "2026-11-12T00:00:00Z"
        self.row("2026-11-12T11:00:00Z", session=key)
        st = {}
        self.assertEqual(hook._session_writes(self.root, key, since, st=st), 1)
        p = self.root / "log" / "2026-11-12.jsonl"
        self.assertEqual(st["log_writes"]["files"][p.name][0], p.stat().st_size)
        with mock.patch.object(hook, "_count_rows", wraps=hook._count_rows) as cr:
            self.assertEqual(hook._session_writes(self.root, key, since, st=st), 1)
            cr.assert_not_called()  # değişmeyen dosya okunmaz
            self.row("2026-11-12T12:00:00Z", session=key)
            self.assertEqual(hook._session_writes(self.root, key, since, st=st), 2)
            self.assertEqual(len(cr.call_args.args[0].splitlines()), 1, "yalnız yeni satır")

    def test_partial_line_waits_and_rewrite_restarts(self):
        key, since = "aaaaaaaaaaaa", "2026-11-12T00:00:00Z"
        p = self.root / "log" / "2026-11-12.jsonl"
        self.row("2026-11-12T11:00:00Z", session=key)
        line = json.dumps({"ts": "2026-11-12T11:05:00Z", "op": "write", "session": key})
        with open(p, "a", encoding="utf-8") as f:
            f.write(line[:20])
        st = {}
        self.assertEqual(hook._session_writes(self.root, key, since, st=st), 1)
        with open(p, "a", encoding="utf-8") as f:
            f.write(line[20:] + "\n")
        self.assertEqual(hook._session_writes(self.root, key, since, st=st), 2)
        p.write_text(line + "\n", encoding="utf-8", newline="")  # kısalan (yeniden yazılmış) dosya
        self.assertEqual(hook._session_writes(self.root, key, since, st=st), 1)
        p.unlink()
        self.assertEqual(hook._session_writes(self.root, key, since, st=st), 0)

    def test_stop_and_end_never_scan_whole_log(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "i1", "prompt": "bir istem yazdım"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "i1", "tool_name": "Edit",
                             "tool_input": {"file_path": "/tmp/x.py"}})
        with mock.patch.object(audit, "iter_log", side_effect=AssertionError("tam tarama")):
            self.assertEqual(json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "i1"}))
                             .get("decision"), "block")
            run_hook(self.root, {"hook_event_name": "SessionEnd", "session_id": "i1"})
        self.assertIn("log_writes", session.load(self.root, session.session_key("i1")))
        self.assertTrue(counters(self.root, "auto_episode"))


class NightWindow(VaultCase):
    def test_interval_reads_only_window(self):
        audit.log_event(self.root, "2026-01-01T00:00:00Z", {"turn_id": "n", "op": "night", "id": "n", "path": "proposals/",
                                                            "content_hash": "-", "policy_sha256": "p"})
        self.assertIsNone(night.last_run(self.root, since="2026-11-11T16:00:00Z"))
        self.assertEqual(night.last_run(self.root), "2026-01-01T00:00:00Z")
        self.assertIsNotNone(night.maybe_run(self.root, NOW), "eski tur: çalışır (eski davranış)")
        self.assertIsNone(night.maybe_run(self.root, NOW), "pencere içindeki tur: çalışmaz")


# ---------------------------------------------------------------- 11: saklama süresi ve izinler

class SessionRetention(VaultCase):
    OLD = epoch("2026-10-01T00:00:00Z")  # NOW - 30 günden eski

    def make(self, sid, old=False):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "mavi renk severim ben"})
        key = session.session_key(sid)
        if old:
            for suf in ("json", "lock"):
                os.utime(self.root / ".index" / "sessions" / f"{key}.{suf}", (self.OLD, self.OLD))
        return key

    def files(self):
        return sorted(p.name for p in (self.root / ".index" / "sessions").iterdir())

    def test_old_pruned_new_kept(self):
        old, new = self.make("eski", old=True), self.make("yeni")
        d = self.root / ".index" / "sessions"
        (d / "notes.json").write_text("{}", encoding="utf-8", newline="")  # motorun adlandırmasına uymaz
        os.utime(d / "notes.json", (self.OLD, self.OLD))
        gone = night.prune_sessions(self.root, NOW)
        self.assertEqual(gone, [old])
        self.assertEqual(self.files(), sorted([f"{new}.json", f"{new}.lock", "notes.json"]))
        ok, why = session.verify_user_quote(self.root, "mavi renk severim", "Kullanıcı mavi renk sever.", old)
        self.assertFalse(ok)
        self.assertIn("oturum bulunamadı", why)
        self.assertTrue(session.verify_user_quote(self.root, "mavi renk severim", "Kullanıcı mavi renk sever.", new)[0])

    def test_active_session_is_skipped(self):
        old = self.make("etkin", old=True)
        with WaitLock(self.root / ".index" / "sessions" / f"{old}.lock"):
            self.assertEqual(night.prune_sessions(self.root, NOW), [])
        self.assertIn(f"{old}.json", self.files())
        self.assertEqual(night.prune_sessions(self.root, NOW), [old])

    def test_reactivated_while_waiting_is_kept(self):
        old = self.make("geri", old=True)
        real = session.locked

        def touch_then_lock(root, key, timeout=None):
            os.utime(session._path(root, key))  # kilit alınmadan hemen önce oturum yeniden yazıldı
            return real(root, key, timeout=timeout)

        with mock.patch.object(session, "locked", touch_then_lock):
            self.assertEqual(session.prune(self.root, epoch(NOW) - 30 * 86400), [])
        self.assertIn(f"{old}.json", self.files())

    def test_night_and_doctor(self):
        self.make("eski2", old=True)
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["old_sessions"], 1)
        rep = doctor.check(self.root, NOW, fix_safe=True)
        self.assertEqual(rep["info"]["sessions_pruned"], 1)
        self.make("eski3", old=True)
        self.assertEqual(night.run(self.root, NOW)["sessions_pruned"], 1)


@unittest.skipUnless(POSIX, "POSIX izin bitleri")
class Perms(VaultCase):
    def mode(self, rel):
        return os.stat(self.root / rel).st_mode & 0o777

    def test_new_sensitive_files_private(self):
        old = os.umask(0o022)
        try:
            r = self.w(draft("Sunucu portu 2222 zeplin."))[0]
            run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "p1", "prompt": "gizli istem metni"})
        finally:
            os.umask(old)
        key = session.session_key("p1")
        for rel in (".index", ".index/sessions", ".locks"):
            self.assertEqual(self.mode(rel), 0o700, rel)
        for rel in (".index/index.db", f".index/sessions/{key}.json", f".index/sessions/{key}.lock",
                    f"log/{NOW[:10]}.jsonl", "log/counters.jsonl"):
            if (self.root / rel).exists():
                self.assertEqual(self.mode(rel), 0o600, rel)
        for side in ("-wal", "-shm"):
            p = self.root / ".index" / f"index.db{side}"
            if p.exists():
                self.assertEqual(p.stat().st_mode & 0o077, 0, side)
        self.assertEqual(self.mode(r.path), 0o644, "notlar umask'e bırakılır (editör/git ile okunan belge)")
        self.assertEqual(bakim.loose_paths(self.root), [])

    def test_doctor_warns_and_fix_safe_tightens(self):
        self.w(draft("Sunucu portu 2222 zeplin."))
        log = self.root / "log" / f"{NOW[:10]}.jsonl"
        os.chmod(log, 0o644)
        os.chmod(self.root / ".index", 0o755)
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("grup ya da diğerlerine açık" in w for w in rep["warnings"]), rep["warnings"])
        self.assertIn([f"log/{NOW[:10]}.jsonl", "0o644"], rep["info"]["loose_perms"])
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertEqual(self.mode(log.relative_to(self.root)), 0o600)
        self.assertEqual(self.mode(".index"), 0o700)
        self.assertEqual(doctor.check(self.root, NOW)["info"]["loose_perms"], [])

    def test_senkron_birlesmesinden_sonra_sikilasir(self):
        # Öbür cihazdan gelen günlük git'le 0644 açılır (git kip taşımaz); birleşme sonrası tazeleme sıkılaştırır.
        from bellek import senkron
        self.w(draft("Sunucu portu 2222 zeplin."))
        log = self.root / "log" / f"{NOW[:10]}.jsonl"
        os.chmod(log, 0o644)
        senkron._index_catch_up(self.root, NOW)
        self.assertEqual(self.mode(log.relative_to(self.root)), 0o600)

    def test_klonlanmis_kasada_setup_sikilastirir(self):
        # İkinci cihaz: kasa klonlanır, sonra `bellek setup`. Günlük klondan 0644 gelir; setup yalnız sahibine açar.
        import contextlib
        import io

        from bellek import cli
        self.w(draft("Sunucu portu 2222 zeplin."))
        log = self.root / "log" / f"{NOW[:10]}.jsonl"
        os.chmod(log, 0o644)
        out = io.StringIO()
        with mock.patch("bellek.hosts.install.setup", return_value=[]), \
                mock.patch.object(cli, "_interactive_human", return_value=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["setup", str(self.root), "--no-git", "--no-vektor", "--no-gece", "--no-openchamber",
                      "--no-global"])
        self.assertEqual(self.mode(log.relative_to(self.root)), 0o600)
        self.assertIn("yalnız sahibine açıldı", out.getvalue())

    def test_symlink_not_followed(self):
        outside = self.tmp / "dis.json"
        outside.write_text("{}", encoding="utf-8", newline="")
        os.chmod(outside, 0o644)
        (self.root / ".index" / "sessions").mkdir(parents=True, exist_ok=True)
        os.symlink(outside, self.root / ".index" / "sessions" / "aaaaaaaaaaaa.json")
        bakim.tighten(self.root)
        self.assertEqual(outside.stat().st_mode & 0o777, 0o644)


@unittest.skipUnless(POSIX, "POSIX izin bitleri")
class PermsGit(VcsCase):
    def test_tightening_is_not_a_git_change(self):
        self.w(draft("Sunucu portu 2222 zeplin."))
        log = self.root / "log" / f"{NOW[:10]}.jsonl"
        os.chmod(log, 0o644)
        vcs.init(self.root, NOW)
        subprocess.run(["git", "-C", str(self.root), "config", "core.fileMode", "true"], check=True)
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(f"log/{NOW[:10]}.jsonl", git(self.root, "status", "--porcelain"),
                         "git yalnız çalıştırma bitini izler")
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertEqual(vcs.stop_scan(self.root)["guarded"], [])


# ---------------------------------------------------------------- 12: host yedekleri

class BackupPrune(VcsCase):
    def settings(self):
        return self.root / ".claude" / "settings.json"

    def baks(self):
        return sorted(p.name for p in (self.root / ".claude").iterdir() if ".bak." in p.name)

    def test_backup_cap_and_naming(self):
        p = self.settings()
        p.parent.mkdir(parents=True, exist_ok=True)
        for i in range(6):
            p.write_text(json.dumps({"i": i}), encoding="utf-8", newline="")
            install._backup(p)
        self.assertEqual(self.baks(), ["settings.json.bak.4", "settings.json.bak.5", "settings.json.bak.6"])
        self.assertEqual(json.loads((p.parent / "settings.json.bak.6").read_text(encoding="utf-8")), {"i": 5}, "en yeni yedek kalır")

    def test_only_engine_pattern_pruned(self):
        p = self.settings()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}", encoding="utf-8", newline="")
        keep = ["settings.json.bak.old", "settings.json.bak.01", "settings.json.bak.2.txt", "other.json.bak.1",
                "settings.json.bak.7x"] + ([] if os.name == "nt" else ["settings.json.bak."])  # Windows sondaki noktayı siler
        for n in keep:
            (p.parent / n).write_text("x", encoding="utf-8", newline="")
        for n in range(1, 8):
            (p.parent / f"settings.json.bak.{n}").write_text("x", encoding="utf-8", newline="")
        install.prune_backups(self.root)
        self.assertEqual(self.baks(), sorted(keep + ["settings.json.bak.5", "settings.json.bak.6", "settings.json.bak.7"]))

    def test_refresh_doctor_and_idempotent_install(self):
        install.install("claude", self.root, portable=True)
        p = self.settings()
        for n in range(1, 20):
            (p.parent / f"settings.json.bak.{n}").write_text("{}", encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertEqual(len(rep["info"]["excess_backups"]), 16)
        self.assertTrue(any("yedeği birikmiş" in w for w in rep["warnings"]))
        install.refresh_hosts(self.root, ["claude"])
        self.assertEqual(self.baks(), ["settings.json.bak.17", "settings.json.bak.18", "settings.json.bak.19"])
        install.install("claude", self.root, portable=True)
        self.assertEqual(len(self.baks()), 3, "aynı içerik: yedek alınmaz")
        for n in range(1, 5):
            (p.parent / f"settings.json.bak.{n}").write_text("{}", encoding="utf-8", newline="")
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertEqual(len(self.baks()), 3)

    def test_backups_ignored_and_tracked_reported(self):
        vcs.init(self.root, NOW)
        p = self.settings()
        p.parent.mkdir(parents=True, exist_ok=True)
        (p.parent / "settings.json.bak.1").write_text("{}", encoding="utf-8", newline="")
        r = subprocess.run(["git", "-C", str(self.root), "check-ignore", "-q", ".claude/settings.json.bak.1"])
        self.assertEqual(r.returncode, 0, "`*.bak.*` dışlanır: tur sonu commit'ine girmez")
        self.assertIsNone(vcs.guard_class(".claude/settings.json.bak.1"), "korumalı yapılandırma değil")
        git(self.root, "add", "-f", ".claude/settings.json.bak.1")
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=u", "-c", "user.email=u@x", "commit", "-qm", "eski"],
                       check=True)
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["tracked_backups"], [".claude/settings.json.bak.1"])


# ---------------------------------------------------------------- 13.3: bayat git kilidi

class StaleGitLock(VcsCase):
    def setUp(self):
        super().setUp()
        vcs.init(self.root, NOW)
        self.lock = self.root / ".git" / "index.lock"
        self.lock.write_text("", encoding="utf-8", newline="")

    def age(self, seconds):
        t = time.time() - seconds
        os.utime(self.lock, (t, t))

    def test_young_lock_never_removed(self):
        with mock.patch.object(bakim, "git_running", return_value=False):
            rep = doctor.check(self.root, NOW, fix_safe=True)
        self.assertTrue(self.lock.exists())
        self.assertTrue(any("index.lock" in w and "bekle" in w for w in rep["warnings"]))

    def test_stale_lock_removed_only_without_git(self):
        self.age(3600)
        for running in (True, None):
            with mock.patch.object(bakim, "git_running", return_value=running):
                doctor.check(self.root, NOW, fix_safe=True)
            self.assertTrue(self.lock.exists(), running)
        with mock.patch.object(bakim, "git_running", return_value=False):
            rep = doctor.check(self.root, NOW)
            self.assertTrue(self.lock.exists(), "--fix-safe olmadan yalnız bildirilir")
            self.assertTrue(any("--fix-safe` siler" in w for w in rep["warnings"]))
            doctor.check(self.root, NOW, fix_safe=True)
        self.assertFalse(self.lock.exists())

    def test_hook_never_removes_lock(self):
        self.age(3600)
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "Core.md").write_text("# Core\n", encoding="utf-8", newline="")
        import contextlib
        import io
        with mock.patch.object(vcs.time, "sleep"), contextlib.redirect_stderr(io.StringIO()):
            run_hook(self.root, {"hook_event_name": "Stop", "session_id": "g1"})
        self.assertTrue(self.lock.exists())
        self.assertTrue(counters(self.root, "git_fail"))

    @unittest.skipUnless(sys.platform.startswith("linux"), "/proc")
    def test_git_running_sees_no_git_here(self):
        self.assertFalse(bakim.git_running(self.root))


if __name__ == "__main__":
    unittest.main()
