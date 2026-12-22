"""Yazma yolu: Ö1, Ö2, Ö3, Ö8, D3, D14, determinizm, çökme matrisi."""

import hashlib
import json
import multiprocessing as mp
import os
import unittest
from pathlib import Path

from bellek import audit, doctor, frontmatter, index, inject, recall, textnorm, vault
from bellek.locking import LockBusy, WriteLock

from .helpers import NOW, VaultCase, draft, src


class Determinism(VaultCase):
    def test_now_is_required(self):
        with self.assertRaises(TypeError):
            vault.write(self.root, [draft("saat yok")], turn_id="t")  # type: ignore[call-arg]

    def test_same_input_same_bytes(self):
        other = vault.init_vault(self.tmp / "v2")
        (a,) = self.w(draft("Aynı girdi aynı dosyayı üretir."))
        (b,) = vault.write(other, [draft("Aynı girdi aynı dosyayı üretir.")], now=NOW, turn_id="t")
        self.assertEqual(a.id, b.id)
        self.assertEqual((self.root / a.path).read_bytes(), (other / b.path).read_bytes())

    def test_bad_now_format(self):
        with self.assertRaises(ValueError):
            vault.write(self.root, [draft("x y z")], now="dün", turn_id="t")


class Integrity(VaultCase):
    def test_n_writes_n_files_and_dedupe(self):  # Ö1'
        texts = [f"Kayıt numarası {i} bağımsız bir iddiadır." for i in range(20)]
        res = self.w(*[draft(t) for t in texts])
        self.assertTrue(all(r.status == "written" for r in res))
        self.assertEqual(len(self.notes()), 20)
        (again,) = self.w(draft(texts[3]))
        self.assertEqual(again.status, "noop")
        self.assertEqual(len(self.notes()), 20)
        logged = [r for r in audit.iter_log(self.root) if r.get("op") == "write"]
        self.assertEqual(len(logged), 20)
        for row in logged:
            for k in audit.LOG_REQUIRED:
                self.assertTrue(row.get(k), k)

    def test_supersede_never_touches_old_file(self):  # D14
        (a,) = self.w(draft("Hitap üstadım.", kind="preference", entity="kullanici", attribute="hitap"))
        before = hashlib.sha256((self.root / a.path).read_bytes()).hexdigest()
        (b,) = self.w(draft("Hitap hocam.", kind="preference", entity="kullanici", attribute="hitap"))
        self.assertEqual(b.superseded, [a.id])
        self.assertEqual(hashlib.sha256((self.root / a.path).read_bytes()).hexdigest(), before)
        conn = index.connect(self.root)
        st = index.validity(conn)
        conn.close()
        self.assertEqual(st[a.id], "superseded")
        self.assertEqual(st[b.id], "active")

    def test_chain_does_not_revive(self):
        ids = [self.w(draft(f"Sürüm {i} geçerli.", entity="urun", attribute="surum"))[0].id for i in range(3)]
        conn = index.connect(self.root)
        st = index.validity(conn)
        conn.close()
        self.assertEqual([st[i] for i in ids], ["superseded", "superseded", "active"])

    def test_dispute_revives_previous(self):
        a = self.w(draft("Port 8080.", entity="srv", attribute="port"))[0].id
        b = self.w(draft("Port 9090.", entity="srv", attribute="port"))[0].id
        self.w(vault.Draft(kind="decision", text=f"{b} yanlış", source=src(),
                           extra={"action": "dispute", "target": b, "reason_code": "wrong"}))
        conn = index.connect(self.root)
        st = index.validity(conn)
        conn.close()
        self.assertEqual(st[b], "disputed")
        self.assertEqual(st[a], "active")

    def test_no_source_rejected(self):  # D3
        for bad in ({"type": "tool", "ref": ""}, {"type": "tool", "ref": "memory://agent/remember"},
                    {"type": "user", "ref": "conv:1"}, {"type": "url", "ref": "ftp://x"}):
            (r,) = self.w(vault.Draft(kind="fact", text="kaynak testi yapılır", source=bad))
            self.assertEqual(r.status, "rejected", bad)
        self.assertEqual(self.notes(), [])

    def test_file_quote_must_exist(self):
        (self.root / "k.md").write_text("Gerçek satır burada.\n", encoding="utf-8", newline="")
        (ok,) = self.w(draft("dosya kaynaklı", source={"type": "file", "ref": "k.md", "quote": "Gerçek satır burada."}))
        (bad,) = self.w(draft("dosya kaynaklı iki", source={"type": "file", "ref": "k.md", "quote": "Olmayan satır"}))
        self.assertEqual(ok.status, "written")
        self.assertIn("quote_not_found", bad.reason)
        self.assertIn("kelimesi kelimesine", bad.reason)  # S-68: eylem ipucu

    def test_source_missing_keeps_record_lowers_score(self):  # Ö3'
        (self.root / "k1.md").write_text("Zeplin hızı ölçüldü.\n", encoding="utf-8", newline="")
        (self.root / "k2.md").write_text("Zeplin hızı ölçüldü.\n", encoding="utf-8", newline="")
        a = self.w(draft("Zeplin hızı saatte 120 km.", source={"type": "file", "ref": "k1.md", "quote": "Zeplin hızı ölçüldü."}))[0]
        b = self.w(draft("Zeplin hızı saatte 120 km.", source={"type": "file", "ref": "k2.md", "quote": "Zeplin hızı ölçüldü."}))[0]
        n_before = len(self.notes())
        (self.root / "k1.md").unlink()
        index.catch_up(self.root, NOW)
        self.assertEqual(len(self.notes()), n_before)
        res = recall.search(self.root, "zeplin hızı", scope="global", now=NOW, log=False)
        scores = {h.id: h for h in res.hits}
        self.assertEqual(scores[a.id].source_status, "missing")
        self.assertLess(scores[a.id].score, scores[b.id].score)
        self.assertLess(scores[a.id].confidence, scores[b.id].confidence)

    def test_explicit_supersede_same_text_is_not_echo(self):
        # Karta enjekte edilmiş açık iş `task done` ile kapatılabilmeli: aynı metin + açık supersedes.
        (a,) = self.w(draft("Enjekte edilmiş iş burada."))
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [(a.id, "Enjekte edilmiş iş burada.")], {a.id: "Enjekte edilmiş iş burada."})
        conn.close()
        d = draft("Enjekte edilmiş iş burada.")
        d.supersedes = [a.id]
        d.source = {"type": "tool", "ref": "bellek-cli:task-done:" + a.id}
        (r,) = self.w(d)
        self.assertEqual(r.status, "written", r.reason)
        (again,) = self.w(draft("Enjekte edilmiş iş burada.", source={"type": "tool", "ref": "baska"}))
        self.assertNotEqual(again.status, "written", "supersedes olmadan yankı kuralı sürer")

    def test_injection_echo_rejected(self):  # Ö8'
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [("x", "Enjekte edilmiş cümle burada.")], {"x": "Enjekte edilmiş cümle burada."})
        conn.close()
        (r,) = self.w(draft("Enjekte edilmiş cümle burada."))
        self.assertEqual(r.status, "rejected")
        self.assertIn("injection_echo", r.reason)
        self.assertEqual(self.notes(), [])
        (later,) = vault.write(self.root, [draft("Enjekte edilmiş cümle burada.")], now="2026-11-14T12:00:00Z", turn_id="t")
        self.assertEqual(later.status, "written", "24 saat penceresi dışında meşru yazım geçer")

    def test_existing_record_reinjected_then_rewritten_is_noop(self):
        (a,) = self.w(draft("Zaten kayıtlı ve enjekte edilmiş cümle."))
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [(a.id, "x")], {a.id: "Zaten kayıtlı ve enjekte edilmiş cümle."})
        conn.close()
        (r,) = self.w(draft("Zaten kayıtlı ve enjekte edilmiş cümle."))
        self.assertEqual(r.status, "noop", "aynı kaydın yeniden yazımı yankı değil, no-op'tur")

    def test_same_claim_other_source_after_injection(self):
        (self.root / "k1.md").write_text("Hitap üstadım.\n", encoding="utf-8", newline="")
        (self.root / "k2.md").write_text("Hitap üstadım.\n", encoding="utf-8", newline="")
        (a,) = self.w(draft("Hitap üstadım.", kind="preference", authored_by="import",
                            source={"type": "file", "ref": "k1.md", "quote": "Hitap üstadım."}))
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [(a.id, "x")], {a.id: "Hitap üstadım."})
        conn.close()
        (imp,) = self.w(draft("Hitap üstadım.", kind="preference", authored_by="import",
                              source={"type": "file", "ref": "k2.md", "quote": "Hitap üstadım."}))
        self.assertEqual((imp.status, imp.id), ("noop", a.id), "içe aktarılan aynı iddia: no-op, yankı reddi değil")
        (ag,) = self.w(draft("Hitap üstadım.", kind="preference", source={"type": "tool", "ref": "x:2"}))
        self.assertEqual(ag.status, "noop", "enjekte edilmiş ve zaten kayıtlı iddia: no-op")
        (other,) = self.w(draft("Hitap üstadım.", kind="preference", scope="proje-x", authored_by="import",
                                source={"type": "file", "ref": "k2.md", "quote": "Hitap üstadım."}))
        self.assertEqual(other.status, "written", "başka kapsamda aynı metin ayrı kayıttır")

    def test_secret_rejected(self):
        (r,) = self.w(draft("token " + "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789 kullan"))
        self.assertIn("secret_detected", r.reason)

    def test_reject_counter_identifies_record_without_text(self):
        # write_rejected yalnız kodu tutuyordu: hangi kaydın reddedildiği bulunamıyordu (0.6.6).
        secret = "token " + "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789 kullan"
        (r,) = vault.write(self.root, [draft(secret)], now=NOW, turn_id="tur-ret")
        self.assertEqual(r.status, "rejected")
        rows = [c for c in audit.read_counters(self.root) if c["name"] == "write_rejected"]
        self.assertEqual(len(rows), 1)
        lab = rows[0]["labels"]
        self.assertEqual((lab["code"], lab["turn"], lab["kind"], lab["chars"]), ("secret_detected", "tur-ret", "fact", len(secret)))
        self.assertEqual(lab["text_sha"], textnorm.norm_text_hash(secret)[:16])
        raw = "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "log").glob("counters*.jsonl"))
        self.assertNotIn("ghp_", raw, "reddedilen metin (gizli bilgi) sayaca sızmamalı")

    def test_private_stripped(self):
        (r,) = self.w(draft("Toplantı notu <private>maaş 100k</private> tamam.", body="Gövde <private>gizli</private>"))
        txt = (self.root / r.path).read_text(encoding="utf-8")
        self.assertNotIn("maaş", txt)
        self.assertNotIn("gizli", txt)

    def test_user_authorship_requires_verification(self):
        (r,) = self.w(vault.Draft(kind="preference", text="Mavi sever.", source={"type": "user", "ref": "conv:1", "quote": "mavi severim"},
                                  authored_by="user"))
        self.assertIn("user_unverified", r.reason)
        # S-68: ret iletisi doğru komutu da söyler (ajan tahmin etmesin)
        self.assertIn("--authored-by agent", r.reason)
        self.assertIn("--source-type file", r.reason)

    def test_derived_fields_rejected(self):
        (r,) = self.w(draft("güven yazmaya çalışır", extra={"confidence": 0.99}))
        self.assertEqual(r.status, "rejected")

    def test_text_cap(self):
        (r,) = self.w(draft("a " * 400))
        self.assertIn("text_too_long", r.reason)


