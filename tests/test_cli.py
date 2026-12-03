"""CLI uçtan uca: gerçek süreç, gerçek çıkış kodları, JSON çıktı sözleşmesi."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from .helpers import VaultCase

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


class Cli(VaultCase):
    def run_cli(self, *args, code=0, json_out=False):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])], capture_output=True,
                           text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout

    def test_full_lifecycle(self):
        out = self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2222.", "--source-type", "tool", "--ref", "cli:1",
                           "--entity", "sunucu", "--attribute", "port", "--tag", "ssh", json_out=True)
        a = out[0]["id"]
        b = self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2200.", "--source-type", "tool", "--ref", "cli:2",
                         "--entity", "sunucu", "--attribute", "port", json_out=True)[0]
        self.assertEqual(b["superseded"], [a])
        rec = self.run_cli("recall", "sunucu portu", json_out=True)
        self.assertEqual([h["id"] for h in rec["hits"]], [b["id"]])
        self.assertEqual(rec["candidates"], rec["returned"] + rec["omitted"])
        show = self.run_cli("show", a, json_out=True)
        self.assertEqual(show["derived"]["state"], "superseded")
        self.assertEqual(show["derived"]["superseded_by"], [b["id"]])
        self.run_cli("dispute", b["id"], "--reason", "yanlış ölçüm")
        self.assertEqual(self.run_cli("show", a, json_out=True)["derived"]["state"], "active")
        self.run_cli("restore", b["id"], "--reason", "doğruymuş")
        self.assertEqual(self.run_cli("show", b["id"], json_out=True)["derived"]["state"], "active")
        old = self.run_cli("recall", "sunucu portu", "--as-of", "2000-01-01T00:00:00Z", json_out=True)
        self.assertEqual(old["hits"], [])

    def _user_write(self, text, quote, *extra, code=0):
        return self.run_cli("write", "--kind", "preference", "--text", text, "--source-type", "user", "--authored-by", "user",
                            "--quote", quote, *extra, code=code, json_out=True)

    def test_user_authorship_quote_rules(self):
        from bellek import session
        from bellek.hosts import hook
        hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "cli-s1",
                                          "prompt": "bugün hava güzel; bundan sonra bana üstadım de"}, None, "2026-11-12T12:00:00Z")
        key = session.session_key("cli-s1")
        # Saldırı: tek kelimelik alıntıyla söylenmemiş iddia.
        (bad,) = self._user_write("Kullanıcı yarın İstanbul'a taşınıyor.", "hava", "--ref", f"oturum:{key}", code=3)
        self.assertEqual(bad["status"], "rejected")
        self.assertIn("çok kısa", bad["reason"])
        # Saldırı: gerçek söz ama metinle ilgisiz.
        (bad,) = self._user_write("Kullanıcı yarın İstanbul'a taşınıyor.", "bana üstadım de", "--ref", f"oturum:{key}", code=3)
        self.assertIn("örtüşmüyor", bad["reason"])
        # Saldırı: var olmayan oturum.
        (bad,) = self._user_write("Kullanıcıya üstadım diye hitap edilir.", "bana üstadım de", "--ref", "x",
                                  "--session", "000000000000", code=3)
        self.assertIn("oturum bulunamadı", bad["reason"])
        # Meşru: ref'teki oturum, --session ile ve hiç oturum verilmeden (etkin oturum).
        (ok,) = self._user_write("Kullanıcıya üstadım diye hitap edilir.", "bana üstadım de", "--ref", f"oturum:{key}")
        self.assertEqual(ok["status"], "written", ok)
        (ok,) = self._user_write("Hitap: üstadım.", "bana üstadım de", "--ref", "konusma", "--session", key)
        self.assertEqual(ok["status"], "written", ok)
        (ok,) = self._user_write("Üstadım diye hitap tercih edilir.", "bana üstadım de", "--ref", "konusma")
        self.assertEqual(ok["status"], "written", ok)

    def test_exit_codes(self):
        self.run_cli("write", "--kind", "fact", "--text", "x y z", "--source-type", "tool", "--ref", "", code=3)
        self.run_cli("write", "--kind", "uydurma", "--text", "x", "--source-type", "tool", "--ref", "a", code=2)
        self.run_cli("show", "2026-01-01-yok", code=1)

    def test_tasks_receipt_recap_views_prefs(self):
        self.run_cli("task", "add", "Fixture yaz", "--due", "2026-11-01", "--owner", "ajan", "--strict")
        tid = self.run_cli("task", "list", json_out=True)[0]["id"]
        self.run_cli("task", "set", tid, "--state", "blocked")
        tid2 = self.run_cli("task", "list", json_out=True)[0]["id"]
        self.run_cli("task", "done", tid2, code=3)
        self.run_cli("task", "done", tid2, "--evidence", "README.md")
        self.assertEqual(self.run_cli("task", "list", json_out=True), [])
        self.assertEqual(self.run_cli("task", "list", "--all", json_out=True)[0]["task_state"], "done")
        (self.root / "x.py").write_text("print(1)\n")
        self.run_cli("receipt", "--summary", "İş bitti\nayrıntı", "--ref", "x.py", "--learned", "Kanıtla kapat")
        recap = self.run_cli("recap", "--days", "3650", json_out=True)
        self.assertTrue(any(r["kind"] == "episode" and r["text"] == "İş bitti" for r in recap))
        self.run_cli("receipt", "--summary", "olmayan", "--ref", "yok.py", code=2)
        self.assertGreater(self.run_cli("views", json_out=True)["pages"], 3)
        self.assertEqual(self.run_cli("prefs", "ekonomik", json_out=True)["card_chars"], 1200)

    def test_doctor_status_backup_canary_export(self):
        self.run_cli("write", "--kind", "decision", "--text", "Vault tabanı seçildi.", "--source-type", "tool", "--ref", "cli:k")
        self.run_cli("write", "--kind", "preference", "--text", "Kısa yanıt sever.", "--source-type", "tool", "--ref", "cli:p")
        self.assertTrue(self.run_cli("doctor", json_out=True)["ok"])
        self.assertIn("counters", self.run_cli("status", json_out=True))
        self.run_cli("write", "--kind", "fact", "--text", "x" * 600, "--source-type", "tool", "--ref", "cli:uzun", code=3)
        st = self.run_cli("status", json_out=True)
        self.assertEqual(st["write_rejected_by_code"], {"text_too_long": 1})
        self.assertIn("write_rejected: 1 (text_too_long 1)", self.run_cli("status"))
        arc = self.tmp / "y.tar.gz"
        self.run_cli("backup", "--out", str(arc))
        res = self.run_cli("canary", str(arc), "--target", str(self.tmp / "geri"), json_out=True)
        self.assertEqual(res["verdict"], "green")
        lines = [json.loads(x) for x in self.run_cli("export").splitlines()]
        self.assertEqual(len(lines), 2)

    def test_gate_and_projects(self):
        self.run_cli("gate", "notes/2026/11/a.md", code=1)
        self.run_cli("gate", "scratch.md")
        self.run_cli("projects", "add", "proje-a", "--path", str(self.tmp / "a"))
        self.assertIn("proje-a", self.run_cli("projects", "list", json_out=True))

    def test_index_rebuild_status(self):
        self.run_cli("write", "--kind", "fact", "--text", "İndeks testi.", "--source-type", "tool", "--ref", "cli:i")
        self.assertEqual(self.run_cli("index", "rebuild", json_out=True)["indexed"], 1)
        st = self.run_cli("index", "status", json_out=True)
        self.assertEqual(st["notes"], st["disk"])


if __name__ == "__main__":
    unittest.main()
