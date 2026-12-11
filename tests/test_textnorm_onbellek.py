"""Dev istem (≈1 MB) kanca yolunda aynı metni defalarca baştan normalleştiriyordu: `terms` 5, `fold_tr` 14 kez;
5 sn'lik kanca bütçesi yük altında aşılıyordu (test_hard.test_megabyte_prompt_within_hook_budget kararsızdı).
Saf fonksiyonlar önbelleklidir; sonuç birebir aynı kalır ve çağırana dönen liste paylaşılmaz."""

import random
import unittest
from unittest import mock

from bellek import textnorm


def _dev_metin(seed: int = 7, n: int = 20_000) -> str:
    rnd = random.Random(seed)
    return " ".join(f"k{rnd.randint(0, 10 ** 9)}" for _ in range(n)) + " sunucu portu"


class TextnormOnbellek(unittest.TestCase):
    def setUp(self):
        textnorm.onbellek_temizle()

    def test_ayni_dev_metin_bir_kez_belirtecleniyor(self):
        metin = _dev_metin()
        with mock.patch.object(textnorm, "raw_tokens", wraps=textnorm.raw_tokens) as rt:
            ilk = textnorm.terms(metin)
            for _ in range(4):
                self.assertEqual(textnorm.terms(metin), ilk)
        self.assertEqual(rt.call_count, 1, "aynı metin her çağrıda baştan belirteçlendi")

    def test_fold_tr_ayni_metni_bir_kez_katlar(self):
        metin = _dev_metin(8)
        with mock.patch.object(textnorm.unicodedata, "normalize", wraps=textnorm.unicodedata.normalize) as nz:
            a = textnorm.fold_tr(metin)
            n1 = nz.call_count
            self.assertEqual(textnorm.fold_tr(metin), a)
        self.assertEqual(nz.call_count, n1, "fold_tr aynı metni yeniden katladı")

    def test_donen_liste_paylasilmaz(self):
        metin = "Sunucu portları ayarlandı S-60"
        a = textnorm.terms(metin)
        a.append("bozuk")
        self.assertNotIn("bozuk", textnorm.terms(metin))

    def test_sonuc_onbelleksizle_ayni(self):
        for metin in ("Sertifikaların süresi doldu", "ℂ𝐒𝐞𝐫𝐯𝐞𝐫 ışığı", "S-60 kararı ve gpt-5", "", _dev_metin(9, 500)):
            beklenen = [textnorm._stem_hesap(t) for t in textnorm._terms_hesap_ham(metin)] + textnorm.id_tokens(metin)
            self.assertEqual(textnorm.terms(metin), beklenen, metin[:40])
            self.assertEqual(textnorm.fold_tr(metin), textnorm._fold_tr_hesap(metin))


if __name__ == "__main__":
    unittest.main()
