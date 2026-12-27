"""Test koşusu geliştiricinin gerçek cihaz ayarlarına (~/.config/bellek) yazmaz.

2026-12-19: süreç içinde `setup --no-openchamber` çalıştıran test (test_setup_ortam) gerçek
~/.config/bellek/openchamber.json'a `otomatik: false` yazıyor, kullanıcının açtığı tercihi kapatıyordu.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests
from bellek import gece, kutu, openchamber, uyduonay, uzakonay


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


class GercekEvKorumasi(unittest.TestCase):
    """2026-12-27: `test_kutu`nun alt süreci HOME'u değiştirdiği hâlde parola veritabanındaki evi kullanan onay anahtarını
    sildi ve yeniledi; öteki cihazla eşleşme koptu. Üç kat: sahte ev, yazma çiti, üründe anahtar yolu denetimi."""

    def test_ev_kosu_kokunde(self):
        kok = Path(tempfile.gettempdir()).resolve()
        for p in (Path.home(), uzakonay._ev(), uyduonay.anahtar_yolu(), kutu.anahtar_yolu()):
            self.assertTrue(p.resolve().is_relative_to(kok), p)

    def test_cit_gercek_eve_yazdirmaz(self):
        y = tests.GERCEK_EV / ".config" / "bellek" / "uydu-onay" / "deneme-olmamali"
        for is_ in (lambda: open(y, "w"), lambda: os.open(y, os.O_CREAT | os.O_WRONLY), y.unlink, lambda: os.rename(y, "x"),
                    lambda: os.rename("yok", y), lambda: os.mkdir(y)):
            with self.assertRaises(tests.GercekEveYazma):
                is_()
        self.assertFalse(y.exists())

    @unittest.skipIf(os.name == "nt", "parola veritabanı yok")
    def test_alt_surec_gercek_anahtara_dokunamaz(self):
        """Çit alt sürece geçmez; ürün, koşu kökü dışındaki anahtarı silmeyi ve üretmeyi kendisi reddeder."""
        kod = ("import sys; from pathlib import Path; from bellek import esleme, kutu, uyduonay\n"
               "silindi = []; Path.unlink = lambda s, **k: silindi.append(s); esleme.sizmis = lambda r, a: True\n"
               "uyduonay._keygen = lambda *a: silindi.append(a)\n"
               "esleme._acik = lambda y: 'x'; Path.exists = lambda s: False\n"
               "for f in (lambda: esleme.anahtarlari_tazele(Path('.')), uyduonay.anahtar_olustur):\n"
               "    try: f()\n"
               "    except RuntimeError as e: print('RED', e)\n"
               "print(len(silindi))")
        r = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True, cwd=Path(__file__).resolve().parent.parent)
        self.assertEqual((r.stdout.count("RED"), r.stdout.split()[-1:]), (2, ["0"]), r.stdout + r.stderr)

    def test_kosu_sonu_olcumu_degisimi_gorur(self):
        with tempfile.TemporaryDirectory() as d:
            a = Path(d) / "id_ed25519"
            a.write_text("1", encoding="utf-8", newline="\n")
            once = tests.anahtar_izi([a])
            self.assertEqual(once, tests.anahtar_izi([a]))
            a.unlink()
            self.assertNotEqual(once, tests.anahtar_izi([a]))


if __name__ == "__main__":
    unittest.main()
