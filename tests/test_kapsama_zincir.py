"""Süpersede zinciri derinliği (S-138) için özellik testi: yinelemesiz `zincir.depths`, aynı kuralları doğrudan
yineleyerek uygulayan basit bir başvuru hesabıyla rastgele (sabit tohumlu) çizgelerde karşılaştırılır. Döngü,
elmas, kendine kenar ve birleştirilmiş baş durumları rastgele çizgelerde kendiliğinden çıkar.
"""

import random
import unittest

from bellek import zincir


def _basvuru(back, node, yol=frozenset()):
    if node in yol:
        return zincir.CYCLE
    yol = yol | {node}
    b = 0
    for s in back.get(node, ()):
        b = max(b, zincir.CYCLE if s in yol else _basvuru(back, s, yol))
    if b >= zincir.CYCLE:
        return zincir.CYCLE
    return 2 if zincir.collapsed(back, node) else 1 + b


class Derinlik(unittest.TestCase):
    def test_rastgele_cizgelerde_basvuru_ile_ayni(self):
        rnd = random.Random(20261213)
        for tur in range(400):
            n = rnd.randint(1, 8)
            dugum = [f"n{i}" for i in range(n)]
            back = {}
            for _ in range(rnd.randint(0, n * 2)):
                a, b = rnd.choice(dugum), rnd.choice(dugum)
                if rnd.random() < 0.8 and a <= b:   # çoğunlukla DAG; arada döngü
                    a, b = max(a, b), min(a, b)
                lst = back.setdefault(a, [])
                if b not in lst:
                    lst.append(b)
            got = zincir.depths(back)
            for d in set(back) | {x for v in back.values() for x in v}:
                with self.subTest(tur=tur, dugum=d, back=back):
                    self.assertEqual(got[d], _basvuru(back, d))

    def test_uzun_zincir_yinelemesiz(self):
        back = {f"n{i}": [f"n{i - 1}"] for i in range(1, 5000)}
        self.assertEqual(zincir.depths(back)["n4999"], 5000)

    def test_kapanis_kendini_icermez_dongude_biter(self):
        back = {"a": ["b"], "b": ["c"], "c": ["a"]}
        self.assertEqual(zincir.closure(back, "a"), ["b", "c"])
        self.assertFalse(zincir.collapsed(back, "a"))
        self.assertEqual(zincir.closure({}, "x"), [])

    def test_birlestirilmis_bas_iki_sayilir(self):
        back = {"d": ["c", "b", "a"], "c": ["b"], "b": ["a"]}
        self.assertTrue(zincir.collapsed(back, "d"))
        self.assertEqual(zincir.depths(back)["d"], 2)
        back["e"] = ["d"]
        self.assertEqual(zincir.depths(back)["e"], 3, "birleştirmeden sonra eklenen halka yeniden sayılır")


if __name__ == "__main__":
    unittest.main()
