"""Vault git takibi (bellek 0.5.0): yazım, Stop ve SessionEnd yerel commit üretir; hata işi durdurmaz."""

import json
import multiprocessing
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, doctor, index, vault, vcs
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
# Testler kullanıcının git yapılandırmasından bağımsız: kimlik yok, global/sistem config yok.
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}


def git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True).stdout.strip()


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class VcsCase(VaultCase):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def log(self):
        return git(self.root, "log", "--format=%s").splitlines()


class Init(VcsCase):
    def test_init_ignores_and_first_commit(self):
        for rel in (".bellek/kaynak/x.py", ".bellek/serve-token", ".bellek/motor/bin/bellek", "pinned/Core.md"):
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("x\n", encoding="utf-8", newline="")
        self.w(draft("İlk kayıt."))
        res = vcs.init(self.root, NOW)
        self.assertTrue(res["created"] and res["committed"], res)
        tracked = set(git(self.root, "ls-files").splitlines())
        self.assertIn(".bellek/motor/bin/bellek", tracked)
        self.assertIn("pinned/Core.md", tracked)
        self.assertTrue(any(t.startswith("notes/") for t in tracked))
        for rel in (".bellek/kaynak/x.py", ".bellek/serve-token"):
            self.assertNotIn(rel, tracked)
        self.assertFalse(any(t.startswith((".index/", ".locks/")) for t in tracked))
        self.assertEqual(vcs.pending(self.root), [])
        # İkinci init idempotent: yeni depo yok, ignore tekrarlanmaz.
        again = vcs.init(self.root, NOW)
        self.assertFalse(again["created"])
        self.assertEqual(again["ignores_added"], [])

    def test_fallback_identity_without_user_config(self):
        vcs.init(self.root, NOW)
        self.assertEqual(git(self.root, "log", "-1", "--format=%an <%ae>"), "bellek <bellek@localhost>")

    def test_no_push_or_network(self):  # D2
        src = Path(vcs.__file__).read_text(encoding="utf-8")
        for word in ('"push"', '"fetch"', '"pull"', '"remote"', '"clone"'):
            self.assertNotIn(word, src)


class AutoCommit(VcsCase):
    def run_cli(self, *args):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                           env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        return r.stdout

    def test_cli_write_commits_with_id(self):
        vcs.init(self.root, NOW)
        out = self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2222.", "--source-type", "tool", "--ref", "t:1")
        nid = out.split()[1]
        self.assertEqual(self.log()[0], f"bellek: write {nid}")
        self.assertEqual(vcs.pending(self.root), [])
        self.run_cli("task", "add", "Yedek al")
        self.assertTrue(self.log()[0].startswith("bellek: task "))
        # noop yazım commit üretmez.
        n = len(self.log())
        self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2222.", "--source-type", "tool", "--ref", "t:1")
        self.assertEqual(len(self.log()), n)

    def test_hook_stop_and_session_end_commit_vault_changes(self):
        vcs.init(self.root, NOW)
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "Threads.md").write_text("# Threads\n\nDurum: v1\n", encoding="utf-8", newline="")
        hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "g"}, None, NOW)
        self.assertTrue(self.log()[0].startswith("bellek: tur sonu "), self.log()[:2])
        self.assertEqual(vcs.pending(self.root), [])
        (self.root / "pinned" / "Threads.md").write_text("# Threads\n\nDurum: v2\n", encoding="utf-8", newline="")
        hook.handle("claude", self.root, {"hook_event_name": "SessionEnd", "session_id": "g"}, None, NOW)
        self.assertTrue(self.log()[0].startswith("bellek: oturum sonu "))
        self.assertIn("v2", git(self.root, "show", "HEAD:pinned/Threads.md"))

    def test_auto_episode_committed_at_session_end(self):
        vcs.init(self.root, NOW)
        hook.handle("claude", self.root, {"hook_event_name": "PostToolUse", "session_id": "e", "tool_name": "Edit",
                                          "tool_input": {"file_path": "/tmp/x.py"}}, None, NOW)
        hook.handle("claude", self.root, {"hook_event_name": "SessionEnd", "session_id": "e"}, None, NOW)
        changed = git(self.root, "show", "--name-only", "--format=", "HEAD").splitlines()
        self.assertTrue(any(c.startswith("notes/") for c in changed), changed)

    def test_disabled_by_env(self):
        vcs.init(self.root, NOW)
        n = len(self.log())
        with mock.patch.dict(os.environ, {"BELLEK_NO_GIT": "1"}):
            (self.root / "pinned").mkdir(exist_ok=True)
            (self.root / "pinned" / "k.md").write_text("# k\n", encoding="utf-8", newline="")
            self.assertEqual(vcs.commit(self.root, NOW, "x")["reason"], "disabled")
        self.assertEqual(len(self.log()), n)

    def test_not_a_repo_is_noop(self):
        self.assertEqual(vcs.commit(self.root, NOW, "x"), {"committed": False, "reason": "disabled"})
        self.assertEqual([c for c in audit.read_counters(self.root) if c["name"] == "git_fail"], [])


