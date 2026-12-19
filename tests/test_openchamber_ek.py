"""İsteğe bağlı OpenChamber eki (`bellek.ekler.openchamber`) ve kalıcı `--no-openchamber` tercihi testleri.

Doğrulananlar:
1. `bellek/ekler/openchamber/` fiziksel olarak çıkarıldığında motor tek CLI ile kurulur;
   setup, doctor, update, wizard ve oturum başı kancası eksiksiz ve sessizce çalışır;
   elle `bellek openchamber` / `--uygula` açıklayıcı yanıt verir.
2. Paket varken OpenChamber algılanınca otomatik ayarlar (%60 boşluk dahil) çalışır.
3. `--no-openchamber` kalıcı tercihi update, oturum başı kancası ve `--oto` içinde dikkate alınır;
   elle `--uygula` yine çalışır ve kalıcı tercihi korur; sihirbazda OpenChamber yokken yanlışlıkla
   tercih yazılmaz.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, doctor, openchamber
from bellek.hosts import hook

from .helpers import CLEAN_ENV, NOW, VaultCase

REPO = Path(__file__).resolve().parents[1]


def _kopya_motor_eksiz(hedef: Path, *, ekler_tumunu_sil: bool = False) -> Path:
    """Deponun `bellek/ekler/openchamber/` (veya tüm `bellek/ekler/`) çıkarılmış bağımsız kopyası."""
    shutil.copytree(REPO / "bellek", hedef / "bellek", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (hedef / "bin").mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO / "bin" / "bellek", hedef / "bin" / "bellek")
    (hedef / "bin" / "bellek").chmod(0o755)
    hedef_sil = hedef / "bellek" / ("ekler" if ekler_tumunu_sil else "ekler/openchamber")
    shutil.rmtree(hedef_sil)
    return hedef


class FizikselCikarilmisEkTest(VaultCase):
    """`bellek/ekler/openchamber/` diskte hiç yokken gerçek alt süreçle uçtan uca doğrulama."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.cfg = self.home / ".config"
        self.vault = self.home / "kasa"
        (self.cfg / "openchamber").mkdir(parents=True)
        self.settings = self.cfg / "openchamber" / "settings.json"
        self.orig = json.dumps({"locale": "tr", "agentMemoryToolEnabled": True}, indent=2) + "\n"
        self.settings.write_text(self.orig, encoding="utf-8", newline="")
        self.repo_eksiz = _kopya_motor_eksiz(self.tmp / "motor-eksiz")
        self.launcher = [sys.executable, str(self.repo_eksiz / "bin" / "bellek")]
        self.env = {
            **CLEAN_ENV,
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
        }

    def _run(self, *args, stdin: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run(
            [*self.launcher, *args],
            input=stdin,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=self.env,
            timeout=60,
        )

    def test_eksiz_setup_doctor_update_hook_ve_elle_cagri(self):
        # 1. setup: ek olmadan tek CLI ile kurulur, OpenChamber satırı yok, ayar dosyasına dokunulmaz.
        r = self._run("setup", str(self.vault), "--host", "claude", "--host", "opencode",
                      "--no-git", "--no-projects", "--no-vektor", "--no-gece")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("OpenChamber:", r.stdout)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig)
        self.assertEqual(list(self.settings.parent.glob("settings.json.bellek-yedek-*")), [])

        # 2. doctor: eksiksiz çalışır, hata üretmez, OpenChamber uyarısı eklemez.
        r = self._run("doctor", "--vault", str(self.vault), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        rep = json.loads(r.stdout)
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["errors"], [])
        self.assertFalse(any("agentMemoryToolEnabled" in w for w in rep["warnings"]))

        # 3. update: sessizce atlar, hata üretmez, ayar dosyasına dokunulmaz.
        r = self._run("update", "--vault", str(self.vault), "--from", str(self.repo_eksiz), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        upd = json.loads(r.stdout)
        self.assertEqual(upd["status"], "updated")
        self.assertEqual(upd.get("openchamber"), "")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig)

        # 4. oturum başı kancası: sessizce atlar, stderr temiz, ayar dosyasına dokunulmaz.
        r = self._run("hook", "--host", "claude", "--vault", str(self.vault),
                      stdin=json.dumps({"hook_event_name": "SessionStart", "session_id": "ek-yok-1"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("additionalContext", r.stdout)
        self.assertNotIn("OpenChamber", r.stderr)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig)

        # 5. otomatik `--oto` sessiz ve çıkış 0.
        r = self._run("openchamber", "--oto", "--json", "--vault", str(self.vault))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout).get("ek_yok"))

        # 6. elle `bellek openchamber`: açıklayıcı mesaj, çıkış 0.
        r = self._run("openchamber", "--vault", str(self.vault))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("bellek.ekler.openchamber", r.stdout)

        # 7. elle `bellek openchamber --uygula`: açıklayıcı mesaj, çıkış 1, dosyaya dokunmaz.
        r = self._run("openchamber", "--uygula", "--vault", str(self.vault))
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("bellek.ekler.openchamber", r.stdout)
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig)

        # 8. sihirbaz tanıma: OpenChamber ayar dosyası olsa bile ek yokken False döner.
        kod = (
            f"import sys; sys.path.insert(0, {str(self.repo_eksiz)!r}); "
            "from bellek import sihirbaz, openchamber; "
            "assert not openchamber.ek_var_mi(); "
            "t = sihirbaz.sistem_tani(); "
            "assert t['openchamber'] is False, t"
        )
        r = subprocess.run([sys.executable, "-c", kod], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=self.env, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_ekler_dizini_tumden_yokken_de_calisir(self):
        repo_ekler_yok = _kopya_motor_eksiz(self.tmp / "motor-ekler-yok", ekler_tumunu_sil=True)
        r = subprocess.run(
            [sys.executable, str(repo_ekler_yok / "bin" / "bellek"), "openchamber", "--oto", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=self.env, timeout=30,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout).get("ek_yok"))

    def test_eksiz_etkinlestirme_yok(self):
        r = self._run("openchamber", "--otomatik", "ac", "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(json.loads(r.stdout)["ek_yok"])


class KaliciNoOpenChamberTest(VaultCase):
    """`--no-openchamber` tercihi kalıcı olur; update, oturum başı kancası ve `--oto` bunu dikkate alır."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.cfg = self.home / ".config"
        self.vault = self.home / "kasa"
        (self.cfg / "openchamber").mkdir(parents=True)
        (self.cfg / "opencode").mkdir(parents=True)
        self.settings = self.cfg / "openchamber" / "settings.json"
        self.oc = self.cfg / "opencode" / "opencode.json"
        self.orig_st = json.dumps({"locale": "tr", "agentMemoryToolEnabled": True}, indent=2) + "\n"
        self.orig_oc = json.dumps({"providers": {"p": {"models": {"m": {"limit": {"context": 1_048_576}}}}}}) + "\n"
        self.settings.write_text(self.orig_st, encoding="utf-8", newline="")
        self.oc.write_text(self.orig_oc, encoding="utf-8", newline="")
        self.env = {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
        }

    def _run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(args))
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def test_tercih_geri_acilabilir(self):
        for secim in ("kapat", "ac"):
            rc, out, err = self._run_cli("openchamber", "--otomatik", secim, "--json")
            self.assertEqual(rc, 0, err)
            self.assertIs(json.loads(out)["otomatik"], secim == "ac")
            self.assertEqual(openchamber.otomatik_kapali(self.cfg), secim == "kapat")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig_st)

    def test_tercih_yazilamazsa_uyar(self):
        with mock.patch.object(openchamber, "tercih_kaydet", side_effect=PermissionError):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude",
                                         "--no-git", "--no-projects", "--no-vektor", "--no-gece", "--no-openchamber")
        self.assertIn("kaydedilemedi", err)

    def test_no_openchamber_kalici_tercih_update_ve_oturumda_gecerli(self):
        self.assertTrue(openchamber.ek_var_mi())
        rc, out, err = self._run_cli(
            "setup", str(self.vault), "--host", "claude", "--host", "opencode",
            "--no-git", "--no-projects", "--no-vektor", "--no-gece", "--no-openchamber",
        )
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig_st)
        self.assertEqual(self.oc.read_text(encoding="utf-8"), self.orig_oc)

        # Tercih cihaz durum dosyasında kalıcı olarak kayıtlı.
        durum_dosya = self.cfg / "bellek" / "openchamber.json"
        self.assertTrue(durum_dosya.is_file())
        self.assertIs(json.loads(durum_dosya.read_text(encoding="utf-8")).get("otomatik"), False)

        with mock.patch.dict(os.environ, self.env, clear=False):
            # 1. Oturum başı kancası: oto_gerekli False, Popen hiç çağrılmaz.
            self.assertTrue(openchamber.otomatik_kapali())
            self.assertFalse(openchamber.oto_gerekli(NOW))
            with mock.patch("bellek.hosts.hook.subprocess.Popen") as popen:
                hook._openchamber_oto(self.vault, NOW)
                popen.assert_not_called()

            # 2. Update: _update_openchamber sessizce atlar, alt süreç açmaz.
            with mock.patch("subprocess.run") as srun:
                self.assertEqual(cli._update_openchamber(self.vault), "")
                srun.assert_not_called()

            # 3. `--oto` çağrısı da ayara dokunmaz.
            res = openchamber.oto_kur(now=NOW)
            self.assertTrue(res["ok"])
            self.assertTrue(res.get("kapali"))
            self.assertEqual(res.get("tercih"), "no_openchamber")
            self.assertEqual(self.settings.read_text(encoding="utf-8"), self.orig_st)
            self.assertEqual(self.oc.read_text(encoding="utf-8"), self.orig_oc)

            # 4. Doctor uyarısı otomatik kurulumun kapalı olduğunu belirtir.
            rep = doctor.check(self.vault, NOW)
            self.assertTrue(any("otomatik kurulum kapalı" in w for w in rep["warnings"]), rep["warnings"])

        # 5. Elle `bellek openchamber` tercihi gösterir.
        rc, out, _ = self._run_cli("openchamber", "--vault", str(self.vault))
        self.assertEqual(rc, 0)
        self.assertIn("--no-openchamber", out)

        # 6. Elle `bellek openchamber --uygula` önerilen ayarları (%60 dahil) uygular ama kalıcı tercihi korur.
        with mock.patch("bellek.ekler.openchamber.ayar._claude_var", return_value=False):
            rc, out, err = self._run_cli("openchamber", "--uygula", "--vault", str(self.vault))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertFalse(json.loads(self.settings.read_text(encoding="utf-8"))["agentMemoryToolEnabled"])
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["buffer"], "60%")
        self.assertIs(json.loads(durum_dosya.read_text(encoding="utf-8")).get("otomatik"), False)

    def test_sihirbaz_openchamber_yokken_no_openchamber_yazmaz(self):
        """Sihirbaz OpenChamber kurulu değilken bitirildiğinde yanlışlıkla kalıcı `--no-openchamber` yazmamalı."""
        import argparse
        args = argparse.Namespace(projects=None, no_projects=False, no_vektor=False, no_gece=False,
                                  no_openchamber=False, no_git=False, vcredist=False, dil=None)
        fake_secim = {
            "dil": "tr", "dil_adi": "Türkçe", "vault": self.vault, "projeler": None,
            "vektor": False, "gece": False, "openchamber": False, "git": False,
            "tani": {"openchamber": False},
        }
        with mock.patch("bellek.sihirbaz.calistir", return_value=fake_secim):
            cli._setup_sihirbaz(args, self.vault)
        self.assertFalse(args.no_openchamber)

        # OpenChamber kuruluysa ve kullanıcı açıkça kapatırsa True olur.
        fake_secim["tani"] = {"openchamber": True}
        with mock.patch("bellek.sihirbaz.calistir", return_value=fake_secim):
            cli._setup_sihirbaz(args, self.vault)
        self.assertTrue(args.no_openchamber)


if __name__ == "__main__":
    unittest.main()
