"""S-87: kullanım raporu (`bellek kullanim`) — salt okuma, birebir sayım, eski şema, telemetri taşınması."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path

from bellek import index, inject, kullanim, vault
from tests.helpers import VaultCase, draft

BIN = Path(__file__).resolve().parent.parent / "bin" / "bellek"
NOW = "2026-11-20T12:00:00Z"  # pencere (14 gün): 2026-11-06T12:00:00Z → NOW
OLD = "2026-11-01T09:00:00Z"   # pencere öncesi
WRITE = "2026-11-02T08:00:00Z"  # kayıtların yazıldığı an (pencere öncesi: "yeni" sayılmazlar)
SECRET = "Kırmızı defter şifresi gizli saklanır."


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


class Base(VaultCase):
    def wr(self, text, kind="preference", now=WRITE, **kw):
        (r,) = vault.write(self.root, [draft(text, kind=kind, **kw)], now=now, turn_id="t")
        self.assertEqual(r.status, "written", r.reason)
        return r.id

    def inj(self, rows):
        conn = index.connect(self.root)
        try:
            conn.executemany("INSERT INTO injections VALUES(?,?,?,?,?,?)", rows)
            conn.commit()
        finally:
            conn.close()

    def rl(self, rows):
        """(ts, session, mode, hit_ids) satırları."""
        conn = index.connect(self.root)
        try:
            for ts, sess, mode, hits in rows:
                conn.execute("INSERT INTO recall_log(ts, session, query, candidates, returned, omitted_budget, "
                             "omitted_threshold, top_score, duration_ms, reason, query_hash, terms, scope, mode, hit_ids) "
                             "VALUES(?,?,'',0,?,0,0,NULL,1.0,'ok','sha256:x','', 'global', ?, ?)",
                             (ts, sess, len([h for h in hits.split(",") if h]), mode, hits))
            conn.commit()
        finally:
            conn.close()


class Sayim(Base):
    def setUp(self):
        super().setUp()
        self.a = self.wr("Kullanıcıya üstadım diye hitap edilir.")
        self.b = self.wr("Yanıtlar kısa tutulur.")
        self.c = self.wr("Testler iki kez koşulmaz.", kind="lesson", extra={"pattern": "iki kez", "why_wrong": "yavaş"})
        self.d = self.wr("Indeks SQLite ile tutulur.", kind="decision")
        self.e = self.wr("Hiç görünmeyen tercih kaydı burada.")
        self.f = self.wr("Arşivlenecek tercih kaydı burada.")
        self.g = self.wr("Eski tercih yerine yenisi gelir.")
        self.g2 = self.wr("Yeni tercih eskisinin yerini aldı.", supersedes=[self.g])
        self.h = self.wr("Unutulacak tercih kaydı burada.")
        self.p = self.wr(SECRET, extra={"visibility": "private"})
        self.q = self.wr("Yedek prosedürü adım adım.", kind="procedure", body="## Adımlar\n1. kontrol et\n")
        self.fact = self.wr("Sunucu adı aslan.", kind="fact")
        self.wr("arşiv", kind="decision", extra={"action": "archive", "target": self.f, "reason_code": "x"})
        self.wr("kayıt unutuldu; metin gizlendi (tombstone)", kind="decision",
                extra={"action": "forget", "target": self.h, "reason_code": "forget"})
        t1, t2, t3 = "2026-11-10T10:00:00Z", "2026-11-11T10:00:00Z", "2026-11-12T10:00:00Z"
        self.inj([
            # A: iki kart turu; ikinci tur sıkıştırılmış oturumda (kök anahtar aynı) + kesilmiş satır biçimi (ek satır)
            (t1, "s1", f"s1-{t1}", self.a, 50, "h1"),
            (t2, "s1:compacted", f"s1-{t2}", self.a, 50, "h1"),
            (t2, "s1:compacted", f"s1-{t2}", self.a, 30, "h1v"),
            # B: bir kart turu + bir istem turu (aynı ts/oturumla strict recall_log eşleşmesi)
            (t1, "s1", f"s1-{t1}", self.b, 40, "h2"),
            (t3, "s2", f"s2-{t3}", self.b, 44, "h2"),
            # fact: kart turu (tür payı için)
            (t1, "s1", f"s1-{t1}", self.fact, 20, "h3"),
            # bilinmeyen kimlik (kanarya/fixture)
            (t1, "canary", "canary", "canary", 10, "h4"),
            # E: yalnız pencere ÖNCESİ görünme: "hiç görünmeyen"de kalır, son_gorulme dolu
            (OLD, "s0", f"s0-{OLD}", self.e, 33, "h5"),
            # P (private): pencere dışı, satır yok → hiç görünmeyen; metin sızmamalı
        ])
        self.rl([
            (t3, "s2", "strict", self.b),                    # B'nin istem enjeksiyonu
            ("2026-11-13T10:00:00Z", "", "explicit", f"{self.c},{self.c},{self.a}"),  # C ikilenmiş kimlik → 1 isabet
            ("2026-11-14T10:00:00Z", "", "explicit", self.c),
            (OLD, "", "explicit", self.d),                 # pencere öncesi: sayılmaz
            ("2026-11-15T10:00:00Z", "s3", "strict", ""),  # boş sonuç
        ])

    def test_sayilar_birebir(self):
        d = kullanim.report(self.root, NOW)
        by = {x["id"]: x for x in d["records"]}
        self.assertEqual((by[self.a]["kart"], by[self.a]["istem"], by[self.a]["chars"]), (2, 0, 100))
        self.assertEqual(by[self.a]["recall"], {"explicit": 1})
        self.assertEqual((by[self.b]["kart"], by[self.b]["istem"], by[self.b]["chars"]), (1, 1, 84))
        self.assertEqual(by[self.b]["recall"], {"strict": 1})
        self.assertEqual((by[self.c]["gorunme"], by[self.c]["recall_hits"]), (0, 2))
        self.assertNotIn(self.d, by)
        self.assertNotIn(self.e, by)
        self.assertEqual(by["canary"]["kind"], "bilinmeyen")
        t = d["totals"]
        self.assertEqual(t["injection_rows"], 7)  # pencere içi ham satır (OLD hariç)
        self.assertEqual((t["gorunme"], t["kart"], t["istem"]), (6, 5, 1))
        self.assertEqual(t["chars"], 100 + 84 + 20 + 10)
        self.assertEqual((t["recall_rows"], t["recall_hits"]), (4, 4))
        self.assertEqual(t["unknown_ids"], 1)
        # sqlite COUNT ile çapraz denetim
        conn = sqlite3.connect(index.db_path(self.root))
        n = conn.execute("SELECT COUNT(*) FROM injections WHERE ts >= ? AND ts <= ?", (d["since"], NOW)).fetchone()[0]
        conn.close()
        self.assertEqual(n, t["injection_rows"])

    def test_tur_payi(self):
        d = kullanim.report(self.root, NOW)
        k = {x["kind"]: x for x in d["by_kind"]}
        self.assertEqual(k["preference"]["chars"], 184)
        self.assertEqual(k["fact"]["chars"], 20)
        self.assertEqual(k["bilinmeyen"]["chars"], 10)
        self.assertEqual(k["preference"]["pay_yuzde"], round(100 * 184 / 214, 1))
        self.assertNotIn("lesson", k)  # yalnız recall isabeti: bağlam karakteri yok

    def test_hic_gorunmeyen(self):
        d = kullanim.report(self.root, NOW)
        ids = [x["id"] for x in d["never_seen"]]
        self.assertIn(self.e, ids)
        self.assertIn(self.p, ids)
        self.assertIn(self.d, ids)   # yalnız pencere öncesi recall isabeti
        self.assertIn(self.q, ids)
        self.assertIn(self.g2, ids)
        for gone in (self.a, self.b, self.c, self.f, self.g, self.h, self.fact):
            self.assertNotIn(gone, ids)
        e = next(x for x in d["never_seen"] if x["id"] == self.e)
        self.assertEqual(e["son_gorulme"], OLD)
        self.assertFalse(e["pencerede_yeni"])
        dd = next(x for x in d["never_seen"] if x["id"] == self.d)
        self.assertEqual(dd["son_gorulme"], OLD)
        self.assertEqual(d["never_seen_by_kind"], {"preference": 3, "lesson": 0, "decision": 1, "procedure": 1})
        # Arşiv/forget karar satırları (action) kural kaydı sayılmaz
        self.assertEqual(d["active_rule_records"]["decision"], 1)

    def test_private_metin_sizmaz(self):
        d = kullanim.report(self.root, NOW)
        blob = json.dumps(d, ensure_ascii=False) + kullanim.render(d, 1000)
        self.assertNotIn("şifresi", blob)
        self.assertNotIn(SECRET, blob)
        self.assertIn(self.p, blob)  # kimlik görünür

    def test_pencere_sonrasi_yaratilan_listeye_girmez(self):
        late = self.wr("Gelecekte yazılmış tercih kaydı.", now="2026-11-25T00:00:00Z")
        d = kullanim.report(self.root, NOW)
        self.assertNotIn(late, [x["id"] for x in d["never_seen"]])
        fresh = self.wr("Pencere içinde yeni tercih kaydı.", now="2026-11-19T00:00:00Z")
        d = kullanim.report(self.root, NOW)
        x = next(x for x in d["never_seen"] if x["id"] == fresh)
        self.assertTrue(x["pencerede_yeni"])

    def test_days_penceresi(self):
        d = kullanim.report(self.root, NOW, days=30)  # OLD artık içeride
        by = {x["id"]: x for x in d["records"]}
        self.assertEqual(by[self.e]["kart"], 1)
        self.assertEqual(by[self.d]["recall"], {"explicit": 1})
        self.assertNotIn(self.e, [x["id"] for x in d["never_seen"]])

    def test_deterministik_ve_salt_okuma(self):
        p = index.db_path(self.root)
        before = _sha(p)
        d1 = kullanim.report(self.root, NOW)
        d2 = kullanim.report(self.root, NOW)
        self.assertEqual(json.dumps(d1, sort_keys=True), json.dumps(d2, sort_keys=True))
        self.assertEqual(kullanim.render(d1), kullanim.render(d2))
        self.assertEqual(_sha(p), before)
        ids = [x["id"] for x in d1["records"]]
        keyed = sorted(d1["records"], key=lambda x: (-x["toplam"], -x["gorunme"], x["id"]))
        self.assertEqual(ids, [x["id"] for x in keyed])

    def test_yeniden_kurmada_telemetri_tasinir(self):
        d1 = kullanim.report(self.root, NOW)
        index.rebuild(self.root, NOW)
        d2 = kullanim.report(self.root, NOW)
        self.assertEqual(d1["totals"], d2["totals"])
        self.assertEqual(d1["records"], d2["records"])
        self.assertEqual(d1["never_seen"], d2["never_seen"])

    def test_host_dagilimi(self):
        sd = self.root / ".index" / "sessions"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "s1.json").write_text(json.dumps({"host": "claude", "prompts": ["GİZLİ istem"]}), encoding="utf-8", newline="")
        (sd / "s2.json").write_text(json.dumps({"host": "opencode"}), encoding="utf-8", newline="")
        d = kullanim.report(self.root, NOW)
        self.assertEqual(d["hosts"], {"claude": 4, "bilinmiyor": 1, "opencode": 1})
        self.assertNotIn("GİZLİ", json.dumps(d, ensure_ascii=False))

    def test_cli(self):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), "kullanim", "--json"], capture_output=True, text=True,
                           timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["days"], 14)
        self.assertIn("never_seen", d)
        r = subprocess.run([sys.executable, str(BIN), "kullanim", "--days", "3650", "--limit", "2"], capture_output=True,
                           text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("kullanım raporu · son 3650 gün", r.stdout)
        self.assertNotIn("şifresi", r.stdout)
        r = subprocess.run([sys.executable, str(BIN), "kullanim", "--days", "0"], capture_output=True, text=True,
                           timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2)


class GercekKanca(Base):
    """Kanca yolu (`session_context` + `prompt_context`) tabloları doldurur; rapor kart/istem ayrımını bulur."""

    def test_kart_ve_istem(self):
        from bellek import kisaid
        a = self.wr("Kullanıcıya üstadım diye hitap edilir.")
        f = self.wr("Sunucunun adı kaplan olarak bilinir.", kind="fact")
        conn = index.connect(self.root)
        try:
            labs = kisaid.labels([a, f], kisaid.universe(conn))
        finally:
            conn.close()
        t1, t2 = "2026-11-19T10:00:00Z", "2026-11-19T10:01:00Z"
        text, _ = inject.session_context(self.root, "global", now=t1, session="k1", turn_id=f"k1-{t1}")
        self.assertIn(labs[a], text)
        ptext, _ = inject.prompt_context(self.root, "sunucunun adı kaplan mı", "global", now=t2, session="k1",
                                         turn_id=f"k1-{t2}")
        d = kullanim.report(self.root, NOW)
        by = {x["id"]: x for x in d["records"]}
        self.assertEqual((by[a]["kart"], by[a]["istem"]), (1, 0))
        self.assertNotIn(labs[f], text)  # fact kartta yok, yalnız istem bağlamında gelir
        self.assertIn(labs[f], ptext)
        self.assertEqual((by[f]["kart"], by[f]["istem"], by[f]["recall"].get("strict")), (0, 1, 1))
        conn = sqlite3.connect(index.db_path(self.root))
        try:
            n = conn.execute("SELECT COUNT(DISTINCT session||'|'||turn_id||'|'||note_id) FROM injections").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(d["totals"]["gorunme"], n)


class EskiVeBos(Base):
    def test_indeks_yok_olusturulmaz(self):
        p = index.db_path(self.root)
        for suf in ("", "-wal", "-shm"):
            Path(str(p) + suf).unlink(missing_ok=True)
        d = kullanim.report(self.root, NOW)
        self.assertEqual(d["index"], "missing")
        self.assertFalse(p.exists())
        self.assertEqual(d["totals"]["gorunme"], 0)
        self.assertIn("indeks yok", kullanim.render(d))

    def test_bos_indeks(self):
        index.rebuild(self.root, NOW)
        d = kullanim.report(self.root, NOW)
        self.assertEqual(d["index"], "ok")
        self.assertEqual(d["records"], [])
        self.assertEqual(d["never_seen"], [])
        self.assertEqual(d["never_seen_total"], 0)
        kullanim.render(d)

    def _old_db(self, sql: str) -> Path:
        p = index.db_path(self.root)
        for suf in ("", "-wal", "-shm"):
            Path(str(p) + suf).unlink(missing_ok=True)
        p.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(p)
        conn.executescript(sql)
        conn.commit()
        conn.close()
        return p

    def test_telemetri_tablosu_olmayan_eski_indeks(self):
        p = self._old_db("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                         "INSERT INTO meta VALUES('version','3');"
                         "CREATE TABLE notes_meta(id TEXT PRIMARY KEY, kind TEXT, scope TEXT, action TEXT, target TEXT, "
                         "created TEXT, visibility TEXT);"
                         "CREATE TABLE supersedes(src TEXT, dst TEXT);"
                         "INSERT INTO notes_meta VALUES('2026-11-01-x','preference','global',NULL,NULL,'2026-11-01T00:00:00Z','internal');")
        before = _sha(p)
        d = kullanim.report(self.root, NOW)
        self.assertEqual(d["index"], "ok")
        self.assertEqual(d["index_version"], "3")
        txt = " ".join(d["notes"])
        self.assertIn("injections tablosu yok", txt)
        self.assertIn("recall_log tablosu yok", txt)
        self.assertEqual([x["id"] for x in d["never_seen"]], ["2026-11-01-x"])
        self.assertEqual(_sha(p), before)  # yükseltilmedi, yeniden kurulmadı
        self.assertIn("eski şema", kullanim.render(d))

    def test_hit_ids_olmayan_recall_log(self):
        self._old_db("CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);"
                     "INSERT INTO meta VALUES('version','5');"
                     "CREATE TABLE recall_log(ts TEXT, session TEXT, query TEXT, returned INTEGER);"
                     "INSERT INTO recall_log VALUES('2026-11-19T00:00:00Z','s','',1);"
                     "CREATE TABLE injections(ts TEXT NOT NULL, session TEXT NOT NULL, turn_id TEXT NOT NULL, "
                     "note_id TEXT NOT NULL, chars INTEGER NOT NULL, text_hash TEXT NOT NULL);"
                     "INSERT INTO injections VALUES('2026-11-19T00:00:00Z','s','s-1','a',12,'h');")
        d = kullanim.report(self.root, NOW)
        self.assertIn("recall_log.hit_ids yok", " ".join(d["notes"]))
        self.assertIn("notes_meta yok", " ".join(d["notes"]))
        self.assertEqual(d["totals"]["gorunme"], 1)
        self.assertIsNone(d["never_seen_total"])
        self.assertIn("hesaplanamadı", kullanim.render(d))

    def test_bozuk_indeks(self):
        p = self._old_db("")
        p.write_bytes(b"bu bir sqlite dosyasi degil" * 100)
        d = kullanim.report(self.root, NOW)
        self.assertEqual(d["index"], "unreadable")
        kullanim.render(d)

    def test_sqlite_uri_quoting_special_chars(self):
        from bellek import denetle, vault
        qroot = self.tmp / ("vault%3Fx=1#frag" if os.name == "nt" else "vault?x=1#frag")  # Windows adında ? geçersiz
        vault.init_vault(qroot)
        index.rebuild(qroot, NOW)
        stray = self.tmp / "vault"
        self.assertFalse(stray.exists())

        d = kullanim.report(qroot, NOW)
        self.assertEqual(d["index"], "ok")
        self.assertEqual(d["notes"], [], f"gerçek indeks okunmalıydı: {d['notes']}")
        self.assertFalse(stray.exists(), "salt okunur rapor yol dışında dosya oluşturmamalı")

        c1 = denetle._open_ro(index.db_path(qroot))
        try:
            tbls = {r[0] for r in c1.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("notes_meta", tbls)
        finally:
            c1.close()
        self.assertFalse(stray.exists())

        # vektor_sunucu.py de uri kaçışlı açmalı (statik + canlı kontrol)
        src = (Path(__file__).resolve().parents[1] / "bellek" / "vektor_sunucu.py").read_text(encoding="utf-8")
        self.assertNotIn('f"file:{idx}?mode=ro"', src)