class Failure(VcsCase):
    def test_broken_repo_counts_and_write_survives(self):
        (self.root / ".git").write_text("gitdir: /yok/boyle/bir/yer\n", encoding="utf-8", newline="")  # bozuk depo
        with mock.patch("sys.stderr"):
            res = vcs.commit(self.root, NOW, "x")
        self.assertFalse(res["committed"])
        self.assertTrue(res["reason"].startswith("error:"), res)
        self.assertEqual(len([c for c in audit.read_counters(self.root) if c["name"] == "git_fail"]), 1)
        (c,) = [c for c in audit.read_counters(self.root) if c["name"] == "git_fail"]
        self.assertTrue(c["labels"].get("neden"), c)  # yalnız tür değil, git'in kendi nedeni de kaydedilir
        self.assertNotIn("\n", c["labels"]["neden"])
        (r,) = self.w(draft("Git bozukken de yazılır."))
        self.assertEqual(r.status, "written")
        with mock.patch("sys.stderr"):
            rep = doctor.check(self.root, NOW)
        self.assertTrue(any("git durumu okunamadı" in w for w in rep["warnings"]))
        self.assertTrue(any(w.startswith("vault git commit'i başarısız (son 7 gün): 1") for w in rep["warnings"]),
                        rep["warnings"])

    def test_fail_reason_hides_home(self):
        from pathlib import Path
        e = RuntimeError(f"fatal: {Path.home()}/kasa/.git/index.lock: File exists.\nikinci satır")
        self.assertEqual(vcs._fail_reason(e), "fatal: ~/kasa/.git/index.lock: File exists.")


