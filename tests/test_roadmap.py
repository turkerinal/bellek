"""Yol haritası (docs/BRAINSTORM-2026-11-15-iki-model.md — v0.105.1 git geçmişinde — Opus denetimli ilk 6) maddelerinin testleri:
N0 kalıcı recall telemetrisi, M22 şema kapısı, M4-ASSERT kart bütçe baskısı."""

import json
import sqlite3
from unittest import mock

from bellek import doctor, frontmatter, index, inject, recall, schema, vault
from bellek import constants as C
from tests.helpers import NOW, VaultCase, draft


def _log_rows(root):
    conn = index.connect(root)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM recall_log ORDER BY rowid")]
    finally:
        conn.close()


def _allow_raw(root):
    p = root / "policy.json"
    pol = json.loads(p.read_text(encoding="utf-8"))
    pol["telemetry"] = {"recall_query_text": True}
    p.write_text(json.dumps(pol), encoding="utf-8", newline="")


# ---------------------------------------------------------------- N0: kalıcı recall telemetrisi

class RecallTelemetry(VaultCase):
    def setUp(self):
        super().setUp()
        (self.n,) = self.w(draft("Sunucu portu 2222 olarak ayarlandı."))

    def test_default_keeps_hash_terms_not_raw_text(self):
        recall.search(self.root, "sunucu portu", scope="projx", now=NOW, session="s1", mode="explicit")
        (r,) = _log_rows(self.root)
        self.assertEqual(r["query"], "")  # ham prompt varsayılan olarak saklanmaz
        self.assertEqual(r["query_hash"], index.query_hash("sunucu portu"))
        self.assertTrue(r["terms"])
        self.assertEqual((r["scope"], r["mode"], r["reason"], r["hit_ids"]), ("projx", "explicit", "ok", self.n.id))

    def test_same_query_same_hash(self):
        for q in ("sunucu portu", "sunucu   portu"):
            recall.search(self.root, q, scope="global", now=NOW)
        a, b = _log_rows(self.root)
        self.assertEqual(a["query_hash"], b["query_hash"])

    def test_raw_text_only_with_user_policy(self):
        _allow_raw(self.root)
        recall.search(self.root, "sunucu portu", scope="global", now=NOW)
        self.assertEqual(_log_rows(self.root)[0]["query"], "sunucu portu")

    def test_secret_in_query_keeps_no_terms(self):
        recall.search(self.root, "anahtar ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8", scope="global", now=NOW)
        r = _log_rows(self.root)[0]
        self.assertEqual(r["terms"], "")
        self.assertEqual(r["query"], "")
        self.assertTrue(r["query_hash"].startswith("sha256:"))

    def test_survives_rebuild(self):
        for q in ("sunucu portu", "zzqx plmo"):
            recall.search(self.root, q, scope="global", now=NOW)
        before = _log_rows(self.root)
        index.rebuild(self.root, NOW)
        self.assertEqual(_log_rows(self.root), before)

    def test_old_format_rows_are_migrated_and_scrubbed(self):
        # 0.12 indeksi: yalnız ham `query` sütunu, sürüm 5. Yükseltme telemetriyi taşır, ham metni siler.
        conn = index.connect(self.root)
        conn.execute("DROP TABLE recall_log")
        conn.execute("CREATE TABLE recall_log(ts TEXT, session TEXT, query TEXT, candidates INTEGER, returned INTEGER, "
                     "omitted_budget INTEGER, omitted_threshold INTEGER, top_score REAL, duration_ms REAL, reason TEXT)")
        conn.execute("INSERT INTO recall_log VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (NOW, "s", "gizli proje planı sunucu", 3, 0, 0, 3, None, 1.0, "below_threshold"))
        conn.execute("UPDATE meta SET value='5' WHERE key='version'")
        conn.commit()
        conn.close()
        with mock.patch("sys.stderr"):
            (r,) = _log_rows(self.root)
        self.assertEqual(r["query"], "")
        self.assertEqual(r["query_hash"], index.query_hash("gizli proje planı sunucu"))
        self.assertIn("sunuc", r["terms"].split())
        self.assertEqual((r["candidates"], r["reason"]), (3, "below_threshold"))
        raw = (self.root / ".index" / "index.db").read_bytes()
        self.assertNotIn("gizli proje planı".encode("utf-8"), raw.replace(b"\x00", b""))

    def test_row_cap(self):
        real = C.get

        def fake(name):
            return 3 if name == "recall_log_max_rows" else real(name)
        with mock.patch.object(C, "get", side_effect=fake):
            for i in range(6):
                recall.search(self.root, f"sorgu{i} sunucu", scope="global", now=NOW)
        rows = _log_rows(self.root)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[-1]["query_hash"], index.query_hash("sorgu5 sunucu"))


# ---------------------------------------------------------------- M22: şema kapısı

