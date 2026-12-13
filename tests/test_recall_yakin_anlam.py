"""S-137: sorgu anı yakın anlam grupları (Türkçe ↔ İngilizce/yerleşik karşılık).

Eşanlam sorgu teriminin alternatifidir: kapının saydığı terim sayısı değişmez, alternatifle eşleşen terim
`yakin_anlam_agirlik` katıyla sayılır, asıl sözcüğü taşıyan kayıt önde kalır.
"""

import unittest

from bellek import constants as C
from bellek import recall, textnorm, yakinanlam

from .helpers import NOW, VaultCase, draft


def _ara(root, q, mode="explicit", explain=False):
    return recall.search(root, q, scope="global", now=NOW, log=False, vector=False, mode=mode, explain=explain)


class Sozluk(unittest.TestCase):
    def test_tek_sozcuk_cok_sozcuklu_alternatif(self):
        alts = yakinanlam.alternatifler(textnorm.terms("virüs taraması"))
        self.assertIn(tuple(textnorm.terms("zararlı yazılım")), alts[textnorm.terms("virüs")[0]])

    def test_cok_sozcuklu_sorgu_ilk_terime_baglanir(self):
        q = textnorm.terms("zararlı yazılım taraması")
        alts = yakinanlam.alternatifler(q)
        self.assertIn(q[0], alts)
        self.assertIn(tuple(textnorm.terms("virüs")), alts[q[0]])
        self.assertNotIn(q[1], alts)

    def test_eslesme_yoksa_bos(self):
        self.assertEqual(yakinanlam.alternatifler(textnorm.terms("kedimin mama saati")), {})

    def test_kisalmis_kisa_kok_atilir(self):
        # Budayıcının ≤3 harfe kısalttığı kök anlamını yitirebilir (S-78: dağıtmak→dag=dağ); sözlüğe girmez.
        self.assertIsNone(yakinanlam._uye("dosya"))  # dosya→dos
        self.assertIsNone(yakinanlam._uye("çeviri"))  # çeviri→cev
        self.assertEqual(yakinanlam._uye("web"), ("web",))  # kendisi kısa, budanmamış: kalır

    def test_agirlik_acik_kapi_esiginin_altinda(self):
        # Alternatif tek başına açık sorgu kapısını (nadir tek terim) açmamalı.
        self.assertLess(C.get("yakin_anlam_agirlik"), C.get("explicit_term_r_idf"))
        self.assertGreater(C.get("yakin_anlam_agirlik"), 0.0)


class Arama(VaultCase):
    def _dolgu(self):
        for i, t in enumerate(["Haftalık bakım listesi güncellendi.", "Yazıcı kartuşu değişti.",
                               "Toplantı notları klasöre kondu.", "Kahve makinesi temizlendi.",
                               "Takvim paylaşımı açıldı.", "Klavye pilleri bitti."]):
            self.w(draft(t, kind="fact"))

    def test_virus_sorusu_zararli_yazilim_kaydini_bulur(self):
        self._dolgu()
        self.w(draft("Zararlı yazılım taraması yalnız kullanıcı isterse yapılır.", kind="preference"))
        for mode in ("explicit", "strict"):
            res = _ara(self.root, "virüs taraması yapalım mı", mode=mode, explain=True)
            self.assertTrue(res.hits, mode)
            self.assertIn("Zararlı yazılım", res.hits[0].text, mode)
            self.assertIn("yakin_anlam", res.hits[0].explain, mode)

    def test_internet_web(self):
        self._dolgu()
        self.w(draft("Web araması her zaman tarayıcı eklentisiyle yapılır.", kind="preference"))
        res = _ara(self.root, "internette arama yapmam lazım")
        self.assertTrue(res.hits)
        self.assertIn("Web araması", res.hits[0].text)

    def test_asil_sozcuk_onde(self):
        self._dolgu()
        self.w(draft("Web araması sabah yapılır.", kind="fact"))
        self.w(draft("İnternet araması sabah yapılır.", kind="fact"))
        res = _ara(self.root, "internet araması", explain=True)
        self.assertGreaterEqual(len(res.hits), 2)
        self.assertIn("İnternet", res.hits[0].text)
        self.assertGreater(res.hits[0].score, res.hits[1].score)

    def test_kapi_terim_sayisi_degismez(self):
        # Kancada çok terimli sorgu iki ayırt edici ortak terim ister; tek eşanlam eşleşmesi kaydı geçirmez.
        self._dolgu()
        self.w(draft("Web sayfasının renkleri koyu olacak.", kind="preference"))
        res = _ara(self.root, "internet bağlantısı kopuyor", mode="strict")
        self.assertFalse(res.hits, [h.text for h in res.hits])

    def test_esanlamsiz_sorgu_aciklamasi_degismez(self):
        self._dolgu()
        self.w(draft("Kahve makinesi her cuma temizlenir.", kind="preference"))
        res = _ara(self.root, "kahve makinesi temizliği", explain=True)
        self.assertTrue(res.hits)
        self.assertNotIn("yakin_anlam", res.hits[0].explain)


if __name__ == "__main__":
    unittest.main()
