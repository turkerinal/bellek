"""S-138: tek ortak kavramlı yedek eşleşme (dalda deney; ölçümde birleştirme koşulunu sağlamadı).

Çok terimli sorguda kapı iki ortak ayırt edici kavram ister. Asıl isabet sayısı `yedek_az_esik`'in altındaysa,
tek güçlü kavramı paylaşan kayıt düşük ağırlıkla ve asıl isabetlerin arkasında döner.
"""

import contextlib
import unittest
from unittest import mock

from bellek import constants as C
from bellek import recall

from .helpers import NOW, VaultCase, draft


def _ara(root, q, mode="explicit"):
    return recall.search(root, q, scope="global", now=NOW, log=False, vector=False, mode=mode, explain=True)


@contextlib.contextmanager
def _ayar(**kv):
    with contextlib.ExitStack() as st:
        for k, v in kv.items():
            st.enter_context(mock.patch.dict(C.CONSTANTS[k], {"value": v}))
        yield


class Yedek(VaultCase):
    def setUp(self):
        super().setUp()
        for t in ["Haftalık bakım listesi güncellendi.", "Yazıcı kartuşu değişti.", "Toplantı notları klasöre kondu.",
                  "Kahve makinesi temizlendi.", "Takvim paylaşımı açıldı.", "Klavye pilleri bitti.",
                  "Pergola boyası alındı.", "Pergola vidaları sıkıldı."]:
            self.w(draft(t, kind="fact"))
        self.w(draft("Pergola gölgeliği akşam katlanır.", kind="preference"))

    def test_sonuc_yokken_tek_kavramli_kayit_doner(self):
        with _ayar(yedek_terim_r_idf=0.5):
            res = _ara(self.root, "pergola tentesi rüzgarda ne olacak")
        self.assertTrue(res.hits)
        self.assertTrue(all("yedek" in h.explain for h in res.hits))
        self.assertLessEqual(len(res.hits), C.get("yedek_en_cok"))
        self.assertIn("Pergola", res.hits[0].text)

    def test_kapali_iken_ayni_sorgu_bos(self):
        with _ayar(yedek_terim_r_idf=0.5, yedek_az_esik=0):
            self.assertEqual(_ara(self.root, "pergola tentesi rüzgarda ne olacak").hits, [])

    def test_asil_isabet_varsa_yedek_eklenmez(self):
        with _ayar(yedek_terim_r_idf=0.5):
            res = _ara(self.root, "pergola gölgeliği ne zaman katlanır")
        self.assertTrue(res.hits)
        self.assertFalse(any("yedek" in h.explain for h in res.hits))

    def test_yedek_asil_isabetin_arkasinda(self):
        with _ayar(yedek_terim_r_idf=0.5, yedek_az_esik=5):
            res = _ara(self.root, "pergola gölgeliği ne zaman katlanır")
        flags = ["yedek" in h.explain for h in res.hits]
        self.assertFalse(flags[0])
        self.assertIn(True, flags)
        self.assertEqual(flags, sorted(flags))  # önce asıl (False), sonra yedek (True)

    def test_kanca_modunda_yedek_yok(self):
        with _ayar(yedek_terim_r_idf=0.5):
            self.assertEqual(_ara(self.root, "pergola tentesi rüzgarda ne olacak", mode="strict").hits, [])

    def test_zayif_kavram_yedek_acmaz(self):
        with _ayar(yedek_terim_r_idf=0.99):
            self.assertEqual(_ara(self.root, "pergola tentesi rüzgarda ne olacak").hits, [])

    def test_tek_terimli_sorgu_etkilenmez(self):
        # Tek ayırt edici terimli sorgunun kendi kapısı var (g_single); yedek yalnız ≥ 2 ayırt edici terimde.
        with _ayar(yedek_terim_r_idf=0.0, yedek_az_esik=99):
            res = _ara(self.root, "pergola")
        self.assertTrue(res.hits)
        self.assertFalse(any("yedek" in h.explain for h in res.hits))

    def test_varsayilan_aciklik_esiginin_altinda_kalir(self):
        # Yedek, açık sorgunun nadir tek terim kapısından gevşek olmalı; yoksa hiç çalışmaz.
        self.assertLess(C.get("yedek_terim_r_idf"), C.get("explicit_term_r_idf"))
        self.assertLess(C.get("yedek_agirlik"), 1.0)
        self.assertNotIn("strict", C.get("yedek_modlar"))


if __name__ == "__main__":
    unittest.main()
