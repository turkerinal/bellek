"""Windows'ta hedefi başka süreç açık tutarken `os.replace` geçici PermissionError verir; `_io.replace` yeniden
dener. POSIX'te tek çağrıdır (hata hemen yükselir)."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import _io


class ReplaceTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        d = Path(self._d.name)
        self.src, self.dst = d / "a.tmp", d / "a"
        self.src.write_text("yeni", encoding="utf-8", newline="")
        self.dst.write_text("eski", encoding="utf-8", newline="")

    def tearDown(self):
        self._d.cleanup()

    def _flaky(self, n):
        gercek, sayac = os.replace, {"n": 0}

        def f(a, b):
            sayac["n"] += 1
            if sayac["n"] <= n:
                raise PermissionError(32, "başka süreç kullanıyor")
            gercek(a, b)
        return f, sayac

    def test_windows_gecici_kilitte_yeniden_dener(self):
        f, sayac = self._flaky(2)
        with mock.patch.object(_io, "_NT", True), mock.patch.object(_io.os, "replace", f), \
                mock.patch("time.sleep"):
            _io.replace(self.src, self.dst)
        self.assertEqual(self.dst.read_text(encoding="utf-8"), "yeni")
        self.assertEqual(sayac["n"], 3)

    def test_windows_kalici_kilit_hata_verir(self):
        f, _ = self._flaky(100)
        with mock.patch.object(_io, "_NT", True), mock.patch.object(_io.os, "replace", f), \
                mock.patch("time.sleep"):
            with self.assertRaises(PermissionError):
                _io.replace(self.src, self.dst)

    def test_posix_tek_deneme(self):
        f, sayac = self._flaky(1)
        with mock.patch.object(_io, "_NT", False), mock.patch.object(_io.os, "replace", f):
            with self.assertRaises(PermissionError):
                _io.replace(self.src, self.dst)
        self.assertEqual(sayac["n"], 1)


if __name__ == "__main__":
    unittest.main()
