"""M20 `bellek unut` (S-57 kararı, S-58 tasarımı).

Yok edici testler:
- gizleme kaydı recall/kart/görünüm/show/--explain'den düşürür, tombstone metni unutulan metni tekrarlamaz;
- indeksteki türetilmiş kopya (terms, notes_meta.text/body) temizlenir;
- `--tamamen` etkileşimli terminal yokken REDDEDİLİR ve hiçbir şey silmez;
- etkileşimli terminalde dosya silinir, motor commit'i silmeyi işler, doctor HATA vermez;
- unutulan hedefe `restore`/`dispute`/`archive` yazılamaz; unutma `--as-of` ile de geri gelmez.
"""

import contextlib
import io
import json
from unittest import mock

from bellek import cli, doctor, index, inject, recall, views
from bellek import frontmatter, vcs

from .helpers import NOW, VaultCase, draft
from .test_vcs import VcsCase, git

MARKER = "ZXQ-9182-ALFA"
TEXT = f"Kullanıcı kısa yanıt tercih eder; gizli parola {MARKER}."
REASON = "kullanıcı istedi, bu gerekçe kayda yazılmamalı"


def run_cli(root, *argv):
    """Süreç içinde CLI: çıktı ve çıkış kodu (ajan/terminal kararı testte mock'lanır)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main([*argv, "--vault", str(root)])
    return code, out.getvalue(), err.getvalue()


class UnutGizle(VaultCase):
    def setUp(self):
        super().setUp()
        (self.n,) = self.w(draft(TEXT, kind="preference", scope="projx"))
        self.conn = index.connect(self.root)

    def tearDown(self):
        self.conn.close()
        super().tearDown()

    def hide(self):
        return run_cli(self.root, "unut", self.n.id, "--neden", REASON)

    def tomb(self):
        row = self.conn.execute("SELECT id, path FROM notes_meta WHERE action='forget' AND target=?",
                                (self.n.id,)).fetchone()
        return row

    def test_hidden_everywhere_and_tombstone_is_safe(self):
        code, out, err = self.hide()
        self.assertEqual(code, 0, err)
        self.assertEqual(index.validity(self.conn)[self.n.id], "forgotten")
        # 1. İndekste türetilmiş kopya yok: terimler silinmiş, metin/gövde boşaltılmış.
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM terms WHERE id=?", (self.n.id,)).fetchone()[0], 0)
        row = self.conn.execute("SELECT text, body FROM notes_meta WHERE id=?", (self.n.id,)).fetchone()
        self.assertEqual((row["text"], row["body"]), ("", ""))
        # 2. Recall: dönen yok, muhasebe değişmezi tutar, unutulan terim aday bile olmaz.
        res = recall.search(self.root, "gizli parola", scope="projx", now=NOW, mode="explicit")
        self.assertEqual(res.hits, [])
        self.assertEqual(res.candidates, res.returned + res.omitted_budget + res.omitted_threshold)
        # 3. Kart ve görünümler.
        card = inject.build_card(self.root, "projx")
        self.assertNotIn(self.n.id, [i for i, _ in card.items])
        self.assertNotIn(MARKER, card.text)
        self.assertNotIn(self.n.id, [r["id"] for r in views.recap(self.root, NOW, days=3650)])
        # `bellek unut` türetilmiş current/ görünümlerini de hemen yeniler; günlük sayfasında metin kalmaz.
        for p in (self.root / "current").rglob("*.md"):
            self.assertNotIn(MARKER, p.read_text(encoding="utf-8"), p)
        # 4. show metni basmaz (JSON ve düz metin).
        code, out, _ = run_cli(self.root, "show", self.n.id, "--json")
        self.assertEqual(code, 0)
        shown = json.loads(out)
        self.assertTrue(shown["forgotten"])
        self.assertEqual(shown["derived"]["state"], "forgotten")
        self.assertNotIn("meta", shown)
        self.assertNotIn("body", shown)
        self.assertNotIn(MARKER, out)
        code, out, _ = run_cli(self.root, "show", self.n.id)
        self.assertEqual(code, 0)
        self.assertNotIn(MARKER, out)
        # 5. recall --explain da sızdırmaz.
        code, out, _ = run_cli(self.root, "recall", "gizli parola", "--scope", "projx", "--explain", "--json")
        self.assertEqual(code, 0)
        self.assertNotIn(MARKER, out)
        self.assertNotIn(self.n.id, out)
        # 6. Tombstone unutulan metni ve gerekçeyi TEKRARLAMAZ; yalnız hedef kimliğini taşır.
        t = self.tomb()
        self.assertIsNotNone(t)
        tomb_text = (self.root / t["path"]).read_text(encoding="utf-8")
        meta, _ = frontmatter.parse(tomb_text)
        self.assertEqual((meta["kind"], meta["action"], meta["target"]), ("decision", "forget", self.n.id))
        self.assertNotIn(MARKER, tomb_text)
        self.assertNotIn(REASON, tomb_text)
        self.assertNotIn(self.n.id, meta["text"])

    def test_forget_is_final_for_ordinary_decisions(self):
        self.assertEqual(self.hide()[0], 0)
        for cmd in ("restore", "dispute", "archive"):
            code, _, err = run_cli(self.root, cmd, self.n.id, "--reason", "geri al")
            self.assertEqual(code, 1, cmd)
            self.assertIn("unutulmuş", err, cmd)
        self.assertEqual(index.validity(self.conn)[self.n.id], "forgotten")

    def test_as_of_does_not_resurrect(self):
        self.assertEqual(self.hide()[0], 0)
        # Unutma kararından ÖNCEKİ ana sorgu: gizlilik tarih sorgusundan üstündür.
        res = recall.search(self.root, "gizli parola", scope="projx", now=NOW, mode="explicit",
                            as_of="2026-11-12T13:00:00Z")
        self.assertEqual(res.hits, [])
        self.assertEqual(res.candidates, 0)

    def test_same_text_can_be_written_again_as_a_new_record(self):
        self.assertEqual(self.hide()[0], 0)
        (r,) = self.w(draft(TEXT, kind="preference", scope="projx"))
        self.assertEqual(r.status, "written")
        self.assertNotEqual(r.id, self.n.id)
        self.assertEqual(index.validity(self.conn)[r.id], "active")
        self.assertEqual(index.validity(self.conn)[self.n.id], "forgotten")

    def test_keyed_chain_stays_consistent(self):
        (b,) = self.w(draft("Sunucu portu 2200.", kind="fact", scope="global", entity="sunucu", attribute="port"))
        self.assertEqual(self.w(draft("Sunucu portu 2222.", kind="fact", scope="global", entity="sunucu",
                                      attribute="port"))[0].superseded, [b.id])
        newest = self.conn.execute("SELECT id FROM notes_meta WHERE entity='sunucu' AND action IS NULL "
                                   "ORDER BY created DESC, id DESC LIMIT 1").fetchone()["id"]
        self.assertEqual(run_cli(self.root, "unut", newest, "--neden", REASON)[0], 0)
        st = index.validity(self.conn)
        self.assertEqual(st[newest], "forgotten")
        self.assertEqual(st[b.id], "superseded")
        # Unutulan değer restore edilemez; anahtarın yeni yazımı yine tek aktif bırakır.
        self.assertEqual(run_cli(self.root, "restore", newest, "--reason", "x")[0], 1)
        (c,) = self.w(draft("Sunucu portu 2201.", kind="fact", scope="global", entity="sunucu", attribute="port"))
        st = index.validity(self.conn)
        self.assertEqual(st[c.id], "active")
        self.assertLessEqual(sum(1 for k, v in st.items()
                                 if v == "active" and self.conn.execute(
                                     "SELECT entity, attribute FROM notes_meta WHERE id=?", (k,)).fetchone()["entity"] == "sunucu"), 1)

    def test_unknown_and_document_targets_are_refused(self):
        code, _, err = run_cli(self.root, "unut", "2026-01-01-yok", "--neden", REASON)
        self.assertEqual(code, 1)
        self.assertIn("bilinmeyen", err)
        (self.root / "serbest.md").write_text("# Serbest belge\n\ngizli parola burada\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        doc = self.conn.execute("SELECT id FROM notes_meta WHERE kind='doc' LIMIT 1").fetchone()
        self.assertIsNotNone(doc)
        code, _, err = run_cli(self.root, "unut", doc["id"], "--neden", REASON)
        self.assertEqual(code, 1)
        self.assertIn("serbest belge", err)


class UnutTamamen(VcsCase):
    def setUp(self):
        super().setUp()
        (self.n,) = self.w(draft(TEXT, kind="preference", scope="projx"))
        vcs_init = vcs.init(self.root, NOW)
        self.assertTrue(vcs_init["committed"], vcs_init)

    def tamamen(self, interactive):
        with mock.patch("bellek.cli._interactive_human", return_value=interactive):
            return run_cli(self.root, "unut", self.n.id, "--neden", REASON, "--tamamen")

    def test_refused_when_not_interactive(self):
        code, out, err = self.tamamen(False)
        self.assertEqual(code, 1)
        self.assertIn("etkileşimli terminal", err)
        self.assertTrue((self.root / self.n.path).exists(), "ret hâlinde dosya silinmez")
        conn = index.connect(self.root)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM notes_meta WHERE action='forget'").fetchone()[0], 0)
        finally:
            conn.close()
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        rep = doctor.check(self.root, "2026-11-15T08:00:00Z")
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["info"]["forgotten"], 0)

    def test_interactive_delete_commits_and_doctor_is_green(self):
        code, out, err = self.tamamen(True)
        self.assertEqual(code, 0, err)
        self.assertFalse((self.root / self.n.path).exists(), "dosya silindi")
        # Tombstone kalır, hedef indeksten düşer.
        conn = index.connect(self.root)
        try:
            self.assertIsNone(conn.execute("SELECT 1 FROM notes_meta WHERE id=?", (self.n.id,)).fetchone())
            t = conn.execute("SELECT id FROM notes_meta WHERE action='forget' AND target=?", (self.n.id,)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(t)
        # Motor commit'i silmeyi işledi; D14 "tampered" kalmaz.
        self.assertIn(f"unut --tamamen {self.n.id}", git(self.root, "log", "--format=%s", "-1"))
        self.assertIn(f"D\t{self.n.path}", git(self.root, "show", "--name-status", "--format=", "HEAD"))
        self.assertEqual(git(self.root, "status", "--porcelain"), "")
        rep = doctor.check(self.root, "2026-11-15T08:00:00Z")
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["info"]["tampered"], [])
        self.assertEqual(rep["info"]["forgotten"], 1)
        self.assertFalse([e for e in rep["errors"] if "kırık" in e or "tamper" in e or "diskte" in e])
        # Runbook BASILIR, çalıştırılmaz: komutlar metinde, dosya sistemi değişmez.
        self.assertIn(f"git filter-repo --invert-paths --path {self.n.path}", out)
        self.assertIn("git push --force", out)
        self.assertIn("git fetch && git reset --hard origin/", out)
        self.assertIn("UYARI", out)
        self.assertIn("yedek", out.lower())
        self.assertFalse((self.root / ".git" / "filter-repo").exists())
        # Silinmiş kayıt show'da "bulunamadı" değil "unutulmuş" der; metin yok.
        code, shown, _ = run_cli(self.root, "show", self.n.id)
        self.assertEqual(code, 0, shown)
        self.assertIn("unutulmuş", shown)
        self.assertNotIn(MARKER, shown)

    def test_deleted_target_with_incoming_supersedes_is_not_a_broken_pointer(self):
        # B, A'yı süpersede eder; A unutulup silinince supersedes satırı (B→A) kalır. Bu kırık işaretçi DEĞİLDİR.
        (a,) = self.w(draft("Eski değer.", kind="fact", scope="global"))
        self.w(draft("Yeni değer.", kind="fact", scope="global", supersedes=[a.id]))
        with mock.patch("bellek.cli._interactive_human", return_value=True):
            code, out, err = run_cli(self.root, "unut", a.id, "--neden", REASON, "--tamamen")
        self.assertEqual(code, 0, err)
        rep = doctor.check(self.root, "2026-11-15T08:00:00Z")
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertFalse([e for e in rep["errors"] if "kırık" in e])


class UnutYenidenIceAlim(VaultCase):
    """S-102: otomatik yolla (import/hook/night; backfill de `import` yazar) gelen olgu unutulduysa aynı kaynak
    yeniden içe alındığında GERİ GELMEZ. Ajanın ya da kullanıcının bilerek yeniden yazması serbest kalır (S-58)."""

    def _forget(self, nid):
        code, _, err = run_cli(self.root, "unut", nid, "--neden", REASON)
        self.assertEqual(code, 0, err)

    def _active(self):
        conn = index.connect(self.root)
        try:
            index.catch_up(self.root, NOW)
            st = index.validity(conn)
            return [r["id"] for r in conn.execute("SELECT id FROM notes_meta WHERE action IS NULL AND kind != 'doc'")
                    if st.get(r["id"]) == "active"]
        finally:
            conn.close()

    def test_reimport_does_not_resurrect(self):
        for author in ("import", "hook", "night"):
            with self.subTest(author=author):
                (n,) = self.w(draft(f"{author} yolundan gelen olgu {MARKER}", authored_by=author))
                self.assertEqual(n.status, "written", n.reason)
                self._forget(n.id)
                (again,) = self.w(draft(f"{author} yolundan gelen olgu {MARKER}", authored_by=author),
                                  now="2026-11-20T00:00:00Z")
                self.assertEqual(again.status, "noop", again.reason)
                self.assertIn("unutul", again.reason)
                self.assertNotIn(again.id, self._active())

    def test_backfill_rerun_does_not_resurrect(self):
        from bellek import backfill
        d = self.tmp / "tr"
        d.mkdir()
        line = {"type": "user", "sessionId": "abc12345", "cwd": "/x", "timestamp": "2026-11-10T10:00:00Z",
                "message": {"role": "user", "content": f"Sunucu kurulumu {MARKER}"}}
        (d / "s.jsonl").write_text(json.dumps(line) + "\n", encoding="utf-8", newline="")
        self.assertEqual(backfill.run(self.root, d, now=NOW)["written"], 1)
        (nid,) = self._active()
        self._forget(nid)
        res = backfill.run(self.root, d, now="2026-11-20T00:00:00Z")
        self.assertEqual((res["written"], res["noop"]), (0, 1), res)
        self.assertEqual(self._active(), [])

    def test_agent_may_rewrite_forgotten_text(self):
        (n,) = self.w(draft(TEXT, authored_by="import"))
        self._forget(n.id)
        (again,) = self.w(draft(TEXT, authored_by="agent"), now="2026-11-20T00:00:00Z")
        self.assertEqual(again.status, "written", again.reason)
