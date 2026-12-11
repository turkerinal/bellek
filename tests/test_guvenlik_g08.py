"""G-08: `{file:…}` başvurusu yalnız bilinen sır klasörlerinden okur (~/.secrets, ~/.config/bellek, /run/secrets,
BELLEK_SECRET_DIRS); sembolik bağ hedefi de denetlenir; boyut sınırı vardır."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import ortak


class DosyaBasvurusu(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="bellek-g08-"))
        (self.home / ".secrets").mkdir()
        (self.home / ".ssh").mkdir()
        (self.home / ".secrets" / "anahtar").write_text("tok-123\n", encoding="utf-8", newline="")
        (self.home / ".ssh" / "id_ed25519").write_text("OZEL-ANAHTAR", encoding="utf-8", newline="")
        self.env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home),
                                                 "XDG_CONFIG_HOME": str(self.home / ".config"),
                                                 "BELLEK_SECRET_DIRS": ""})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        import shutil
        shutil.rmtree(self.home, ignore_errors=True)

    def test_known_secret_dir_still_works(self):
        self.assertEqual(ortak.coz("Bearer {file:~/.secrets/anahtar}"), "Bearer tok-123")

    def test_other_files_refused(self):
        for yol in ("~/.ssh/id_ed25519", "/etc/passwd", "/proc/self/environ"):
            with self.assertRaises(ValueError, msg=yol):
                ortak.coz(f"{{file:{yol}}}")

    def test_symlink_out_of_allowed_dir_refused(self):
        (self.home / ".secrets" / "bag").symlink_to(self.home / ".ssh" / "id_ed25519")
        with self.assertRaises(ValueError):
            ortak.coz("{file:~/.secrets/bag}")

    def test_dotdot_escape_refused(self):
        with self.assertRaises(ValueError):
            ortak.coz("{file:~/.secrets/../.ssh/id_ed25519}")

    def test_oversize_refused(self):
        (self.home / ".secrets" / "buyuk").write_text("x" * (64 * 1024), encoding="utf-8", newline="")
        with self.assertRaises(ValueError):
            ortak.coz("{file:~/.secrets/buyuk}")

    def test_extra_dirs_via_env(self):
        extra = self.home / "kasa"
        extra.mkdir()
        (extra / "s").write_text("ek\n", encoding="utf-8", newline="")
        with mock.patch.dict(os.environ, {"BELLEK_SECRET_DIRS": str(extra)}):
            self.assertEqual(ortak.coz("{file:" + str(extra / "s") + "}"), "ek")

    def test_error_message_names_the_rule_not_the_content(self):
        with self.assertRaises(ValueError) as cm:
            ortak.coz("{file:~/.ssh/id_ed25519}")
        self.assertIn("BELLEK_SECRET_DIRS", str(cm.exception))
        self.assertNotIn("OZEL-ANAHTAR", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
