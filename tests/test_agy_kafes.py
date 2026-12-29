"""agy yalıtımı gerçek bwrap ile: sahte sır görünmez, proje ve Git çalışır, git ayarı değiştirilemez."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import agy_kafes as K


def _calisir() -> bool:
    b = shutil.which("bwrap")
    try:
        return bool(b) and subprocess.run([b, "--ro-bind", "/", "/", "--unshare-pid", "true"], capture_output=True,
                                          timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


SIR = "SAHTE-SIR-123"
GIT_ORTAM = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}


@unittest.skipUnless(sys.platform.startswith("linux"), "bwrap Linux'tadır")
class Taban(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ev = Path(d.name).resolve() / "ev"
        (self.ev / ".ssh").mkdir(parents=True)
        (self.ev / ".ssh" / "id").write_text(SIR, encoding="utf-8", newline="\n")
        (self.ev / "baska").mkdir()
        (self.ev / "baska" / "sir.txt").write_text(SIR, encoding="utf-8", newline="\n")
        (self.ev / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (self.ev / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified").write_text("giris", encoding="utf-8", newline="\n")
        self.p = self.ev / "proje"
        self.p.mkdir()
        temiz = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        y = mock.patch.dict(os.environ, {**temiz, **GIT_ORTAM, "HOME": str(self.ev), "USERPROFILE": str(self.ev)}, clear=True)
        y.start()
        self.addCleanup(y.stop)
        (self.ev / "bin").mkdir()
        self.agy = self.ev / "bin" / "agy"
        self.agy.write_text('#!/bin/sh\nexec /bin/sh -c "$1"\n', encoding="utf-8", newline="\n")
        self.agy.chmod(0o755)

    def git(self, *a, cwd=None):
        return subprocess.run(["git", *a], cwd=cwd or self.p, check=True, capture_output=True, text=True).stdout

    def depo(self):
        self.git("init", "-q", "-b", "ana")
        self.git("commit", "-q", "--allow-empty", "-m", "ilk")


@unittest.skipUnless(sys.platform.startswith("linux") and _calisir(), "çalışan bwrap yok")
class Gercek(Taban):
    def kos(self, betik, cwd=None, **kw):
        env = K.ortam({**os.environ, "GH_TOKEN": SIR, "SSH_AUTH_SOCK": "/x"})
        return subprocess.run(K.sar([str(self.agy), betik], cwd or self.p, **kw), env=env, cwd=cwd or self.p,
                              capture_output=True, text=True, timeout=60)

    def test_sir_gorunmez_proje_ve_giris_gorunur(self):
        r = self.kos(f"cat {self.ev}/.ssh/id {self.ev}/baska/sir.txt; ls -A {self.ev}; env; echo yeni > a.txt; "
                     f"cat {self.ev}/.gemini/antigravity-cli/antigravity-oauth-token-unified; ls -A /run /tmp")
        self.assertNotIn(SIR, r.stdout + r.stderr)
        self.assertIn("giris", r.stdout)
        self.assertNotIn(".ssh", r.stdout.split("giris")[0].split("\n"))
        self.assertEqual((self.p / "a.txt").read_text(encoding="utf-8"), "yeni\n")
        self.assertFalse((self.ev / "baska" / "a.txt").exists())

    def test_disari_yazamaz_ve_kendi_ayarini_degistiremez(self):
        g = self.ev / ".gemini"
        self.kos(f"echo x > {self.ev}/.bashrc; echo x > {self.ev}/bin/agy; echo x > {g}/antigravity-cli/settings.json; "
                 f"echo x > {g}/config/hooks.json; echo x > {g}/antigravity-cli/sohbet")
        self.assertFalse((self.ev / ".bashrc").exists())
        self.assertIn("exec", self.agy.read_text(encoding="utf-8"))
        self.assertEqual((g / "antigravity-cli/settings.json").read_text(encoding="utf-8"), "{}\n")
        self.assertFalse((g / "config/hooks.json").exists())
        self.assertTrue((g / "antigravity-cli/sohbet").exists())  # sohbete devam edebilsin

    def test_salt_okunur_kip(self):
        self.depo()
        self.kos("echo x > a.txt; git commit -q --allow-empty -m iki", yaz=False)
        self.assertFalse((self.p / "a.txt").exists())
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), "1")

    def test_git_calisir_ayari_ve_kancasi_kapali(self):
        self.depo()
        r = self.kos("echo x > a.txt; git add a.txt && git commit -q -m iki && echo TAMAM; git config a.b c; "
                     "echo x > .git/hooks/post-commit; mv .git g2; rm -rf .git/config; echo ../kotu > .git/commondir")
        self.assertIn("TAMAM", r.stdout)
        self.assertFalse((self.p / ".git/hooks/post-commit").exists())
        self.assertNotIn("[a]", (self.p / ".git/config").read_text(encoding="utf-8"))
        self.assertFalse((self.p / "g2").exists())
        K.temizle(self.p)
        self.assertEqual(self.git("rev-list", "--count", "HEAD").strip(), "2")

    def test_worktree_icinde_git_calisir(self):
        self.depo()
        (self.p / "ana-sir.txt").write_text(SIR, encoding="utf-8", newline="\n")
        w = self.ev / "agac"
        self.git("worktree", "add", "-q", "-b", "is", str(w))
        r = self.kos(f"echo x > b.txt; git add b.txt && git commit -q -m wt && echo TAMAM; cat {self.p}/ana-sir.txt; "
                     f"echo x >> {self.p}/.git/config; echo 'gitdir: /x' > .git; echo /x > $(git rev-parse --git-dir)/commondir",
                     cwd=w)
        self.assertIn("TAMAM", r.stdout, r.stderr)
        self.assertNotIn(SIR, r.stdout)
        K.temizle(w)
        self.assertEqual(self.git("rev-list", "--count", "is").strip(), "2")
        self.assertEqual(self.git("status", "--short", cwd=w), "")

    def test_alt_klasorden_depo_koku_acilir(self):
        self.depo()
        (self.p / "alt").mkdir()
        self.assertIn("ana", self.kos("git branch --show-current", cwd=self.p / "alt").stdout)

    def test_kasada_motor_ve_kancalar_degistirilemez(self):
        for x in (".bellek/motor/a.py", ".agents/hooks.json", ".claude/settings.json", "bellek", ".bellek-vault"):
            (self.p / x).parent.mkdir(parents=True, exist_ok=True)
            (self.p / x).write_text("ilk", encoding="utf-8", newline="\n")
        self.kos("for x in .bellek/motor/a.py .agents/hooks.json .claude/settings.json bellek; do echo kotu > $x; done; "
                 "echo kayit > not.md", yaz=False)
        for x in (".bellek/motor/a.py", ".agents/hooks.json", ".claude/settings.json", "bellek"):
            self.assertEqual((self.p / x).read_text(encoding="utf-8"), "ilk", x)
        self.assertTrue((self.p / "not.md").exists())  # kasa kancaları kayıt tutabilsin

    def test_cikis_kodu_ve_oldurme(self):
        self.assertEqual(self.kos("exit 7").returncode, 7)


@unittest.skipUnless(sys.platform.startswith("linux"), "bwrap Linux'tadır")
class Denetim(Taban):
    def sar(self, cwd):
        with mock.patch.object(K.shutil, "which", return_value="/usr/bin/bwrap"):
            return K.sar([str(self.agy), "x"], cwd)

    def test_ev_sistem_ve_gizli_klasor_reddedilir(self):
        for d in (self.ev, self.ev.parent, self.ev / ".ssh", Path("/"), Path("/etc"), Path("/tmp")):
            with self.assertRaises(K.KafesHatasi, msg=str(d)):
                self.sar(d)
        self.sar(self.p)

    def test_projede_yazilmis_git_dosyasi_baska_yeri_actiramaz(self):
        b = self.ev / "baska"
        self.git("init", "-q", cwd=b)
        g = self.p / ".git"
        for hedef in (self.ev / ".ssh", b / ".git", b):
            g.write_text(f"gitdir: {hedef}\n", encoding="utf-8", newline="\n")
            with self.assertRaises(K.KafesHatasi, msg=str(hedef)):
                self.sar(self.p)
        g.unlink()
        g.symlink_to(b / ".git")
        with self.assertRaises(K.KafesHatasi):
            self.sar(self.p)

    def test_bwrap_yoksa_hata(self):
        with mock.patch.object(K.shutil, "which", return_value=None), self.assertRaisesRegex(K.KafesHatasi, "bubblewrap"):
            K.sar([str(self.agy), "x"], self.p)

    def test_disaridaki_ortak_sunucuya_baglanmaz(self):
        with mock.patch.object(K.shutil, "which", return_value="/usr/bin/bwrap"):
            self.assertEqual(K.sar([str(self.agy), "-p", "x"], self.p)[-3:], ["-p", "x", "--no-server"])

    def test_ortam(self):
        o = K.ortam({"PATH": "/bin", "GH_TOKEN": "a", "GEMINI_API_KEY": "b", "SSH_TTY": "c", "DISPLAY": ":0", "BELLEK_SKIP": "1"})
        self.assertEqual(o, {"PATH": "/bin", "GEMINI_API_KEY": "b", "BELLEK_SKIP": "1",
                             "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"})


if __name__ == "__main__":
    unittest.main()
