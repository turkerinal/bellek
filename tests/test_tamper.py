"""D14 değişmezliği kapı dışı yollardan da korunur: Bash/editör/betikle değişen authored kayıt
doctor'da hata, git'te commit dışı, Stop kancasında bir kez uyarı. Araçtan bağımsızdır."""

import json
import os
import subprocess
from unittest import mock

from bellek import audit, doctor, frontmatter, vcs
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft
from .test_vcs import ISOLATED, VcsCase, git


def tamper(path, **changes):
    meta, body = frontmatter.parse(path.read_text(encoding="utf-8"))
    meta.update(changes)
    path.write_text(frontmatter.dump(meta, body), encoding="utf-8", newline="")  # Bash `sed -i` eşdeğeri


class DoctorDetects(VaultCase):
    def test_non_semantic_field_change_detected_by_file_hash(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        p = self.root / r.path
        self.assertEqual(doctor.check(self.root, NOW)["info"]["tampered"], [])
        tamper(p, created="2020-01-01T00:00:00Z")  # anlamsal özet bunu görmezdi
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["tampered"], [r.path])
        self.assertFalse(rep["ok"])
        self.assertTrue(any("D14" in e for e in rep["errors"]))

    def test_legacy_log_without_file_hash_uses_content_hash(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        # 0.5.3 öncesi günlük satırı: file_sha256 yok.
        for lp in (self.root / "log").glob("????-??-??.jsonl"):
            rows = [json.loads(x) for x in lp.read_text(encoding="utf-8").splitlines() if x.strip()]
            for row in rows:
                row.pop("file_sha256", None)
            lp.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in rows), encoding="utf-8", newline="")
        self.assertEqual(doctor.check(self.root, NOW)["info"]["tampered"], [])
        tamper(self.root / r.path, text="Sunucu portu 22.")
        self.assertEqual(doctor.check(self.root, NOW)["info"]["tampered"], [r.path])

    def test_untouched_notes_never_flagged(self):
        self.w(draft("Bir."), draft("İki.", source={"type": "tool", "ref": "t:2"}),
               draft("Üç.", kind="task", extra={"state": "open"}))
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["tampered"], [])
        self.assertTrue(rep["ok"], rep["errors"])


class GitExcludesTampered(VcsCase):
    def test_modified_note_not_committed_other_changes_are(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        vcs.init(self.root, NOW)
        original = git(self.root, "show", f"HEAD:{r.path}")
        tamper(self.root / r.path, text="Sunucu portu 9999.")
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "x.md").write_text("# x\n", encoding="utf-8", newline="")
        res = vcs.commit(self.root, NOW, "karışık")
        self.assertTrue(res["committed"])
        self.assertEqual(res["tampered"], [r.path])
        self.assertEqual(git(self.root, "show", f"HEAD:{r.path}"), original, "tarih doğru sürümü tutar")
        self.assertIn("pinned/x.md", git(self.root, "ls-files"))
        self.assertEqual(vcs.tampered(self.root), [r.path])

    def test_deleted_note_not_committed_and_restorable(self):
        (r,) = self.w(draft("Silinmemesi gereken kayıt."))
        vcs.init(self.root, NOW)
        (self.root / r.path).unlink()
        self.assertEqual(vcs.commit(self.root, NOW, "x")["reason"], "tampered_only")
        self.assertIn(r.path, git(self.root, "ls-files"))
        subprocess.run(["git", "-C", str(self.root), "checkout", "--", r.path], check=True)
        self.assertEqual(vcs.tampered(self.root), [])
        self.assertTrue(doctor.check(self.root, NOW)["ok"])

    def test_new_note_is_not_tampering(self):
        vcs.init(self.root, NOW)
        self.w(draft("Yeni kayıt."))
        self.assertEqual(vcs.tampered(self.root), [])
        self.assertTrue(vcs.commit(self.root, NOW, "yeni")["committed"])


class StopWarnsOnce(VcsCase):
    def test_stop_notes_once_with_checkout_hint(self):
        # Uyarı turu sürdürmez (engelleme yok), yalnız not; şüpheli yol yine commit'lenmez.
        (r,) = self.w(draft("Sunucu portu 2222."))
        vcs.init(self.root, NOW)
        tamper(self.root / r.path, text="Sunucu portu 1.")
        out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "t"}, None, NOW))
        self.assertNotIn("decision", out)
        self.assertIn("commit --geri-al " + r.path, out["systemMessage"])
        again = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "t"}, None, NOW))
        self.assertNotIn(r.path, json.dumps(again), "aynı oturumda ikinci kez bildirilmez")
        n = [c for c in audit.read_counters(self.root) if c["name"] == "tamper_detected"]
        self.assertEqual(len(n), 1)
        head = git(self.root, "show", f"HEAD:{r.path}")
        self.assertIn("Sunucu portu 2222.", head)
        self.assertNotIn("Sunucu portu 1.", head, "elle değişiklik tarihe girmedi")

    def test_stop_hook_active_skips_tamper_check(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        vcs.init(self.root, NOW)
        tamper(self.root / r.path, text="X.")
        out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "u",
                                                           "stop_hook_active": True}, None, NOW))
        self.assertEqual(out, {})
