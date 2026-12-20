"""CLI sadeleştirme: ana yardım gruplu ve kısa; bütün komutlar ve eski çağrılar yerinde."""
import argparse
import contextlib
import io
import unittest

from bellek import cli


def _komutlar() -> dict:
    for a in cli.build_parser()._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a.choices
    return {}


def _cikti(*argv) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            rc = cli.main(list(argv))
        except SystemExit as e:
            rc = e.code
    return rc, out.getvalue()


class Yardim(unittest.TestCase):
    def test_her_komut_tam_bir_grupta(self):
        gruplu = [k for _, _, ks in cli.KOMUT_GRUPLARI for k in ks]
        self.assertEqual(len(gruplu), len(set(gruplu)), "bir komut iki grupta")
        self.assertEqual(set(gruplu), set(_komutlar()), "gruplanmamış ya da var olmayan komut")

    def test_komutlar_modullerinde_ve_eski_giriste(self):
        for ad, parser in _komutlar().items():
            fn = parser.get_default("fn")
            with self.subTest(komut=ad):
                self.assertTrue(fn.__module__.startswith("bellek.commands."), fn)
                if ad not in {"dispute", "archive", "restore"}:  # durum kararları lambda ile bağlanır
                    self.assertIs(getattr(cli, fn.__name__), fn)

    def test_ana_yardim_kisa_ve_gruplu(self):
        rc, metin = _cikti("--help")
        self.assertEqual(rc, 0)
        self.assertLessEqual(len(metin), 2600, metin)
        self.assertLessEqual(len(metin.splitlines()), 40, metin)
        for baslik, _, ks in cli.KOMUT_GRUPLARI:
            self.assertIn(baslik, metin)
            for k in ks:
                self.assertRegex(metin, rf"(?<![\w-]){k}(?![\w-])", f"{k} ana yardımda yok")
        self.assertIn("--help-all", metin)
        self.assertNotIn("{init,write", metin, "usage satırında komut yığını")

    def test_help_all_tum_aciklamalar(self):
        rc, metin = _cikti("--help-all")
        self.assertEqual(rc, 0)
        for ad, sp in _komutlar().items():
            self.assertIn(ad, metin)
            self.assertIn(cli._KOMUT_YARDIM[ad].split()[0], metin)

    def test_alt_komut_yardimi_aciklamayi_korur(self):
        rc, metin = _cikti("status", "--help")
        self.assertEqual(rc, 0)
        self.assertIn(cli._KOMUT_YARDIM["status"], metin)

    def test_eski_cagrilar_ayni(self):
        ap = cli.build_parser()
        for argv in (["proposals", "list"], ["task", "list"], ["recall", "x"], ["gece", "durum"],
                     ["openchamber", "--otomatik", "kapat"], ["show", "@abcd", "--detay"]):
            with self.subTest(argv=argv):
                self.assertEqual(ap.parse_args(argv).cmd, argv[0])

    def test_yazim_hatasi_onerisi(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["recal", "x"])
        self.assertIn("recall", err.getvalue())


if __name__ == "__main__":
    unittest.main()
