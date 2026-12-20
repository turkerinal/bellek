"""S-140: motor dışı commit'in bulgusunu ajan da geri alabilir (kabuk kapısı gevşemeden).

Bulgu (laptop, 2026-12-13): görev notu motorun commit'iyle yazıldı, bir dakika sonra motor dışı bir commit notu elle
değiştirdi. doctor iki HATA verdi ("motor dışı commit", D14). Stop ve doctor ajana `git revert` / `git checkout <taban>
-- <yol>` öneriyordu; kabuk kapısı ikisini de (.git/ yazımı) engelledi, `commit --geri-al` yalnız commit'lenmemiş
değişikliği tanıyordu ve `--onayla` notları bilerek kapsamaz (D14). İş kullanıcının terminaline kaldı.

Karar: `bellek commit --geri-al <yol>` doctor'un gösterdiği commit'lenmiş bulguyu da kapatır: yol güvenilen içeriğe
döner (not: HEAD günlüğündeki köken özetiyle tutan sürüm; korumalı yol: güvenilen taban), motorun kendi commit'iyle
işlenir, günlüğe `geri_al` satırı düşer. Geçmiş yeniden yazılmaz (motor dışı commit geçmişte kalır). Bulgusu olmayan
yol, günlük ve taban kaydı reddedilir. Yarım kalmış `git revert` yalnız bulgulu commit'in revert'iyse toparlanır."""

import contextlib
import io
import json
import os
import subprocess
import sys
from unittest import mock

from bellek import audit, cli, doctor, vcs
from bellek.hosts import hook

from .helpers import NOW, draft, tamper_warned
from .test_guard import loosened, stop, write_policy
from .test_history import agent_commit
from .test_provenance import plant
from .test_vcs import BIN, ISOLATED, VcsCase, git


def errors(root, needle):
    return [e for e in doctor.check(root, NOW)["errors"] if needle in e]


