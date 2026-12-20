"""S-74 denetim C: regresyon testleri (indeks, recall, kart, görünüm, fixture)."""
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import constants as C
from bellek.core import sources
from bellek import fixture, index, inject, recall, views
from tests.helpers import NOW, VaultCase, draft


def fsrc(ref, quote):
    return {"type": "file", "ref": ref, "quote": quote}


class SourceCap(VaultCase):
    def test_big_file_not_read_and_file_read_once(self):
        small = self.tmp / "small.md"
        small.write_text("lorem  ipsum\nhedef cumle burada\n", encoding="utf-8", newline="")
        big = self.tmp / "big.bin"
        with open(big, "wb") as f:
            f.write(b"ozel ifade burada\n")
            f.truncate(C.get("source_max_bytes") + 1024)
        ds = [draft(f"kayit {i} tekil{i}", source=fsrc(str(big if i < 3 else small),
                                                      "ozel ifade burada" if i < 3 else "hedef  cumle\nburada"))
              for i in range(8)]
        self.w(*ds)
        index.ensure(self.root, NOW)
        opened = []
        real_open = open

        def spy(p, *a, **k):
            opened.append(str(p))
            return real_open(p, *a, **k)
        with mock.patch("bellek.core.sources.open", spy, create=True):
            res = index.catch_up(self.root, NOW)
        self.assertEqual(res["source_changed"], 0)
        self.assertNotIn(str(big), opened)          # dev dosya yenilemede okunmaz
        self.assertEqual(opened.count(str(small)), 1)  # aynı dosya bir kez

    def test_big_file_keeps_stored_status(self):
        big = self.tmp / "big.bin"
        with open(big, "wb") as f:
            f.write(b"x")
            f.truncate(C.get("source_max_bytes") + 1)
        self.assertIsNone(index.source_status(self.root, fsrc(str(big), "yok"), refresh=True))
        self.assertEqual(index.source_status(self.root, fsrc(str(big), "yok")), "stale")

    def test_write_reads_big_source_only_up_to_cap(self):
        # vault._finalize_source indeksle aynı kuralı kullanır: tavanın ötesi okunmaz, yok alıntı yine RET.
        big = self.tmp / "big.bin"
        with open(big, "wb") as f:
            f.write(b"basta duran ifade\n")
            f.truncate(C.get("source_max_bytes") * 4)
        reads = []
        real = sources._load_source

        def spy(p, cap, truncate):
            out = real(p, cap, truncate)
            reads.append(len(out.text))
            return out
        with mock.patch.object(sources, "_load_source", spy):
            (ok,) = self.w(draft("buyuk kaynakli kayit", source=fsrc(str(big), "basta duran ifade")))
        self.assertEqual(ok.status, "written")
        self.assertTrue(reads and max(reads) <= C.get("source_max_bytes"))
        (bad,) = self.w(draft("olmayan alintili kayit", source=fsrc(str(big), "hic gecmeyen ifade")))
        self.assertEqual(bad.status, "rejected")

    def test_status_semantics(self):
        f = self.tmp / "k.md"
        f.write_text("bir  iki\nüç", encoding="utf-8", newline="")
        self.assertEqual(index.source_status(self.root, fsrc(str(f), "iki üç")), "fresh")
        self.assertEqual(index.source_status(self.root, fsrc(str(f), "dört")), "stale")
        self.assertEqual(index.source_status(self.root, fsrc(str(f), "")), "stale")
        self.assertEqual(index.source_status(self.root, fsrc(str(self.tmp / "yok"), "a")), "missing")