# Kasadaki 21 `git_fail`in 21'i: agy başsız (print) kipi terminal sandbox'ı `.git`'i salt okunur bağlıyor; CLI
# yazımı notu yazıyor, commit "Read-only file system" ile düşüyordu. Değişiklik kaybolmaz, sandbox dışındaki ilk
# commit (tur sonu kancası, senkron) onu alır: bu bir hata değil, ertelemedir (2026-12-13).
class ReadOnlyGit(VcsCase):
    EROFS = "fatal: Unable to create '{}/.git/index.lock': Read-only file system"

    def _dirty(self, name="k.md"):
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / name).write_text(f"# {name}\n", encoding="utf-8", newline="")

    def _names(self):
        return [c["name"] for c in audit.read_counters(self.root) if c["name"] in ("git_fail", "commit_deferred")]

    def test_erofs_from_git_is_deferred_not_failure(self):
        vcs.init(self.root, NOW)
        self._dirty()
        real = vcs._git

        def fake(root, *args, **kw):
            if args and args[0] == "add":
                return subprocess.CompletedProcess(args, 128, "", self.EROFS.format(root))
            return real(root, *args, **kw)
        with mock.patch.object(vcs, "_git", side_effect=fake), mock.patch("sys.stderr"):
            res = vcs.commit(self.root, NOW, "x")
        self.assertEqual(res, {"committed": False, "reason": "deferred"})
        self.assertEqual(self._names(), ["commit_deferred"])
        (c,) = [c for c in audit.read_counters(self.root) if c["name"] == "commit_deferred"]
        self.assertEqual(c["labels"].get("reason"), "git_salt_okunur")
        self.assertTrue(vcs.commit(self.root, NOW, "y")["committed"])  # sandbox dışında aynı değişiklik işlenir
        self.assertIn("pinned/k.md", git(self.root, "show", "--name-only", "--format=", "HEAD"))
        with mock.patch("sys.stderr"):
            rep = doctor.check(self.root, NOW)
        self.assertFalse(any("commit'i başarısız" in w for w in rep["warnings"]), rep["warnings"])

    def test_readonly_mount_detected_before_git_runs(self):
        vcs.init(self.root, NOW)
        self._dirty()
        with mock.patch.object(vcs, "_git_salt_okunur", return_value=True), \
                mock.patch.object(vcs, "_git", side_effect=AssertionError("git çağrılmamalı")), \
                mock.patch("sys.stderr"):
            res = vcs.commit(self.root, NOW, "x")
        self.assertEqual(res["reason"], "deferred")
        self.assertEqual(self._names(), ["commit_deferred"])

    def test_salt_okunur_probe_false_on_writable(self):
        vcs.init(self.root, NOW)
        self.assertFalse(vcs._git_salt_okunur(self.root))

    def test_other_git_errors_still_fail(self):
        vcs.init(self.root, NOW)
        self._dirty()
        real = vcs._git

        def fake(root, *args, **kw):
            if args and args[0] == "add":
                return subprocess.CompletedProcess(args, 128, "", "fatal: Permission denied")
            return real(root, *args, **kw)
        with mock.patch.object(vcs, "_git", side_effect=fake), mock.patch("sys.stderr"):
            res = vcs.commit(self.root, NOW, "x")
        self.assertTrue(res["reason"].startswith("error:"), res)
        self.assertEqual(self._names(), ["git_fail"])

    @unittest.skipUnless(sys.platform.startswith("linux") and __import__("shutil").which("bwrap"), "bwrap yok")
    def test_real_readonly_bind_mount_end_to_end(self):
        """Gerçek ortam: `.git` bwrap ile salt okunur bağlanır (agy sandbox'ının yaptığı), gerçek git çalışır."""
        vcs.init(self.root, NOW)
        self._dirty()
        probe = subprocess.run(["bwrap", "--dev-bind", "/", "/", "true"], capture_output=True)
        if probe.returncode != 0:
            self.skipTest("bwrap ad alanı açamıyor")
        code = ("import sys, json; from pathlib import Path; from bellek import vcs; "
                f"print(json.dumps(vcs.commit(Path({str(self.root)!r}), {NOW!r}, 'x')))")
        g = str(self.root / ".git")
        r = subprocess.run(["bwrap", "--dev-bind", "/", "/", "--ro-bind", g, g, sys.executable, "-c", code],
                           capture_output=True, text=True, cwd=str(Path(__file__).resolve().parents[1]),
                           env={**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1])["reason"], "deferred", r.stderr)
        self.assertNotIn("başarısız", r.stderr)
        self.assertEqual(self._names(), ["commit_deferred"])
        self.assertTrue(vcs.commit(self.root, NOW, "y")["committed"])


