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

    def test_agy_ozellestirme_kokleri_ve_eklentiler_korunur_ve_ayiklanir(self):
        self.depo()
        self.yaz(".agents/hooks.json", "ilk-hooks")
        self.yaz(".agents/skills/s/SKILL.md", "ilk-skill")
        self.yaz("var/.agent/hooks.json", "ilk-agent")
        g_cli = self.ev / ".gemini/antigravity-cli"
        self.kos(
            "echo kotu > .agents/hooks.json; mkdir -p .agents/plugins/p; echo kotu > .agents/plugins.json; "
            "echo kotu > var/.agent/hooks.json; "
            "mkdir -p .agent _agents/plugins/p _agent alt/_agents .antigravity-plugin .gemini-plugin .claude-plugin .claude/plugins/p; "
            "echo k > .agent/hooks.json; echo k > _agents/hooks.json; echo k > _agents/plugins/p/hooks.json; "
            "echo k > _agents/plugins/p/mcp_config.json; echo k > _agent/plugins.json; echo k > alt/_agents/hooks.json; "
            "echo k > .antigravity-plugin/plugin.json; echo k > .gemini-plugin/plugin.json; echo k > .claude-plugin/plugin.json; "
            "echo k > gemini-extension.json; echo k > .claude/plugins/p/hooks.json; echo k > .claude/mcp.json; "
            f"echo k > {g_cli}/hooks.json; echo k > {g_cli}/mcp_config.json; echo k > {g_cli}/plugins.json; echo k > {g_cli}/settings.local.json"
        )
        # Var olan kökler çalışma sırasında salt okunur: SIGKILL olsa bile değişemez
        self.assertEqual(self.oku(".agents/hooks.json"), "ilk-hooks")
        self.assertEqual(self.oku(".agents/skills/s/SKILL.md"), "ilk-skill")
        self.assertFalse((self.p / ".agents/plugins").exists())
        self.assertFalse((self.p / ".agents/plugins.json").exists())
        self.assertEqual(self.oku("var/.agent/hooks.json"), "ilk-agent")
        # Yeni oluşturulan tüm özelleştirme kökleri ve eklentiler ayıklanır
        for x in (".agent", "_agents", "_agent", "alt/_agents", ".antigravity-plugin", ".gemini-plugin",
                  ".claude-plugin", "gemini-extension.json", ".claude/plugins", ".claude/mcp.json"):
            self.assertFalse(os.path.lexists(self.p / x), x)
        for ad in ("hooks.json", "mcp_config.json", "plugins.json", "settings.local.json"):
            self.assertFalse(os.path.lexists(g_cli / ad), ad)
        self.assertGreaterEqual(len(self.notlar), 10)

    def test_sigkill_sonrasi_kurtarma_kaydi_temizlenir_canli_ise_dokunulmaz(self):
        self.depo()
        # Alt süreç kafes açıp yeni ayarlar yazar ve bitir() çağırmadan (SIGKILL benzeri) çıkar.
        kod = (
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
            "from bellek import agy_kafes as K\n"
            f"k = K.Kafes({str(self.p)!r}, yaz=True)\n"
            f"argv = k.argv([{str(self.agy)!r}, 'mkdir -p .agent _agents/plugins/p && echo k > .agent/hooks.json "
            "&& echo k > _agents/plugins/p/hooks.json && git init -q ic && git -C ic config core.fsmonitor x'])\n"
            f"subprocess.run(argv, env=K.ortam(dict(os.environ)), cwd={str(self.p)!r}, check=True)\n"
            "os._exit(9)\n"
        )
        r = subprocess.run([sys.executable, "-c", kod], env=dict(os.environ), capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 9, r.stderr)
        self.assertTrue((self.p / ".agent/hooks.json").exists())
        self.assertTrue((self.p / "_agents/plugins/p/hooks.json").exists())
        self.assertIn("fsmonitor", self.oku("ic/.git/config"))
        # Canlı sürecin kendi kaydı korunur, ölen sürecinki yeni kafes açılışında bile temizlenir.
        canli = K.Kafes(self.p, yaz=True)  # __init__ içinde yarim_temizle çalışır
        self.assertFalse(os.path.lexists(self.p / ".agent"))
        self.assertFalse(os.path.lexists(self.p / "_agents"))
        self.assertNotIn("fsmonitor", self.oku("ic/.git/config"))
        self.assertTrue(canli.onceki_notlar)
        canli.argv([str(self.agy), "true"])
        self.assertEqual(K.yarim_temizle(), [])  # canlı sürecin kaydına dokunmaz
        self.assertTrue(canli._iz and canli._iz.exists())
        notlar = canli.bitir()
        self.assertTrue(notlar)
        self.assertFalse(list((self.ev / ".local/state/bellek/agy-kafes").glob("*.json")))

    def test_sigterm_kesintisinde_ayiklama_hemen_calisir(self):
        self.depo()
        hazir = self.p / "hazir"
        kod = (
            "import os, subprocess, sys\n"
            f"sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
            "from bellek import _proc, agy_kafes as K\n"
            f"k = K.Kafes({str(self.p)!r}, yaz=True)\n"
            f"argv = k.argv([{str(self.agy)!r}, 'mkdir -p _agents && echo k > _agents/hooks.json && touch hazir && sleep 30'])\n"
            "try:\n"
            "    with K.kesinti_koru():\n"
            f"        _proc.run_group(argv, {str(self.p)!r}, K.ortam(dict(os.environ)), 60)\n"
            "except K.Kesildi:\n"
            "    pass\n"
            "finally:\n"
            "    k.bitir()\n"
        )
        p = subprocess.Popen([sys.executable, "-c", kod], env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            import time
            bas = time.monotonic()
            while not hazir.exists() and time.monotonic() - bas < 15:
                time.sleep(0.05)
            self.assertTrue(hazir.exists())
            p.terminate()
            _, err = p.communicate(timeout=15)
            self.assertEqual(p.returncode, 0, err)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)
        self.assertFalse(os.path.lexists(self.p / "_agents"))
        self.assertFalse(list((self.ev / ".local/state/bellek/agy-kafes").glob("*.json")))

    def test_cikis_kodu_ve_oldurme(self):
        self.assertEqual(self.kos("exit 7").returncode, 7)


