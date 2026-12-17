"""Test ortamı gerçek masaüstüne bağlanmaz: onay penceresi geliştiricinin ekranında açılmamalı."""
import os
import subprocess
import sys
import unittest
from pathlib import Path


class EkranYalitimi(unittest.TestCase):
    def test_tests_paketi_ekran_degiskenlerini_siler(self):
        env = {**os.environ, "DISPLAY": ":99", "WAYLAND_DISPLAY": "wayland-99"}
        kod = "import os, tests; print([k for k in ('DISPLAY', 'WAYLAND_DISPLAY') if k in os.environ])"
        out = subprocess.run([sys.executable, "-c", kod], cwd=Path(__file__).resolve().parent.parent, env=env,
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), "[]")


if __name__ == "__main__":
    unittest.main()
