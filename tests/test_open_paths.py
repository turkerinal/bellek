"""Kapsam ölçümünde (trace) hiç çalışmadığı görülen yollar ve açık kalan noktalar.

Her sınıfın notu, hangi satırı/davranışı kapsadığını söyler. Ölçüm: 0.4.9, %90,3 satır kapsamı.
"""

import json
import multiprocessing
import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, gate, index, locking, session, vault
from bellek.hosts import hook
from bellek.locking import LockBusy, WriteLock

from .helpers import NOW, VaultCase, draft


def hook_run(root, payload, host="claude"):
    return hook.handle(host, root, payload, None, NOW)


def counter_total(root, name):
    return sum(c["value"] for c in audit.read_counters(root) if c["name"] == name)


# ---------------------------------------------------------------- kilit: yeniden deneme (vault.py:200-204)

class RetryUnderContention(VaultCase):
    """Eski `test_retry_succeeds_after_release` kilidi hiç tutmuyordu: döngü hiç koşmuyordu."""

    def test_retry_waits_for_release(self):
        lock = WriteLock(self.root / ".locks" / "write.lock")
        lock.__enter__()
        t = threading.Timer(0.3, lambda: lock.__exit__(None, None, None))
        t.start()
        t0 = time.monotonic()
        res = vault.write_retry(self.root, [draft("Kilit bırakılınca yazılan kayıt.")], now=NOW, turn_id="t",
                                attempts=30, base_delay=0.05)
        t.join()
        self.assertEqual(res[0].status, "written")
        self.assertGreaterEqual(time.monotonic() - t0, 0.25, "kilit tutulurken yazmamalı")
        self.assertGreaterEqual(counter_total(self.root, "lock_conflict"), 1, "her kayıp tur sayılır")

    def test_retry_exhausted_raises(self):
        with WriteLock(self.root / ".locks" / "write.lock"):
            with self.assertRaises(LockBusy):
                vault.write_retry(self.root, [draft("Hiç yazılamayacak kayıt.")], now=NOW, turn_id="t",
                                  attempts=3, base_delay=0.001)
        self.assertEqual(counter_total(self.root, "lock_conflict"), 3)
        self.assertEqual(self.notes(), [])


# ---------------------------------------------------------------- kilit: ölü sahip (locking._pid_alive)

class LockOwnerRecovery(VaultCase):
    """Mevcut test yalnız farklı boot_id'yi deniyordu; aynı açılışta pid kontrolü hiç koşmuyordu."""

    def _owner(self, pid):
        p = self.root / ".locks" / "write.lock"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"pid": pid, "boot_id": locking.boot_id()}), encoding="utf-8", newline="")
        return p

    def _dead_pid(self):
        ctx = multiprocessing.get_context("spawn")
        pr = ctx.Process(target=time.sleep, args=(0,))
        pr.start()
        pr.join()
        return pr.pid

    def test_same_boot_dead_pid_recovered(self):
        with WriteLock(self._owner(self._dead_pid())) as lk:
            self.assertTrue(lk.recovered)

    def test_same_boot_alive_pid_not_recovered(self):
        # Sahip canlı ama kilidi bırakmış (temiz çıkış öncesi kesinti): kurtarma sayılmaz.
        with WriteLock(self._owner(os.getpid())) as lk:
            self.assertFalse(lk.recovered)

    @unittest.skipIf(os.geteuid() == 0 if hasattr(os, "geteuid") else True, "root için PermissionError yok")
    def test_foreign_alive_pid_permission_error_is_alive(self):
        self.assertTrue(locking._pid_alive(1))  # init: başka kullanıcı → PermissionError → canlı

    def test_garbage_owner_counts_as_recovered(self):
        p = self.root / ".locks" / "write.lock"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"\xff\xfe bozuk")
        with WriteLock(p) as lk:
            self.assertTrue(lk.recovered)
        self.assertFalse(locking._pid_alive(0))
        self.assertFalse(locking._pid_alive(-5))

    def test_clean_exit_clears_owner(self):
        p = self.root / ".locks" / "write.lock"
        with WriteLock(p):
            if os.name != "nt":  # Windows bayt kilidi zorunludur: kilitli bayt tutulurken okunamaz
                self.assertIn(str(os.getpid()), p.read_text(encoding="utf-8"))
        self.assertEqual(p.read_text(encoding="utf-8"), "")


