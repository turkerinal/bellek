"""Kaldırılmış bir seçenek adını yeniden kullanan komutta değer sessizce düşmez."""

import unittest

from bellek import cli


class YasayanSecenek(unittest.TestCase):
    def test_gun_degeri_korunur(self):
        for argv in (["istatistik", "--gun", "7"], ["zamanla", "ekle", "x", "--gun", "pzt"]):
            self.assertEqual(cli._kaldirilan(argv), (argv, None))


if __name__ == "__main__":
    unittest.main()