class IndexFixes(VaultCase):
    def test_generated_doc_dropped(self):
        d = self.root / "belge.md"
        d.write_text("# B\n\nkangurudiyar içerik\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        self.assertEqual(len(recall.search(self.root, "kangurudiyar", scope="global", now=NOW, log=False).hits), 1)
        d.write_text("---\ngenerated: true\n---\n# B\n\nkangurudiyar içerik\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        self.assertEqual(len(recall.search(self.root, "kangurudiyar", scope="global", now=NOW, log=False).hits), 0)

    def test_invalid_edit_drops_row(self):
        self.w(draft("zebra kuyruğu tekrarlanan test"))
        index.catch_up(self.root, NOW)
        p = self.notes()[0]
        p.write_text(p.read_text(encoding="utf-8").replace('"kind": "fact"', '"kind": "bogus"'), encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        self.assertEqual(len(recall.search(self.root, "zebra kuyruğu", scope="global", now=NOW, log=False).hits), 0)
        c = index.connect(self.root)
        try:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM index_errors").fetchone()[0], 1)
        finally:
            c.close()

    def test_pdf_timeout_is_index_error(self):
        import subprocess
        (self.root / "x.pdf").write_bytes(b"%PDF")
        with mock.patch("shutil.which", return_value="/bin/pdftotext"), \
                mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("p", 60)):
            index.catch_up(self.root, NOW)
        c = index.connect(self.root)
        try:
            self.assertIn("zaman aşımı", c.execute("SELECT error FROM index_errors").fetchone()[0])
        finally:
            c.close()

    def test_doc_paths_prunes_hidden_and_reserved(self):
        for rel in (".git/a.md", "notes/b.md", "node_modules/c.md", "alt/.gizli/d.md", "alt/ok.md", "ok2.md", "AGENTS.md"):
            p = self.root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("# x\n", encoding="utf-8", newline="")
        got = [p.relative_to(self.root).as_posix() for p in index.doc_paths(self.root)]
        self.assertEqual(got, ["alt/ok.md", "ok2.md"])


class RecallFixes(VaultCase):
    def test_cap_applies_after_state_filter(self):
        old = self.w(draft("papatyaxyz eski değer"))[0]
        self.w(draft("papatyaxyz yeni değer", supersedes=[old.id]))
        with mock.patch.dict(C.CONSTANTS["candidate_cap"], {"value": 1}):
            res = recall.search(self.root, "papatyaxyz", scope="global", now=NOW, log=False)
        self.assertEqual(len(res.hits), 1)
        self.assertIn("yeni", res.hits[0].text)

    def test_reason_budget(self):
        self.w(draft("alfazzz gözlem kaydı " + "abc " * 40))
        res = recall.search(self.root, "alfazzz", scope="global", now=NOW, log=False, budget=10)
        self.assertEqual(res.reason, "budget")


class InjectFixes(VaultCase):
    def test_first_sentence_folded_length(self):
        self.assertEqual(inject._first_sentence("Straße ß… ½ Durum: hazır. Sonra."), "Durum: hazır.")

    def test_prompt_context_respects_total_budget(self):
        self.w(draft("alfazzz gözlem kaydı " + "abc " * 40))
        index.catch_up(self.root, NOW)
        text, st = inject.prompt_context(self.root, "alfazzz", "global", now=NOW, session="s", turn_id="t", budget=300)
        self.assertLessEqual(len(text), 300)
        text, st = inject.prompt_context(self.root, "alfazzz", "global", now=NOW, session="s2", turn_id="t", budget=500)
        self.assertTrue(text)
        self.assertLessEqual(len(text), 500)

    def test_pin_cap_holds_in_second_round(self):
        (self.root / "pinned").mkdir()
        for i in range(14):
            (self.root / "pinned" / f"p{i:02d}.md").write_text(f"# Belge {i}\n\n" + "durum satırı uzun metin " * 40, encoding="utf-8", newline="")
        for i in range(40):
            self.w(draft(f"tercih {i} " + "uzun açıklama " * 8, kind="preference", source={"type": "tool", "ref": f"r{i}"}))
        index.catch_up(self.root, NOW)
        c = inject.build_card(self.root, "global")
        pin = sum(len(ln) + 1 for i, ln in c.items if i.startswith("doc:"))
        self.assertLessEqual(pin, inject.PIN_SHARE_MAX)

    def test_tiny_budget_collapses_markers(self):
        self.w(draft("tercih bir", kind="preference"), draft("karar bir", kind="decision"))
        index.catch_up(self.root, NOW)
        full = inject.build_card(self.root, "global", budget=10_000)
        tiny = inject.build_card(self.root, "global", budget=len(inject.HEADER) + 40)
        self.assertLess(len(tiny.text), len(inject.build_card(self.root, "global", budget=1).text) + 1)
        self.assertEqual(tiny.candidates, tiny.returned + tiny.omitted_budget)
        self.assertEqual(full.candidates, full.returned + full.omitted_budget)

    def test_sliced_decisions_counted(self):
        n = C.get("card_recent_decisions") + 3
        for i in range(n):
            self.w(draft(f"karar numara{i} ayrık{i}", kind="decision", source={"type": "tool", "ref": f"d{i}"}))
        index.catch_up(self.root, NOW)
        c = inject.build_card(self.root, "global")
        self.assertEqual(c.candidates, n)
        self.assertEqual(c.candidates, c.returned + c.omitted_budget)


class ViewsFixtureFixes(VaultCase):
    def test_load_prefs_validates(self):
        p = self.root / "prefs.json"
        for bad in ('["x"]', "{bozuk", '{"card_chars":"abc"}', '{"recall_chars":-5}'):
            p.write_text(bad, encoding="utf-8", newline="")
            with self.assertRaises(ValueError):
                views.load_prefs(self.root)
        p.write_text(json.dumps({"mode": "ekonomik", "card_chars": 900}), encoding="utf-8", newline="")
        self.assertEqual(views.load_prefs(self.root)["card_chars"], 900)

    def test_manifest_errors_are_fixture_errors(self):
        d = self.tmp / "fx"
        d.mkdir()
        for content in ("tekparca\n", "abc ../disari.json\n", "abc yok.json\n"):
            (d / "MANIFEST.sha256").write_text(content, encoding="utf-8", newline="")
            with self.assertRaises(fixture.FixtureError) as cm:
                fixture.verify_manifest(d)
            self.assertEqual(cm.exception.code, fixture.EXIT_MANIFEST)


if __name__ == "__main__":
    unittest.main()