# ---------------------------------------------------------------- atomik yazım (vault.py:111-128)

class AtomicWrite(VaultCase):
    def test_existing_target_untouched_and_no_tmp_left(self):
        p = self.root / "notes" / "2026" / "11" / "x.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("özgün\n", encoding="utf-8", newline="")
        with self.assertRaises(FileExistsError):
            vault._atomic_write_new(p, "yeni\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "özgün\n")
        self.assertEqual(list(p.parent.glob(".*.tmp")), [])

    def test_leftover_tmp_from_crash_does_not_block_writes(self):
        # Çökmüş bir yazımın bıraktığı tmp, pid yeniden kullanılınca O_EXCL ile her yazmayı düşürmemeli.
        p = self.root / "notes" / "2026" / "11" / "y.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        (p.parent / f".{p.name}.{os.getpid()}.tmp").write_text("yarım", encoding="utf-8", newline="")
        vault._atomic_write_new(p, "tam\n")
        self.assertEqual(p.read_text(encoding="utf-8"), "tam\n")


# ---------------------------------------------------------------- kanca: [kaydetme] ve Stop korumaları

class HookOptOutAndStop(VaultCase):
    def test_opt_out_silences_capture_stop_and_episode(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        sid = "gizli"
        out = json.loads(hook_run(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid,
                                              "prompt": "sunucu portu nedir [kaydetme] parolam abc123xyz"}))
        self.assertEqual(out, {}, "opt-out turunda bağlam enjekte edilmez")
        self.assertFalse(session.quote_in_prompts(self.root, "parolam abc123xyz"), "mesaj yakalanmaz")
        hook_run(self.root, {"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Edit",
                             "tool_input": {"file_path": "/tmp/a.py"}})
        self.assertEqual(json.loads(hook_run(self.root, {"hook_event_name": "Stop", "session_id": sid})), {})
        before = len(self.notes())
        hook_run(self.root, {"hook_event_name": "SessionEnd", "session_id": sid})
        self.assertEqual(len(self.notes()), before, "opt-out oturumda otomatik episode yazılmaz")

    def _edited(self, sid):
        hook_run(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "bir iş yap"})
        hook_run(self.root, {"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Edit",
                             "tool_input": {"file_path": "/tmp/b.py"}})

    def test_stop_hook_active_never_blocks(self):
        self._edited("aktif")
        out = json.loads(hook_run(self.root, {"hook_event_name": "Stop", "session_id": "aktif", "stop_hook_active": True}))
        self.assertEqual(out, {}, "Stop kancası kendi devamında yeniden engellerse döngü olur")

    def test_sessionless_write_after_start_counts_hook_write_does_not(self):
        self._edited("s2")
        # Kancanın kendi yazımı (authored_by=hook) "ajan kaydetti" sayılmaz.
        vault.write(self.root, [draft("Kanca yazımı.", authored_by="hook")], now=NOW, turn_id="h")
        self.assertEqual(json.loads(hook_run(self.root, {"hook_event_name": "Stop", "session_id": "s2"}))["decision"], "block")
        self._edited("s3")
        # --session verilmeden yazılan ajan kaydı, oturum başladıktan sonraysa sayılır.
        vault.write(self.root, [draft("Oturumsuz ajan kaydı.")], now=NOW, turn_id="a")
        self.assertEqual(json.loads(hook_run(self.root, {"hook_event_name": "Stop", "session_id": "s3"})), {})

    def test_non_claude_host_stop_is_informational(self):
        self._edited("oc")
        out = hook.handle("hermes", self.root, {"hook_event_name": "Stop", "session_id": "oc"}, None, NOW)
        self.assertIn("no memory record was written", out)


# ---------------------------------------------------------------- serbest belge: YAML frontmatter (index._doc_meta)

