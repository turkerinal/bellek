"""Özellik (property) testleri: rastgele ama tohumlu işlem dizileri; her adımda değişmezler.

Örnek tabanlı testlerin kaçırdığı etkileşimleri arar: yaz / süpersede / dispute / restore /
archive / kaynak sil / indeks sil-yeniden kur karışık sırayla, 6 tohum × ~60 adım.
"""

import hashlib
import random
import unittest

from bellek import frontmatter, index, recall, textnorm, vault

from .helpers import VaultCase

VOCAB = ("liman gemi rüzgar fener harita pusula dalga kıyı ada köprü tren istasyon bilet vagon raylar "
         "sunucu port kilit yedek arşiv kanarya ölçüm gecikme indeks kayıt").split()


def ts(i: int) -> str:
    return f"2026-{1 + (i // 600) % 12:02d}-{1 + (i // 20) % 28:02d}T{i % 20:02d}:00:00Z"


class RandomOps(VaultCase):
    def run_seed(self, seed: int, steps: int = 60):
        rnd = random.Random(seed)
        written: list[str] = []
        hashes: dict[str, str] = {}
        sources = []
        for i in range(steps):
            op = rnd.choice(("write", "write", "write", "keyed", "dispute", "restore", "archive", "dup", "unlink", "rebuild"))
            now = ts(i)
            if op in ("write", "keyed", "dup") or not written:
                words = " ".join(rnd.choice(VOCAB) for _ in range(rnd.randint(3, 8)))
                text = f"Kayıt {seed}-{i}: {words}." if op != "dup" or not written else None
                if text is None:
                    meta, body, _ = vault.read_note(self.root, rnd.choice(written))
                    if meta.get("action") or meta["kind"] == "task":
                        continue
                    dr = vault.Draft(kind=meta["kind"], text=meta["text"], source=meta["source"] | {}, body=body,
                                     scope=meta["scope"], entity=meta.get("entity"), attribute=meta.get("attribute"))
                    dr.source.pop("hash", None)
                    (r,) = vault.write(self.root, [dr], now=now, turn_id="p")
                    # Aynı içerik: no-op. Tek istisna: kaynak dosyası silinmişse alıntı gösterilemez → ret.
                    self.assertTrue(r.status == "noop" or (r.status == "rejected" and r.reason.startswith("source.missing")), r)
                    continue
                src = {"type": "tool", "ref": f"prop:{seed}:{i}"}
                if rnd.random() < 0.25:
                    f = self.root / "kaynak" / f"{seed}-{i}.md"
                    f.parent.mkdir(exist_ok=True)
                    f.write_text(f"Satır {words}\n", encoding="utf-8", newline="")
                    src = {"type": "file", "ref": f"kaynak/{seed}-{i}.md", "quote": f"Satır {words}"}
                    sources.append(f)
                kw = {"entity": "nesne", "attribute": f"a{rnd.randint(0, 3)}"} if op == "keyed" else {}
                (r,) = vault.write(self.root, [vault.Draft(kind=rnd.choice(("fact", "decision", "preference")), text=text,
                                                           source=src, **kw)], now=now, turn_id="p")
                self.assertEqual(r.status, "written", r.reason)
                written.append(r.id)
                hashes[r.path] = hashlib.sha256((self.root / r.path).read_bytes()).hexdigest()
            elif op in ("dispute", "restore", "archive"):
                tgt = rnd.choice(written)
                (r,) = vault.write(self.root, [vault.Draft(kind="decision", text=f"{op} {tgt} {i}", source={"type": "tool", "ref": f"prop:{op}:{i}"},
                                                           extra={"action": op, "target": tgt, "reason_code": "prop"})], now=now, turn_id="p")
                self.assertEqual(r.status, "written", r.reason)
                hashes[r.path] = hashlib.sha256((self.root / r.path).read_bytes()).hexdigest()
            elif op == "unlink" and sources:
                f = sources.pop(rnd.randrange(len(sources)))
                if f.exists():
                    f.unlink()
                index.catch_up(self.root, now)
            elif op == "rebuild":
                index.catch_up(self.root, now)
                before = self.snapshot()
                index.db_path(self.root).unlink()
                index.rebuild(self.root, now)
                self.assertEqual(self.snapshot(), before, "yeniden kurma aynı geçerlilik ve aynı sıralamayı vermeli (D13)")
            self.check_invariants(hashes, now)

    def snapshot(self):
        conn = index.connect(self.root)
        try:
            st = index.validity(conn)
        finally:
            conn.close()
        q = recall.search(self.root, "liman gemi sunucu kayıt", scope="global", now="2026-12-31T00:00:00Z", log=False)
        return st, [h.id for h in q.hits]

    def check_invariants(self, hashes, now):
        # D14: authored dosyalar hiç değişmedi; disk = yazılanlar
        for rel, h in hashes.items():
            self.assertEqual(hashlib.sha256((self.root / rel).read_bytes()).hexdigest(), h, rel)
        self.assertEqual(len(list((self.root / "notes").rglob("*.md"))), len(hashes))
        conn = index.connect(self.root)
        try:
            st = index.validity(conn)
            rows = conn.execute("SELECT scope, agent, entity, attribute, id FROM notes_meta WHERE entity IS NOT NULL AND action IS NULL").fetchall()
        finally:
            conn.close()
        # Aynı anahtarda en çok bir aktif kayıt (otomatik süpersede); dispute yalnız diriltir, çoğaltmaz
        active_keys = {}
        for r in rows:
            if st.get(r["id"]) == "active":
                k = (r["scope"], r["agent"], r["entity"], r["attribute"])
                active_keys[k] = active_keys.get(k, 0) + 1
        # Otomatik süpersede her yazımda anahtarın bütün aktiflerini kapatır; dispute yalnız bir öncekini
        # diriltir. Dolayısıyla en çok BİR aktif (eski kontrol ≤2 idi ve iki aktif çelişkiyi kaçırırdı).
        for k, n in active_keys.items():
            self.assertLessEqual(n, 1, f"{k}: {n} aktif")
        # Ö4: muhasebe
        for q in ("liman", "gemi rüzgar", "sunucu port kilit", "zzqx"):
            for mode in ("strict", "explicit"):
                r = recall.search(self.root, q, scope="global", now=now, log=False, mode=mode, budget=600)
                self.assertEqual(r.candidates, r.returned + r.omitted_budget + r.omitted_threshold)
                self.assertLessEqual(r.chars, 600)
                for h in r.hits:
                    self.assertEqual(st.get(h.id), "active", "aktif olmayan kayıt dönmez")

    def test_seed_1(self):
        self.run_seed(1)

    def test_seed_2(self):
        self.run_seed(2)

    def test_seed_3(self):
        self.run_seed(3)

    def test_seed_4(self):
        self.run_seed(4)

    def test_seed_5(self):
        self.run_seed(5)

    def test_seed_6(self):
        self.run_seed(6)


