"""Gizli tarama için değişmezler: maskelenen metin yeniden taranınca temizdir, maskeleme idempotenttir ve özel
anahtarın gövdesi (base64) maskeden kaçmaz. Commit taraması (`filescan`) için ad ve eklenen-satır kuralları.

Örnek değerler uydurmadır; gerçek anahtar biçimine benzesinler diye parçalı kurulur.
"""

import unittest

from bellek import filescan, secretscan

PEM_BAS = "-----BEGIN RSA PRIV" + "ATE KEY-----"
PEM_SON = "-----END RSA PRIV" + "ATE KEY-----"
GOVDE = "MIIEpAIBAAKCAQEAzxQ1w2e3r4t5y6u7i8o9p0asdfghjklzxcvbnm1234567890AB"

ORNEKLER = {
    "aws": "anahtar AKIA" + "ABCDEFGHIJKLMNOP",
    "github": "tok ghp_" + "a" * 36,
    "anthropic": "sk-ant-" + "a1" * 15,
    "jwt": "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + ".cccccccc",
    "parola": "password = Hunter2!xyz",
    "bearer": "Authorization: Bearer abcdef1234567890abcdef",
    "url": "https://kisi:s3cret@example.com/x",
    "iki": "ghp_" + "b" * 36 + " ve AKIA" + "QRSTUVWXYZ123456",
    "pem": f"{PEM_BAS}\n{GOVDE}\n{GOVDE[:20]}==\n{PEM_SON}",
}


class Maskeleme(unittest.TestCase):
    def test_maskelenen_metin_temiz_ve_idempotent(self):
        for ad, metin in ORNEKLER.items():
            for duzey in secretscan.LEVELS:
                with self.subTest(ad=ad, duzey=duzey):
                    temiz = secretscan.redact(metin, level=duzey)
                    self.assertEqual(secretscan.scan(temiz, level=duzey), [])
                    self.assertEqual(secretscan.redact(temiz, level=duzey), temiz)

    def test_ozel_anahtar_govdesi_maskelenir(self):
        metin = f"önce\n{PEM_BAS}\n{GOVDE}\n{GOVDE[:20]}==\n{PEM_SON}\nsonra"
        for duzey in secretscan.LEVELS:
            temiz = secretscan.redact(metin, level=duzey)
            self.assertNotIn(GOVDE[:16], temiz, duzey)
            self.assertTrue(temiz.startswith("önce\n") and temiz.endswith("\nsonra"), temiz)

    def test_kirpilmis_ozel_anahtar_govdesi_de_maskelenir(self):
        # Çıktı kırpılınca END satırı düşebilir: gövde satırları yine maskelenir, sonraki düz metin kalır.
        metin = f"{PEM_BAS}\n{GOVDE}\n{GOVDE}\nbu satır düz metin"
        temiz = secretscan.redact(metin)
        self.assertNotIn(GOVDE[:16], temiz)
        self.assertIn("bu satır düz metin", temiz)

    def test_yalniz_baslik_anilan_belge_bozulmaz(self):
        metin = f"Başlık {PEM_BAS} biçimindedir.\nAyrıntı için belgeye bak."
        temiz = secretscan.redact(metin)
        self.assertIn("Ayrıntı için belgeye bak.", temiz)

    def test_bos_ve_bilinmeyen_duzey(self):
        self.assertEqual(secretscan.redact(""), "")
        self.assertEqual(secretscan.scan("", None or ""), [])
        with self.assertRaises(ValueError):
            secretscan.redact("x", level="gevsek")
        with self.assertRaises(ValueError):
            secretscan.scan("x", level="gevsek")

    def test_sonuc_gizli_degeri_tasimaz(self):
        for metin in ORNEKLER.values():
            _, adlar = secretscan.redact_with_hits(metin)
            for ad in adlar:
                self.assertRegex(ad, r"^[a-z_]+$")


