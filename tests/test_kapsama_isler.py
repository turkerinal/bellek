"""İş kutusu (S-135) için kapsama boşlukları: süre sınırını aşan elle yazılmış kayıtlar, bir kez çalışma kuralı,
izin dosyasının bozuk hâlleri ve süre ayrıştırıcısının sınırları.

Saat sabittir (`helpers.NOW`), kasa geçici dizindedir; cihaz adları uydurmadır.
"""

import json
import unittest

from bellek import isler, vcs

from .helpers import NOW
from .test_isler import A, B, PY, SONRA, IsCase


class SureSiniri(unittest.TestCase):
    def test_sure_ayristirici_sinirlar(self):
        self.assertEqual(isler._sure_saat(None), isler.VARSAYILAN_SURE_SAAT)
        self.assertEqual(isler._sure_saat("12"), 12)
        self.assertEqual(isler._sure_saat(" 12s "), 12)
        self.assertEqual(isler._sure_saat("3g"), 72)
        self.assertEqual(isler._sure_saat("3D"), 72)
        self.assertEqual(isler._sure_saat("14g"), isler.AZAMI_SURE_SAAT)
        for kotu in ("0", "15g", "-1", "1.5", "abc", "", "3 gün"):
            with self.subTest(kotu), self.assertRaises(isler.IsError):
                isler._sure_saat(kotu)

    def test_bellek_guvenli_tam_eslesme(self):
        self.assertTrue(isler.bellek_guvenli(["bellek", "status"]))
        self.assertTrue(isler.bellek_guvenli(["bellek", "doctor", "--json"]))
        self.assertFalse(isler.bellek_guvenli(["bellek", "status", "--json", "--json"]))
        self.assertFalse(isler.bellek_guvenli(["bellek", "sync", "--kontrol", "x"]))
        self.assertFalse(isler.bellek_guvenli(["bellek"]))
        self.assertFalse(isler.bellek_guvenli([]))
        self.assertFalse(isler.bellek_guvenli(["/usr/bin/bellek", "status"]))

    def test_kirpma_bas_ve_son_kalir(self):
        b = b"A" * isler.CIKTI_AZAMI + b"Z" * 10
        t = isler._kirp(b)
        self.assertTrue(t.startswith("A"))
        self.assertTrue(t.endswith("Z" * 10))
        self.assertIn("10 bayt kırpıldı", t)
        self.assertEqual(isler._kirp(b"kisa"), "kisa")


