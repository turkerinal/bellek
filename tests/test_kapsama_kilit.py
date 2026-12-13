"""Yazma kilidi (`locking.WriteLock`) kurtarma kararı ve bekleyen kilit (`WaitLock`) süresi: önceki sahibin bilgisi
bozuk, ölmüş ya da başka açılıştan ise `recovered`; temiz çıkıştan sonra değil. Geçici dizin kullanılır; bekleme
süreleri sıfırdır (tek deneme), saate bağlı değildir.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from bellek import locking


class YazmaKilidi(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="bellek-kilit-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.p = self.d / "a.lock"

    def sahip(self, veri):
        self.p.write_bytes(veri if isinstance(veri, bytes) else json.dumps(veri).encode())

    def test_temiz_cikistan_sonra_kurtarma_yok(self):
        with locking.WriteLock(self.p) as lk:
            self.assertFalse(lk.recovered)
            self.assertEqual(json.loads(self.p.read_bytes())["pid"], os.getpid())
        self.assertEqual(self.p.read_bytes(), b"", "temiz çıkış sahip bilgisini siler")
        with locking.WriteLock(self.p) as lk:
            self.assertFalse(lk.recovered)

    def test_bozuk_olu_ya_da_baska_acilis_kurtarma_sayilir(self):
        ornekler = [b"\xff\xfebozuk", b"{bozuk", {"pid": True, "boot_id": locking.boot_id()},
                    {"pid": "12", "boot_id": locking.boot_id()}, {"pid": 2 ** 70, "boot_id": locking.boot_id()},
                    {"pid": 2 ** 22 + 12345, "boot_id": locking.boot_id()}]
        if locking.boot_id():
            ornekler.append({"pid": os.getpid(), "boot_id": "baska-acilis"})
        for veri in ornekler:
            with self.subTest(veri=veri):
                self.sahip(veri)
                with locking.WriteLock(self.p) as lk:
                    self.assertTrue(lk.recovered)
                    self.assertIsNotNone(lk.previous_owner)

    def test_canli_ayni_acilis_kurtarma_degil(self):
        self.sahip({"pid": os.getpid(), "boot_id": locking.boot_id()})
        with locking.WriteLock(self.p) as lk:
            self.assertFalse(lk.recovered)

    def test_pidsiz_sahip_bilgisi_yok_sayilir(self):
        self.sahip({"boot_id": "x"})
        with locking.WriteLock(self.p) as lk:
            self.assertFalse(lk.recovered)
            self.assertIsNone(lk.previous_owner)

    @unittest.skipIf(sys.platform == "win32", "flock davranışı POSIX'e özgü")
    def test_tutulan_kilit_mesgul_ve_bekleyen_zaman_asimi(self):
        with locking.WriteLock(self.p):
            with self.assertRaises(locking.LockBusy):
                with locking.WriteLock(self.p):
                    pass
            with self.assertRaises(locking.LockTimeout):
                with locking.WaitLock(self.p, timeout=0):
                    pass
        with locking.WaitLock(self.p, timeout=0) as wl:
            self.assertIsNotNone(wl.fd)
        self.assertEqual(sorted(x.name for x in self.d.iterdir()), ["a.lock"])

    def test_bekleyen_kilit_silinen_dosyada_yeniden_dener(self):
        with locking.WaitLock(self.p, timeout=0) as wl:
            self.assertTrue(locking._same_file(wl.fd, self.p))
            self.p.unlink()
            self.assertFalse(locking._same_file(wl.fd, self.p))
        with locking.WaitLock(self.p, timeout=0):
            self.assertTrue(self.p.exists())


if __name__ == "__main__":
    unittest.main()