class CommitTaramasi(unittest.TestCase):
    def test_tehlikeli_adlar_harf_duyarsiz(self):
        for yol in ("id_rsa", "a/b/ID_RSA", "x.PEM", ".env", ".env.local", "conf/credentials-prod.json",
                    "k.p12", "terraform.tfstate"):
            with self.subTest(yol):
                self.assertIsNotNone(filescan.dangerous_name(yol))
        for yol in (".env.example", "a/.env.sample", "notes/env.md", "pem.md", "id_rsa.pub.md"):
            with self.subTest(yol):
                self.assertIsNone(filescan.dangerous_name(yol))

    def test_yeni_tehlikeli_adli_dosya_icerik_ne_olursa_alinmaz(self):
        self.assertIn("id_rsa", filescan.reason("anahtar/id_rsa", b"zararsiz", new=True))
        self.assertIn(".env", filescan.reason(".env", b"\0\1ikili", new=True))

    def test_degismis_dosyada_yalniz_eklenen_satirlar_taranir(self):
        gizli = ("ghp_" + "c" * 36).encode()
        taban = b"eski satir\n" + gizli + b"\n"
        self.assertIsNone(filescan.reason("notes/a.md", taban + b"yeni satir\n", new=False, base=taban),
                          "tarihte olan değer yeniden alarm vermez")
        self.assertIn("github_token", filescan.reason("notes/a.md", b"eski satir\n" + b"x " + gizli, new=False,
                                                       base=b"eski satir\n"))

    def test_ikili_dosya_icerikce_taranmaz(self):
        self.assertIsNone(filescan.reason("img.png", b"\0" + ("ghp_" + "d" * 36).encode(), new=True))
        self.assertTrue(filescan.is_binary(b"a\0b"))
        self.assertFalse(filescan.is_binary(b"a" * filescan.BINARY_PROBE + b"\0"))

    def test_elle_yazilan_yuzey_tam_duzeyde(self):
        self.assertEqual(filescan.level_for("pinned/x.md"), "tam")
        self.assertEqual(filescan.level_for("notes/x.md"), "kesin")
        self.assertIn("password_assign", filescan.reason("pinned/x.md", b"password = Hunter2!xyz", new=True))
        self.assertIsNone(filescan.reason("notes/x.md", b"password = Hunter2!xyz", new=True))

    def test_gunluk_kuyrugu_dogrudan_taranir(self):
        self.assertIn("aws_access_key", filescan.reason("log/2026-11.md", ("AKIA" + "Z" * 16).encode(),
                                                         new=False, tail=True))

    def test_boyut_iletisi_taranmadi_sinifinda(self):
        r = filescan.oversize(filescan.MAX_BYTES + 1)
        self.assertTrue(filescan.unscanned(r))
        self.assertFalse(filescan.unscanned("pattern: github_token"))


if __name__ == "__main__":
    unittest.main()


class Sagama(unittest.TestCase):
    """Sayı desenlerinin sağlama kuralları: geçerli örnek yakalanır, tek hanesi bozulan örnek yakalanmaz."""

    def test_tckn(self):
        self.assertTrue(secretscan._tckn_ok("10000000146"))
        for kotu in ("10000000147", "00000000146", "1000000014", "100000001460"):
            with self.subTest(kotu):
                self.assertFalse(secretscan._tckn_ok(kotu))
        self.assertIn("tc_kimlik", secretscan.scan("kimlik 10000000146"))
        self.assertNotIn("tc_kimlik", secretscan.scan("kimlik 10000000147"))
        self.assertNotIn("tc_kimlik", secretscan.scan("ozet a10000000146"), "belirteç parçası sayılmaz")

    def test_iban(self):
        self.assertTrue(secretscan._iban_ok("GB82WEST12345698765432"))
        self.assertTrue(secretscan._iban_ok("GB82 WEST 1234 5698 7654 32"))
        self.assertFalse(secretscan._iban_ok("GB82WEST12345698765433"))
        self.assertFalse(secretscan._iban_ok("GB82WEST1234"))
        self.assertIn("iban", secretscan.scan("hesap GB82 WEST 1234 5698 7654 32"))

    def test_kart_luhn_ag_ve_gruplama(self):
        self.assertTrue(secretscan._card_ok("4111111111111111"))
        self.assertTrue(secretscan._card_ok("4111 1111 1111 1111"))
        self.assertFalse(secretscan._card_ok("3782-822463-10005"), "4-6-5 gruplaması kart yazımı sayılmaz")
        for kotu in ("4111111111111112", "4111 1111-1111 1111", "1111111111111117", "4444444444444444",
                     "41111111-1111-1111"):
            with self.subTest(kotu):
                self.assertFalse(secretscan._card_ok(kotu))
        self.assertIn("card_number", secretscan.scan("kart 4111 1111 1111 1111"))

    def test_kimlik_sozcugu_ayracsiz_sayiyi_karttan_ayirir(self):
        self.assertNotIn("card_number", secretscan.scan("sipariş no 4111111111111111"))
        self.assertIn("card_number", secretscan.scan("sipariş kartı 4111111111111111"))
        self.assertIn("card_number", secretscan.scan("sipariş 4111 1111 1111 1111"), "gruplu yazım bağlamdan bağımsız")
