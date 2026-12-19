"""Test koşusu geliştiricinin gerçek cihaz ayarlarına (~/.config/bellek) yazmaz.

2026-12-19: süreç içinde `setup --no-openchamber` çalıştıran test (test_setup_ortam) gerçek
~/.config/bellek/openchamber.json'a `otomatik: false` yazıyor, kullanıcının açtığı tercihi kapatıyordu.
"""
import os
import tempfile
import unittest
from pathlib import Path

from bellek import gece, openchamber


class GercekAyarYalitimi(unittest.TestCase):
    def kok(self) -> Path:
        return Path(tempfile.gettempdir()).resolve()

    def test_xdg_config_kosu_kokunde(self):
        self.assertTrue(os.environ.get("XDG_CONFIG_HOME"), "XDG_CONFIG_HOME test koşusunda ayarlı değil")
        self.assertTrue(Path(os.environ["XDG_CONFIG_HOME"]).resolve().is_relative_to(self.kok()))

    def test_openchamber_tercihi_gercek_dosyaya_gitmez(self):
        self.assertTrue(openchamber.durum_yolu().resolve().is_relative_to(self.kok()), openchamber.durum_yolu())

    def test_gece_ayari_gercek_dosyaya_gitmez(self):
        self.assertTrue(gece.config_dir().resolve().is_relative_to(self.kok()), gece.config_dir())


if __name__ == "__main__":
    unittest.main()