class SchemaGate(VaultCase):
    def _future_note(self, nid="2026-11-12-yeni-semali-kayit", sv=2):
        meta = {"id": nid, "kind": "fact", "scope": "global", "text": "Yeni şemayla yazılmış kayıt.", "status": "active",
                "created": NOW, "valid_from": NOW, "turn_id": "t", "authored_by": "agent", "supersedes": [],
                "source": {"type": "tool", "ref": "x", "hash": "sha256:00"}, "schema": sv, "yeni_alan": {"a": 1}}
        p = self.root / "notes" / "2026" / "11" / f"{nid}.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(frontmatter.dump(meta, ""), encoding="utf-8", newline="")
        return p

    def test_validate_schema_field(self):
        base = {"kind": "fact", "id": "2026-11-12-a", "scope": "global", "text": "x", "status": "active"}
        for bad in (0, "1", True, 1.5):
            with self.assertRaises(schema.ValidationError):
                schema.note_schema({**base, "schema": bad})
        with self.assertRaises(schema.ValidationError) as cm:
            schema.validate({**base, "schema": 99}, "")
        self.assertEqual(cm.exception.code, "schema_too_new")
        self.assertEqual(schema.note_schema(base), 1)
        self.assertFalse(schema.is_future(base))
        self.assertTrue(schema.is_future({**base, "schema": 99}))

    def test_engine_does_not_stamp_schema_1(self):
        (r,) = self.w(draft("Damgasız kayıt."))
        meta, _ = frontmatter.parse(self.notes()[0].read_text(encoding="utf-8"))
        self.assertNotIn("schema", meta)

    def test_future_note_quarantined_not_error_not_tamper(self):
        (ok,) = self.w(draft("Eski şemalı normal kayıt.", kind="preference"))
        self._future_note()
        rb = index.rebuild(self.root, NOW)
        self.assertEqual((rb["indexed"], rb["errors"], rb["unverified"], rb["future_schema"]), (1, 0, 0, 1))
        rep = doctor.check(self.root, NOW)
        self.assertFalse([e for e in rep["errors"] if "yeni-semali" in e or "indeks" in e], rep["errors"])
        self.assertTrue(any("daha yeni şemalı not: 1" in w for w in rep["warnings"]), rep["warnings"])
        self.assertEqual(rep["info"]["tampered"], [])
        # okuma yolları çalışır, yeni şemalı kayıt görünmez
        ids = [h.id for h in recall.search(self.root, "şemayla yazılmış kayıt", scope="global", now=NOW, mode="explicit").hits]
        self.assertNotIn("2026-11-12-yeni-semali-kayit", ids)
        self.assertIn(ok.id, [i for i, _ in inject.build_card(self.root, "global").items])

    def test_catch_up_sees_future_note_and_its_removal(self):
        self.w(draft("Normal kayıt."))
        p = self._future_note()
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        self.assertEqual(len(index.future_schema(conn)), 1)
        conn.close()
        p.unlink()
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        self.assertEqual(index.future_schema(conn), [])
        conn.close()

    def test_write_refused_while_future_notes_present(self):
        self.w(draft("Normal kayıt."))
        p = self._future_note()
        index.catch_up(self.root, NOW)
        (r,) = self.w(draft("Eski motorun yeni yazımı."))
        self.assertEqual(r.status, "rejected")
        self.assertTrue(r.reason.startswith("vault_too_new"), r.reason)
        p.unlink()
        index.catch_up(self.root, NOW)
        (r,) = self.w(draft("Eski motorun yeni yazımı."))
        self.assertEqual(r.status, "written")

    def test_vault_marker_newer_refuses_write(self):
        (self.root / ".bellek-vault").write_text("2\n", encoding="utf-8", newline="")
        self.assertEqual(vault.vault_schema(self.root), 2)
        (r,) = self.w(draft("Yazılmamalı."))
        self.assertEqual(r.status, "rejected")
        self.assertIn("vault şeması 2", r.reason)
        self.assertEqual(self.notes(), [])
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("vault şeması 2" in e for e in rep["errors"]), rep["errors"])

    def test_unreadable_marker_refuses_write(self):
        (self.root / ".bellek-vault").write_text("bilinmiyor\n", encoding="utf-8", newline="")
        self.assertIsNone(vault.vault_schema(self.root))
        (r,) = self.w(draft("Yazılmamalı."))
        self.assertEqual(r.status, "rejected")
        self.assertEqual(vault.vault_schema(vault.init_vault(self.tmp / "v2")), 1)

    def test_engine_upgrade_brings_note_back(self):
        # Motor şeması geriye alınmış gibi (rollback): mevcut not "yeni" görünür; güncellenince geri gelir.
        (r,) = self.w(draft("Rollback sonrası görünmeyen kayıt."))
        with mock.patch.object(schema, "SCHEMA_VERSION", 0):
            index.rebuild(self.root, NOW)
            conn = index.connect(self.root)
            self.assertEqual([f["id"] for f in index.future_schema(conn)], [r.id])
            conn.close()
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            self.assertEqual(index.future_schema(conn), [])
            self.assertIsNotNone(conn.execute("SELECT 1 FROM notes_meta WHERE id=?", (r.id,)).fetchone())
            self.assertIsNone(conn.execute("SELECT 1 FROM unverified").fetchone())
        finally:
            conn.close()