def _parallel_writer(root: str, i: int, q) -> None:
    try:
        res = vault.write(Path(root), [draft(f"Paralel yazma {i} benzersiz içerik.")], now=NOW, turn_id=f"p{i}")
        q.put(("ok", res[0].status))
    except LockBusy:
        q.put(("busy", None))


class ParallelWrite(VaultCase):  # Ö2'
    def test_eight_parallel_writes(self):
        q = mp.Queue()
        procs = [mp.Process(target=_parallel_writer, args=(str(self.root), i, q)) for i in range(8)]
        for p in procs:
            p.start()
        for p in procs:
            p.join(30)
        out = [q.get(timeout=5) for _ in procs]
        ok = sum(1 for s, _ in out if s == "ok")
        busy = sum(1 for s, _ in out if s == "busy")
        self.assertEqual(ok + busy, 8)
        self.assertEqual(len(self.notes()), ok, "her başarılı yazma tam bir dosya; kayıp yok")
        self.assertEqual(list((self.root / "notes").rglob(".*.tmp")), [], "yarım tmp yok")
        conflicts = sum(c["value"] for c in audit.read_counters(self.root) if c["name"] == "lock_conflict")
        self.assertEqual(conflicts, busy)
        for p in self.notes():
            frontmatter.parse(p.read_text(encoding="utf-8"))  # kısmi dosya yok

    def test_lock_busy_is_explicit(self):
        with WriteLock(self.root / ".locks" / "write.lock"):
            pid = os.fork() if hasattr(os, "fork") else None
            if pid == 0:
                try:
                    vault.write(self.root, [draft("kilit yarışı testi")], now=NOW, turn_id="t")
                    os._exit(0)
                except LockBusy:
                    os._exit(75)
            if pid:
                _, status = os.waitpid(pid, 0)
                self.assertEqual(os.waitstatus_to_exitcode(status), 75)
        self.assertEqual(self.notes(), [])

    def test_retry_succeeds_after_release(self):
        res = vault.write_retry(self.root, [draft("yeniden deneme yazısı")], now=NOW, turn_id="t")
        self.assertEqual(res[0].status, "written")

    def test_stale_owner_reported(self):
        lock = self.root / ".locks" / "write.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps({"pid": 999999, "boot_id": "baska-boot"}), encoding="utf-8", newline="")
        self.w(draft("ölü sahip sonrası yazma"))
        names = [c["name"] for c in audit.read_counters(self.root)]
        self.assertIn("lock_recovered", names)


