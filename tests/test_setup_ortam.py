"""`bellek setup` hedefini BELLEK_VAULT'tan almaz; öteki komutlar önce ona bakar. Ayrışınca kurulum uyarır."""
import contextlib
import io
import os
import unittest
from unittest import mock

from bellek import cli
from tests.helpers import VaultCase


class SetupBellekVault(VaultCase):
    def kur(self, ortam):
        err = io.StringIO()
        with mock.patch.dict(os.environ, ortam), mock.patch("bellek.hosts.install.setup", return_value=[]), \
                mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main(["setup", str(self.root), "--no-git", "--no-vektor", "--no-gece", "--no-openchamber",
                           "--no-global", "--no-projects"])
        self.assertEqual(rc, 0)
        return err.getvalue()

    def test_baska_yeri_gosterirse_uyarir(self):
        self.assertIn("BELLEK_VAULT başka bir yeri gösteriyor", self.kur({"BELLEK_VAULT": str(self.tmp / "baska")}))

    def test_ayni_yer_ya_da_yoksa_sessiz(self):
        self.assertNotIn("BELLEK_VAULT", self.kur({"BELLEK_VAULT": str(self.root)}))
        with mock.patch.dict(os.environ):
            os.environ.pop("BELLEK_VAULT", None)
            self.assertNotIn("BELLEK_VAULT", self.kur({}))


if __name__ == "__main__":
    unittest.main()
