"""Senkronun saf parçaları için kapsama: günlük birleşimi (`union_bytes`) satır kaybetmez, uzak adres denetimi
komut çalıştıran taşıyıcıları ve seçenek gibi görünen adresleri reddeder, adres maskesi kimlik bilgisini gizler.

Rastgele girdiler sabit tohumludur; ağ ve git yoktur.
"""

import random
import unittest
from collections import Counter

from bellek import senkron


class Birlesim(unittest.TestCase):
    def test_rastgele_eklemelerde_satir_kaybolmaz(self):
        rnd = random.Random(1213)
        havuz = [f'{{"n": {i}}}'.encode() for i in range(6)]
        for _ in range(500):
            taban = [rnd.choice(havuz) for _ in range(rnd.randint(0, 5))]
            biz = taban + [rnd.choice(havuz) for _ in range(rnd.randint(0, 4))]
            onlar = taban + [rnd.choice(havuz) for _ in range(rnd.randint(0, 4))]
            j = lambda xs: b"".join(x + b"\n" for x in xs)  # noqa: E731
            out = senkron.union_bytes(j(biz), j(onlar), j(taban)).splitlines()
            with self.subTest(taban=taban, biz=biz, onlar=onlar):
                self.assertEqual(out[:len(biz)], biz, "bizim sıramız korunur")
                beklenen = Counter(biz) + (Counter(onlar) - Counter(taban))
                self.assertEqual(Counter(out), beklenen, "karşı tarafın eklediği her satır, çokluğuyla")

    def test_ayni_taraflar_ve_bos(self):
        a = b'{"a": 1}\n{"b": 2}\n'
        self.assertEqual(senkron.union_bytes(a, a, a), a)
        self.assertEqual(senkron.union_bytes(b"", b"", b""), b"")
        self.assertEqual(senkron.union_bytes(b"", a, b""), a)

    def test_son_satir_sonu_eksik_olsa_da_birlesir(self):
        self.assertEqual(senkron.union_bytes(b"x", b"x\ny", b"x\n"), b"x\ny\n")

    def test_crlf_satirlar_esit_sayilir(self):
        self.assertEqual(senkron.union_bytes(b"a\r\nb\r\n", b"a\r\nb\r\nc\r\n", b"a\r\nb\r\n"), b"a\nb\nc\n")


class Adres(unittest.TestCase):
    def test_guvenli_tasiyicilar(self):
        for u in ("https://example.com/k/kasa.git", "ssh://git@example.com/k.git", "git@example.com:k/kasa.git",
                  "file:///srv/kasa.git", "/srv/kasa.git", "../kasa", "~/kasa"):
            with self.subTest(u):
                self.assertTrue(senkron.url_ok(u, nt=False))

    def test_komut_calistiran_ve_secenek_gibi_adresler_reddedilir(self):
        for u in ("ext::sh -c touch% /tmp/x", "fd::3", "-oProxyCommand@x:y", "--upload-pack=x@y:z",
                  "-u@host:path", "C:\\kasa", "kasa", ""):
            with self.subTest(u):
                self.assertFalse(senkron.url_ok(u, nt=False))

    def test_windows_yerel_yollari_yalniz_windowsta(self):
        for u in ("C:\\kasa", "D:/kasa", "\\\\sunucu\\pay\\kasa", ".\\kasa"):
            with self.subTest(u):
                self.assertTrue(senkron.url_ok(u, nt=True))
                self.assertFalse(senkron.url_ok(u, nt=False))

    def test_maske_kimlik_bilgisini_gizler_ssh_kullanicisini_birakir(self):
        self.assertEqual(senkron.mask_url("https://kisi:parola@example.com/k.git"), "https://***@example.com/k.git")
        self.assertEqual(senkron.mask_url("https://belirtec@example.com/k.git"), "https://***@example.com/k.git")
        self.assertEqual(senkron.mask_url("ssh://git@example.com/k.git"), "ssh://git@example.com/k.git")
        self.assertEqual(senkron.mask_url("ssh://git:parola@example.com/k"), "ssh://***@example.com/k")
        self.assertEqual(senkron.mask_url("git@example.com:k.git"), "git@example.com:k.git")
        self.assertIsNone(senkron.mask_url(None))


if __name__ == "__main__":
    unittest.main()
