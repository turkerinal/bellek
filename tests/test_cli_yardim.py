"""CLI sadeleştirme: ana yardım gruplu ve kısa; bütün komutlar ve eski çağrılar yerinde."""
import argparse
import contextlib
import io
import os
import re
import shlex
import sys
import unittest
from unittest import mock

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


GUNLUK = ("write", "recall", "show")


def _ornek_satirlari(komut: str) -> list[str]:
    """Komut yardımının sonundaki örnek satırları, yazıldığı gibi (yalnız baştaki girinti atılır)."""
    _, metin = _cikti(komut, "--help")
    blok = re.split(r"^örnek\b.*$", metin, maxsplit=1, flags=re.M)[1]
    return [satir.strip() for satir in blok.splitlines() if satir.strip()]


def _ornekler(komut: str) -> list[list[str]]:
    """Örneklerin argümanları (yorum atılır). Başlatıcı atılmadan önce adı doğrulanır."""
    sonuc = []
    for satir in _ornek_satirlari(komut):
        baslatici, *argv = shlex.split(satir, comments=True)
        if baslatici != "./bellek":
            raise AssertionError(f"kasa içi örnek ./bellek ile başlamalı: {satir}")
        sonuc.append(argv)
    return sonuc


class GunlukYardim(unittest.TestCase):
    """write, recall ve show yardımında ilk kullanım için örnek ve açıklamalar; iç görev numarası yok."""

    def test_ornek_var_ve_ayristirilabilir(self):
        ap = cli.build_parser()
        for komut in GUNLUK:
            with self.subTest(komut=komut):
                ornekler = _ornekler(komut)
                self.assertGreaterEqual(len(ornekler), 2)
                for argv in ornekler:
                    self.assertEqual(argv[0], komut)
                    self.assertEqual(ap.parse_args(argv).cmd, komut)

    def test_temel_secenekler_aciklamali_ic_numara_yok(self):
        temel = {"write": ("--kind", "--text", "--scope", "--body", "--ref", "--quote", "--due", "--authored-by"),
                 "recall": ("query", "--scope", "--kinds", "--limit", "--explain", "--include-private", "--no-vector"),
                 "show": ("id", "--detay")}
        komutlar = _komutlar()
        for komut, secenekler in temel.items():
            yardim = {(a.option_strings[0] if a.option_strings else a.dest): a.help for a in komutlar[komut]._actions}
            for secenek in secenekler:
                with self.subTest(komut=komut, secenek=secenek):
                    self.assertTrue(yardim.get(secenek), f"{komut} {secenek} açıklamasız")
            _, metin = _cikti(komut, "--help")
            self.assertIsNone(re.search(r"\bS-\d+", metin), f"{komut} yardımında iç görev numarası")

    def test_ana_yardim_satirlari_degismedi(self):
        _, metin = _cikti("--help")
        for komut, satir in (("write", "kayıt yaz"), ("recall", "kayıtlarda ara"),
                             ("show", "kaydı ve türetilmiş durumunu göster")):
            self.assertRegex(metin, rf"  {komut}\s+{satir}\n")

    def test_kapsam_varsayilani_calisma_klasorunden(self):
        """Yardımdaki varsayılan: --scope verilmezse çalışma klasörüne uyan proje, yoksa global."""
        import tempfile
        from bellek import projects, vault
        _, metin = _cikti("write", "--help")
        self.assertIn("çalışma klasörüne uyan kayıtlı proje", " ".join(metin.split()))
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "0"}):
            root = vault.init_vault(os.path.join(d, "v"))
            klasor = os.path.join(d, "fener", "alt")
            os.makedirs(klasor)
            projects.add(root, "fener", [os.path.join(d, "fener")], "Fener", "2026-12-22T00:00:00Z")
            eski = os.getcwd()
            try:
                with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    os.chdir(klasor)
                    self.assertEqual(cli.main(["write", "--kind", "fact", "--text", "Fener deposu yarın taşınıyor.",
                                               "--vault", str(root)]), 0)
                    os.chdir(d)
                    self.assertEqual(cli.main(["write", "--kind", "fact", "--text", "Genel depo kuralı aynı.",
                                               "--vault", str(root)]), 0)
            finally:
                os.chdir(eski)
            from bellek import recall
            kapsam = {h.text: h.scope for h in recall.search(root, "depo", scope="fener", now="2026-12-22T00:00:00Z",
                                                            log=False, vector=False).hits}
        self.assertEqual(kapsam, {"Fener deposu yarın taşınıyor.": "fener", "Genel depo kuralı aynı.": "global"})

    def test_kaynak_turu_aciklamasi_session_istisnasini_soyler(self):
        _, metin = _cikti("write", "--help")
        self.assertIn("session: dışı bir --ref", " ".join(metin.split()))

    def test_ornekler_kasada_calisir(self):
        import tempfile
        from bellek import vault
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "0"}):
            root = str(vault.init_vault(os.path.join(d, "v")))
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                for argv in _ornekler("write"):
                    self.assertEqual(cli.main([*argv, "--vault", root]), 0)
                for argv in _ornekler("recall"):
                    self.assertEqual(cli.main([*argv, "--vault", root]), 0)
            self.assertIn("Yanıtlar kısa ve sade olsun.", out.getvalue())
            self.assertIn("PostgreSQL", out.getvalue())
            kisa = re.search(r"\[(@[a-z0-9]+)\]", out.getvalue()).group(1)
            for argv in _ornekler("show"):
                argv = [kisa if a.startswith("@") else a for a in argv]
                goster = io.StringIO()
                with contextlib.redirect_stdout(goster):
                    self.assertEqual(cli.main([*argv, "--vault", root]), 0)
                self.assertIn("Yanıtlar kısa ve sade olsun.", goster.getvalue())

    def test_ornek_basligi_kasa_dizinini_soyler(self):
        for komut in GUNLUK:
            with self.subTest(komut=komut):
                _, metin = _cikti(komut, "--help")
                self.assertRegex(metin, r"(?m)^örnek \(kasa dizininde")

    @unittest.skipIf(sys.platform == "win32", "örnekler POSIX kabuğunda olduğu gibi çalıştırılır")
    def test_ornekler_path_kurulumu_olmadan_oldugu_gibi_calisir(self):
        """Temiz ev, PATH'te `bellek` yok: altı satır kasa dizininde kabuğa aynen verilir."""
        import shutil
        import subprocess
        import tempfile
        from pathlib import Path
        from bellek.hosts import install
        from .test_kurulum_uctan_uca import _clean_env, _hermetic_bin
        with tempfile.TemporaryDirectory() as d:
            ev = Path(d) / "ev"
            ev.mkdir()
            kasa = ev / "kasa"
            env = _clean_env(ev, _hermetic_bin(Path(d) / "bin"))
            self.assertIsNone(shutil.which("bellek", path=env["PATH"]))
            install.setup(kasa, hosts=())

            def kos(satir: str) -> str:
                r = subprocess.run(["sh", "-c", satir], cwd=kasa, env=env, capture_output=True, text=True,
                                   encoding="utf-8", timeout=120)
                self.assertEqual(r.returncode, 0, f"{satir}\n{r.stderr}")
                return r.stdout

            satirlar = {komut: _ornek_satirlari(komut) for komut in GUNLUK}
            self.assertEqual({k: len(v) for k, v in satirlar.items()}, {"write": 2, "recall": 2, "show": 2})
            kisa = "@a1b2"
            for komut in GUNLUK:
                for satir in satirlar[komut]:
                    with self.subTest(ornek=satir):
                        cikti = kos(satir.replace("@a1b2", kisa))
                        if komut == "recall":
                            beklenen = "PostgreSQL" if "veritabanı" in satir else "Yanıtlar kısa ve sade olsun."
                            self.assertIn(beklenen, cikti)
                            if "veritabanı" not in satir:
                                kisa = re.search(r"\[(@[a-z0-9]+)\]", cikti).group(1)
                        elif komut == "show":
                            self.assertIn("Yanıtlar kısa ve sade olsun.", cikti)


if __name__ == "__main__":
    unittest.main()
