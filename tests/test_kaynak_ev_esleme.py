"""Denetim 2026-12-11: başka makinenin ev dizinindeki mutlak kaynak yolu bu makinenin ev dizinine eşlenir (yalnız
türetilmiş durum; yazım doğrulaması eşlemez, kayıt yeniden yazılmaz)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import index


class EvEsleme(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-ev-"))
        (self.tmp / "proj").mkdir()
        (self.tmp / "proj" / "x.md").write_text("Kök neden: önbellek bayattı.\n", encoding="utf-8", newline="")
        self.src = {"type": "file", "ref": "/home/baska/proj/x.md", "quote": "önbellek bayattı"}
        p = mock.patch.object(Path, "home", return_value=self.tmp)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_turetilmis_durum_eslenir(self):
        self.assertEqual(index.source_status(self.tmp, self.src, remap=True), "fresh")

    def test_varsayilan_eslemez(self):
        # Yazım doğrulaması (vault._finalize_source) varsayılanı kullanır: başka yolu kabul etmez.
        self.assertEqual(index.source_status(self.tmp, self.src), "missing")

    def test_alinti_yoksa_stale(self):
        src = dict(self.src, quote="hiç geçmeyen ifade")
        self.assertEqual(index.source_status(self.tmp, src, remap=True), "stale")

    def test_ev_disi_yol_eslenmez(self):
        src = dict(self.src, ref="/opt/baska/proj/x.md")
        self.assertEqual(index.source_status(self.tmp, src, remap=True), "missing")

    def test_eslenen_dosya_yoksa_ozgun_yol_kalir(self):
        p = Path("/home/baska/yok/y.md")
        self.assertEqual(index.resolve_file_ref(self.tmp, str(p), remap=True), p)

    def test_windows_ve_mac_onekleri(self):
        for ref in ("/Users/baska/proj/x.md", "C:\\Users\\baska\\proj\\x.md", "/mnt/c/Users/baska/proj/x.md",
                    "/var/home/baska/proj/x.md", "/ro" + "ot/proj/x.md"):
            self.assertEqual(index.resolve_file_ref(self.tmp, ref, remap=True), self.tmp / "proj" / "x.md", ref)


if __name__ == "__main__":
    unittest.main()
