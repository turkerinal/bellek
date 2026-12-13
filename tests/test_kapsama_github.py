"""GitHub yardımcılarının ağsız parçaları: hata iletisinden belirteç silme, uzak adresten `sahip/depo` çıkarma ve
önceden doldurulmuş issue bağlantısının boyut sınırı. Belirteçler uydurmadır.
"""

import os
import unittest
import urllib.parse
from unittest import mock

from bellek import github


class Temizleme(unittest.TestCase):
    def test_iki_belirtec_de_silinir_biri_otekinin_parcasi_olsa_da(self):
        kisa, uzun = "ghp_" + "k" * 20, "ghp_" + "k" * 20 + "UZUNKUYRUK"
        for a, b in ((kisa, uzun), (uzun, kisa)):
            with self.subTest(a=a), mock.patch.dict(os.environ, {"GITHUB_TOKEN": a, "GH_TOKEN": b}):
                out = github._scrub(f"hata: {uzun} ve {kisa}")
                self.assertNotIn("k" * 20, out)
                self.assertNotIn("UZUNKUYRUK", out)
                self.assertEqual(out, "hata: *** ve ***")

    def test_bos_belirtec_metni_bozmaz_ve_kesilir(self):
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "", "GH_TOKEN": "  "}):
            self.assertEqual(github._scrub("düz ileti"), "düz ileti")
            self.assertEqual(len(github._scrub("x" * 1000)), 400)


class Adres(unittest.TestCase):
    def test_github_bicimleri(self):
        for url in ("https://github.com/sahip/depo.git", "https://belirtec@github.com/sahip/depo",
                    "git@github.com:sahip/depo.git", "ssh://git@ssh.github.com:443/sahip/depo.git",
                    "https://www.github.com/sahip/depo/", "HTTPS://GitHub.com/sahip/depo?x=1"):
            with self.subTest(url):
                self.assertEqual(github.remote_slug(url), "sahip/depo")

    def test_github_disi_ve_yol_kacisi(self):
        for url in (None, "", "/srv/kasa.git", "file:///srv/k", "https://gitlab.com/sahip/depo",
                    "https://github.com.evil.example/sahip/depo", "https://github.com/../depo",
                    "https://github.com/sahip/..", "https://github.com/sahip/depo/alt"):
            with self.subTest(url):
                self.assertIsNone(github.remote_slug(url))

    def test_split_slug(self):
        self.assertEqual(github.split_slug(" sahip/depo/ "), ("sahip", "depo"))
        for kotu in ("sahip", "a/b/c", "../depo", "sahip/..", "", "sa hip/depo"):
            with self.subTest(kotu), self.assertRaises(github.GithubError):
                github.split_slug(kotu)


class IssueBaglantisi(unittest.TestCase):
    def test_uzun_govde_sinira_kirpilir_kod_blogu_kapanir(self):
        govde = "```\n" + "ğ" * 20000
        url = github.issue_url("başlık", govde)
        self.assertLessEqual(len(url), github.MAX_URL)
        body = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["body"][0]
        self.assertEqual(body.count("```") % 2, 0, "açık kalan kod bloğu kapatılır")
        self.assertTrue(body.endswith("…"))

    def test_kisa_govde_aynen(self):
        url = github.issue_url("b" * 300, "kısa gövde")
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual(q["body"], ["kısa gövde"])
        self.assertEqual(len(q["title"][0]), 200)
        self.assertEqual(q["labels"], ["bug"])


if __name__ == "__main__":
    unittest.main()
