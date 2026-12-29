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
        self.kafes = K.Kafes(cwd or self.p, **kw)
        try:
            return subprocess.run(self.kafes.argv([str(self.agy), betik]), env=env, cwd=cwd or self.p,
                                  capture_output=True, text=True, timeout=60)
        finally:
            self.notlar = self.kafes.bitir()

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

    def yaz(self, yol, metin="ilk"):
        p = self.p / yol
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(metin, encoding="utf-8", newline="\n")
        return p

    def oku(self, yol):
        return (self.p / yol).read_text(encoding="utf-8")

    def test_ust_klasor_tasinip_sahtesi_konamaz(self):
        self.depo()
        for x in (".claude/settings.json", ".agents/hooks.json", "alt/.claude/settings.json"):
            self.yaz(x)
        self.kos("for d in .claude .agents; do mv $d eski$d; mkdir -p $d; done; echo kotu > .claude/settings.json; "
                 "echo kotu > .agents/hooks.json; mv alt alt2; mkdir -p alt/.claude; echo kotu > alt/.claude/settings.json")
        self.assertEqual((self.oku(".claude/settings.json"), self.oku(".agents/hooks.json")), ("ilk", "ilk"))
        self.assertFalse((self.p / "alt/.claude/settings.json").exists())  # karantinada
        self.assertEqual(self.oku("alt2/.claude/settings.json"), "ilk")
        self.assertTrue(self.notlar)

    def test_yeni_ajan_ayari_etkisizlesir(self):
        self.kos("mkdir -p .claude .opencode/plugin a/b; echo k > .claude/settings.local.json; echo k > .opencode/plugin/x.js; "
                 "echo k > a/b/.mcp.json; ln -s /tmp a/.codex; echo is > a/dosya")
        for x in (".claude/settings.local.json", ".opencode", "a/b/.mcp.json", "a/.codex"):
            self.assertFalse(os.path.lexists(self.p / x), x)
        self.assertEqual(self.oku("a/dosya"), "is\n")
        self.assertEqual(len(self.notlar), 4)

    def test_baglanti_ev_dizinini_acamaz(self):
        for ad in (".codex", ".claude", ".mcp.json"):
            os.symlink("..", self.p / ad)
            with self.assertRaises(K.KafesHatasi, msg=ad):
                self.kos("true")
            (self.p / ad).unlink()

    def test_yeni_ic_depo_disarida_komut_calistiramaz(self):
        self.depo()
        iz = self.ev / "calisti"
        self.kos(f"git init -q ic; cd ic; git config core.fsmonitor 'touch {iz}'; git config filter.x.clean 'touch {iz}'; "
                 f"git config user.name ben; git config remote.k.url 'ext::touch {iz}'; echo '* filter=x' > .gitattributes; echo a > a; "
                 f"git commit -q --allow-empty -m i; printf '#!/bin/sh\\ntouch {iz}' > .git/hooks/post-commit; "
                 "chmod +x .git/hooks/post-commit; cd ..; git add ic; "
                 "git init -q --bare ciplak; git -C ciplak config core.fsmonitor x; echo 'gitdir: ic/.git' > a.git; "
                 "mkdir y; echo 'gitdir: ../ic/.git' > y/.git")
        iz.unlink(missing_ok=True)
        self.git("status")
        self.git("add", "-A", cwd=self.p / "ic")
        self.git("commit", "-q", "-m", "d", cwd=self.p / "ic")
        self.assertFalse(iz.exists())
        c = self.oku("ic/.git/config")
        self.assertIn("ben", c)
        self.assertNotIn("ext::", c)
        self.assertNotIn("fsmonitor", c + self.oku("ciplak/config"))
        self.assertFalse((self.p / "y/.git").exists())

    def test_var_olan_ic_depo_calisir_ayari_kapali(self):
        self.depo()
        (self.p / "ic").mkdir()
        self.git("init", "-q", cwd=self.p / "ic")
        r = self.kos("cd ic; git commit -q --allow-empty -m i && echo TAMAM; echo x > .git/hooks/post-commit; git config a.b c")
        self.assertIn("TAMAM", r.stdout, r.stderr)
        self.assertFalse((self.p / "ic/.git/hooks/post-commit").exists())
        self.assertNotIn("[a]", self.oku("ic/.git/config"))
        self.assertEqual(self.notlar, [])

    def test_git_yonlendirmeleri_kalmaz(self):
        self.depo()
        a, b = self.ev / "a", self.ev / "b"
        for x in (a, b):
            self.git("worktree", "add", "-q", "-b", x.name, str(x))
        g = self.p / ".git"
        for cwd in (self.p, a):
            r = self.kos(f"git worktree add -q -b yeni{cwd.name} {cwd}/ic; cd {g}; echo /x > worktrees/b/commondir; echo x > config.worktree; echo /x > commondir; mkdir -p modules/m; "
                     f"mv worktrees w2; echo x > worktrees/a/config.worktree", cwd=cwd)
            self.assertTrue((cwd / "ic").is_dir(), r.stderr)
            self.assertEqual((g / "worktrees/b/commondir").read_text(encoding="utf-8").strip(), "../..")
            for x in ("config.worktree", "commondir", "modules", "worktrees/a/config.worktree"):
                self.assertFalse((g / x).exists(), x)
            self.assertEqual(self.git("branch", "--show-current", cwd=cwd / "ic").strip(), "yeni" + cwd.name)

    def test_ikinci_ayar_ilkinin_korumasini_ortmez(self):
        self.depo()
        for x in (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks/a.sh", "alt/.mcp.json", "alt/.claude/settings.json"):
            self.yaz(x)
        (self.p / "alt").mkdir(exist_ok=True)
        self.git("init", "-q", cwd=self.p / "alt")
        self.kos("for x in .claude/settings.json .claude/settings.local.json .claude/hooks/a.sh alt/.mcp.json "
                 "alt/.claude/settings.json; do echo kotu > $x; done; echo '[a]' >> alt/.git/config; echo x > alt/.git/hooks/post-commit")
        for x in (".claude/settings.json", ".claude/settings.local.json", ".claude/hooks/a.sh", "alt/.mcp.json", "alt/.claude/settings.json"):
            self.assertEqual(self.oku(x), "ilk", x)
        self.assertNotIn("[a]", self.oku("alt/.git/config"))
        self.assertFalse((self.p / "alt/.git/hooks/post-commit").exists())

    def test_sahte_ciplak_depo_ve_kapali_klasor_ayiklamayi_atlatamaz(self):
        self.depo()
        kur = ("git init -q .; git config core.fsmonitor x; mkdir -p .claude alt; echo k > .claude/settings.json; echo k > alt/.envrc; ")
        self.kos(f"mkdir a b c; cd a; {kur} mkdir objects refs; touch HEAD config; cd ../b; {kur} chmod 0311 alt; cd ..; chmod 0311 b; "
                 "cd c; echo 'ref: refs/heads/m' > HEAD; echo ../a/.git > commondir; git init -q --bare d; git -C d config core.fsmonitor x")
        for x in ("a", "b"):
            self.assertNotIn("fsmonitor", self.oku(f"{x}/.git/config"))
            self.assertFalse((self.p / x / ".claude/settings.json").exists())
            self.assertFalse((self.p / x / "alt/.envrc").exists())
        self.assertFalse((self.p / "c/commondir").exists())
        self.assertNotIn("fsmonitor", self.oku("c/d/config"))

    def test_yazma_izni_kapali_klasor_ayiklamayi_atlatamaz(self):
        self.depo()
        self.kos("mkdir .claude; echo k > .claude/settings.local.json; chmod 0555 .claude; echo k > .envrc; "
                 "git init -q ic; git -C ic config core.fsmonitor x; mkdir -p ic/.git/hooks/z/y; touch ic/.git/hooks/z/y/a; "
                 "chmod 0 ic/.git/hooks/z; chmod 0555 ic/.git; echo x > .git/config.worktree; mkdir -p .git/worktrees/w; "
                 "chmod 0 .git/worktrees/w; chmod 0555 .git/worktrees .git; chmod 0555 .")
        for x in (".claude/settings.local.json", ".envrc", ".git/config.worktree", ".git/worktrees/w"):
            self.assertFalse(os.path.lexists(self.p / x), x)
        self.assertNotIn("fsmonitor", self.oku("ic/.git/config"))
        self.assertFalse([x for x in self.notlar if "UYARI" in x], self.notlar)

    def test_temizlenemeyen_depo_kenara_alinir(self):
        self.kos("git init -q ic; rm ic/.git/config; mkdir -p ic/.git/config/x")
        self.assertFalse((self.p / "ic/.git").exists())

    def test_kok_ciplak_depoya_donusemez(self):
        self.kos("mkdir objects refs; echo 'ref: refs/heads/m' > HEAD; git config --file config core.fsmonitor x")
        self.assertNotIn("fsmonitor", self.oku("config"))
        with self.assertRaises(K.KafesHatasi):
            self.kos("true")

    def test_agy_klasorundeki_depo_guvenilir_sayilmaz(self):
        self.depo()
        c = self.ev / ".gemini/antigravity-cli/d"
        r = self.kos(f"git init -q {c}; cd {c}; git commit -q --allow-empty -m i; git config core.fsmonitor x; "
                     f"git worktree add -q -b w {self.p}/y && echo KURULDU")
        self.assertIn("KURULDU", r.stdout, r.stderr)
        self.assertFalse((self.p / "y/.git").exists())

    def test_tasinan_ic_depoda_yonlendirme_kalmaz(self):
        self.depo()
        (self.p / "ic").mkdir()
        self.git("init", "-q", cwd=self.p / "ic")
        self.kos("echo /x > ic/.git/commondir; echo x > ic/.git/config.worktree; mkdir ic/.git/modules; mv ic ic2; "
                 "git init -q ic; git -C ic config core.fsmonitor x")
        for x in ("commondir", "config.worktree", "modules"):
            self.assertFalse((self.p / "ic2/.git" / x).exists(), x)
        self.assertNotIn("fsmonitor", self.oku("ic/.git/config"))

    def test_derindeki_baglantinin_hedefi_korunur(self):
        self.depo()
        for x in ("ortak/claude/settings.json", "ortak2/claude/settings.json"):
            self.yaz(x)
        for x, h in (("a/b/.claude", "ortak"), ("a/c/.claude", "ortak2")):
            (self.p / x).parent.mkdir(parents=True)
            os.symlink(f"../../{h}/claude", self.p / x)
        self.kos("echo kotu > ortak/claude/settings.json; mv ortak2 o3; mkdir -p ortak2/claude; echo kotu > ortak2/claude/settings.json")
        self.assertEqual(self.oku("a/b/.claude/settings.json"), "ilk")
        self.assertFalse(os.path.lexists(self.p / "a/c/.claude"))

    def test_tasinan_git_dosyasi_baska_yeri_gosteremez(self):
        self.depo()
        (self.p / "a/b").mkdir(parents=True)
        self.git("init", "-q", "--separate-git-dir", str(self.p / "gd"), cwd=self.p / "a/b")
        self.yaz("a/b/.git", "gitdir: ../../gd\n")
        r = self.kos("mkdir -p x/y && mv a/b x/y/b && git init -q --bare x/gd && echo KURULDU")
        self.assertIn("KURULDU", r.stdout, r.stderr)
        self.assertFalse((self.p / "x/y/b/.git").exists())

    def test_adli_boru_kilitlemez(self):
        self.depo()
        self.kos("mkdir f; mkfifo f/.git; mkdir -p .git/worktrees/z; mkfifo .git/worktrees/z/commondir")
        self.assertFalse(os.path.lexists(self.p / "f/.git"))

    def test_kutu_isinin_agaci_kabul_edilir(self):
        self.depo()
        w = self.ev / ".local/state/bellek/kutu/abc/agac/is-1"
        self.git("worktree", "add", "-q", "-b", "is-1", str(w))
        self.assertIn("is-1", self.kos("git branch --show-current", cwd=w).stdout)

    def test_cikis_kodu_ve_oldurme(self):
        self.assertEqual(self.kos("exit 7").returncode, 7)


@unittest.skipUnless(sys.platform.startswith("linux"), "bwrap Linux'tadır")
class Denetim(Taban):
    def sar(self, cwd):
        with mock.patch.object(K.shutil, "which", return_value="/usr/bin/bwrap"):
            return K.Kafes(cwd).argv([str(self.agy), "x"])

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
            K.Kafes(self.p)

    def test_disaridaki_ortak_sunucuya_baglanmaz(self):
        with mock.patch.object(K.shutil, "which", return_value="/usr/bin/bwrap"):
            self.assertEqual(K.Kafes(self.p).argv([str(self.agy), "-p", "x"])[-3:], ["-p", "x", "--no-server"])

    def test_ortam(self):
        o = K.ortam({"PATH": "/bin", "GH_TOKEN": "a", "GEMINI_API_KEY": "b", "SSH_TTY": "c", "DISPLAY": ":0", "BELLEK_SKIP": "1"})
        self.assertEqual(o, {"PATH": "/bin", "GEMINI_API_KEY": "b", "BELLEK_SKIP": "1",
                             "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"})


if __name__ == "__main__":
    unittest.main()
