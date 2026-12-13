"""Cihaz yedeğinin geri kurulumu (S-134) güvenlik sınırları: paket başka bir cihazdan (ortak kasa) gelir; geri
kurulum ev dizini dışına bağ koymaz, `..` ile kaçamaz, bozuk proje adı süreci yarıda kesmez, var olan farklı
dosyanın üstüne `ustune` olmadan yazmaz. Sahte ev geçici dizindedir.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazyedek as cy
from bellek import vault

CID = "c-bbbbbbbb"


class GeriKurulum(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-cy-kap-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "ev"
        self.home.mkdir()
        self.disari = self.tmp / "disari"
        self.disari.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k not in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "BELLEK_CIHAZ")}
        env["HOME"] = env["USERPROFILE"] = str(self.home)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        self.root = vault.init_vault(self.home / "bellek-vault")
        self.agac = cy.kok(self.root) / CID / cy.AGAC

    def paket(self, dosyalar: dict, baglar=()):
        for rel, veri in {**dosyalar, "meta.json": json.dumps({"baglar": list(baglar)})}.items():
            f = self.agac / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_bytes(veri.encode() if isinstance(veri, str) else veri)

    def test_bag_ev_disina_kurulmaz(self):
        (self.home / "hedef").write_text("h", encoding="utf-8", newline="")
        self.paket({}, baglar=[
            {"yol": str(self.disari / "mutlak-bag"), "hedef": str(self.home / "hedef")},
            {"yol": "~/../disari/kacak-bag", "hedef": str(self.home / "hedef")},
            {"yol": "~/ic-bag", "hedef": str(self.home / "hedef")},
            {"yol": "~/hedefsiz", "hedef": str(self.tmp / "yok")},
            "bozuk-girdi",
        ])
        out = cy.geri(self.root, CID)
        self.assertEqual(list(self.disari.iterdir()), [], "ev dışına bağ konmaz")
        self.assertTrue((self.home / "ic-bag").is_symlink())
        self.assertFalse((self.home / "hedefsiz").exists() or (self.home / "hedefsiz").is_symlink())
        self.assertEqual(sum("ev dizini dışında" in d for d in out["diger"]), 3, out["diger"])

    def test_dosya_konur_var_olan_farkli_dosya_korunur(self):
        (self.home / ".ayar").write_text("yerel", encoding="utf-8", newline="")
        self.paket({"ev/.ayar": "paketten", "ev/.yeni/dosya": "yeni"})
        out = cy.geri(self.root, CID)
        self.assertEqual((self.home / ".ayar").read_text(encoding="utf-8"), "yerel")
        self.assertEqual((self.home / ".yeni" / "dosya").read_text(encoding="utf-8"), "yeni")
        self.assertIn("~/.ayar", out["atlanan"])
        out = cy.geri(self.root, CID, ustune=True)
        self.assertEqual((self.home / ".ayar").read_text(encoding="utf-8"), "paketten")
        self.assertTrue(list(self.home.glob(".ayar.bak.cihaz-yedek-*")), "üstüne yazmadan önce yedek alınır")

    def test_kuru_calisma_hicbir_sey_yazmaz(self):
        self.paket({"ev/.kuru": "x"}, baglar=[{"yol": "~/kuru-bag", "hedef": str(self.root)}])
        out = cy.geri(self.root, CID, kuru=True)
        self.assertIn("~/.kuru", out["konan"])
        self.assertFalse((self.home / ".kuru").exists())
        self.assertFalse((self.home / "kuru-bag").is_symlink())

    def test_bozuk_proje_adi_geri_kurulumu_kesmez(self):
        self.paket({"proje/tekparca": "x", "ev/.sonra": "geldi"})
        cy.geri(self.root, CID)
        self.assertEqual((self.home / ".sonra").read_text(encoding="utf-8"), "geldi")

    def test_bilinmeyen_cihaz_reddedilir(self):
        self.paket({"ev/.x": "x"})
        with self.assertRaises(cy.YedekHata):
            cy.geri(self.root, "c-yokboyle")

    def test_ev_ici_yol_cozumu(self):
        self.assertEqual(cy._ev_ici("~/a/b"), self.home / "a" / "b")
        for kotu in ("/etc/x", "~/../x", "~/a/../../x", "~/", "a/b", None, 5):
            with self.subTest(kotu):
                self.assertIsNone(cy._ev_ici(kotu))


if __name__ == "__main__":
    unittest.main()
