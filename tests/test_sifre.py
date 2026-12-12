"""S-133: cihaz yedeğinin stdlib şifrelemesi; RFC test vektörleri, bozulma ve yanlış parola."""

import hashlib
import unittest
from unittest import mock

from bellek import sifre

h = bytes.fromhex


class X25519(unittest.TestCase):
    def test_rfc7748_vectors(self):
        self.assertEqual(sifre.x25519(
            h("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4"),
            h("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c")).hex(),
            "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552")
        self.assertEqual(sifre.x25519(
            h("4b66e9d4d1b4673c5ad22691957d6af5c11b6421e0ea01d42ca4169e7918ba0d"),
            h("e5210f12786811d3f4b7959d0538ae2c31dbe7106fc03c3efc4cd549c715a493")).hex(),
            "95cbde9476e8907d7aade45cb4b873f88b595a68799fa152e6f8f7647aac7957")

    def test_rfc7748_iterations(self):
        k = u = (9).to_bytes(32, "little")
        k, u = sifre.x25519(k, u), k
        self.assertEqual(k.hex(), "422c8e7a6227d7bca1350b3e2bb7279f7897b87bb6854b783c60e80311ae3079")
        for _ in range(999):
            k, u = sifre.x25519(k, u), k
        self.assertEqual(k.hex(), "684cf59ba83309552800ef566f2f4d3c1c3887c49360e3875f2eb94d99532c51")

    def test_rfc7748_diffie_hellman(self):
        a = h("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
        b = h("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")
        self.assertEqual(sifre.acik_anahtar(a).hex(), "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
        self.assertEqual(sifre.acik_anahtar(b).hex(), "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
        ortak = "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742"
        self.assertEqual(sifre.x25519(a, sifre.acik_anahtar(b)).hex(), ortak)
        self.assertEqual(sifre.x25519(b, sifre.acik_anahtar(a)).hex(), ortak)


class Hkdf(unittest.TestCase):
    def test_rfc5869_case_1(self):
        self.assertEqual(sifre.hkdf(bytes([11]) * 22, bytes(range(13)), bytes(range(0xF0, 0xFA)), 42).hex(),
                         "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865")


class Paket(unittest.TestCase):
    def setUp(self):
        self.gizli, self.acik = sifre.anahtar_cifti()

    def test_roundtrip_and_fresh_output(self):
        for veri in (b"", b"x", bytes(range(256)) * 400):
            a = sifre.muhurle(veri, self.acik)
            self.assertEqual(sifre.ac(a, self.gizli), veri)
            if len(veri) > 1:
                self.assertNotIn(veri, a)
                self.assertNotEqual(a, sifre.muhurle(veri, self.acik), "her şifreleme yeni geçici anahtar kullanır")

    def test_tampering_and_wrong_key_are_rejected(self):
        a = bytearray(sifre.muhurle(b"gizli veri" * 50, self.acik))
        for i in (5, 40, 100, len(a) - 1):
            b = bytearray(a)
            b[i] ^= 1
            with self.assertRaises(sifre.SifreHata):
                sifre.ac(bytes(b), self.gizli)
        with self.assertRaises(sifre.SifreHata):
            sifre.ac(bytes(a), sifre.anahtar_cifti()[0])
        with self.assertRaises(sifre.SifreHata):
            sifre.ac(bytes(a[:60]), self.gizli)

    def test_text_forms(self):
        al = sifre.alici_metni(self.acik)
        self.assertTrue(al.startswith("bcy1"))
        self.assertEqual(sifre.alici_coz(al), self.acik)
        self.assertIsNone(sifre.alici_coz("age1" + "q" * 58))
        self.assertEqual(sifre.gizli_coz(sifre.gizli_metni(self.gizli)), self.gizli)
        with self.assertRaises(sifre.SifreHata):
            sifre.gizli_coz(b"AGE-SECRET-KEY-1XYZ")


class Kilit(unittest.TestCase):
    def test_passphrase_lock(self):
        gizli, _ = sifre.anahtar_cifti()
        metin = sifre.kilitle(gizli, "çok gizli parola")
        self.assertNotIn(sifre.gizli_metni(gizli).decode().split(":")[1].strip(), metin)
        self.assertEqual(sifre.kilit_ac(metin, "çok gizli parola"), gizli)
        # aynı parola başka Unicode biçiminde (ayrık ç) de açar
        self.assertEqual(sifre.kilit_ac(metin, "çok gizli parola"), gizli)
        with self.assertRaisesRegex(sifre.SifreHata, "parola yanlış"):
            sifre.kilit_ac(metin, "çok gizli parolA")
        bozuk = metin.replace(sifre.alici_metni(sifre.acik_anahtar(gizli)),
                              sifre.alici_metni(sifre.anahtar_cifti()[1]))
        with self.assertRaises(sifre.SifreHata):
            sifre.kilit_ac(bozuk, "çok gizli parola")

    def test_pbkdf2_fallback_without_scrypt(self):
        gizli, _ = sifre.anahtar_cifti()
        with mock.patch.object(hashlib, "scrypt", side_effect=ValueError("yok")):
            metin = sifre.kilitle(gizli, "parola parola", kdf=None)
        self.assertEqual(sifre.kilit_bilgi(metin)["kdf"]["ad"], "pbkdf2-sha256")
        self.assertEqual(sifre.kilit_ac(metin, "parola parola"), gizli)


if __name__ == "__main__":
    unittest.main()
