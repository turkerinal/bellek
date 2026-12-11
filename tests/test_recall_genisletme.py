"""`recall._expand_unknown`: dev istemde (on binlerce terim) terim başına iki SQLite sorgusu atıyordu (90 bin terimde
180 bin sorgu ≈0,8 sn; 5 sn kanca bütçesinin büyük payı). Çok terimde sözlük bir kez okunur, önek seçimi ikili
aramayla yapılır; seçim kuralı (en sık terim, eşitlikte alfabetik ilk) ve sonuç terim terim aynıdır."""

import random
import sqlite3
import unittest

from bellek import index, recall

from .helpers import VaultCase, draft


class _SayanBag:
    """sqlite3.Connection sarmalayıcısı: execute çağrılarını sayar."""

    def __init__(self, conn):
        self._c = conn
        self.n = 0

    def execute(self, *a, **k):
        self.n += 1
        return self._c.execute(*a, **k)


class GenisletmeToplu(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 olarak ayarlandı; sertifikaların süresi doldu."),
               draft("Sertifika yenileme betiği ve sunucular için yedekleme planı."),
               draft("Portlar: ssh 2222, web 8443; yedekler gece alınır."))
        self.conn = index.connect(self.root)
        self.addCleanup(self.conn.close)
        self.vocab = [r[0] for r in self.conn.execute("SELECT DISTINCT term FROM terms")]
        self.assertTrue(self.vocab)

    def _sorgu_terimleri(self, n: int) -> list[str]:
        rnd = random.Random(5)
        out = []
        for i in range(n):
            v = rnd.choice(self.vocab)
            secim = i % 4
            if secim == 0:
                out.append(v)  # bilinen terim
            elif secim == 1:
                out.append(v[: max(4, len(v) - 1)])  # önek: genişletilmeli
            elif secim == 2:
                out.append(f"k{rnd.randint(0, 10 ** 9)}")  # hiç eşleşmeyen
            else:
                out.append(v[:3])  # kısa: olduğu gibi kalır
        return out

    def test_toplu_yol_tekil_yolla_ayni(self):
        terimler = self._sorgu_terimleri(3000)
        self.assertEqual(recall._expand_unknown(self.conn, terimler), recall._expand_unknown_tekil(self.conn, terimler))

    def test_cok_terimde_sorgu_sayisi_sabit(self):
        terimler = self._sorgu_terimleri(3000)
        bag = _SayanBag(self.conn)
        recall._expand_unknown(bag, terimler)
        self.assertLessEqual(bag.n, 2, f"terim başına sorgu: {bag.n} execute")

    def test_az_terimde_tekil_yol(self):
        terimler = ["sunucu", "sertifik", "yedekl", "abc"]
        self.assertEqual(recall._expand_unknown(self.conn, terimler), recall._expand_unknown_tekil(self.conn, terimler))

    def test_esitlikte_alfabetik_ilk(self):
        c = sqlite3.connect(":memory:")
        c.row_factory = sqlite3.Row
        c.execute("CREATE TABLE terms(id TEXT, term TEXT, tf INTEGER)")
        c.executemany("INSERT INTO terms VALUES (?,?,1)",
                      [("a", "portb"), ("b", "portb"), ("a", "porta"), ("c", "porta"), ("d", "portc")])
        terimler = ["port"] * (recall._GENISLET_TOPLU_ESIK + 1)
        self.assertEqual(set(recall._expand_unknown(c, terimler)), {"porta"})
        self.assertEqual(recall._expand_unknown_tekil(c, ["port"]), ["porta"])


if __name__ == "__main__":
    unittest.main()