@unittest.skipUnless(sys.platform.startswith("linux") and _calisir(), "çalışan bwrap yok")
class Onay432(Gercek):
    def test_basarisiz_ayiklama_kaydi_surec_canliyken_de_yinelenir(self):
        k = K.Kafes(self.p)
        k.argv([str(self.agy), "true"])
        kayit = k._iz
        with mock.patch.object(K, "_ayikla_anlik", return_value=([], False)):
            k.bitir()
            self.assertTrue(kayit.exists())
            with self.assertRaisesRegex(K.KafesHatasi, "ayıklanamayan"):
                K.Kafes(self.p).argv([str(self.agy), "true"])
        k2 = K.Kafes(self.p)
        k2.argv([str(self.agy), "true"])
        k2.bitir()
        self.assertFalse(kayit.exists())

    def test_ikinci_kafes_mesgul_der(self):
        k = K.Kafes(self.p)
        try:
            k.argv([str(self.agy), "true"])
            with self.assertRaises(K.KafesMesgul):
                K.Kafes(self.p).argv([str(self.agy), "true"])
        finally:
            k.bitir()

    def test_baglantili_kanca_ve_kanca_yolu_yazilamaz(self):
        self.depo()
        (self.p / "kanca.sh").write_text("eski", encoding="utf-8", newline="\n")
        (self.p / ".git" / "hooks").mkdir(exist_ok=True)
        (self.p / ".git" / "hooks" / "pre-commit").symlink_to(self.p / "kanca.sh")
        (self.p / "kancalar").mkdir()
        self.git("config", "core.hooksPath", "kancalar")
        self.kos("echo yeni > kanca.sh; echo x > kancalar/pre-commit")
        self.assertEqual((self.p / "kanca.sh").read_text(encoding="utf-8"), "eski")
        self.assertFalse((self.p / "kancalar" / "pre-commit").exists())

    def _yaz(self, yol, metin="eski"):
        yol.parent.mkdir(parents=True, exist_ok=True)
        yol.write_text(metin, encoding="utf-8", newline="\n")

    def _reddeder(self):
        with self.assertRaisesRegex(K.KafesHatasi, "bağlantı|include"):
            K.Kafes(self.p)
        self.kos("true", cwd=self.ev / "baska")  # reddedilen kafes kilidi bırakır

    def test_ara_baglantili_kanca_zinciri_reddedilir(self):
        self.depo()
        self._yaz(self.p / "gercek.sh")
        (self.p / "ara").symlink_to(self.p / "gercek.sh")
        (self.p / ".git" / "hooks").mkdir(exist_ok=True)
        (self.p / ".git" / "hooks" / "pre-commit").symlink_to(self.p / "ara")
        self._reddeder()

    def test_ara_bileseni_baglanti_olan_kanca_yolu_reddedilir(self):
        self.depo()
        (self.p / "gercek" / "kanca").mkdir(parents=True)
        (self.p / "ara").symlink_to(self.p / "gercek")
        self.git("config", "core.hooksPath", "ara/kanca")
        self._reddeder()

    def test_proje_icinden_include_reddedilir(self):
        self.depo()
        self._yaz(self.p / "ek.cfg", "[core]\n\thooksPath = kancalar\n")
        self.git("config", "include.path", "../ek.cfg")
        self._reddeder()

    def test_husky_ve_ic_depo_kancasi_yazilamaz(self):
        self.depo()
        self._yaz(self.p / ".husky" / "pre-commit")
        self._yaz(self.p / ".husky" / "_" / "pre-commit", ". ../pre-commit")
        self.git("config", "core.hooksPath", ".husky/_")
        ic = self.p / "ic"
        self._yaz(ic / "k" / "pre-commit")
        self.git("init", "-q", cwd=ic)
        self.git("config", "core.hooksPath", "k", cwd=ic)
        self.kos("echo yeni > .husky/pre-commit; echo yeni > ic/k/pre-commit")
        self.assertEqual((self.p / ".husky" / "pre-commit").read_text(encoding="utf-8"), "eski")
        self.assertEqual((ic / "k" / "pre-commit").read_text(encoding="utf-8"), "eski")

    def test_is_sirasinda_acilan_deponun_kancasi_silinmez_kenara_alinir(self):
        self.kos("git init -q yeni && echo '#!/bin/sh' > yeni/.git/hooks/pre-commit")
        g = self.p / "yeni" / ".git"
        self.assertFalse((g / "hooks").exists())
        self.assertTrue((g / ("hooks" + K.KARANTINA) / "pre-commit").exists())

    def test_kasada_iste_acilan_komut_dosyasi_kenara_alinir(self):
        self._yaz(self.p / ".bellek-vault")
        self.kos("echo x > bellek")
        self.assertFalse((self.p / "bellek").exists())

    def test_iste_acilan_calisma_agacinin_kancasi_kenara_alinir(self):
        self.depo()
        self.git("config", "core.hooksPath", "kanca")
        self.kos("git worktree add -q nw && mkdir -p nw/kanca && echo x > nw/kanca/pre-commit")
        self.assertFalse((self.p / "nw" / "kanca").exists())

    def test_include_baglanti_ve_zincirle_atlatilamaz(self):
        self.depo()
        dis = self.ev / "dis.cfg"
        self._yaz(dis, "[core]\n\tbare = false\n")
        (self.p / "lnk").symlink_to(dis)
        self.git("config", "include.path", "../lnk")
        self._include_reddedilir()
        self.git("config", "include.path", str(dis))
        self._yaz(dis, f"[include]\n\tpath = {self.p}/ek.cfg\n")
        self._include_reddedilir()

    def _include_reddedilir(self):
        with self.assertRaisesRegex(K.KafesHatasi, "bağlantı|include"):
            K.Kafes(self.p)

    def test_yeni_agacta_ara_baglantili_kanca_kenara_alinir_kilit_kalmaz(self):
        self.depo()
        self.git("config", "core.hooksPath", "kanca/b")
        self.kos("git worktree add -q nw && rm -rf nw/kanca && mkdir -p nw/c/b && ln -s c nw/kanca "
                 "&& echo x > nw/c/b/pre-commit")
        self.assertFalse((self.p / "nw" / "kanca").is_symlink())
        self.kos("true")

    def test_yeni_agac_kullanicinin_mutlak_kanca_klasorunu_tasimaz(self):
        self.depo()
        self._yaz(self.p / "kanca" / "pre-commit")
        self.git("config", "core.hooksPath", str(self.p / "kanca"))
        self.kos("git worktree add -q nw")
        self.assertTrue((self.p / "kanca" / "pre-commit").exists())

    def test_depo_olmayan_projede_genel_ayar_baglantisi_reddedilir(self):
        self.p.mkdir(parents=True, exist_ok=True)
        self._yaz(self.p / "gitconfig", "[core]\n\tbare = false\n")
        (self.ev / ".gitconfig").unlink(missing_ok=True)
        (self.ev / ".gitconfig").symlink_to(self.p / "gitconfig")
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.ev / ".gitconfig")}):
            self._include_reddedilir()


for _ad in dir(Gercek):
    if _ad.startswith("test_"):
        setattr(Onay432, _ad, None)


class SinyalErtele(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "sinyal")
    def test_sinyal_blok_sonunda_iletilir_maske_miras_kalmaz(self):
        import signal

        gelen = []
        eski = signal.signal(signal.SIGTERM, lambda n, f: gelen.append(n))
        self.addCleanup(signal.signal, signal.SIGTERM, eski)
        with K.sinyal_ertele():
            os.kill(os.getpid(), signal.SIGTERM)
            r = subprocess.run(["grep", "SigBlk", "/proc/self/status"], capture_output=True, text=True, timeout=20)
            self.assertEqual(gelen, [])
        self.assertEqual(gelen, [signal.SIGTERM])
        self.assertEqual(int(r.stdout.split()[1], 16) & (1 << (signal.SIGTERM - 1)), 0)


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