class GeriAlCommit(VcsCase):
    def setUp(self):
        super().setUp()
        (self.rec,) = self.w(draft("Laptopta cihazdan cihaza düzeni aç zeplin."))
        vcs.init(self.root, NOW)
        self.base = git(self.root, "rev-parse", "HEAD")
        self.note = self.root / self.rec.path
        self.good = self.note.read_bytes()

    def geri_al(self, *paths, agent=True):
        env = {**os.environ, **ISOLATED, "BELLEK_VAULT": str(self.root)}
        if agent:
            env["CLAUDECODE"] = "1"  # ajan oturumu: --onayla burada reddedilir, --geri-al çalışmalı
        return subprocess.run([sys.executable, str(BIN), "commit", "--geri-al", *paths, "--json"],
                              capture_output=True, text=True, timeout=180, env=env, stdin=subprocess.DEVNULL)

    def tamper_note_commit(self, extra=b"\nelle eklenen satir\n"):
        self.note.write_bytes(self.good + extra)
        return agent_commit(self.root, "elle düzenleme")

    def test_committed_note_change_restored_from_agent(self):
        bad = self.tamper_note_commit()
        self.assertTrue(errors(self.root, "motor dışı commit"))
        self.assertTrue(errors(self.root, "D14"))
        r = self.geri_al(self.rec.path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.note.read_bytes(), self.good)
        self.assertEqual(git(self.root, "show", f"HEAD:{self.rec.path}").encode() + b"\n",
                         self.good if self.good.endswith(b"\n") else self.good + b"\n")
        self.assertEqual(errors(self.root, "motor dışı commit"), [])
        self.assertEqual(errors(self.root, "D14"), [])
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(git(self.root, "status", "--porcelain"), "", "geri alma motorun commit'iyle işlendi")
        self.assertEqual(subprocess.run(["git", "-C", str(self.root), "cat-file", "-e", bad]).returncode, 0,
                         "geçmiş yeniden yazılmaz")
        rows = [r for r in audit.iter_log(self.root) if r.get("op") == "geri_al"]
        self.assertEqual([r["path"] for r in rows], [self.rec.path])
        self.assertIn(bad[:12], rows[0]["reason"])
        out = json.loads(r.stdout)
        self.assertEqual(out["restored"], [self.rec.path])
        self.assertTrue(out["commit"])

    def test_note_restored_when_history_record_lost(self):
        # Taban kaydı yok (yeni klon, `.index` silinmiş): motor dışı commit bulgusu düşer ama D14 kalır; hedef yine
        # günlükteki köken özetiyle tutan sürümdür.
        self.tamper_note_commit()
        (self.root / vcs.STATE_FILE).unlink()
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertTrue(errors(self.root, "D14"))
        r = self.geri_al(self.rec.path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.note.read_bytes(), self.good)
        self.assertEqual(errors(self.root, "D14"), [])
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_committed_fake_note_removed(self):
        fake = plant(self.root)
        rel = fake.relative_to(self.root).as_posix()
        agent_commit(self.root)
        self.assertTrue(errors(self.root, "motor dışı commit"))
        r = self.geri_al(rel)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(fake.exists())
        self.assertNotIn(rel, git(self.root, "ls-files").splitlines())
        self.assertEqual(vcs.history_check(self.root), [])

    def test_committed_policy_restored_to_trusted_base(self):
        good = (self.root / "policy.json").read_bytes()
        write_policy(self.root, loosened())
        agent_commit(self.root)
        r = self.geri_al("policy.json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((self.root / "policy.json").read_bytes(), good)
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(vcs.guarded(self.root), [])

    def test_guarded_path_touched_twice_refused(self):
        # Tabandan sonra yola iki commit dokunduysa tabana dönmek araya giren değişikliği de silebilir: karar insanın.
        write_policy(self.root, loosened())
        agent_commit(self.root, "bir")
        write_policy(self.root, loosened(drop=("bellek",)))
        agent_commit(self.root, "iki")
        before = (self.root / "policy.json").read_bytes()
        r = self.geri_al("policy.json")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual((self.root / "policy.json").read_bytes(), before)
        self.assertIn("policy.json", r.stdout + r.stderr)
        self.assertTrue(vcs.history_check(self.root))

    def test_log_and_unflagged_paths_refused(self):
        log = next((self.root / "log").glob("????-??-??.jsonl"))
        rel = log.relative_to(self.root).as_posix()
        lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
        log.write_text("".join(lines[1:]), encoding="utf-8", newline="")
        agent_commit(self.root)
        r = self.geri_al(rel, "pinned")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(log.read_text(encoding="utf-8"), "".join(lines[1:]), "günlük kendiliğinden geri alınmaz")
        self.assertTrue(vcs.history_check(self.root))
        self.assertEqual(json.loads(r.stdout)["restored"], [])

    def test_unrelated_note_not_touched(self):
        # Bulgusu olmayan notu geri alma bahanesiyle değiştirmek yok (rastgele revert kapısı açılmaz).
        (other,) = self.w(draft("Başka bir kayıt zeplin.", source={"type": "tool", "ref": "t:2"}))
        vcs.commit(self.root, NOW, "ikinci")
        before = (self.root / other.path).read_bytes()
        r = self.geri_al(other.path)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual((self.root / other.path).read_bytes(), before)

    def test_half_finished_revert_of_flagged_commit_is_cleaned(self):
        bad = self.tamper_note_commit()
        self.note.write_bytes(self.good + b"\nikinci elle satir\n")
        agent_commit(self.root, "ikinci elle düzenleme")
        r = subprocess.run(["git", "-C", str(self.root), "-c", "user.name=a", "-c", "user.email=a@x", "revert",
                            "--no-edit", bad], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, "revert çakışmalı kalmalı")
        self.assertIsNotNone(vcs.revert_in_progress(self.root))
        self.assertTrue(errors(self.root, "revert"))
        r = self.geri_al(self.rec.path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(vcs.revert_in_progress(self.root))
        self.assertEqual(self.note.read_bytes(), self.good)
        self.assertEqual(errors(self.root, "D14"), [])
        self.assertEqual(errors(self.root, "motor dışı commit"), [])
        self.assertEqual(errors(self.root, "revert"), [])
        self.assertEqual(git(self.root, "status", "--porcelain"), "")

    def test_half_finished_unrelated_revert_left_alone(self):
        plan = self.root / "projeler" / "plan.md"
        plan.parent.mkdir(parents=True, exist_ok=True)
        plan.write_text("# plan\nbir\n", encoding="utf-8", newline="")
        first = agent_commit(self.root, "plan")
        plan.write_text("# plan\niki\n", encoding="utf-8", newline="")
        agent_commit(self.root, "plan 2")
        subprocess.run(["git", "-C", str(self.root), "-c", "user.name=a", "-c", "user.email=a@x", "revert",
                        "--no-edit", first], capture_output=True, text=True)
        rv = vcs.revert_in_progress(self.root)
        self.assertIsNotNone(rv)
        self.tamper_note_file_only()
        r = self.geri_al(self.rec.path)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(vcs.revert_in_progress(self.root), rv, "kullanıcının kendi revert'i ellenmez")
        self.assertIn("revert", r.stdout + r.stderr)

    def tamper_note_file_only(self):
        self.note.write_bytes(self.good + b"\ncalisma agacinda\n")

    def test_uncommitted_restore_still_works(self):
        self.tamper_note_file_only()
        r = self.geri_al(self.rec.path)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.note.read_bytes(), self.good)

    def test_stop_and_doctor_point_agent_to_geri_al(self):
        bad = self.tamper_note_commit()
        out = stop(self.root)
        self.assertIn(f"./bellek commit --geri-al {self.rec.path}", out["systemMessage"])
        self.assertNotIn(f"revert {bad[:12]}", out["systemMessage"], "kapının engellediği komut önerilmez")
        (err,) = errors(self.root, "motor dışı commit")
        self.assertIn("commit --geri-al", err)
        self.assertNotIn("git revert", err)

    def test_shell_deny_for_git_revert_points_to_geri_al(self):
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                                                "tool_input": {"command": "git revert --no-edit 0547e632"},
                                                "cwd": str(self.root)}, None, NOW)
        d = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "deny")
        self.assertIn("./bellek commit --geri-al", d["permissionDecisionReason"])

    def test_onayla_closes_committed_note_finding(self):
        """S-144 [@z6fk]: commit'lenmiş not bulgusunun meşru onay yolu; kararı kullanıcı verir, içerik korunur."""
        from bellek import doctor
        self.tamper_note_commit()
        yol = self.root / self.rec.path
        onceki = yol.read_bytes()
        self.assertIn(self.rec.path, [e["path"] for e in doctor.check(self.root, NOW)["info"]["history"]])

        def onayla(karar):
            with mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                    mock.patch.object(cli.context, "_opencode_user_shell", return_value=False), \
                    mock.patch("bellek.yetki.ask_consent", **karar) as ask, \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                return cli.main(["commit", "--onayla", self.rec.path, "--vault", str(self.root)]), ask
        rc, ask = onayla({"return_value": False})
        self.assertEqual(rc, 1)
        self.assertIn(self.rec.path, ask.call_args[0][1], "kullanıcı hangi notu onayladığını görür")
        self.assertEqual(ask.call_args.kwargs["baglam"]["duzey"], "dugme")
        self.assertIn(self.rec.path, [e["path"] for e in doctor.check(self.root, NOW)["info"]["history"]])
        rc, _ = onayla({"return_value": True})
        self.assertEqual(rc, 0)
        self.assertEqual(yol.read_bytes(), onceki)
        self.assertEqual([e["path"] for e in doctor.check(self.root, NOW)["info"]["history"]], [])
        self.assertEqual([e for e in vcs.history_check(self.root) if e["path"] == self.rec.path], [])

    def test_onayla_uncommitted_note_change_points_to_geri_al(self):
        yol = self.root / self.rec.path
        yol.write_bytes(yol.read_bytes() + b"\nelle eklenen\n")
        err = io.StringIO()
        with mock.patch.object(cli.context, "_interactive_human", return_value=True), contextlib.redirect_stderr(err), \
                contextlib.redirect_stdout(io.StringIO()):
            rc = cli.main(["commit", "--onayla", self.rec.path, "--vault", str(self.root)])
        self.assertEqual(rc, 1)
        self.assertIn("--geri-al", err.getvalue())

    def test_shell_gate_permits_geri_al(self):
        # Kapının izin kümesi değişmedi: motor komutu ajan kabuğundan geçer (yazımı motorun kendi yolundan yapar).
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "s1", "tool_name": "Bash",
                                                "tool_input": {"command": f"./bellek commit --geri-al {self.rec.path}"},
                                                "cwd": str(self.root)}, None, NOW)
        d = (json.loads(out) if out.strip() else {}).get("hookSpecificOutput") or {}
        self.assertNotEqual(d.get("permissionDecision"), "deny", out)