class CrashMatrix(VaultCase):
    def test_file_without_log_is_orphan_not_deleted(self):
        (r,) = self.w(draft("Yetim testi için kayıt."))
        p = self.root / r.path
        orphan = p.with_name("2026-11-12-yetim-kayit.md")
        meta, body = frontmatter.parse(p.read_text(encoding="utf-8"))
        meta["id"] = orphan.stem
        meta["text"] = "Yetim kayıt."
        orphan.write_text(frontmatter.dump(meta, "Yetim kayıt."), encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertIn(orphan.relative_to(self.root).as_posix(), rep["info"]["orphans"])
        self.assertTrue(orphan.exists())

    def test_half_tmp_cleaned_only_by_fix_safe(self):
        d = self.root / "notes" / "2026" / "11"
        d.mkdir(parents=True, exist_ok=True)
        t = d / ".x.md.1.tmp"
        t.write_text("yarım", encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("tmp" in w for w in rep["warnings"]))
        self.assertTrue(t.exists())
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertFalse(t.exists())

    def test_index_deleted_rebuilds_same(self):
        for i in range(10):
            self.w(draft(f"Yeniden kurma kaydı {i} konusu bulut."))
        r1 = recall.search(self.root, "yeniden kurma bulut", scope="global", now=NOW, log=False)
        index.db_path(self.root).unlink()
        index.rebuild(self.root, NOW)
        r2 = recall.search(self.root, "yeniden kurma bulut", scope="global", now=NOW, log=False)
        self.assertEqual([h.id for h in r1.hits], [h.id for h in r2.hits])
        self.assertEqual([round(h.score, 9) for h in r1.hits], [round(h.score, 9) for h in r2.hits])


if __name__ == "__main__":
    unittest.main()