class DocYamlFrontmatter(VaultCase):
    def test_yaml_title_scope_pin_and_generated(self):
        d = self.root / "Notlar"
        d.mkdir()
        (d / "a.md").write_text('---\ntitle: "Mavi Pusula"\nscope: kariyer\npin: true\n  girintili: yok\n- liste\n---\n'
                                "Görüşme cuma günü.\n", encoding="utf-8", newline="")
        (d / "b.md").write_text("---\ngenerated: true\n---\nüretilmiş görünüm\n", encoding="utf-8", newline="")
        (d / "c.md").write_text("---\nscope: GEÇERSİZ KAPSAM\n---\n# Başlıklı\ngövde\n", encoding="utf-8", newline="")
        index.rebuild(self.root, NOW)
        conn = index.connect(self.root)
        try:
            rows = {r["path"]: r for r in conn.execute("SELECT * FROM notes_meta WHERE kind='doc'")}
        finally:
            conn.close()
        a = rows["Notlar/a.md"]
        self.assertEqual((a["text"], a["scope"], a["pinned"]), ("Mavi Pusula", "kariyer", 1))
        self.assertNotIn("Notlar/b.md", rows, "generated: true belge indekslenmez")
        c = rows["Notlar/c.md"]
        self.assertEqual((c["text"], c["scope"]), ("Başlıklı", "global"))


# ---------------------------------------------------------------- kapı: büyük/küçük harf (macOS, Windows)

class GateCaseInsensitive(VaultCase):
    """Büyük/küçük harf duyarsız dosya sisteminde `NOTES/x.md` aynı dosyadır; kapı geçirmemeli."""

    VARIANTS = ("NOTES/2026/11/x.md", "Notes/x.md", "Policy.JSON", "agents.md", ".Claude/settings.json")

    def test_case_variants_denied_on_case_insensitive_fs(self):
        with mock.patch.object(gate, "case_insensitive_fs", return_value=True):
            for t in self.VARIANTS:
                self.assertFalse(gate.decide(self.root, "policy", {"target": t}).permit, t)
            self.assertTrue(gate.decide(self.root, "policy", {"target": "notlar/x.md"}).permit)

    def test_case_sensitive_fs_no_false_positive(self):
        # Linux: kullanıcının kendi `Notes/` ya da `Projects/` klasörü vault'un notes/ dizini değildir.
        if not sys.platform.startswith("linux"):
            self.skipTest("NTFS/APFS varsayılan olarak harf duyarsız")
        self.assertFalse(gate.case_insensitive_fs(self.root), "test ortamı harf duyarlı olmalı")
        self.assertTrue(gate.decide(self.root, "policy", {"target": "Notes/x.md"}).permit)
        self.assertFalse(gate.decide(self.root, "policy", {"target": "notes/x.md"}).permit)

    def test_detection_on_real_case_insensitive_marker(self):
        # Duyarsız FS taklidi: büyük harfli işaret de var → algılanır.
        (self.root / ".BELLEK-VAULT").write_text("1\n", encoding="utf-8", newline="")
        self.assertTrue(gate.case_insensitive_fs(self.root))


# ---------------------------------------------------------------- oturum durumu: eşzamanlı kancalar

def _post_edits(root, sid, worker, n, q):
    try:
        for j in range(n):
            hook.handle("claude", Path(root), {"hook_event_name": "PostToolUse", "session_id": sid, "tool_name": "Edit",
                                               "tool_input": {"file_path": f"/tmp/w{worker}-{j}.py"}}, None, NOW)
        q.put("ok")
    except Exception as e:  # noqa: BLE001 — test süreci: hata ana sürece iletilir
        q.put(f"err:{type(e).__name__}:{e}")


class ConcurrentHookState(VaultCase):
    """Paralel araç çağrıları paralel PostToolUse üretir; yükle-değiştir-kaydet yarışında düzenleme kaybolmamalı."""

    def test_parallel_post_tool_use_loses_no_edit(self):
        index.rebuild(self.root, NOW)
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        workers, n = 6, 8
        ps = [ctx.Process(target=_post_edits, args=(str(self.root), "par", w, n, q)) for w in range(workers)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(60)
        self.assertEqual(sorted(q.get(timeout=5) for _ in ps), ["ok"] * workers)
        edits = session.load(self.root, session.session_key("par"))["edits"]
        self.assertEqual(len(edits), workers * n, f"kayıp düzenleme: {workers * n - len(edits)}")


if __name__ == "__main__":
    unittest.main()
