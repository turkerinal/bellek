"""S-115: halka açık yayın öncesi gizlilik kapısı (`scripts/yayin_gizlilik.py`)."""

import contextlib
import importlib.util
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

_YOL = Path(__file__).resolve().parents[1] / "scripts" / "yayin_gizlilik.py"
_spec = importlib.util.spec_from_file_location("yayin_gizlilik", _YOL)
yg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yg)


class YayinGizlilik(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-yg-"))
        self.depo = self.tmp / "depo"
        self.depo.mkdir()
        self.git("init", "-q")
        self.yasak = self.tmp / "yasak.txt"
        self.yasak.write_text("# yorum\n\\bgizliad\\b\nozel-saglayici\n", encoding="utf-8", newline="")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *a):
        subprocess.run(["git", "-C", str(self.depo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                       check=True, capture_output=True)

    def commit(self, files: dict):
        for ad, metin in files.items():
            p = self.depo / ad
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(metin, encoding="utf-8", newline="")
        self.git("add", "-A")
        self.git("commit", "-qm", "x")

    def run_main(self, *extra):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            kod = yg.main(["--depo", str(self.depo), "--yasak", str(self.yasak), *extra])
        return kod, out.getvalue(), err.getvalue()

    def test_clean_tree_passes(self):
        self.commit({"a.py": "yol = '/home/u/bellek'\nadres = 'kisi@example.com'\nurl = 'git@github.com:a/b'\n"
                             "u = 'https://user:pw@github.com/a/b'\nh = 'vault/home/package'\n"})
        kod, out, _ = self.run_main()
        self.assertEqual(kod, 0, out)
        self.assertIn("GİZLİLİK TEMİZ", out)

    def test_real_home_path_email_and_denylist_are_caught(self):
        ev, eposta = "/" + "home/gercekkisi/proje", "ad.soyad" + "@" + "posta.com.tr"  # kapı bu satırı yakalamasın
        self.commit({"docs/x.md": f"kaynak {ev}\niletisim {eposta}\n",
                     "b.py": "# GizliAd burada\nSAGLAYICI = 'ozel-saglayici'\n"})
        kod, out, err = self.run_main()
        self.assertEqual(kod, 1)
        self.assertIn("docs/x.md:1: ev dizini yolu", out)
        self.assertIn("docs/x.md:2: e-posta adresi", out)
        self.assertIn("b.py:1: yasak liste satırı #1", out)   # büyük/küçük harf duyarsız
        self.assertIn("b.py:2: yasak liste satırı #2", out)
        self.assertIn("yayın YAPILMAZ", err)
        self.assertNotIn("gercekkisi@", out)

    def test_file_names_are_scanned_too(self):
        self.commit({"notlar/gizliad.md": "temiz\n"})
        kod, out, _ = self.run_main()
        self.assertEqual(kod, 1)
        self.assertIn("notlar/gizliad.md:0:", out)

    def test_scans_the_given_ref_not_the_worktree(self):
        self.commit({"a.txt": "temiz\n"})
        self.git("tag", "v1")
        self.commit({"a.txt": "gizliad\n"})
        self.assertEqual(self.run_main("--ref", "v1")[0], 0)
        self.assertEqual(self.run_main("--ref", "HEAD")[0], 1)

    def test_missing_denylist_stops_unless_explicitly_skipped(self):
        self.commit({"a.txt": "temiz\n"})
        self.yasak.unlink()
        kod, _, err = self.run_main()
        self.assertEqual(kod, 2)
        self.assertIn("yasak listesi yok", err)
        self.assertEqual(self.run_main("--yasaksiz")[0], 0)

    def test_binary_files_are_skipped(self):
        (self.depo / "resim.bin").write_bytes(b"\x00\x01gizliad\x00")
        self.commit({"a.txt": "temiz\n"})
        self.assertEqual(self.run_main()[0], 0)

    def test_denylist_is_not_in_repository(self):
        """Kişisel terim listesi depoya girmez: depoda yalnız betik var, liste kullanıcı ayarındadır."""
        kok = Path(__file__).resolve().parents[1]
        self.assertFalse(any(kok.glob("**/yayin-yasak*")))


if __name__ == "__main__":
    unittest.main()
