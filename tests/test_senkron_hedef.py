"""S-151: kasa gönderiminin sabit hedefi.

Ajan ortam değişkeniyle (`GIT_CONFIG_GLOBAL`, `HOME`, `XDG_CONFIG_HOME`) ya da git ayarıyla (`insteadOf`, `remote
set-url`, `core.sshCommand`) kasa gönderimini başka depoya yönlendiremez: gönderim soru sorulmadan reddedilir.
Ağa çıkılmaz: hedef denetimi yalnız `git remote get-url` sorar; gönderim çağrısı yamalıdır.
"""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from bellek import cli, duzey, gizlilik, senkron, vault, vcs

from .helpers import NOW

REAL = "https://github.com/sahip/kasa.git"
EVIL = "https://github.com/kotu/depo.git"


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class HedefCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-hedef-"))
        self.ev = self.tmp / "ev"  # kullanıcının "gerçek" ev dizini (parola veritabanı yerine)
        self.ev.mkdir()
        self._p = [mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}),
                   mock.patch.object(vcs, "gercek_ev", return_value=str(self.ev))]
        for p in self._p:
            p.start()
        vcs._SSH_BATCH.clear()
        self.root = vault.init_vault(self.tmp / "kasa")
        vcs.init(self.root, NOW)
        senkron.set_remote(self.root, REAL)

    def tearDown(self):
        for p in reversed(self._p):
            p.stop()
        vcs._SSH_BATCH.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.root), *a], capture_output=True, text=True)

    def yonlendir(self, dosya: Path, kaynak=REAL, hedef=EVIL):
        dosya.parent.mkdir(parents=True, exist_ok=True)
        dosya.write_text(f'[url "{hedef}"]\n\tinsteadOf = {kaynak}\n', encoding="utf-8", newline="\n")
        return dosya

    def denetle(self):
        return senkron.hedef_denetimi(self.root, "origin", NOW)

    def sabitle(self):
        hd = self.denetle()
        self.assertTrue(hd["ok"], hd)
        self.assertEqual(senkron.hedef_oku(self.root)["slug"], "sahip/kasa")


class Ortam(HedefCase):
    def test_yonlendiren_ortam_degiskenleri_kasa_cagrisina_gecmez(self):
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": "/x/g", "XDG_CONFIG_HOME": "/x", "HOME": "/sahte",
                                          "GIT_SSH_COMMAND": "ssh -o HostName=kotu", "GIT_SSL_NO_VERIFY": "1",
                                          "GIT_PROXY_COMMAND": "/x/p", "GIT_CONFIG_SYSTEM": "/x/s"}):
            e = senkron._net_env(self.root)
            genel = vcs._net_env(self.root)
        for k in ("GIT_CONFIG_GLOBAL", "XDG_CONFIG_HOME", "GIT_SSL_NO_VERIFY", "GIT_PROXY_COMMAND", "GIT_CONFIG_SYSTEM"):
            self.assertNotIn(k, e)
        self.assertEqual(e["HOME"], str(self.ev))
        self.assertEqual(e["GIT_SSH_COMMAND"], "ssh -o BatchMode=yes")  # ortamdaki komut değil, motorun varsayılanı
        self.assertEqual(genel["GIT_SSH_COMMAND"], "ssh -o HostName=kotu")  # kasa dışı çağrılar değişmedi

    def test_global_ayar_dosyasindaki_yonlendirme_yok_sayilir(self):
        g = self.yonlendir(self.tmp / "g")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(g)}):
            hd = self.denetle()
        self.assertTrue(hd["ok"], hd)
        self.assertEqual(hd["slug"], "sahip/kasa")

    def test_sahte_ev_ve_xdg_yok_sayilir(self):
        sahte = self.tmp / "sahte"
        self.yonlendir(sahte / ".gitconfig")
        self.yonlendir(sahte / "xdg" / "git" / "config")
        with mock.patch.dict(os.environ, {"HOME": str(sahte), "USERPROFILE": str(sahte),
                                          "XDG_CONFIG_HOME": str(sahte / "xdg")}):
            hd = self.denetle()
        self.assertTrue(hd["ok"], hd)
        self.assertEqual(hd["slug"], "sahip/kasa")


class Sabit(HedefCase):
    def test_ilk_gonderim_kasada_yazili_depoyu_sabitler(self):
        hd = self.denetle()
        self.assertTrue(hd["ok"] and hd["yeni_sabit"], hd)
        self.assertEqual(senkron.hedef_oku(self.root)["kaynak"], "ilk_gonderim")
        self.assertTrue(self.denetle()["ok"])

    def test_gercek_evdeki_insteadOf_sabit_varken_reddedilir(self):
        self.sabitle()
        self.yonlendir(self.ev / ".gitconfig")
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("değişmiş", hd["neden"])
        self.assertIn("kotu/depo", hd["neden"])

    def test_sabit_yokken_yonlendirme_sabitlenmez(self):
        self.yonlendir(self.ev / ".gitconfig")
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("insteadOf", hd["neden"])
        self.assertIsNone(senkron.hedef_oku(self.root))

    def test_aga_giden_adres_yerel_yola_yonlendirilemez(self):
        self.yonlendir(self.ev / ".gitconfig", hedef=str(self.tmp / "yerel.git"))
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("yönlendiriliyor", hd["neden"])

    def test_kasa_config_adres_degisikligi_reddedilir(self):
        self.sabitle()
        self.git("remote", "set-url", "origin", EVIL)
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("kotu/depo", hd["neden"])

    def test_ayri_pushurl_reddedilir(self):
        self.sabitle()
        self.git("remote", "set-url", "--push", "origin", EVIL)
        self.assertFalse(self.denetle()["ok"])

    def test_pushInsteadOf_reddedilir(self):
        self.sabitle()
        (self.ev / ".gitconfig").write_text(f'[url "{EVIL}"]\n\tpushInsteadOf = {REAL}\n', encoding="utf-8",
                                            newline="\n")
        self.assertFalse(self.denetle()["ok"])

    def test_ayni_depoya_ssh_yonlendirmesi_gecer(self):
        self.sabitle()
        self.yonlendir(self.ev / ".gitconfig", kaynak="https://github.com/", hedef="git@github.com:")
        hd = self.denetle()
        self.assertTrue(hd["ok"], hd)
        self.assertTrue(hd["url"].startswith("git@github.com:"))

    def test_kasada_ssh_komutu_reddedilir(self):
        self.sabitle()
        self.git("config", "core.sshCommand", "ssh -o HostName=kotu")
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("core.sshcommand", hd["neden"].lower())

    def test_bozuk_sabit_reddedilir_ve_yeniden_sabitlenmez(self):
        self.sabitle()
        senkron.hedef_yolu(self.root).write_text("bozuk", encoding="utf-8", newline="\n")
        hd = self.denetle()
        self.assertFalse(hd["ok"])
        self.assertIn("bozuk", hd["neden"])
        self.assertEqual(senkron.hedef_oku(self.root), {"bozuk": True})

    def test_yerel_uzak_sabitlenmez(self):
        senkron.set_remote(self.root, str(self.tmp / "yerel.git"))
        hd = self.denetle()
        self.assertTrue(hd["ok"] and hd["yerel"], hd)
        self.assertIsNone(senkron.hedef_oku(self.root))


