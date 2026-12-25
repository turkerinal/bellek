"""S-196: uzun mesajda arama hızlanır, sonuç değişmez. Süre ölçülmez; sayımlar eski sorgularla karşılaştırılır,
sorgu planının kayıt satırı okumadan dizinden yürüdüğü denetlenir."""

import random
import sqlite3
import unittest

from bellek import index, recall, textnorm

from .helpers import NOW, VaultCase, draft

SOZ = [a + b for a in ("kira", "tele", "mono", "gala", "peri", "zepl", "karo", "firo") for b in ("bat", "dok", "gon", "zum", "pir", "vek")]


def _kok_basvuru(t: str) -> str:
    """0.134.0'daki ek budama: tablo baştan sona gezilir."""
    if t.isdigit() or len(t) <= textnorm._MIN_STEM or not t.isascii():
        return t
    for _ in range(4):
        for suf in textnorm._SUFFIXES:
            if t.endswith(suf) and len(t) - len(suf) >= textnorm._MIN_STEM - (suf not in textnorm._UZUN_KOK_EKLERI):
                t = t[: -len(suf)]
                break
        else:
            break
    if len(t) >= textnorm._MIN_STEM and t[-1] in textnorm._SOFTEN:
        t = t[:-1] + textnorm._SOFTEN[t[-1]]
    return t


class _Karsilastiran:
    """Bağlantı sarmalayıcısı: iki sayım sorgusunun yanında 0.134.0'daki karşılığını da koşar."""

    def __init__(self, conn):
        self._c, self.df, self.ortak = conn, [], []

    def execute(self, sql, args=()):
        rows = self._c.execute(sql, args).fetchall()
        n = len(args)
        if "NOT IN (SELECT id FROM notes_meta" in sql:
            eski = self._c.execute(
                "SELECT t.term, COUNT(*) c FROM terms t JOIN notes_meta m ON m.id=t.id WHERE m.action IS NULL "
                f"AND t.term IN ({','.join('?' * n)}) GROUP BY t.term", args).fetchall()
            self.df.append((sorted(map(tuple, rows)), sorted(map(tuple, eski))))
        elif "CROSS JOIN" in sql:
            ic, kalan = sql.split("GROUP BY id) s CROSS JOIN notes_meta m ON m.id=s.id WHERE m.action IS NULL ")
            soru = ic.split("WHERE term IN ")[1].strip()
            eski = self._c.execute(
                "SELECT m.id, m.created, COUNT(t.term) shared FROM terms t JOIN notes_meta m ON m.id=t.id "
                f"WHERE t.term IN {soru} AND m.action IS NULL {kalan} GROUP BY m.id", args).fetchall()
            self.ortak.append((sorted(map(tuple, rows)), sorted(map(tuple, eski))))
        return _Satirlar(rows)


class _Satirlar(list):
    def fetchone(self):
        return self[0] if self else None

    def fetchall(self):
        return self


class UzunMesaj(VaultCase):
    def setUp(self):
        super().setUp()
        rnd = random.Random(3)
        cumle = lambda k: " ".join(rnd.choice(SOZ) for _ in range(k))  # noqa: E731
        ids = [r.id for r in self.w(*(draft(f"{cumle(6)} {i}.", body=cumle(20), scope=rnd.choice(["global", "projx", "projy"]))
                                      for i in range(60)))]
        # Karar kaydının kendi metni de indekslenir; belge sıklığına girmemeli.
        self.w(draft(f"Yanlış: {cumle(5)}", kind="decision",
                     extra={"action": "dispute", "target": ids[0], "reason_code": "wrong"}))
        self.conn = index.connect(self.root)
        self.addCleanup(self.conn.close)
        self.mesaj = " ".join(SOZ) + " " + " ".join(f"bilinmeyen{i}" for i in range(700))

    def _ara(self, conn, q, as_of=None):
        return recall._lexical(conn, q, scope="projx", now=NOW, agent=None, isolate=False, kinds=None, as_of=as_of,
                               exclude_ids=set(), explain=True, mode="strict", include_private=False)

    def test_sayimlar_eski_sorgularla_ayni(self):
        self.assertGreater(self.conn.execute(
            "SELECT COUNT(*) FROM terms t JOIN notes_meta m ON m.id=t.id WHERE m.action IS NOT NULL").fetchone()[0], 0)
        for q in (self.mesaj, SOZ[0] + " " + SOZ[1]):
            for as_of in (None, NOW):
                bag = _Karsilastiran(self.conn)
                lx = self._ara(bag, q, as_of)
                self.assertTrue(lx.cand_ids)
                self.assertTrue(bag.df and bag.ortak)
                for yeni, eski in bag.df + bag.ortak:
                    self.assertEqual(yeni, eski)
        self.assertGreater(len(set(textnorm.terms(self.mesaj))), 500)  # uzun mesaj birden çok parçaya bölünür

    def test_sayim_yalniz_dizinden(self):
        for ek in ("GROUP BY id", "AND id NOT IN (SELECT id FROM notes_meta WHERE action IS NOT NULL) GROUP BY term"):
            plan = " | ".join(r[3] for r in self.conn.execute(
                f"EXPLAIN QUERY PLAN SELECT COUNT(*) FROM terms WHERE term IN ('a','b') {ek}"))
            self.assertIn("COVERING INDEX ix_terms_term_id", plan)
            if "notes_meta" in ek:
                self.assertIn("COVERING INDEX ix_meta_action", plan)

    def test_eski_indeks_yerinde_yukselir(self):
        n = self.conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0]
        self.conn.close()
        c = sqlite3.connect(index.db_path(self.root))
        c.executescript("DROP INDEX ix_terms_term_id; DROP INDEX ix_meta_action; CREATE INDEX ix_terms_term ON terms(term);"
                        "INSERT INTO meta(key, value) VALUES('sinama', '1');")
        c.close()
        self.conn = index.connect(self.root)
        self.addCleanup(self.conn.close)
        adlar = {r[0] for r in self.conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        self.assertLessEqual({"ix_terms_term_id", "ix_meta_action"}, adlar)
        self.assertNotIn("ix_terms_term", adlar)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0], n)
        # İşaret duruyor: indeks baştan kurulmadı.
        self.assertIsNotNone(self.conn.execute("SELECT 1 FROM meta WHERE key='sinama'").fetchone())


class EkBudama(unittest.TestCase):
    def test_tabloyu_gezen_yolla_ayni(self):
        rnd = random.Random(11)
        for _ in range(40000):
            t = ("".join(rnd.choice("abcdeghiklmnoprstuvyz") for _ in range(rnd.randint(1, 7)))
                 + "".join(rnd.choice(textnorm._SUFFIXES) for _ in range(rnd.randint(0, 4))))
            self.assertEqual(textnorm._stem_hesap(t), _kok_basvuru(t), t)


if __name__ == "__main__":
    unittest.main()
