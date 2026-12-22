"""Kendiliğinden kurulan servis paketi (S-182). Ağ ve gerçek systemd YOK: yerel git deposu, geçici HOME, sahte systemctl."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihaz, cli, extra, servis_paketi as sp, vault

from .helpers import NOW

PAKET = '''import subprocess, sys
from pathlib import Path
SURUM = "%s"
d = Path.home() / ".config/systemd/user"
def ctl(*a): return subprocess.run(["systemctl", "--user", *a]).returncode
if sys.argv[1] == "kur":
    d.mkdir(parents=True, exist_ok=True)
    for b in ("bellek-servis.timer", "bellek-servis.service"): (d / b).write_text(SURUM)
    sys.exit(ctl("enable", "--now", "bellek-servis.timer"))
ctl("disable", "--now", "bellek-servis.timer")
for b in ("bellek-servis.timer", "bellek-servis.service"): (d / b).unlink(missing_ok=True)
'''
SYSTEMCTL = """#!/bin/sh
echo "$@" >> "$HOME/systemctl.log"
[ -e "$HOME/dus-$2" ] && exit 1
exit 0
"""


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("git"), "Linux ve git gerekir")
class Servis(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.ev = Path(t.name).resolve()
        ctl = self.ev / "bin" / "systemctl"
        ctl.parent.mkdir()
        ctl.write_text(SYSTEMCTL, encoding="utf-8", newline="")
        ctl.chmod(0o755)
        self.repo = self.ev / "depo"
        self.repo.mkdir()
        env = {"HOME": str(self.ev), "USERPROFILE": str(self.ev), "PATH": f"{ctl.parent}:{os.environ['PATH']}", "XDG_CONFIG_HOME": str(self.ev / ".config"),
               "XDG_DATA_HOME": "", "XDG_RUNTIME_DIR": str(self.ev), "BELLEK_SERVIS": "", "BELLEK_EXTRA": "",
               "BELLEK_EXTRA_KAYNAK": str(self.repo), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        for p in (mock.patch.dict(os.environ, env), mock.patch.object(sp, "_gercek_ev", return_value=True)):
            p.start()
            self.addCleanup(p.stop)
        self.git("init", "-q", "-b", "main")
        self.root = vault.init_vault(self.ev / "kasa")
        cfg = self.ev / ".config" / "bellek" / "config.json"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"vault": str(self.root)}), encoding="utf-8", newline="")
        self.birim = self.ev / ".config/systemd/user"
        self.hedef = self.ev / ".local/share/bellek/bellek-servis"
        self.yayinla("1.0.0")

    def git(self, *a):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                              check=True, capture_output=True, text=True).stdout.strip()

    def yayinla(self, surum, sabitle=True, ek=""):
        d = self.repo / sp.YOL / "bellek_servis"
        d.mkdir(parents=True, exist_ok=True)
        (d / "__init__.py").write_text("", encoding="utf-8", newline="")
        (d / "__main__.py").write_text(PAKET % surum + ek, encoding="utf-8", newline="")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", surum)
        if sabitle:
            for ad, deger in (("SURUM", surum), ("COMMIT", self.git("rev-parse", "HEAD")), ("OZET", sp.ozet(d.parent))):
                p = mock.patch.object(sp, ad, deger)
                p.start()
                self.addCleanup(p.stop)

    def log(self):
        p = self.ev / "systemctl.log"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    def kurulu_surum(self):
        p = self.birim / "bellek-servis.timer"
        return p.read_text(encoding="utf-8") if p.exists() else None

    def cli(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*a, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    # -- kurulum
    def test_sormadan_kurar_tek_satir_ve_kapatma_komutu_yazar(self):
        with mock.patch("builtins.input", side_effect=AssertionError("soru soruldu")):
            r = sp.tamamla(self.root)
        self.assertEqual(r["durum"], "kuruldu", r)
        self.assertNotIn("\n", r["satir"])
        self.assertIn("./bellek extra kapat bellek-servis", r["satir"])
        self.assertEqual(self.kurulu_surum(), "1.0.0")
        self.assertIn("enable --now bellek-servis.timer", self.log())
        self.assertEqual(sp.tamamla(self.root), {"durum": "guncel", "satir": ""})
        self.assertEqual([p.name for p in self.hedef.parent.iterdir()], ["bellek-servis"], "geçici klasör kaldı")
        self.assertEqual(extra.kurulu(self.root), {}, "`extra otomatik` bu pakete dokunmamalı")

    def test_ozet_tutmazsa_calistirmaz(self):
        self.yayinla("1.0.1", sabitle=False, ek="# değişti\n")
        with mock.patch.object(sp, "COMMIT", self.git("rev-parse", "HEAD")):
            r = sp.tamamla(self.root)
        self.assertEqual(r["durum"], "kurulamadi")
        self.assertIn("özeti", r["satir"])
        self.assertFalse(self.hedef.exists())
        self.assertIsNone(self.kurulu_surum())
        self.assertNotIn("enable", self.log())

    def test_dal_ilerlese_de_sabit_commit_kurulur(self):
        self.yayinla("2.0.0", sabitle=False)
        self.assertEqual(sp.tamamla(self.root)["durum"], "kuruldu")
        self.assertEqual(self.kurulu_surum(), "1.0.0")

    def test_ozet_baglantiyi_reddeder(self):
        d = self.ev / "p"
        d.mkdir()
        (d / "x").symlink_to("/etc/hostname")
        with self.assertRaises(sp.ServisError):
            sp.ozet(d)

    def test_ag_yoksa_dusmez_sonra_kurar(self):
        with mock.patch.dict(os.environ, {"BELLEK_EXTRA_KAYNAK": str(self.ev / "yok")}):
            self.assertEqual(sp.tamamla(self.root)["durum"], "kurulamadi")
        self.assertEqual(sp.tamamla(self.root)["durum"], "kuruldu")

    def test_systemd_hatasinda_geri_alir_sonra_yeniden_dener(self):
        (self.ev / "dus-enable").touch()
        r = sp.tamamla(self.root)
        self.assertEqual(r["durum"], "kurulamadi")
        self.assertFalse(self.hedef.exists())
        self.assertIsNone(self.kurulu_surum())
        (self.ev / "dus-enable").unlink()
        self.assertEqual(sp.tamamla(self.root)["durum"], "kuruldu")

    def test_beklenmeyen_hata_yutulur(self):
        with mock.patch.object(sp, "_tamamla", side_effect=RuntimeError("x")):
            self.assertEqual(sp.tamamla(self.root)["durum"], "kurulamadi")

    # -- yenileme
    def test_yeni_sabit_surume_gecer(self):
        sp.tamamla(self.root)
        self.yayinla("1.1.0")
        r = sp.tamamla(self.root)
        self.assertEqual(r["durum"], "guncellendi", r)
        self.assertEqual(self.kurulu_surum(), "1.1.0")

    def test_yenileme_duserse_eski_surum_doner(self):
        sp.tamamla(self.root)
        self.yayinla("1.1.0", ek="sys.exit(3)\n")
        kotu = self.repo / sp.YOL / "bellek_servis" / "__main__.py"
        kotu.write_text("import sys; sys.exit(3 if sys.argv[1] == 'kur' else 0)\n", encoding="utf-8", newline="")
        self.git("commit", "-qam", "kotu")
        with mock.patch.object(sp, "COMMIT", self.git("rev-parse", "HEAD")), \
                mock.patch.object(sp, "OZET", sp.ozet(self.repo / sp.YOL)):
            self.assertEqual(sp.tamamla(self.root)["durum"], "kurulamadi")
        self.assertEqual(self.kurulu_surum(), "1.0.0")
        self.assertIn('"1.0.0"', (self.hedef / "bellek_servis/__main__.py").read_text(encoding="utf-8"))
        self.assertEqual(sp.kayit()["surum"], "1.0.0")

    def test_devre_disi_zamanlayici_yenilemede_acilmaz(self):
        sp.tamamla(self.root)
        (self.ev / "dus-is-enabled").touch()
        (self.ev / "systemctl.log").unlink()
        self.yayinla("1.1.0")
        self.assertEqual(sp.tamamla(self.root)["durum"], "guncellendi")
        self.assertNotIn("--user enable", self.log())

    # -- kapatma
    def test_kapatana_yeniden_kurulmaz_acinca_kurulur(self):
        sp.tamamla(self.root)
        rc, out, _ = self.cli("extra", "kapat", "bellek-servis")
        self.assertEqual(rc, 0, out)
        self.assertFalse(self.hedef.exists())
        self.assertIsNone(self.kurulu_surum())
        self.assertEqual(sp.tamamla(self.root), {"durum": "kapali", "satir": ""})
        self.assertEqual(self.cli("extra", "tamamla")[:2], (0, ""))
        rc, out, _ = self.cli("extra", "ac", "bellek-servis")
        self.assertEqual((rc, self.kurulu_surum()), (0, "1.0.0"), out)

    def test_kurulmadan_kapatilabilir(self):
        self.assertEqual(self.cli("extra", "kapat", "bellek-servis")[0], 0)
        self.assertEqual(sp.tamamla(self.root)["durum"], "kapali")

    def test_birimi_silen_kullaniciya_geri_gelmez(self):
        sp.tamamla(self.root)
        for b in sp.BIRIMLER:
            (self.birim / b).unlink()
        self.assertEqual(sp.tamamla(self.root)["durum"], "kapali")
        self.assertEqual(sp.tamamla(self.root), {"durum": "kapali", "satir": ""})
        self.assertIsNone(self.kurulu_surum())

    def test_bozuk_kayit_kurulum_baslatmaz(self):
        sp._kayit_yolu().write_text("{", encoding="utf-8", newline="")
        self.assertEqual(sp.tamamla(self.root)["durum"], "kapali")

    def test_ortam_degiskenleri_kapatir(self):
        for ad in ("BELLEK_SERVIS", "BELLEK_EXTRA"):
            with self.subTest(ad=ad), mock.patch.dict(os.environ, {ad: "0"}):
                self.assertEqual(sp.tamamla(self.root), {"durum": "kapali", "satir": ""})

    def test_yalniz_bu_paket_acilip_kapatilir(self):
        for op in ("kapat", "ac"):
            self.assertEqual(self.cli("extra", op, "ses")[0], 2)
            self.assertEqual(self.cli("extra", op)[0], 2)

    # -- dokunulmayan yerler
    def test_elle_kurulmus_kopyaya_dokunmaz(self):
        self.birim.mkdir(parents=True)
        (self.birim / "bellek-servis.timer").write_text("elle", encoding="utf-8", newline="")
        self.assertEqual(sp.tamamla(self.root), {"durum": "elle_kurulu", "satir": ""})
        self.assertIn("dokunulmadı", sp.kapat())
        self.assertEqual(self.kurulu_surum(), "elle")
        self.assertNotIn("disable", self.log())

    def test_uygun_olmayan_yerde_sessiz(self):
        (self.ev / "dus-show-environment").touch()
        self.sessiz()
        (self.ev / "dus-show-environment").unlink()
        with mock.patch.object(sp.sys, "platform", "darwin"):
            self.sessiz()
        with mock.patch.object(sp.shutil, "which", return_value=None):
            self.sessiz()
        with mock.patch.object(sp, "_gercek_ev", return_value=False):
            self.sessiz()
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}):
            self.sessiz()
        with mock.patch.object(cihaz, "kimlik", return_value={"misafir": True}):
            self.sessiz()
        self.sessiz(vault.init_vault(self.ev / "baska"))

    def sessiz(self, root=None):
        r = sp.tamamla(root or self.root)
        self.assertEqual((r["durum"], r["satir"]), ("uygun_degil", ""))
        self.assertFalse(self.hedef.exists())

    # -- tetikler
    def test_update_yeni_motorla_tamamlar_ve_dusmez(self):
        from bellek.commands import update
        r = subprocess.CompletedProcess([], 0, json.dumps({"durum": "kuruldu", "satir": "tek satır"}), "")
        with mock.patch("subprocess.run", return_value=r) as run:
            self.assertEqual(update._servis_tamamla(self.root), "tek satır")
        self.assertIn(str(self.root / ".bellek/motor/bin/bellek"), run.call_args[0][0])
        for hata in (OSError("x"), subprocess.TimeoutExpired("x", 1)):
            with mock.patch("subprocess.run", side_effect=hata):
                self.assertEqual(update._servis_tamamla(self.root), "")
        with mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 2, "", "bilinmeyen komut")):
            self.assertEqual(update._servis_tamamla(self.root), "")

    def test_kontrol_eksigi_tamamlar_kapaliyken_dokunmaz(self):
        from bellek import guncelleme
        with mock.patch.dict(os.environ, {"BELLEK_GUNCELLEME": ""}), \
                mock.patch.object(guncelleme, "kontrol", return_value={}), \
                mock.patch.object(extra, "tazele_gerekirse", return_value={}):
            guncelleme.ayar_yaz(kontrol=False)
            self.cli("update", "kontrol")
            self.assertIsNone(self.kurulu_surum())
            guncelleme.ayar_yaz(kontrol=True)
            self.cli("update", "kontrol")
        self.assertEqual(self.kurulu_surum(), "1.0.0")

    def test_kesif_ipucu_onermez(self):
        extra._dizin(self.root).mkdir(parents=True, exist_ok=True)
        extra._yaz(extra._katalog_yolu(self.root), {"paketler": [{"ad": sp.AD, "anahtarlar": ["kasa denetimi"],
                                                                "ozet": {"tr": "a", "en": "a"}}], "guncellendi": NOW})
        self.assertEqual(extra.hint(self.root, "kasa denetimi", "s"), ("", []))

    def test_sabitler_gercek(self):
        kaynak = Path(sp.__file__).read_text(encoding="utf-8")
        self.assertRegex(kaynak, r'\nCOMMIT = "[0-9a-f]{40}"\n')
        self.assertRegex(kaynak, r'\nOZET = "[0-9a-f]{64}"\n')


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux gerekir")
class GercekEv(unittest.TestCase):
    def test_gecici_home_gercek_ev_sayilmaz(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"HOME": t}):
            self.assertFalse(sp._gercek_ev())


if __name__ == "__main__":
    unittest.main()