# ---------------------------------------------------------------- M4-ASSERT: kart bütçe baskısı

class CardBudgetPressure(VaultCase):
    """Kart üründür: proje kapsamlı kart baskı altındayken global tercih VE global ders taşımalı, her dolu
    bölüm en az bir öğe göstermeli, kart bütçeyi aşmamalı ve muhasebe tutmalı."""

    def setUp(self):
        super().setUp()
        pin = self.root / "pinned"
        pin.mkdir(exist_ok=True)
        for i in range(6):
            (pin / f"P{i}.md").write_text(f"# Pin {i}\n\n" + ("uzun sabit metin parçası " * 200), encoding="utf-8", newline="")
        old = "2026-11-01T00:00:00Z"
        (self.gp,) = self.w(draft("Kullanıcı kısa yanıt sever (global tercih).", kind="preference"), now=old)
        (self.gl,) = self.w(draft("Testleri çalıştırmadan bitti deme (global ders).", kind="lesson",
                                  extra={"pattern": "testsiz bitti", "why_wrong": "kırık çıkıyor"}), now=old)
        for i in range(30):
            t = lambda h: f"2026-11-10T{h:02d}:{i:02d}:00Z"  # noqa: E731
            self.w(draft(f"Proje tercihi {i}: uzunca bir açıklama metniyle birlikte yazılı.", kind="preference", scope="projx"), now=t(0))
            self.w(draft(f"Proje dersi {i}: uzunca açıklama metni burada.", kind="lesson", scope="projx",
                         extra={"pattern": f"desen {i}", "why_wrong": f"neden {i}"}), now=t(1))
            self.w(draft(f"Proje kararı {i}: uzun karar metni.", kind="decision", scope="projx"), now=t(2))
            self.w(draft(f"Proje oturumu {i}: olay özeti.", kind="episode", scope="projx"), now=t(3))
            self.w(draft(f"Proje işi {i}: yapılacak.", kind="task", scope="projx", extra={"state": "open"}), now=t(4))
        index.rebuild(self.root, NOW)

    def test_global_preference_and_lesson_survive_project_pressure(self):
        card = inject.build_card(self.root, "projx")
        ids = {i for i, _ in card.items}
        self.assertIn(self.gp.id, ids)
        self.assertIn(self.gl.id, ids)
        self.assertGreater(card.omitted_budget, 0)  # gerçekten baskı var

    def test_every_nonempty_section_keeps_its_floor(self):
        card = inject.build_card(self.root, "projx")
        for name, _ in inject.SECTIONS:
            sec = card.sections[name]
            if sec["returned"] + sec["omitted"]:
                self.assertGreaterEqual(sec["returned"], 1, (name, card.sections))

    def test_budget_and_accounting_hold_across_budgets(self):
        for budget in (1200, 2500, C.get("card_budget_chars"), 8000):
            card = inject.build_card(self.root, "projx", budget=budget)
            self.assertLessEqual(len(card.text), budget)
            self.assertEqual(card.candidates, card.returned + card.omitted_budget, budget)

    def test_global_card_order_unchanged(self):
        # global kartta karışım yok: tercihler yenilik sırasıyla
        card = inject.build_card(self.root, "global")
        prefs = [i for i, _ in card.items if i == self.gp.id]
        self.assertEqual(prefs, [self.gp.id])

    def test_reserved_pin_share_does_not_starve_others(self):
        card = inject.build_card(self.root, "projx")
        pin_chars = sum(len(ln) + 1 for i, ln in card.items if i.startswith("doc:pinned/"))
        self.assertLessEqual(pin_chars, C.get("card_budget_chars") * inject.SECTIONS[0][1] + 200)


class DocStaysFresh(VaultCase):
    """Serbest belge dosyanın kendisinden indekslenir; düzenlendikçe "bayat" sayılıp güveni düşmemeli."""

    def test_edited_pinned_doc_stays_fresh(self):
        pin = self.root / "pinned"
        pin.mkdir(exist_ok=True)
        p = pin / "Core.md"
        p.write_text("# Çekirdek\n\nilk sürüm zeplin metni\n", encoding="utf-8", newline="")
        index.rebuild(self.root, NOW)
        p.write_text("# Çekirdek\n\nikinci sürüm zeplin metni, düzenlendi\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            st = conn.execute("SELECT source_status FROM notes_meta WHERE id='doc:pinned/Core.md'").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(st, "fresh")
