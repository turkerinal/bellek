"""Konu katmanı (S-98): konulu tercih/ders kartta dizin satırına iner, konu geçince tam gelir.

Kök neden: bütün global tercih/dersler her kartta tam basılıyordu; kart bütçesi sabit (kanca tavanı)
olduğu için her yeni duruma bağlı tercih (agy modeli, sağlayıcı hesabı…) temel kuralları karttan düşürüyordu.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from bellek import doctor, index, inject, schema
from .helpers import NOW, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


def pref(text, topic=None, **kw):
    extra = kw.pop("extra", {})
    if topic:
        extra["topic"] = topic
    return draft(text, kind="preference", extra=extra, **kw)


def lesson(text, topic=None):
    extra = {"pattern": "p", "why_wrong": "w"}
    if topic:
        extra["topic"] = topic
    return draft(text, kind="lesson", extra=extra)


class Schema(VaultCase):
    def test_topic_on_preference_and_lesson(self):
        (a,) = self.w(pref("Varsayılan model neon-low", topic="agy"))
        (b,) = self.w(lesson("Kota bitince bekle", topic="agy"))
        self.assertEqual((a.status, b.status), ("written", "written"))

    def test_topic_rejected_on_other_kinds_and_bad_slug(self):
        (a,) = self.w(draft("Sunucu portu 22", kind="fact", extra={"topic": "agy"}))
        (b,) = self.w(pref("Kötü konu", topic="Agy Modeli"))
        self.assertEqual((a.status, b.status), ("rejected", "rejected"))

    def test_topic_changes_content_hash(self):
        (a,) = self.w(pref("Varsayılan model neon-low"))
        (b,) = self.w(pref("Varsayılan model neon-low", topic="agy", supersedes=[a.id]))
        self.assertEqual(b.status, "written")  # aynı metin + konu = yeni içerik (no-op değil)

    def test_index_column(self):
        (a,) = self.w(pref("Varsayılan model neon-low", topic="agy"))
        conn = index.connect(self.root)
        try:
            self.assertEqual(conn.execute("SELECT topic FROM notes_meta WHERE id=?", (a.id,)).fetchone()[0], "agy")
        finally:
            conn.close()


class Card(VaultCase):
    def test_topical_folded_to_index_line(self):
        (core,) = self.w(pref("Kullanıcıya üstadım diye hitap et"))
        (t1,) = self.w(pref("agy varsayılan model neon-low", topic="agy"))
        (t2,) = self.w(lesson("agy kotası bitince bekle", topic="agy"))
        (t3,) = self.w(pref("Bulut hesapları ali ve ayse", topic="bulut"))
        card = inject.build_card(self.root, "global")
        ids = {i for i, _ in card.items}
        self.assertIn(core.id, ids)
        self.assertFalse({t1.id, t2.id, t3.id} & ids, card.text)
        line = next(ln for ln in card.text.splitlines() if ln.startswith("Topics:"))
        self.assertIn("agy 2", line)
        self.assertIn("bulut 1", line)
        self.assertEqual(card.topics, {"agy": 2, "bulut": 1})
        # Konulu kayıt "sığmadı" sayılmaz: doctor taşma uyarısı yalnız çekirdek içindir.
        self.assertEqual(card.sections["Kullanıcı ve tercihler"]["omitted"], 0)
        self.assertLessEqual(len(card.text), 8400)

    def test_matching_scope_shows_topic_in_full(self):
        (t1,) = self.w(pref("webapp hedefi gözle görülür çözünürlük", topic="webapp"))
        ids = {i for i, _ in inject.build_card(self.root, "webapp-api").items}
        self.assertIn(t1.id, ids)
        ids = {i for i, _ in inject.build_card(self.root, "webapp").items}
        self.assertIn(t1.id, ids)
        self.assertNotIn(t1.id, {i for i, _ in inject.build_card(self.root, "tabular-arena").items})

    def test_no_topics_no_line(self):
        self.w(pref("Kullanıcıya üstadım diye hitap et"))
        self.assertNotIn("Topics:", inject.build_card(self.root, "global").text)

    def test_overflow_only_counts_core(self):
        # Bütçeyi taşıracak kadar konulu tercih: çekirdek tercih yine görünür, taşma sayılmaz.
        for i in range(60):
            self.w(pref(f"agy kuralı numara {i} " + "uzun açıklama " * 8, topic="agy"))
        (core,) = self.w(pref("Kullanıcıya üstadım diye hitap et"))
        card = inject.build_card(self.root, "global")
        self.assertIn(core.id, {i for i, _ in card.items})
        self.assertEqual(card.sections["Kullanıcı ve tercihler"]["omitted"], 0)
        rep = doctor.check(self.root, NOW)
        self.assertFalse([w for w in rep["warnings"] if "kart taşıyor" in w], rep["warnings"])


class Prompt(VaultCase):
    def _label(self, nid):
        from bellek import kisaid
        conn = index.connect(self.root)
        try:
            return kisaid.labels([nid], kisaid.universe(conn))[nid]
        finally:
            conn.close()

    def test_topic_word_injects_topic_records(self):
        (t1,) = self.w(pref("Varsayılan dengeli model neon-low olsun", topic="agy"))
        (t2,) = self.w(lesson("Kota sıfırlanınca görev kendiliğinden sürer", topic="agy"))
        txt, st = inject.prompt_context(self.root, "AGY ile şu işi yap", "global", now=NOW, session="s", turn_id="t")
        self.assertIn(self._label(t1.id), txt)
        self.assertIn(self._label(t2.id), txt)
        self.assertIn("neon-low", txt)
        self.assertIn("kendiliğinden sürer", txt)
        self.assertEqual(st.get("topics"), ["agy"])

    def test_topic_prefix_and_suffix_forms(self):
        (t1,) = self.w(pref("Yalnız ali ve ayse hesapları", topic="bulut"))
        l1 = self._label(t1.id)
        for msg in ("bulutllm yoğun mu", "Bulut'ta dene", "agy'de çalıştır bulut hesaplarıyla"):
            txt, _ = inject.prompt_context(self.root, msg, "global", now=NOW, session=f"s-{msg}", turn_id="t")
            self.assertIn(l1, txt, msg)

    def test_no_topic_word_no_topic_injection(self):
        (t1,) = self.w(pref("Varsayılan dengeli model neon-low olsun", topic="agy"))
        txt, st = inject.prompt_context(self.root, "hava nasıl bugün", "global", now=NOW, session="s", turn_id="t")
        self.assertNotIn(self._label(t1.id), txt)
        self.assertNotIn("neon-low", txt)
        self.assertFalse(st.get("topics"))

    def test_topic_records_not_repeated_in_session(self):
        (t1,) = self.w(pref("Varsayılan dengeli model neon-low olsun", topic="agy"))
        l1 = self._label(t1.id)
        inject.prompt_context(self.root, "agy ile yap", "global", now=NOW, session="s", turn_id="t1")
        txt, _ = inject.prompt_context(self.root, "agy ile tekrar", "global", now=NOW, session="s", turn_id="t2")
        self.assertNotIn(l1, txt)
        self.assertNotIn("neon-low", txt)


class Cli(VaultCase):
    def run_cli(self, *args, code=0, json_out=False):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])], capture_output=True,
                           text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout

    def test_write_with_topic(self):
        out = self.run_cli("write", "--kind", "preference", "--text", "agy modeli neon-low", "--source-type", "tool",
                           "--ref", "cli:1", "--topic", "agy", json_out=True)
        show = self.run_cli("show", out[0]["id"], json_out=True)
        self.assertEqual(show["meta"]["topic"] if "meta" in show else show.get("topic"), "agy")

    def test_assign_preserves_text_and_source(self):
        (self.root / "README.md").write_text("neon\n", encoding="utf-8", newline="")
        (a,) = self.w(pref("agy modeli neon-low", source={"type": "file", "ref": "README.md", "quote": "neon"}))
        self.assertEqual(a.status, "written", a.reason)
        out = self.run_cli("konu", "ata", a.id, "--konu", "agy", json_out=True)
        new = out[0]["id"]
        conn = index.connect(self.root)
        try:
            r = conn.execute("SELECT text, topic, source_ref, source_quote, kind FROM notes_meta WHERE id=?", (new,)).fetchone()
            st = index.validity(conn)
        finally:
            conn.close()
        self.assertEqual(tuple(r), ("agy modeli neon-low", "agy", "README.md", "neon", "preference"))
        self.assertEqual(st[a.id], "superseded")
        # konuyu kaldırmak: çekirdeğe geri döner
        out2 = self.run_cli("konu", "ata", new, "--konu", "-", json_out=True)
        self.assertEqual(out2[0]["status"], "written")  # S-153: no-op'un döndürdüğü eski kimlik başarı sanılmasın
        conn = index.connect(self.root)
        try:
            self.assertIsNone(conn.execute("SELECT topic FROM notes_meta WHERE id=?", (out2[0]["id"],)).fetchone()[0] or None)
            st = index.validity(conn)
        finally:
            conn.close()
        self.assertEqual((st[out2[0]["id"]], st[new], st[a.id]), ("active", "superseded", "superseded"))
        # etkin kayda aynı konu yeniden atanırsa yine no-op: boş yere yeni halka üretilmez
        out3 = self.run_cli("konu", "ata", out2[0]["id"], "--konu", "-", json_out=True)
        self.assertEqual(out3[0]["status"], "noop")

    def test_assign_keeps_user_authorship(self):
        # Kullanıcının sözü olan tercih, konu atanınca da kullanıcının sözü kalır (metin ve alıntı değişmez).
        (a,) = self.w(pref("Hitap üstadım", authored_by="user",
                           source={"type": "user", "ref": "session:x", "quote": "üstadım de"},
                           extra={"_user_verified": True}))
        out = self.run_cli("konu", "ata", a.id, "--konu", "hitap", json_out=True)
        conn = index.connect(self.root)
        try:
            r = conn.execute("SELECT authored_by, source_type, source_quote FROM notes_meta WHERE id=?",
                             (out[0]["id"],)).fetchone()
        finally:
            conn.close()
        self.assertEqual(tuple(r), ("user", "user", "üstadım de"))

    def test_assign_rejects_other_kinds(self):
        (a,) = self.w(draft("Sunucu portu 22"))
        self.run_cli("konu", "ata", a.id, "--konu", "agy", code=1)

    def test_list_and_suggest(self):
        self.w(pref("agy modeli neon-low", topic="agy"))
        self.w(pref("agy kotası yüzde olarak gösterilir"))
        self.w(pref("Kullanıcıya üstadım diye hitap et"))
        out = self.run_cli("konu", json_out=True)
        self.assertEqual(out["topics"], {"agy": 1})
        self.assertEqual(out["core"], 2)
        sug = self.run_cli("konu", "oner", json_out=True)
        self.assertEqual([(s["topic"]) for s in sug], ["agy"])
        self.assertIn("kotası", sug[0]["text"])

    def test_suggest_skips_records_already_in_that_scope(self):
        # Kapsamı zaten o proje olan kayıt proje kartında tam görünür: konu önermek gereksizdir.
        self.w(pref("webapp çıktısı TIFF olsun", topic="webapp"))
        self.w(pref("webapp hedefi çözünürlük", scope="webapp-api"))
        self.assertEqual(self.run_cli("konu", "oner", json_out=True), [])