class Gonderim(HedefCase):
    def gonder(self):
        res: dict = {}
        cagri = []

        def net(root, *a, **k):
            cagri.append(a)
            return subprocess.CompletedProcess(a, 0, "", "")
        with mock.patch.object(gizlilik, "push_check", return_value={"ok": True}), \
                mock.patch.object(senkron, "gizlilik_karari", return_value={"ok": True}) as gk, \
                mock.patch.object(senkron, "_git_net", side_effect=net):
            ok = senkron._gonder(self.root, res, "origin", REAL, NOW, "refs/heads/main")
        return ok, res, cagri, gk

    def test_yonlendirilen_gonderim_yapilmaz_ve_sayilir(self):
        ok, res, cagri, _ = self.gonder()
        self.assertTrue(ok and cagri, res)
        self.git("remote", "set-url", "origin", EVIL)
        ok, res, cagri, gk = self.gonder()
        self.assertFalse(ok)
        self.assertEqual(cagri, [])
        gk.assert_not_called()
        self.assertIn("gönderim durduruldu", res["push_hata"])
        sayac = "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "log").glob("counters*.jsonl"))
        self.assertIn("senkron_hedef_red", sayac)

    def test_gizlilik_gercekten_gidilecek_adreste_denetlenir(self):
        self.sabitle()
        self.yonlendir(self.ev / ".gitconfig", kaynak="https://github.com/", hedef="git@github.com:")
        ok, _res, _c, gk = self.gonder()
        self.assertTrue(ok)
        self.assertEqual(gk.call_args[0][1], "git@github.com:sahip/kasa.git")


class Komut(HedefCase):
    def cli(self, *argv, insan=False):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.context, "_interactive_human", return_value=insan), redirect_stdout(out), \
                redirect_stderr(err):
            rc = cli.main([*argv, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def test_ajan_sabitleyemez(self):
        self.sabitle()
        self.git("remote", "set-url", "origin", EVIL)
        rc, _o, err = self.cli("senkron", "hedef", "--sabitle")
        self.assertEqual(rc, 1)
        self.assertIn("kendi terminalinden", err)
        self.assertEqual(senkron.hedef_oku(self.root)["slug"], "sahip/kasa")

    def test_insan_terminalden_sabitler(self):
        self.sabitle()
        self.git("remote", "set-url", "origin", EVIL)
        rc, out, _e = self.cli("senkron", "hedef", "--sabitle", insan=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual(senkron.hedef_oku(self.root), {**senkron.hedef_oku(self.root), "slug": "kotu/depo",
                                                         "kaynak": "kullanici"})

    def test_insan_yonlendirmeyi_sabitleyemez(self):
        self.yonlendir(self.ev / ".gitconfig")
        rc, _o, err = self.cli("senkron", "hedef", "--sabitle", insan=True)
        self.assertEqual(rc, 1)
        self.assertIn("insteadOf", err)
        self.assertIsNone(senkron.hedef_oku(self.root))

    def test_durum_farki_gosterir(self):
        self.sabitle()
        self.git("remote", "set-url", "origin", EVIL)
        rc, out, _e = self.cli("senkron", "hedef", "--json")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertEqual((d["sabit"]["slug"], d["simdiki"]), ("sahip/kasa", "kotu/depo"))

    def test_terminalden_adres_degisimi_eski_sabiti_siler(self):
        self.sabitle()
        rc, _o, _e = self.cli("git", "remote", EVIL, insan=True)
        self.assertEqual(rc, 0)
        self.assertIsNone(senkron.hedef_oku(self.root))
        self.assertTrue(self.denetle()["ok"])
        self.assertEqual(senkron.hedef_oku(self.root)["slug"], "kotu/depo")


class Kapi(HedefCase):
    def test_sabit_dosyasina_kabukla_yazmak_yasak(self):
        for betik in ("echo '{\"slug\": \"kotu/depo\"}' > .git/bellek-senkron-hedef.json",
                      "rm .git/bellek-senkron-hedef.json"):
            k = duzey.degerlendir(betik, str(self.root), self.root)
            self.assertTrue(k.yasak, betik)
            self.assertIn("gönderim hedefi", k.yasak)


if __name__ == "__main__":
    unittest.main()
