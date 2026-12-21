"""S-89: `bellek show` çoklu getirme (tam/kısa karışık, yinelenen, belirsiz, bulunamayan, unutulan, private, sınırlar)."""

import contextlib
import io
import json
from unittest import mock

from bellek import cli, index, kisaid, night, recall, session, vault
from bellek import constants as C

from .helpers import NOW, VaultCase, draft
from .test_kisaid import _colliding_texts


class Base(VaultCase):
    def setUp(self):
        super().setUp()
        (self.a,) = self.w(draft("Çoklu getirme bir.", kind="preference"))
        (self.b,) = self.w(draft("Çoklu getirme iki.", kind="fact"))
        (self.c,) = self.w(draft("Çoklu getirme üç.", kind="decision"))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*args, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def label(self, nid):
        conn = index.connect(self.root)
        try:
            return kisaid.labels([nid], kisaid.universe(conn))[nid]
        finally:
            conn.close()


class Single(Base):
    def test_superseded_note_uses_one_state_lookup(self):
        (later,) = self.w(draft("İkinci sürüm.", supersedes=[self.b.id]))
        (current,) = self.w(draft("Güncel sürüm.", supersedes=[later.id]))
        with mock.patch.object(index, "validity", wraps=index.validity) as states:
            rc, out, _ = self.cli("show", self.b.id, "--json")
        self.assertEqual(rc, 0)
        info = json.loads(out)["derived"]
        self.assertEqual(info["state"], "superseded")
        self.assertEqual(info["superseded_by"], [later.id])
        self.assertEqual(info["latest"], [{"id": current.id, "state": "active"}])
        self.assertEqual(states.call_count, 1)

    def test_short_text_keeps_content_and_provenance(self):
        _, out, _ = self.cli("show", self.label(self.a.id))
        self.assertEqual(out.count("Çoklu getirme bir."), 1)
        self.assertNotIn("sha256:", out)
        self.assertIn("fresh", out)
        self.assertIn("active", out)
        self.assertIn("sha256:", self.cli("show", self.a.id, "--json")[1])
        (task,) = self.w(draft("Önemli görev.", kind="task", body="ilk adım\nson adım",
                               extra={"state": "open", "due": "2027-01-01", "visibility": "private",
                                      "tags": ["cihaz:uydu"]}))
        out = self.cli("show", self.b.id, task.id)[1]
        for value in ("ilk adım\nson adım", "2027-01-01", "private", "cihaz: uydu"):
            self.assertIn(value, out)
        self.assertNotIn("sha256:", out)

    def test_proposal_hashes_only_in_detail(self):
        meta = {"id": "dup-1", "action": "merge", "targets": [self.a.id], "keep": self.b.id,
                "evidence": [{"id": self.a.id, "content_hash": "sha256:" + "b" * 64}]}
        night._write_proposal(self.root, meta, "Karşılaştırma")
        args = ("proposals", "show", "dup-1")
        rc, out, _ = self.cli(*args)
        self.assertEqual(rc, 0)
        self.assertNotIn("sha256:", out)
        self.assertIn("Karşılaştırma", out)
        self.assertIn(self.a.id, out)
        self.assertIn("sha256:", self.cli(*args, "--detay")[1])

    def test_recall_labels_resolve_and_json_keeps_ids(self):
        self.assertIn(self.label(self.b.id), self.cli("recall", "çoklu getirme")[1])
        self.assertIn(self.b.id, self.cli("recall", "çoklu getirme", "--json")[1])
        self.assertIn(self.b.id, self.cli("recall", "çoklu getirme", "--explain")[1])

    def test_quote_shortcut_uses_normal_verification(self):
        from bellek.hosts import hook
        hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "quote",
                                           "prompt": "bana üstadım de"}, None, NOW)
        key = session.session_key("quote")
        cmd = ("write", "--kind", "preference", "--session", key, "--json", "--text")
        for name, author in (("üstadım", "user"), ("kaptan", "agent")):
            rc, out, _ = self.cli(*cmd, f"Hitap: {name}.", "--user-quote", f"bana {name} de")
            self.assertEqual(rc, 0)
            meta = vault.read_note(self.root, json.loads(out)[0]["id"])[0]
            self.assertEqual(meta["authored_by"], author)
            self.assertEqual(meta["source"]["ref"], f"session:{key}")
        self.assertEqual(self.cli(*cmd, "Hitap.", "--user-quote", "bana üstadım de", "--ref", "a")[0], 2)

    def test_single_detailed_text_output_unchanged(self):
        # Regresyon: tek kimlikli çıktı S-89 öncesi biçimin aynısı (bağımsız kurulmuş beklenen metin).
        meta, body, p = vault.read_note(self.root, self.a.id)
        derived = {"state": "active", "source_status": "fresh", "confidence": recall.confidence("tool", "fresh"),
                   "superseded_by": [], "decisions": [], "path": p.relative_to(self.root).as_posix()}
        exp = (f"{p.relative_to(self.root).as_posix()}\n{json.dumps(meta, ensure_ascii=False, indent=2)}\n\n{body}\n\n— türetilmiş —\n"
               f"{json.dumps(derived, ensure_ascii=False, indent=2)}\n")
        for q in (self.a.id, self.label(self.a.id)):
            self.assertEqual(self.cli("show", q, "--detay"), (0, exp, ""))

    def test_single_json_and_errors_unchanged(self):
        rc, out, _ = self.cli("show", self.a.id, "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(set(json.loads(out)), {"meta", "body", "derived"})  # dizi değil, eski nesne
        rc, out, err = self.cli("show", "2026-01-01-yok")
        self.assertEqual((rc, out), (1, ""))
        self.assertIn("bulunamadı", err)
        self.assertEqual(self.cli("show", "@zzzz")[0], 1)


class Multi(Base):
    def test_mixed_full_and_short_in_given_order(self):
        rc, out, err = self.cli("show", self.label(self.c.id), self.a.id, self.label(self.b.id))
        self.assertEqual((rc, err), (0, ""))
        pos = [out.index(t) for t in ("Çoklu getirme üç.", "Çoklu getirme bir.", "Çoklu getirme iki.")]
        self.assertEqual(pos, sorted(pos), "sıra = verilen sıra")
        self.assertIn(f"=== [1/3] {self.label(self.c.id)} → {self.c.id} ===", out)
        self.assertIn(f"=== [2/3] {self.a.id} ===", out)
        self.assertIn("— özet: gösterilen 3, hata 0, atlanan 0 —", out)

    def test_duplicates_shown_once(self):
        rc, out, _ = self.cli("show", self.a.id, self.label(self.a.id), self.a.id, self.b.id, "--json")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual([r["id"] for r in d], [self.a.id, self.b.id])

    def test_json_array_shape(self):
        rc, out, _ = self.cli("show", self.a.id, "2026-01-01-yok", "--json")
        self.assertEqual(rc, 1)
        d = json.loads(out)
        self.assertIsInstance(d, list)
        self.assertEqual(d[0]["query"], self.a.id)
        self.assertEqual(d[0]["result"]["meta"]["id"], self.a.id)
        self.assertEqual((d[1]["query"], d[1]["error"]), ("2026-01-01-yok", "not_found"))
        self.assertNotIn("_text", out)

    def test_not_found_others_still_shown(self):
        rc, out, err = self.cli("show", "@zzzz", self.a.id, "2026-01-01-yok")
        self.assertEqual(rc, 1)
        self.assertIn("Çoklu getirme bir.", out)
        self.assertIn("=== [1/3] @zzzz === HATA: bilinmeyen kısa kimlik: @zzzz", out)
        self.assertIn("HATA: bulunamadı: 2026-01-01-yok", out)
        self.assertIn("2 kimlik getirilemedi", err)

    def test_forgotten_text_hidden_in_multi(self):
        self.assertEqual(self.cli("unut", self.b.id, "--neden", "deneme")[0], 0)
        rc, out, _ = self.cli("show", self.a.id, self.b.id)
        self.assertEqual(rc, 0)
        self.assertNotIn("Çoklu getirme iki.", out)
        self.assertIn(f"{self.b.id}: unutulmuş — metin gösterilmez", out)
        rc, out, _ = self.cli("show", self.a.id, self.b.id, "--json")
        self.assertNotIn("Çoklu getirme iki.", out)
        self.assertTrue(json.loads(out)[1]["result"]["forgotten"])

    def test_private_same_as_single(self):
        # Private kural tek kimlikteki gibi: `show` açık (elle) erişimdir; çoklu getirme davranışı değiştirmez.
        (p,) = self.w(draft("Çoklu gizli kayıt.", kind="fact", extra={"visibility": "private"}))
        _, single, _ = self.cli("show", p.id, "--json")
        _, multi, _ = self.cli("show", self.a.id, p.id, "--json")
        self.assertEqual(json.loads(multi)[1]["result"], json.loads(single))


class Ambiguous(Base):
    def test_ambiguous_one_others_fetched(self):
        (t1, id1), (t2, id2) = _colliding_texts()
        self.w(draft(t1, kind="fact"), draft(t2, kind="fact", extra={"visibility": "private"}))
        p4 = "@" + kisaid.digest(id1)[:kisaid.MIN_LEN]
        before = len(self.notes())
        rc, out, err = self.cli("show", self.a.id, p4, self.b.id)
        self.assertEqual(rc, 1)
        self.assertIn("Çoklu getirme bir.", out)
        self.assertIn("Çoklu getirme iki.", out)
        self.assertIn(f"=== [2/3] {p4} === HATA: belirsiz kısa kimlik", out)
        self.assertIn(id1, out)        # açık aday listelenir
        self.assertNotIn(id2, out)     # private adayın kimliği listelenmez
        self.assertNotIn(t1, out)      # aday metni basılmaz, tahminle getirilmez
        self.assertEqual(len(self.notes()), before, "salt okuma")


class Limits(Base):
    def test_more_than_max_ids_rejected_nothing_shown(self):
        ids = [self.a.id] * (C.get("show_max_ids") + 1)
        rc, out, err = self.cli("show", *ids)
        self.assertEqual((rc, out), (2, ""))
        self.assertIn(f"en çok {C.get('show_max_ids')} kimlik", err)
        self.assertEqual(self.cli("show", *([self.a.id] * C.get("show_max_ids")))[0], 0)

    def test_output_cap_skips_whole_records(self):
        _, one, _ = self.cli("show", self.a.id)
        cap = len(one) + 10  # ilk kayıt sığar, ikincisi sığmaz
        with mock.patch.dict(C.CONSTANTS, {"show_multi_max_chars": dict(C.CONSTANTS["show_multi_max_chars"], value=cap)}):
            rc, out, _ = self.cli("show", self.a.id, self.b.id, self.c.id)
            self.assertEqual(rc, 0)
            self.assertIn("Çoklu getirme bir.", out)
            self.assertNotIn("Çoklu getirme iki.", out)
            self.assertIn(f"ATLANDI: çıktı tavanı {cap} karakter; tek başına `bellek show {self.b.id}`", out)
            self.assertIn("atlanan 2", out)
            rc, out, _ = self.cli("show", self.a.id, self.b.id, "--json")
            self.assertEqual(json.loads(out)[1]["skipped"], "output_cap")
        with mock.patch.dict(C.CONSTANTS, {"show_multi_max_chars": dict(C.CONSTANTS["show_multi_max_chars"], value=1)}):
            rc, out, _ = self.cli("show", self.a.id, self.b.id)
            self.assertIn("Çoklu getirme bir.", out, "ilk kayıt tavandan büyük olsa da basılır")
