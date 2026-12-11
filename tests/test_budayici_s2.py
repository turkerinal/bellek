"""İkinci denetim (2026-12-12): ek budayıcı boşlukları ve indeks sürümünün terim üretimine bağlanması.

1. İstek kipi 1. tekil (-ayım/-eyim), görülen geçmiş 3. tekil (-dı/-du), -ınca/-ünce, -ırsa koşulu ve geniş zaman
   (-ır/-ar) aynı köke iner: kayıtlar çoğu kez "kapanır/yapılır" diye, sorular "kapanıyor/yapayım" diye yazılır.
2. -tı/-tu eklenmez: "portu", "kartı", "özeti" gibi t ile biten kök + belirtme ekini yiyordu (holdout scope_leak).
3. İndeks sürümü terim üretiminin parmak izini taşır: tablo değişince eski indeks kendiliğinden yeniden kurulur.
"""

import unittest
from unittest import mock

from bellek import index, textnorm

from .helpers import VaultCase, draft


class EkBudayici(unittest.TestCase):
    def esit(self, *sozcukler):
        kokler = {tuple(textnorm.terms(s)) for s in sozcukler}
        self.assertEqual(len(kokler), 1, f"{sozcukler} → {kokler}")

    def test_istek_kipi_birinci_tekil(self):
        self.esit("yapayım", "yapalım", "yapmalı")
        self.esit("bakayım", "bakmak")
        self.esit("geleyim", "gelelim")

    def test_gorulen_gecmis_ve_zarf_fiil(self):
        self.esit("azaldı", "azalınca", "azalmak")
        self.esit("geldi", "gelince")
        self.esit("güncellendi", "güncellenince")
        self.esit("gördü", "görünce")

    def test_kosul_ve_genis_zaman(self):
        self.esit("yaparsa", "yapar", "yapmak")
        self.esit("kapanır", "kapanıyor", "kapanmalı")
        self.esit("kaydedilir", "kaydedildi")

    def test_t_ile_biten_kok_korunur(self):
        self.assertEqual(textnorm.terms("portu"), ["port"])
        self.assertEqual(textnorm.terms("portunda"), ["port"])
        self.assertEqual(textnorm.terms("kartı"), ["kart"])
        self.assertEqual(textnorm.terms("özeti"), ["ozet"])

    def test_onceki_korumalar_surer(self):
        self.assertEqual(textnorm.terms("doğum"), ["dogum"])
        self.assertEqual(textnorm.terms("kalem"), ["kalem"])
        self.assertEqual(textnorm.terms("hitabım"), textnorm.terms("hitap"))


class IndeksSurumu(VaultCase):
    def test_surum_parmak_izi_tasir(self):
        self.assertTrue(index.INDEX_VERSION.endswith(textnorm.terim_parmak_izi()))
        self.assertEqual(textnorm.terim_parmak_izi(), textnorm.terim_parmak_izi())

    def test_parmak_izi_tablo_degisince_degisir(self):
        once = textnorm.terim_parmak_izi()
        with mock.patch.object(textnorm, "_SUFFIXES", textnorm._SUFFIXES + ("zzz",)):
            self.assertNotEqual(textnorm.terim_parmak_izi(), once)
        with mock.patch.object(textnorm, "ARAMA_STOPWORDS", textnorm.ARAMA_STOPWORDS | {"yenisozcuk"}):
            self.assertNotEqual(textnorm.terim_parmak_izi(), once)

    def test_eski_surumlu_indeks_yeniden_kurulur(self):
        self.w(draft("yanıtlar kısa olsun", kind="preference"))
        conn = index.connect(self.root)
        conn.execute("UPDATE meta SET value='10' WHERE key='version'")
        conn.execute("DELETE FROM terms")
        conn.commit()
        conn.close()
        conn = index.connect(self.root)
        try:
            self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0], index.INDEX_VERSION)
            self.assertGreater(conn.execute("SELECT COUNT(*) FROM terms").fetchone()[0], 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main()
