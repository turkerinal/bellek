"""Kapı günlüğü yol temizliği (`gate.safe_log_path`, `secretscan.redact`) ve
`bellek gizlilik --temizle` (gönderilmemiş commit'lerde `log/*.jsonl` maskeleme) testleri."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, gate, gizlilik, secretscan, vcs
from bellek.hosts import hook

from .helpers import NOW, VaultCase
from .test_vcs import ISOLATED, git

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
GH_TOK = "ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
AWS_KEY = "AKIA" + "IOSFODNN7EXAMPLE"


class SecretscanRedact(unittest.TestCase):
    def test_redact_precise_and_tam(self):
        text = f"token={GH_TOK} ve aws={AWS_KEY}"
        red, hits = secretscan.redact_with_hits(text, level="kesin")
        self.assertEqual(hits, ["aws_access_key", "github_token"])
        self.assertNotIn(GH_TOK, red)
        self.assertNotIn(AWS_KEY, red)
        self.assertIn("[GIZLI]", red)
        self.assertEqual(secretscan.scan(red, level="kesin"), [])

    def test_redact_tam_clears_all_heuristic_patterns(self):
        samples = [
            f"github: {GH_TOK}",
            "password=supersecret123",
            "Authorization: Bearer abcdef1234567890xyz",
            "https://alice:topsecret99@example.com/db",
            "şifrem Gizli!2026",
        ]
        for s in samples:
            red = secretscan.redact(s, level="tam")
            self.assertIn("[GIZLI]", red, s)
            self.assertEqual(secretscan.scan(red, level="tam"), [], f"kalan eşleşme: {red!r}")

    def test_redact_leaves_clean_text_unchanged(self):
        clean = "/home/user/projects/bellek/bellek/gate.py"
        red, hits = secretscan.redact_with_hits(clean, level="tam")
        self.assertEqual(red, clean)
        self.assertEqual(hits, [])


class GateSafeLogPath(VaultCase):
    def test_safe_log_path_truncates_first_line_strips_controls_and_redacts(self):
        snippet = (
            f"/tmp/proje/\x00\x07\x1b[31mtest/{GH_TOK}/" + ("a" * 3200)
            + f"\npassword=secret12345\n{AWS_KEY}\nmore pasted code"
        )
        safe = gate.safe_log_path(snippet)
        self.assertLessEqual(len(safe), 300)
        self.assertNotIn("\n", safe)
        self.assertNotIn("\r", safe)
        self.assertNotIn("\x00", safe)
        self.assertNotIn("\x07", safe)
        self.assertNotIn("\x1b", safe)
        self.assertNotIn(GH_TOK, safe)
        self.assertNotIn(AWS_KEY, safe)
        self.assertIn("[GIZLI]", safe)
        self.assertEqual(secretscan.scan(safe, level="tam"), [])

    def test_safe_log_path_redacts_before_truncation_no_partial_secret(self):
        prefix = "/" + ("x" * 290) + "/"
        raw = prefix + GH_TOK
        safe = gate.safe_log_path(raw)
        self.assertLessEqual(len(safe), 300)
        self.assertNotIn("ghp_", safe)
        self.assertEqual(secretscan.scan(safe, level="tam"), [])

    def test_safe_log_path_empty_or_newlines_returns_dash(self):
        self.assertEqual(gate.safe_log_path(""), "-")
        self.assertEqual(gate.safe_log_path("\n/tmp/secret"), "-")
        self.assertEqual(gate.safe_log_path("\x00\x07   "), "-")

    def test_hook_gate_logs_safe_path_for_outside_vault_snippet(self):
        pasted = (
            f"/tmp/outside/pasted/{GH_TOK}/" + ("z" * 3500)
            + f"\nline2: {AWS_KEY}\nline3: password=hunter2abc\n"
        )
        payload = {"session_id": "s-gate-test", "tool_name": "Write", "tool_input": {"file_path": pasted}}
        out = hook._gate_targets("claude", self.root, payload, "Write", [pasted], "/tmp/outside", NOW, shell=False)
        self.assertNotIn('"deny"', out)
        rows = list(audit.iter_log(self.root))
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["op"], "gate")
        self.assertEqual(row["reason"], "outside_vault")
        self.assertLessEqual(len(row["path"]), 300)
        self.assertNotIn("\n", row["path"])
        self.assertNotIn(GH_TOK, json.dumps(row, ensure_ascii=False))
        self.assertNotIn(AWS_KEY, json.dumps(row, ensure_ascii=False))
        self.assertIn("[GIZLI]", row["path"])

    def test_direct_audit_log_event_gate_sanitizes_path(self):
        raw = f"/tmp/dir\x00/foo\n{GH_TOK}\n" + ("q" * 1000)
        audit.log_event(self.root, NOW, {
            "turn_id": "t-1", "op": "gate", "id": "gate:Write",
            "path": raw, "content_hash": "-", "policy_sha256": "p",
            "permit": True, "reason": "outside_vault",
        })
        rows = list(audit.iter_log(self.root))
        self.assertEqual(rows[0]["path"], "/tmp/dir/foo")


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class GizlilikTemizle(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        self.addCleanup(self._env.stop)
        self._td = tempfile.TemporaryDirectory(prefix="bellek-temizle-test-")
        self.addCleanup(self._td.cleanup)
        base = Path(self._td.name)
        self.remote_dir = base / "remote.git"
        self.repo = base / "repo"
        self.repo.mkdir()
        r = subprocess.run(["git", "init", "--bare", "-q", str(self.remote_dir)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = subprocess.run(["git", "init", "-q", "-b", "main", str(self.repo)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        git(self.repo, "config", "user.name", "Test User")
        git(self.repo, "config", "user.email", "test@example.invalid")
        git(self.repo, "remote", "add", "origin", str(self.remote_dir))
        self.put("README.md", "temiz depo\n")
        self.commit_all("ilk commit")
        git(self.repo, "push", "-qu", "origin", "main")

    def put(self, rel: str, text: str):
        p = self.repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")

    def commit_all(self, msg: str) -> str:
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", msg)
        return git(self.repo, "rev-parse", "HEAD").strip()

    def cli(self, *args, json_out: bool = True, code: int = 0):
        cmd = [sys.executable, str(BIN), "gizlilik", "--path", str(self.repo), *args]
        if json_out:
            cmd.append("--json")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, env=dict(os.environ),
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: stdout={r.stdout[-400:]} stderr={r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else (r.stdout, r.stderr)

    def test_redacts_unpushed_log_jsonl_keeps_backup_and_passes_rescan(self):
        pushed_oid = git(self.repo, "rev-parse", "origin/main").strip()
        bad_row = json.dumps({
            "content_hash": "-", "id": "gate:Write", "op": "gate",
            "path": f"/tmp/snippet {GH_TOK} ve {AWS_KEY}",
            "permit": True, "policy_sha256": "abc", "reason": "outside_vault",
            "ts": NOW, "turn_id": "t1",
        }, ensure_ascii=False, sort_keys=True)
        clean_row = json.dumps({
            "content_hash": "-", "id": "gate:Write", "op": "gate",
            "path": "notes/ok.md", "permit": False, "policy_sha256": "abc",
            "reason": "protected:notes/ok.md", "ts": NOW, "turn_id": "t2",
        }, ensure_ascii=False, sort_keys=True)
        self.put("log/2026-12-06.jsonl", bad_row + "\n" + clean_row + "\n")
        self.put("not.txt", "normal içerik\n")
        self.commit_all("sızıntılı günlük")
        self.put("log/2026-12-06.jsonl", bad_row + "\n" + clean_row + "\n" + clean_row + "\n")
        self.put("not.txt", "güncel içerik\n")
        old_head = self.commit_all("ikinci gönderilmemiş commit")

        # Temizleme öncesi gönderim taraması engellenir.
        before = self.cli("--gonderilecek", code=1)
        self.assertFalse(before["ok"])

        # Metin çıktısı konumları basar, değerleri ASLA basmaz.
        stdout, stderr = self.cli("--temizle", json_out=False, code=0)
        self.assertIn("log/2026-12-06.jsonl:1", stdout)
        self.assertIn("github_token", stdout)
        self.assertIn("aws_access_key", stdout)
        self.assertIn("yedek dal:", stdout)
        self.assertNotIn(GH_TOK, stdout + stderr)
        self.assertNotIn(AWS_KEY, stdout + stderr)

        # Gönderilmiş commit aynı kalır ve yeni HEAD'in atasıdır.
        self.assertEqual(git(self.repo, "rev-parse", "origin/main").strip(), pushed_oid)
        new_head = git(self.repo, "rev-parse", "HEAD").strip()
        self.assertNotEqual(new_head, old_head)
        anc = subprocess.run(["git", "-C", str(self.repo), "merge-base", "--is-ancestor", pushed_oid, new_head])
        self.assertEqual(anc.returncode, 0)

        # Yedek dal eski HEAD'i tutar.
        branches = git(self.repo, "branch", "--format=%(refname:short)").splitlines()
        backups = [b for b in branches if b.startswith(gizlilik.BACKUP_PREFIX)]
        self.assertEqual(len(backups), 1, branches)
        self.assertEqual(git(self.repo, "rev-parse", backups[0]).strip(), old_head)

        # Çalışma ağacındaki log geçerli JSONL ve maskelenmiş, diğer dosya korunmuş.
        log_lines = (self.repo / "log/2026-12-06.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(log_lines), 3)
        parsed0 = json.loads(log_lines[0])
        self.assertIn("[GIZLI]", parsed0["path"])
        self.assertNotIn(GH_TOK, parsed0["path"])
        self.assertNotIn(AWS_KEY, parsed0["path"])
        self.assertEqual(json.loads(log_lines[1])["path"], "notes/ok.md")
        self.assertEqual((self.repo / "not.txt").read_text(encoding="utf-8"), "güncel içerik\n")

        # Yedek dal dururken bile gizlilik taraması artık TEMİZ.
        after_inc = self.cli("--gonderilecek", code=0)
        self.assertTrue(after_inc["ok"])
        after_full = self.cli(code=0)
        self.assertTrue(after_full["ok"])

    def test_refuses_dirty_working_tree(self):
        self.put("log/2026-12-06.jsonl", json.dumps({"path": GH_TOK}) + "\n")
        old_head = self.commit_all("sızıntı")
        self.put("untracked.txt", "kirli\n")
        stdout, stderr = self.cli("--temizle", json_out=False, code=2)
        self.assertIn("temiz değil", stderr)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), old_head)
        branches = git(self.repo, "branch", "--format=%(refname:short)").splitlines()
        self.assertEqual([b for b in branches if b.startswith(gizlilik.BACKUP_PREFIX)], [])

    def test_refuses_secret_in_pushed_history(self):
        self.put("log/2026-12-05.jsonl", json.dumps({"path": GH_TOK}) + "\n")
        self.commit_all("zaten gönderilmiş sızıntı")
        git(self.repo, "push", "-q", "origin", "main")
        self.put("log/2026-12-06.jsonl", json.dumps({"path": AWS_KEY}) + "\n")
        old_head = self.commit_all("yeni sızıntı")

        stdout, stderr = self.cli("--temizle", json_out=False, code=2)
        self.assertIn("gönderilmiş geçmişte", stderr)
        self.assertIn("log/2026-12-05.jsonl:1", stderr)
        self.assertNotIn(GH_TOK, stdout + stderr)
        self.assertNotIn(AWS_KEY, stdout + stderr)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), old_head)

    def test_refuses_without_remote_tracking_ref(self):
        git(self.repo, "checkout", "-qb", "yerel-dal")
        self.put("log/2026-12-06.jsonl", json.dumps({"path": GH_TOK}) + "\n")
        old_head = self.commit_all("sızıntı")
        _, stderr = self.cli("--temizle", json_out=False, code=2)
        self.assertIn("uzak izleme dalı bulunamadı", stderr)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), old_head)

    def test_refuses_detached_head(self):
        old_head = git(self.repo, "rev-parse", "HEAD").strip()
        git(self.repo, "checkout", "-q", "--detach", old_head)
        _, stderr = self.cli("--temizle", json_out=False, code=2)
        self.assertIn("ayrık HEAD", stderr)

    def test_non_log_secret_not_redacted_and_rescan_fails(self):
        self.put("log/2026-12-06.jsonl", json.dumps({"path": GH_TOK}) + "\n")
        self.put("baska.txt", f"anahtar: {AWS_KEY}\n")
        self.commit_all("iki sızıntı")

        res = self.cli("--temizle", json_out=True, code=1)
        self.assertFalse(res["ok"])
        self.assertEqual(res["rewritten_commits"], 1)
        self.assertIsNotNone(res["backup_branch"])
        self.assertEqual([s["path"] for s in res["redacted"]], ["log/2026-12-06.jsonl"])
        self.assertEqual([s["path"] for s in res["scan"]["secrets"]], ["baska.txt"])
        self.assertNotIn(GH_TOK, json.dumps(res, ensure_ascii=False))
        self.assertNotIn(AWS_KEY, json.dumps(res, ensure_ascii=False))
        # baska.txt değiştirilmemiş.
        self.assertIn(AWS_KEY, (self.repo / "baska.txt").read_text(encoding="utf-8"))

    def test_no_secrets_in_unpushed_commits_is_noop(self):
        self.put("log/2026-12-06.jsonl", json.dumps({"path": "notes/ok.md"}) + "\n")
        old_head = self.commit_all("temiz günlük")
        res = self.cli("--temizle", json_out=True, code=0)
        self.assertTrue(res["ok"])
        self.assertEqual(res["rewritten_commits"], 0)
        self.assertIsNone(res["backup_branch"])
        self.assertEqual(res["redacted"], [])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD").strip(), old_head)


if __name__ == "__main__":
    unittest.main()
