"""S-190: recall_log dönen her kaydın kaynağını (lexical / vector / both) yazar; sonuç ve çıktı değişmez."""

from __future__ import annotations

import json
import sqlite3
import unittest
from unittest import mock

from bellek import index, recall

from .helpers import NOW, VaultCase, draft

ESKI = [c for c in index.RECALL_LOG_COLS if c != "hit_sources"]


def satirlar(root) -> list[dict]:
    conn = index.connect(root)
    try:
        return [dict(r) for r in conn.execute("SELECT * FROM recall_log ORDER BY rowid")]
    finally:
        conn.close()


class Kaynak(VaultCase):
    def setUp(self):
        super().setUp()
        self.a, self.b, self.c = (x.id for x in self.w(
            draft("Zeplin raporu cuma günü yazılır."), draft("Zeplin raporu arşivde durur."), draft("Mandalina kasası mutfakta.")))

    def ara(self, vektor=None, **kw):
        with mock.patch.object(recall.vektor, "search", return_value=vektor):
            return recall.search(self.root, "zeplin raporu", scope="global", now=NOW, vector=vektor is not None, **kw)

    def kaynaklar(self) -> dict[str, str]:
        r = satirlar(self.root)[-1]
        ids, src = r["hit_ids"].split(","), r["hit_sources"].split(",")
        self.assertEqual(len(ids), len(src))
        return dict(zip(ids, src))

    def test_vector_off_is_lexical(self):
        self.ara()
        self.assertEqual(self.kaynaklar(), {self.a: "lexical", self.b: "lexical"})

    def test_lexical_vector_and_both(self):
        res = self.ara([(self.c, 0.9), (self.b, 0.8)])
        k = self.kaynaklar()
        self.assertEqual(k, {self.a: "lexical", self.b: "both", self.c: "vector"})
        self.assertEqual(list(k), [h.id for h in res.hits], "sıra hit_ids ile aynı")

    def test_first_lexical_hits_are_marked_both_too(self):
        # İlk `vektor_lex_keep` sonuç yerinde kalır ve vektör döngüsünde atlanır; kaynağı yine ikisidir.
        self.ara([(self.a, 0.9), (self.b, 0.8)])
        self.assertEqual(self.kaynaklar(), {self.a: "both", self.b: "both"})

    def test_failed_or_empty_vector_is_lexical(self):
        for v in ([], None):
            with mock.patch.object(recall.vektor, "search", return_value=v):
                recall.search(self.root, "zeplin raporu", scope="global", now=NOW, vector=True)
            self.assertEqual(set(self.kaynaklar().values()), {"lexical"})

    def test_empty_result_is_known_not_null(self):
        recall.search(self.root, "zzqx plmo", scope="global", now=NOW)
        self.assertEqual((satirlar(self.root)[-1]["hit_ids"], satirlar(self.root)[-1]["hit_sources"]), ("", ""))

    def test_output_does_not_carry_source(self):
        res = self.ara([(self.c, 0.9), (self.b, 0.8)], explain=True)
        self.assertNotIn("origin", json.dumps(res.as_dict()))
        for h in res.hits:
            self.assertNotIn(h.origin, h.render())

    def test_log_has_no_record_text_or_raw_query(self):
        self.ara([(self.c, 0.9)])
        metin = json.dumps(satirlar(self.root)[-1], ensure_ascii=False)
        for x in ("zeplin raporu", "cuma günü", "Mandalina kasası"):
            self.assertNotIn(x, metin)

    def test_old_log_is_carried_and_source_stays_unknown(self):
        for q in ("zeplin raporu", "zzqx plmo", "mandalina"):
            recall.search(self.root, q, scope="global", now=NOW, session="eski")
        p = index.db_path(self.root)
        conn = sqlite3.connect(p)
        conn.execute("ALTER TABLE recall_log DROP COLUMN hit_sources") if sqlite3.sqlite_version_info >= (3, 35) else self.skipTest("eski SQLite")
        conn.execute("UPDATE meta SET value='12.' || substr(value, instr(value, '.') + 1) WHERE key='version'")
        conn.commit()
        once = conn.execute(f"SELECT {','.join(ESKI)} FROM recall_log ORDER BY rowid").fetchall()
        conn.close()
        with mock.patch("sys.stderr"):
            sonra = satirlar(self.root)
        self.assertEqual([tuple(r[c] for c in ESKI) for r in sonra], once)
        self.assertEqual([r["hit_sources"] for r in sonra], [None] * 3, "kaynak tahminle doldurulmaz")
        self.ara()
        index.rebuild(self.root, NOW)
        self.assertEqual([r["hit_sources"] for r in satirlar(self.root)], [None] * 3 + ["lexical,lexical"])


if __name__ == "__main__":
    unittest.main()
