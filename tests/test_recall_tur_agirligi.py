"""Denetim 2026-12-11: kişisel asistan sorularında aramanın iyileştirmeleri.

1. Türkçe kip/istek/iyelik ekleri indeks ve sorguda aynı köke iner ("vermeliyim"→ver, "hitabım"→hitap).
2. Zamir ve soru sözcükleri (bana, nerede, hangisi, miyim, zaman) ve "etmek" yardımcı fiili terim değildir.
3. Aynı sözcüksel skorda tercih ve ders, kanca episode'unun önünde sıralanır (`kind_mult_*`, `hook_episode_mult`).
"""

import unittest

from bellek import constants as C
from bellek import recall, textnorm

from .helpers import NOW, VaultCase, draft


class Budayici(unittest.TestCase):
    def test_kip_ve_istek_ekleri(self):
        self.assertEqual(textnorm.terms("vermeliyim"), ["ver"])
        self.assertEqual(textnorm.terms("yapmalı"), ["yap"])
        self.assertEqual(textnorm.terms("okuyalım"), ["oku"])
        self.assertEqual(textnorm.terms("kurabilir"), ["kur"])
        self.assertEqual(textnorm.terms("yapmam"), ["yap"])

    def test_iyelik_kok_yemez(self):
        self.assertEqual(textnorm.terms("hitabım"), textnorm.terms("hitap"))
        self.assertEqual(textnorm.terms("adresim"), textnorm.terms("adres"))
        # Kısa kökte -im/-um budanmaz: "doğum" kelimesi "dog" olmaz.
        self.assertEqual(textnorm.terms("doğum"), ["dogum"])
        self.assertEqual(textnorm.terms("günüm"), ["gunum"])

    def test_zamir_soru_ve_yardimci_fiil_dusar(self):
        self.assertEqual(textnorm.terms("bana nasıl hitap etmelisin"), ["hitap"])
        self.assertEqual(textnorm.terms("paket kurabilir miyim"), ["paket", "kur"])
        self.assertEqual(textnorm.terms("ev adresim neresi"), ["ev", "adres"])
        self.assertEqual(textnorm.terms("diş randevum ne zaman"), ["dis", "randev"])

    def test_temel_kelime_bozulmaz(self):
        self.assertEqual(textnorm.terms("temeli"), ["temel"])
        self.assertEqual(textnorm.terms("kalem"), ["kalem"])


class TurAgirligi(VaultCase):
    def test_carpanlar(self):
        self.assertGreater(C.get("kind_mult_preference"), 1.0)
        self.assertGreater(C.get("kind_mult_lesson"), 1.0)
        self.assertLess(C.get("hook_episode_mult"), 1.0)
        self.assertEqual(recall.kind_mult("fact", "agent"), 1.0)
        self.assertEqual(recall.kind_mult("episode", "agent"), 1.0)
        self.assertEqual(recall.kind_mult("episode", "hook"), C.get("hook_episode_mult"))

    def test_tercih_episodeun_onunde(self):
        # Aynı uzunlukta, aynı terimleri taşıyan iki kayıt: önce yazılan tercih, sonra yazılan kanca episode'u.
        # Çarpan olmadan created DESC eşitlik kuralı episode'u öne alırdı.
        # Episode daha kısa (daha az terim) ve daha yeni: çarpan olmadan sözcüksel skoru ve eşitlik kuralı onu
        # öne alır; tercih 1,25 ve kanca episode'u 0,75 ile sıra döner.
        self.w(draft("Kullanıcıya hitap şekli: Efendim diye seslen, resmi ve nazik bir dil kullan.", kind="preference"))
        self.w(draft("Hitap şekli Efendim olarak konuşuldu.", kind="episode", authored_by="hook"),
               now="2026-11-13T12:00:00Z")
        res = recall.search(self.root, "hitap şekli nasıl olmalı", scope="global", now="2026-11-14T12:00:00Z",
                            log=False, vector=False)
        kinds = [h.kind for h in res.hits]
        self.assertEqual(kinds[:2], ["preference", "episode"], [(h.kind, h.score) for h in res.hits])

    def test_aciklamada_carpan_gorunur(self):
        self.w(draft("Kullanıcıya hitap şekli: Efendim diye seslen.", kind="preference"))
        res = recall.search(self.root, "hitap şekli", scope="global", now=NOW, log=False, vector=False,
                            explain=True)
        self.assertEqual(res.hits[0].explain["kind_mult"], C.get("kind_mult_preference"))


if __name__ == "__main__":
    unittest.main()
