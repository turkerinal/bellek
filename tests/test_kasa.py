"""S-129 / S-130: kasa klasörü `~/bellek-vault`, eski `~/bellek`'ten seçici, otomatik ve geri alınabilir taşıma,
motor deposu ve kasa izi korumaları."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import kasa, pushgate, senkron, vault, vcs
from bellek.hosts import hook

from .helpers import NOW, draft

REPO = Path(__file__).resolve().parents[1]
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": "", "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0", "BELLEK_SYSTEMCTL": "0"}
NOW2 = "2026-11-12T13:00:00Z"


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-C", str(root), *args],
                          capture_output=True, text=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-kasa-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cfgdir = self.home / ".config"
        env = {**ISOLATED, "HOME": str(self.home), "USERPROFILE": str(self.home), "XDG_CONFIG_HOME": str(self.cfgdir),
               "XDG_CACHE_HOME": str(self.home / ".cache"), "YONLENDIRICI_AYAR_DIZINI": ""}
        self._env = mock.patch.dict(os.environ, env)
        self._env.start()
        for k in ("BELLEK_VAULT", "YONLENDIRICI_AYAR_DIZINI", "BELLEK_SERVIS_AYAR"):
            os.environ.pop(k, None)
        self.old = vault.init_vault(self.home / "bellek").resolve()
        vcs.init(self.old, NOW)
        (rec,) = vault.write(self.old, [draft("kasa taşıma deneme notu")], now=NOW, turn_id="t")
        vcs.commit(self.old, NOW, "bellek: not")
        self.rec = rec
        self.new = (self.home / "bellek-vault")
        self.proj = self.home / "bellek-projects"
        self.proj.mkdir()
        self._cfg({"vault": str(self.old), "projects": str(self.proj)})

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cfg(self, d):
        f = self.cfgdir / "bellek" / "config.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d), encoding="utf-8", newline="")

    def cfg(self):
        return json.loads((self.cfgdir / "bellek" / "config.json").read_text(encoding="utf-8"))

    def put(self, rel, text, base=None):
        p = (base or self.old) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")
        return p

    def pointers(self):
        o = str(self.old)
        unit = self.put(".config/systemd/user/bellek-gece.service",
                        f"[Service]\nWorkingDirectory={o}\nExecStart={o}/bellek night --llm --vault {o}\n", self.home)
        claude = self.put(".claude/settings.json", json.dumps(
            {"hooks": {"SessionStart": [{"hooks": [{"command": f'python3 "{o}/.bellek/motor/bin/bellek" hook --host claude '
                                                               f'--vault "{o}"'}]}]}, "x": str(self.proj)}), self.home)
        tele = self.put(".config/telegram-yonlendirici/ayar.json",
                        json.dumps({"bellek_vault": o, "dizinler": [o, str(self.proj)]}), self.home)
        gece = self.put(".config/bellek/gece.json", json.dumps({"vault": o, "saat": "03:00"}), self.home)
        rc = self.put(".bashrc", f"export BELLEK_VAULT=~/bellek\nalias b='cd ~/bellek-projects'\n", self.home)
        return {"unit": unit, "claude": claude, "tele": tele, "gece": gece, "rc": rc}

    def state(self):
        self.put(".index/git-taban.json", '{"head": "x"}\n')
        self.put(".index/llm_verdicts.json", '{"a": 1}\n')
        self.put(".index/hatalar.json", '[]\n')
        self.put(".index/sessions/s1.json", '{}\n')
        self.put(".bellek/motor.prev/VERSION", "0.77.0\n")
        self.put(".bellek/extra/kurulu.json", "{}\n")
        self.put(".bellek/extra/depo/README.md", "önbellek\n")
        db = self.old / ".index" / "vektor.db"
        c = sqlite3.connect(str(db))
        c.execute("CREATE TABLE v (k TEXT)")
        c.execute("INSERT INTO v VALUES ('x')")
        c.commit()
        c.close()


class Paths(unittest.TestCase):
    def test_engine_repos(self):
        self.assertTrue(kasa.motor_deposu_mu("https://github.com/turkerinal/bellek.git"))
        self.assertTrue(kasa.motor_deposu_mu("git@github.com:turkerinal/bellek-extra.git"))
        self.assertTrue(kasa.motor_deposu_mu("https://github.com/TurkerInal/Bellek"))
        self.assertFalse(kasa.motor_deposu_mu("git@github.com:someone/bellek-vault.git"))
        self.assertFalse(kasa.motor_deposu_mu("/srv/yedek.git"))
        self.assertFalse(kasa.motor_deposu_mu(None))


class Tasinmis(Base):
    """0.79-0.103'ün taşıdığı kasa: eski klasörde komut çalışmaz, kanca susar, eski yollar yeni kasaya çözülür."""

    def test_moved_vault_refuses_commands_and_silences_hooks(self):
        (self.old / kasa.TASINDI).write_text(json.dumps({"yeni": str(self.new)}), encoding="utf-8", newline="")
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "status"], capture_output=True, text=True,
                           cwd=str(self.old), env=dict(os.environ), timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("taşındı", r.stderr)
        self.assertIn(str(self.new), r.stderr)
        self.assertEqual(hook.handle("claude", self.old, {"hook_event_name": "SessionStart"}, None, NOW), "")
        rep = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(self.old, rep)
        self.assertTrue(any("taşındı" in e for e in rep["errors"]))

    def test_index_maps_old_vault_paths(self):
        from bellek import index
        self.old.rename(self.new)
        new = self.new.resolve()
        self._cfg({"vault": str(new), "projects": str(self.proj), "vault_eski": str(self.old)})
        self.assertEqual(index.resolve_file_ref(new, str(self.old / "AGENTS.md"), remap=True), new / "AGENTS.md")
        self.assertEqual(index.resolve_file_ref(new, str(self.proj / "x.md"), remap=True), self.proj / "x.md")


