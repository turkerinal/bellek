"""Süresiz onay (S-61) durum dosyasının okunması: bozuk dosya, bilinmeyen durum, ölmüş ya da yeniden başlatmadan
önceki süreç `bayat` sayılır; canlı bekleyen istek bekliyor kalır. Ağ ve pencere yoktur; geçici dizin kullanılır.
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from bellek import onay
from bellek.locking import boot_id


class Durum(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="bellek-onay-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def yaz(self, icerik: str):
        p = onay.state_path(self.root)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(icerik, encoding="utf-8", newline="")

    def test_dosya_yok_ya_da_bozuk(self):
        self.assertEqual(onay.durum(self.root), {"durum": "yok"})
        for icerik in ("{bozuk", "[]", "null", '"metin"'):
            with self.subTest(icerik):
                self.yaz(icerik)
                self.assertEqual(onay.load(self.root), {})
                self.assertEqual(onay.durum(self.root), {"durum": "yok"})

    def test_bilinmeyen_durum_yok_sayilir(self):
        self.yaz(json.dumps({"durum": "onaylandi-sayilsin", "pid": os.getpid()}))
        self.assertEqual(onay.durum(self.root)["durum"], "yok")

    def test_canli_bekleyen_ve_bayat(self):
        st = {"durum": "bekliyor", "pid": os.getpid(), "boot_id": boot_id()}
        onay.save(self.root, st)
        self.assertEqual(onay.durum(self.root)["durum"], "bekliyor")
        onay.save(self.root, {**st, "boot_id": "baska-acilis-" + "0" * 8})
        if boot_id():
            self.assertEqual(onay.durum(self.root)["durum"], "bayat", "yeniden başlatmadan önceki pid")
        for pid in (None, "123", True, -1, 2 ** 22 + 12345):
            with self.subTest(pid=pid):
                onay.save(self.root, {**st, "pid": pid})
                self.assertEqual(onay.durum(self.root)["durum"], "bayat")

    def test_bitmis_durum_aynen(self):
        onay.save(self.root, {"durum": "reddedildi", "pid": None})
        self.assertEqual(onay.durum(self.root)["durum"], "reddedildi")

    def test_kayit_atomik_ve_gecici_dosya_kalmaz(self):
        onay.save(self.root, {"durum": "tamam"})
        self.assertEqual([p.name for p in onay.state_path(self.root).parent.iterdir()], ["onay.json"])

    def test_bilinmeyen_eylem_ve_slug(self):
        with self.assertRaises(onay.OnayError):
            onay.perform(self.root, "2026-11-12T12:00:00Z", {"eylem": "sil"})
        self.assertEqual(onay._slug({"sahip": "s", "depo": "d"}), "s/d")
        self.assertEqual(onay._slug({"eylem": "senkron"}), "senkron")
        self.assertEqual(onay._slug({}), "-")


if __name__ == "__main__":
    unittest.main()
