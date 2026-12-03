"""Kullanıcı bellek'i istediği dilde kullanabilir: hiçbir yazı (script) aramada bozulmamalı.

Eski davranış: `fold_tr` bütün birleşik işaretleri (Mn) siliyordu ve `_TOKEN_RE` işaretleri (Mn/Mc) sözcük sınırı
sayıyordu. Latin aksanı için doğru, ama Hint ve Güneydoğu Asya yazılarında sesli harf işaretleri ve virama harfin
kendisidir: "बैकअप" (backup) "कअप"a iniyor (ilk harf düşüyordu), Tayca sözcükler parçalanıyor ve boşluksuz Tayca
metinde "พอร์ต" (port) hiç bulunamıyordu.
"""
import unittest

from bellek import recall, textnorm
from tests.helpers import NOW, VaultCase, draft


class IsaretliYazilar(unittest.TestCase):
    def test_devanagari_sozcuk_butun_kalir(self):
        self.assertEqual(textnorm.terms("बैकअप सर्वर पोर्ट"), ["बैकअप", "सर्वर", "पोर्ट"])

    def test_diger_hint_yazilari_butun_kalir(self):
        self.assertEqual(textnorm.terms("সার্ভার"), ["সার্ভার"])   # Bengalce
        self.assertEqual(textnorm.terms("சேவையகம்"), ["சேவையகம்"])  # Tamilce

    def test_tayca_ara_sozcuk_terimleri_metinde(self):
        metin = set(textnorm.terms("เซิร์ฟเวอร์สำรองข้อมูลทำงานบนพอร์ต"))
        for q in ("พอร์ต", "สำรองข้อมูล", "เซิร์ฟเวอร์"):
            qt = textnorm.terms(q)
            self.assertTrue(qt, q)
            self.assertTrue(set(qt) <= metin, (q, qt))

    def test_latin_aksan_ve_turkce_degismez(self):
        self.assertEqual(textnorm.fold_tr("Çağrı ÉTÉ Ñandú Straße"), "cagri ete nandu strasse")
        self.assertEqual(textnorm.terms("Işığı kitabı sertifikaların İSTANBUL'da"),
                         ["isik", "kitap", "sertifik", "istanbul"])

    def test_istege_bagli_harekeler_yine_silinir(self):
        # Arapça hareke ve İbranice nikud isteğe bağlıdır: harekeli ve harekesiz yazım aynı kayda gitmeli.
        self.assertEqual(textnorm.terms("كَتَبَ"), textnorm.terms("كتب"))
        self.assertEqual(textnorm.terms("שָׁלוֹם"), textnorm.terms("שלום"))

    def test_hint_noktalama_sozcuge_yapismaz(self):
        self.assertEqual(textnorm.terms("सर्वर चलता है।"), textnorm.terms("सर्वर चलता है"))


class IsaretliYazilarVault(VaultCase):
    def test_tayca_ve_hintce_recall(self):
        self.w(draft("เซิร์ฟเวอร์สำรองข้อมูลทำงานบนพอร์ต 8443"),
               draft("बैकअप सर्वर पोर्ट 8443 पर चलता है।"),
               draft("Yedek sunucu 8443 portunda çalışıyor"))
        for q, needle in (("พอร์ต", "พอร์ต"), ("สำรองข้อมูล", "สำรองข้อมูล"), ("बैकअप", "बैकअप"), ("पोर्ट", "पोर्ट")):
            for mode in ("strict", "explicit"):
                res = recall.search(self.root, q, scope="global", now=NOW, mode=mode)
                self.assertTrue(any(needle in h.text for h in res.hits), (q, mode, res.reason))


if __name__ == "__main__":
    unittest.main()