class ElleKayit(IsCase):
    def _yaz(self, is_id, **alan):
        d = isler.is_dizini(self.root, is_id)
        d.mkdir(parents=True)
        rec = {"surum": 1, "id": is_id, "baslik": "elle", "tur": "komut", "kimden": self.a_id, "kimden_ad": A,
               "kime": B, "kime_ad": B, "olusturma": NOW, "son": SONRA, "zaman_asimi": 60, "komut": ["ls"]}
        rec.update(alan)
        (d / isler.IS_DOSYA).write_text(json.dumps(rec), encoding="utf-8", newline="")
        vcs.commit(self.root, NOW, isler.commit_iletisi("test: elle iş", is_id))
        return is_id

    def test_gelecek_tarihli_is_suresiz_kalmaz(self):
        # Oluşturma tarihi ileriye yazılırsa `son - olusturma` sınırı tutsa da iş yıllarca "bekliyor" kalırdı:
        # 24 saat / 14 gün sınırı boşa çıkar. Saat kayması payından (1 saat) ilerisi reddedilir.
        is_id = self._yaz("2026-11-12-1201-gelecek", olusturma="2099-01-01T00:00:00Z", son="2099-01-01T02:00:00Z")
        self.b()
        sorun = isler.dogrula(self.root, isler.oku(self.root, is_id), NOW)
        self.assertTrue(any("gelecekte" in s for s in sorun), sorun)

    def test_saat_kaymasi_payi_icinde_gecer(self):
        is_id = self._yaz("2026-11-12-1202-kayma", olusturma="2026-11-12T12:30:00Z", son="2026-11-13T12:30:00Z")
        self.b()
        self.assertEqual(isler.dogrula(self.root, isler.oku(self.root, is_id), NOW), [])

    def test_zaman_asimi_mantiksal_ve_sinir_disi(self):
        for i, za in enumerate((True, 0, isler.AZAMI_ZAMAN_ASIMI + 1, "60", 1.5)):
            is_id = self._yaz(f"2026-11-12-130{i}-za", zaman_asimi=za)
            self.b()
            with self.subTest(za=za):
                sorun = isler.dogrula(self.root, isler.oku(self.root, is_id), NOW)
                self.assertTrue(any("zaman aşımı" in s for s in sorun), sorun)
            self.a()

    def test_baskasina_verilen_is_bu_cihazda_dogrulanmaz(self):
        is_id = self._yaz("2026-11-12-1203-baskasi", kime="cihaz-ornek-c")
        self.b()
        self.assertIn("iş bu cihaza değil", isler.dogrula(self.root, isler.oku(self.root, is_id), NOW))

    def test_sonuc_varsa_ikinci_kez_calismaz(self):
        is_id = self._yaz("2026-11-12-1204-bir-kez", komut=[*PY, "print('x')"])
        self.b()
        rec = isler.oku(self.root, is_id)
        isler.sonuc_yaz(self.root, NOW, rec, isler.BITTI, onay="insan", cikis=0)
        rec = isler.oku(self.root, is_id)
        self.assertEqual(isler.durum_of(rec, NOW), isler.BITTI)
        self.assertTrue(any("bekleyen değil" in s for s in isler.dogrula(self.root, rec, NOW)))

    def test_yabanci_sonuc_dosyasi_yok_sayilir(self):
        # Başka işin kimliğini taşıyan sonuç dosyası bu işi "bitti" göstermez.
        is_id = self._yaz("2026-11-12-1205-yabanci")
        (isler.is_dizini(self.root, is_id) / isler.SONUC_DOSYA).write_text(
            json.dumps({"id": "2026-11-12-1299-baska", "durum": "bitti"}), encoding="utf-8", newline="")
        rec = isler.oku(self.root, is_id)
        self.assertIsNone(rec["sonuc"])
        self.assertEqual(isler.durum_of(rec, NOW), isler.BEKLIYOR)

    def test_gecersiz_kimlik_yol_disina_cikmaz(self):
        for kotu in ("../../etc", "2026-11-12-1200-../x", "", None, "2026-11-12-1200-A"):
            with self.subTest(kotu), self.assertRaises(isler.IsError):
                isler.is_dizini(self.root, kotu)


class IzinDosyasi(IsCase):
    def test_bozuk_izin_dosyasi_kapaliya_duser(self):
        p = isler.izin_yolu()
        p.parent.mkdir(parents=True, exist_ok=True)
        for icerik in ("{bozuk", "[]", json.dumps({"seviye": "herkes", "gonderenler": [B]}),
                       json.dumps({"seviye": "serbest", "gonderenler": "hepsi"})):
            p.write_text(icerik, encoding="utf-8", newline="")
            with self.subTest(icerik):
                iz = isler.izin_oku()
                self.assertIsInstance(iz["gonderenler"], list)
                if iz["seviye"] != "kapali":
                    self.assertNotEqual(iz["gonderenler"], list("hepsi"),
                                        "dizge gönderen listesi harflere bölünmemeli")

    def test_gevsetir_mi(self):
        self.assertTrue(isler.gevsetir_mi({"seviye": "kapali", "gonderenler": []},
                                          {"seviye": "onayli", "gonderenler": []}))
        self.assertTrue(isler.gevsetir_mi({"seviye": "serbest", "gonderenler": []},
                                          {"seviye": "serbest", "gonderenler": [B]}))
        self.assertFalse(isler.gevsetir_mi({"seviye": "serbest", "gonderenler": [B]},
                                           {"seviye": "bellek", "gonderenler": [B]}))


if __name__ == "__main__":
    unittest.main()
