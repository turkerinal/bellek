"""Rutin otomasyon varsayılan açık (0.95.0): kasa push TTY'siz, ayar varsayılanı, ek paket kataloğu kendiliğinden tazelenir.

AĞ YOKTUR: "uzak" yerel bare depo; katalog kaynağı yerel git deposu (`BELLEK_EXTRA_KAYNAK`).
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import extra, senkron, vault, vcs

from .helpers import NOW, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}
IDENT = ("-c", "user.name=test", "-c", "user.email=test@localhost")


def git(root, *args):
    return subprocess.run(["git", *IDENT, "-C", str(root), *args], capture_output=True, text=True)


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class SyncPush(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-rutin-"))
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        self.root = vault.init_vault(self.tmp / "v")
        vcs.init(self.root, NOW)
        self.bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
        senkron.set_remote(self.root, str(self.bare))
        self.branch = git(self.root, "symbolic-ref", "--short", "HEAD").stdout.strip()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def tip(self):
        r = git(self.bare, "rev-parse", "--verify", "-q", f"refs/heads/{self.branch}")
        return r.stdout.strip() if r.returncode == 0 else None

    def write(self, text):
        vault.write(self.root, [draft(text)], now=NOW, turn_id="t")
        vcs.commit(self.root, NOW, f"bellek: {text}")

    def cli(self, *args):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        for k in ("CLAUDECODE", "CODEX_SANDBOX"):
            env.pop(k, None)
        return subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=120,
                              env=env, stdin=subprocess.DEVNULL)

    def test_ayar_varsayilani_acik(self):
        self.assertTrue(senkron.otomatik_ayar(self.root)["otomatik"])
        self.assertTrue(senkron.otomatik_etkin(self.root))

    def test_acik_kapatma_korunur(self):
        senkron.otomatik_yaz(self.root, False, "origin")
        self.assertFalse(senkron.otomatik_ayar(self.root)["otomatik"])

    def test_sync_tty_olmadan_gonderir(self):
        self.write("Başsız ortamdan giden kayıt.")
        r = self.cli("sync")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(self.tip(), git(self.root, "rev-parse", "HEAD").stdout.strip(), r.stdout)

    def test_sync_kapaliyken_gonderilmez(self):
        senkron.otomatik_yaz(self.root, False, "origin")
        vcs.commit(self.root, NOW, "bellek: kapat", trusted=(vcs.POLICY_FILE,))
        self.write("Gönderilmemeli.")
        r = self.cli("sync")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertIsNone(self.tip())
        self.assertIn("kapalı", r.stdout)

    def test_sync_no_push_gonderilmez(self):
        self.write("no-push.")
        r = self.cli("sync", "--no-push")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertIsNone(self.tip())

    def test_uzak_erisilemezse_hata_gorunur(self):
        self.write("Uzak yok.")
        shutil.rmtree(self.bare)
        r = self.cli("sync")
        self.assertNotEqual(r.returncode, 0)
        son = senkron.load_state(self.root).get("son") or {}
        self.assertFalse(son.get("ok"))
        self.assertTrue(son.get("hata"))

    def test_cakisma_zorlanmaz_acik_hata(self):
        self.write("İlk.")
        self.assertEqual(self.cli("sync").returncode, 0)
        ilk = self.tip()
        # başka cihaz uzağa ilgisiz bir commit koyar → bu cihazın push'u fast-forward olamaz
        b = self.tmp / "b"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(b)], check=True)
        (b / "x.txt").write_text("b\n", encoding="utf-8", newline="")
        git(b, "add", "x.txt")
        git(b, "commit", "-q", "-m", "b")
        git(b, "push", "-q", "origin", f"HEAD:refs/heads/{self.branch}")
        uzak = self.tip()
        self.assertNotEqual(uzak, ilk)
        self.write("Yerel ikinci.")
        r = self.cli("sync")
        # ya birleştirip ff gönderir ya da açık hata verir; HİÇBİR zaman uzağı geri sarmaz
        self.assertTrue(git(self.bare, "merge-base", "--is-ancestor", uzak, self.tip()).returncode == 0, r.stderr)


class _Kaynak(unittest.TestCase):
    def setUp(self):
        if shutil.which("git") is None:
            self.skipTest("git yok")
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-katalog-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "kaynak"
        self.repo.mkdir()
        self.root = vault.init_vault(self.tmp / "v")
        self._eski = os.environ.get("BELLEK_EXTRA_KAYNAK")
        os.environ["BELLEK_EXTRA_KAYNAK"] = str(self.repo)
        os.environ.pop("BELLEK_EXTRA", None)
        self.addCleanup(self._geri)
        self.yaz_katalog("0.8.0")
        git(self.repo, "init", "-q")
        self.commit()

    def _geri(self):
        if self._eski is None:
            os.environ.pop("BELLEK_EXTRA_KAYNAK", None)
        else:
            os.environ["BELLEK_EXTRA_KAYNAK"] = self._eski

    def yaz_katalog(self, surum):
        (self.repo / "katalog.json").write_text(json.dumps({"surum": 1, "paketler": [{
            "ad": "demo", "surum": surum, "yol": "p/demo", "ozet": {"tr": "d", "en": "d"},
            "aciklama": {"tr": "x", "en": "x"}, "anahtarlar": ["demo"], "kurulum": "AGENTS.md"}]}),
            encoding="utf-8", newline="")

    def commit(self):
        git(self.repo, "add", ".")
        self.assertEqual(git(self.repo, "commit", "-q", "-m", "k").returncode, 0)

    def cli(self, *args, **extra_env):
        env = {**os.environ, "BELLEK_VAULT": str(self.root), **extra_env}
        env.pop("CLAUDECODE", None)
        return subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=120,
                              env=env, stdin=subprocess.DEVNULL)


class Katalog(_Kaynak):
    def _eskit(self):
        """Yerel katalog notunu 3 gün eskitir (bayat önbellek)."""
        yol = self.root / ".bellek" / "extra" / "katalog.json"
        d = json.loads(yol.read_text(encoding="utf-8"))
        d["guncellendi"] = "2020-01-01T00:00:00Z"
        yol.write_text(json.dumps(d), encoding="utf-8", newline="")

    def test_liste_bayat_katalogu_kendiliginden_tazeler(self):
        self.assertEqual(self.cli("extra", "guncelle").returncode, 0)
        self._eskit()
        self.yaz_katalog("0.9.0")
        self.commit()
        r = self.cli("extra", "liste")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0.9.0", r.stdout)
        self.assertNotIn("0.8.0", r.stdout)

    def test_ara_ve_goster_katalog_yokken_kendiliginden_ceker(self):
        self.assertIn("demo", self.cli("extra", "ara", "demo").stdout)
        shutil.rmtree(self.root / ".bellek" / "extra")
        self.assertIn("demo", self.cli("extra", "goster", "demo").stdout)

    def test_ag_yokken_onbellekten_calisir_ve_belirtir(self):
        self.assertEqual(self.cli("extra", "guncelle").returncode, 0)
        self._eskit()
        shutil.rmtree(self.repo)  # kaynağa ulaşılamaz
        r = self.cli("extra", "liste")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0.8.0", r.stdout)
        self.assertIn("önbellek", r.stderr)

    def test_taze_katalog_agi_calistirmaz(self):
        self.assertEqual(self.cli("extra", "guncelle").returncode, 0)
        shutil.rmtree(self.repo)
        r = self.cli("extra", "liste")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("önbellek", r.stderr)

    def test_extra_0_kapatir(self):
        self.assertEqual(self.cli("extra", "guncelle").returncode, 0)
        self._eskit()
        self.yaz_katalog("0.9.0")
        self.commit()
        r = self.cli("extra", "liste", BELLEK_EXTRA="0")
        self.assertIn("0.8.0", r.stdout)

    def test_kurulum_ve_guncelleme_yardimcisi_katalogu_ceker(self):
        """H-87745eb2 regresyonu: `_katalog_oto_tazele` NameError vermez; kurulumda katalog çekilir."""
        from bellek import cli, guncelleme
        with mock.patch.object(guncelleme, "ayar", return_value={"kontrol": True, "depo": ""}):
            self.assertIn("güncellendi", cli._katalog_oto_tazele(self.root))
            self.assertTrue((self.root / ".bellek" / "extra" / "katalog.json").exists())
            shutil.rmtree(self.repo)
            self.assertIn("önbellek", cli._katalog_oto_tazele(self.root))
        with mock.patch.object(guncelleme, "ayar", return_value={"kontrol": False, "depo": ""}):
            self.assertEqual(cli._katalog_oto_tazele(self.root), "")

    def test_tazele_fonksiyonu_durum_doner(self):
        extra.guncelle(self.root, NOW)
        d = extra.hazirla(self.root, "2026-12-16T12:00:00Z", max_yas_saat=1)
        self.assertTrue(d["tazelendi"])
        shutil.rmtree(self.repo)
        d = extra.hazirla(self.root, "2026-12-17T12:00:00Z", max_yas_saat=1)
        self.assertFalse(d["tazelendi"])
        self.assertTrue(d["onbellekten"])


if __name__ == "__main__":
    unittest.main()