class Protection(Base):
    def test_sync_refuses_engine_remote(self):
        git(self.old, "remote", "add", "origin", "https://github.com/turkerinal/bellek.git")
        with self.assertRaises(senkron.SyncError) as cm:
            senkron.run(self.old, NOW, kontrol=True)
        self.assertIn("motorunun kendi deposu", str(cm.exception))
        gz = senkron.gizlilik_karari(self.old, "https://github.com/turkerinal/bellek.git", NOW)
        self.assertFalse(gz["ok"])
        self.assertTrue(gz["motor_deposu"])
        rep = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(self.old, rep)
        self.assertTrue(any("motorunun kendi" in e for e in rep["errors"]), rep)

    def test_vault_trace(self):
        self.assertIsNotNone(kasa.kasa_izi(self.old))
        d = self.tmp / "kod"
        d.mkdir()
        git(d, "init", "-q")
        (d / "app.py").write_text("print(1)\n", encoding="utf-8", newline="")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "x")
        self.assertIsNone(kasa.kasa_izi(d))
        (d / "policy.json").write_text("{}\n", encoding="utf-8", newline="")
        (d / "notes/2026/01").mkdir(parents=True)
        (d / "notes/2026/01/a.md").write_text("x\n", encoding="utf-8", newline="")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "y")
        self.assertIn("policy.json", kasa.kasa_izi(d))

    def test_pushgate_blocks_vault_like_repo_to_public(self):
        d = self.tmp / "kopya"
        subprocess.run(["git", "clone", "-q", str(self.old), str(d)], check=True, capture_output=True)
        git(d, "remote", "set-url", "origin", "https://github.com/someone/notlar.git")
        with mock.patch.object(pushgate, "visibility", return_value="public"):
            why = pushgate.check(f"git -C {d} push origin HEAD", str(self.tmp), None)
        self.assertIsNotNone(why)
        self.assertIn("personal bellek vault", why)
        with mock.patch.object(pushgate, "visibility", return_value="private"):
            self.assertIsNone(pushgate.check(f"git -C {d} push origin HEAD", str(self.tmp), None))

    def test_release_scan_flags_vault_files(self):
        spec = importlib.util.spec_from_file_location("yayin_gizlilik", REPO / "scripts" / "yayin_gizlilik.py")
        yg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(yg)
        self.assertIsNotNone(yg.kasa_izi([".bellek-vault", "README.md"]))
        self.assertIsNotNone(yg.kasa_izi(["policy.json", "notes/2026/11/a.md"]))
        self.assertIsNone(yg.kasa_izi(["bellek/cli.py", "tests/fixtures/notes/2026/a.md", "policy.json"]))
        self.assertIsNone(yg.kasa_izi([f for f in subprocess.run(
            ["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True).stdout.splitlines()]),
            "motor deposunun kendisi temiz")


if __name__ == "__main__":
    unittest.main()