class TextProperties(unittest.TestCase):
    def test_fold_idempotent_and_ascii(self):
        rnd = random.Random(9)
        alphabet = "abcçdefgğhıijklmnoöprsştuüvyzABCÇDEFGĞHIİJKLMNOÖPRSŞTUÜVYZ0123456789 -_.,"
        for _ in range(500):
            s = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 40)))
            f = textnorm.fold_tr(s)
            self.assertEqual(textnorm.fold_tr(f), f)
            self.assertTrue(all(ord(c) < 128 for c in f), repr(f))

    def test_stem_bounded_and_case_insensitive(self):
        # Eski sürüm totolojiydi (uzun kelimede stem(x)==stem(x); "i" içeren kelimede kontrol atlanıyordu).
        rnd = random.Random(11)
        for _ in range(2000):
            w = "".join(rnd.choice("abcçdefgğhıijklmnoöprsştuüvyz") for _ in range(rnd.randint(2, 14)))
            t = textnorm.terms(w)
            up = w.replace("i", "İ").replace("ı", "I").upper()
            self.assertEqual(textnorm.terms(up), t, w)
            for raw, x in zip([r for r in textnorm.raw_tokens(w) if len(r) >= 2 and r not in textnorm.STOPWORDS], t):
                self.assertTrue(raw.startswith(x[:-1]), (raw, x))      # kök kelimenin önekidir (son harf yumuşayabilir)
                self.assertGreaterEqual(len(x), min(len(raw), 3), (raw, x))  # kök _MIN_STEM-1'den kısa olmaz

    def test_frontmatter_roundtrip(self):
        rnd = random.Random(13)
        for _ in range(200):
            meta = {f"k{i}": rnd.choice(["değer", 1, 2.5, None, True, ["a", "ğ"], {"i": "ç"}]) for i in range(rnd.randint(0, 6))}
            body = "".join(rnd.choice("ab\n#şı ") for _ in range(rnd.randint(0, 50)))
            m2, b2 = frontmatter.parse(frontmatter.dump(meta, body))
            self.assertEqual(m2, meta)
            self.assertEqual(b2.rstrip("\n"), body.rstrip("\n").lstrip("\n"))

    def test_slug_ascii_bounded(self):
        rnd = random.Random(17)
        for _ in range(300):
            s = "".join(rnd.choice("Iıİiğüşöç abc-!?") for _ in range(rnd.randint(0, 120)))
            slug = textnorm.slugify(s, 5, 60)
            self.assertTrue(slug and len(slug) <= 60 and all(c.isascii() for c in slug))


if __name__ == "__main__":
    unittest.main()