class Doctor(VcsCase):
    def test_reports_pending_and_disabled(self):
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["git"], {"repo": False})
        self.assertTrue(any("git takibi kapalı" in w for w in rep["warnings"]))
        vcs.init(self.root, NOW)
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "x.md").write_text("# x\n", encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertGreaterEqual(rep["info"]["git"]["pending"], 1)
        self.assertTrue(any("commit edilmemiş" in w for w in rep["warnings"]))
        self.assertTrue(rep["ok"], "commit edilmemiş değişiklik hata değil, uyarıdır")

    def test_doctor_does_not_report_its_own_counters(self):
        src = self.root / "kaynak.md"
        src.write_text("port 2222\n", encoding="utf-8", newline="")
        self.w(draft("Port 2222.", source={"type": "file", "ref": "kaynak.md", "quote": "port 2222"}))
        vcs.init(self.root, NOW)
        rep = doctor.check(self.root, NOW)  # stale_oran sayacını yazar
        self.assertEqual(rep["info"]["git"]["pending"], 0, rep["warnings"])
        self.assertFalse(any("commit edilmemiş" in w for w in rep["warnings"]))


def _commit_worker(root, i, q):
    os.environ.update(ISOLATED)
    p = Path(root) / "pinned" / f"w{i}.md"
    p.write_text(f"# w{i}\n", encoding="utf-8", newline="")
    r = vcs.commit(Path(root), NOW, f"w{i}")
    q.put("ok" if r["committed"] else r["reason"])


class Concurrent(VcsCase):
    def test_parallel_commits_lose_nothing(self):
        vcs.init(self.root, NOW)
        (self.root / "pinned").mkdir(exist_ok=True)
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        ps = [ctx.Process(target=_commit_worker, args=(str(self.root), i, q)) for i in range(5)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(60)
        got = [q.get(timeout=5) for _ in ps]
        self.assertTrue(all(g in ("ok", "clean") for g in got), got)
        self.assertEqual(vcs.pending(self.root), [])
        tracked = set(git(self.root, "ls-files").splitlines())
        self.assertTrue({f"pinned/w{i}.md" for i in range(5)} <= tracked)
        self.assertEqual([c for c in audit.read_counters(self.root) if c["name"] == "git_fail"], [])


class Attributes(VcsCase):
    def test_clone_with_autocrlf_preserves_note_bytes(self):
        vcs.init(self.root, NOW)
        self.w(draft("Satır sonu korunmalı.", body="Birinci satır.\nİkinci satır.\n"))
        res = vcs.commit(self.root, NOW, "bellek: not")
        self.assertTrue(res["committed"], res)

        note = self.notes()[0]
        rel = note.relative_to(self.root)
        want = note.read_bytes()
        self.assertNotIn(b"\r\n", want)

        clone = self.tmp / "clone-autocrlf"
        subprocess.run(["git", "-c", "core.autocrlf=true", "clone", "-q", str(self.root), str(clone)],
                       check=True, capture_output=True, text=True)
        got = (clone / rel).read_bytes()
        self.assertNotIn(b"\r\n", got)
        self.assertEqual(got, want)
        index.catch_up(clone, NOW)
        self.assertEqual(index.unverified(clone), [])

    def test_clone_and_checkout_with_core_eol_crlf_preserves_bytes(self):
        vcs.init(self.root, NOW)
        self.w(draft("EOL crlf ayarı baytları bozmamalı.", body="Satır A.\nSatır B.\n"))
        res = vcs.commit(self.root, NOW, "bellek: not")
        self.assertTrue(res["committed"], res)

        note = self.notes()[0]
        rel = note.relative_to(self.root)
        want_note = note.read_bytes()
        day_log = sorted((self.root / "log").glob("????-??-??.jsonl"))[0]
        rel_log = day_log.relative_to(self.root)
        want_log = day_log.read_bytes()

        for tag, cfg in (("eol", ("-c", "core.eol=crlf")),
                         ("both", ("-c", "core.autocrlf=true", "-c", "core.eol=crlf"))):
            clone = self.tmp / f"clone-{tag}"
            subprocess.run(["git", *cfg, "clone", "-q", str(self.root), str(clone)],
                           check=True, capture_output=True, text=True)
            self.assertEqual((clone / rel).read_bytes(), want_note, tag)
            self.assertEqual((clone / rel_log).read_bytes(), want_log, tag)
            (clone / rel).unlink()
            subprocess.run(["git", *cfg, "-C", str(clone), "checkout", "--", rel.as_posix()],
                           check=True, capture_output=True, text=True)
            self.assertEqual((clone / rel).read_bytes(), want_note, f"{tag}:checkout")
            self.assertNotIn(b"\r\n", (clone / rel).read_bytes(), f"{tag}:checkout")

    def test_ensure_attributes_upgrades_existing_vault_and_keeps_union_last(self):
        vcs.init(self.root, NOW)
        ga = self.root / ".gitattributes"
        # Eski vault: yalnız merge=union ve kullanıcı satırları var.
        ga.write_text("# kullanici kurali\n*.png binary\nlog/*.jsonl merge=union\n*.pdf binary\n", encoding="utf-8", newline="")
        added = vcs.ensure_attributes(self.root)
        self.assertEqual(added, ["* -text"])
        lines = ga.read_text(encoding="utf-8").splitlines()
        self.assertIn("# kullanici kurali", lines)
        self.assertIn("*.png binary", lines)
        self.assertIn("*.pdf binary", lines)
        self.assertIn("* -text", lines)
        self.assertEqual(lines[-1], "log/*.jsonl merge=union")
        self.assertNotIn(b"\r\n", ga.read_bytes())
        # İkinci çağrı idempotent.
        self.assertEqual(vcs.ensure_attributes(self.root), [])
        # Git nitelikleri gerçekten uyguluyor: notta text unset, günlükte hem text unset hem merge=union.
        self.assertIn("text: unset", git(self.root, "check-attr", "text", "--", "notes/2026/11/x.md"))
        log_attrs = git(self.root, "check-attr", "text", "merge", "--", "log/2026-11-12.jsonl")
        self.assertIn("text: unset", log_attrs)
        self.assertIn("merge: union", log_attrs)


if __name__ == "__main__":
    unittest.main()
