"""`XDG_RUNTIME_DIR` olmayan sistemde (macOS) vektör soketi herkesin yazabildiği `/tmp` altındadır: başkasına ait
ya da açık izinli dizinde soket kurulmaz, bağlanılmaz."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import vektor


@unittest.skipUnless(hasattr(os, "getuid"), "POSIX")
class OzelDizinTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.base = Path(self._d.name)

    def tearDown(self):
        self._d.cleanup()

    def test_yeni_dizin_ozel(self):
        d = self.base / "bellek-1"
        self.assertTrue(vektor.ozel_dizin(d))
        self.assertEqual(d.stat().st_mode & 0o777, 0o700)

    def test_acik_izinli_dizin_ret(self):
        d = self.base / "acik"
        d.mkdir()
        os.chmod(d, 0o777)
        self.assertFalse(vektor.ozel_dizin(d))

    def test_baskasinin_dizini_ret(self):
        d = self.base / "baska"
        d.mkdir(mode=0o700)
        with mock.patch.object(vektor.os, "getuid", return_value=os.getuid() + 1):
            self.assertFalse(vektor.ozel_dizin(d))

    def test_sembolik_bag_ret(self):
        hedef = self.base / "hedef"
        hedef.mkdir(mode=0o700)
        (self.base / "bag").symlink_to(hedef)
        self.assertFalse(vektor.ozel_dizin(self.base / "bag"))

    def test_macos_tmp_yolu_guvensizse_baglanmaz(self):
        d = self.base / "acik"
        d.mkdir()
        os.chmod(d, 0o777)
        with mock.patch.object(vektor, "tcp_mode", return_value=False), \
                mock.patch.object(vektor, "socket_path", return_value=d / "s.sock"), \
                mock.patch.object(vektor.socket, "socket") as sk:
            self.assertIsNone(vektor.connect(self.base, 1.0))
            sk.assert_not_called()
            self.assertFalse(vektor.spawn(self.base, {}))


if __name__ == "__main__":
    unittest.main()
