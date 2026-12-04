"""S-74 denetim B: vcs/senkron/github/githubkur/guncelleme/backup düzeltmelerinin regresyon testleri."""

import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import backup, github, guncelleme, senkron, vault, vcs

from .helpers import NOW

ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}
IDENT = ("-c", "user.name=t", "-c", "user.email=t@l")


def git(root, *args, env=None):
    return subprocess.run(["git", *IDENT, "-C", str(root), *args], capture_output=True, text=True, env=env)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-s74b-"))
        p = mock.patch.dict(os.environ, ISOLATED)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(shutil.rmtree, self.tmp, True)


class GitEnv(Base):
    def test_b1_git_dir_sizmaz(self):
        a, b = self.tmp / "a", self.tmp / "b"
        for d in (a, b):
            d.mkdir()
            subprocess.run(["git", "init", "-q", str(d)], check=True)
        (a / "x.txt").write_text("a", encoding="utf-8", newline="")
        with mock.patch.dict(os.environ, {"GIT_DIR": str(b / ".git"), "GIT_INDEX_FILE": str(b / "idx")}):
            self.assertNotIn("GIT_DIR", vcs._env())
            self.assertEqual(vcs.pending(a), ["x.txt"])
            vcs.commit(a, NOW, "t")
        clean = {k: v for k, v in os.environ.items() if k != "GIT_DIR"}
        self.assertEqual(git(b, "log", "--oneline", env=clean).returncode != 0 or git(b, "log", "--oneline", env=clean).stdout.strip(), True)
        self.assertNotIn("x.txt", git(b, "ls-files", env=clean).stdout)

    def test_b1_kullanici_ayari_korunur(self):
        with mock.patch.dict(os.environ, {"GIT_SSH_COMMAND": "ssh -i k", "GIT_ASKPASS": "x"}):
            e = vcs._env()
            self.assertEqual(e["GIT_SSH_COMMAND"], "ssh -i k")
            self.assertEqual(e["GIT_ASKPASS"], "x")

    def test_b9_ssh_batchmode(self):
        vcs._SSH_BATCH.clear()
        env = {k: v for k, v in os.environ.items() if k not in ("GIT_SSH", "GIT_SSH_COMMAND")}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertIn("BatchMode=yes", vcs._net_env()["GIT_SSH_COMMAND"])
        with mock.patch.dict(os.environ, {"GIT_SSH_COMMAND": "ssh -i k"}):
            self.assertEqual(vcs._net_env()["GIT_SSH_COMMAND"], "ssh -i k")
        vcs._SSH_BATCH.clear()

    def test_b9_core_sshcommand_vault_deposundan_okunur(self):  # S-74 inceleme 5
        vcs._SSH_BATCH.clear()
        r = self.tmp / "r"
        r.mkdir()
        subprocess.run(["git", "init", "-q", str(r)], check=True)
        subprocess.run(["git", "-C", str(r), "config", "core.sshCommand", "ssh -i /tmp/k"], check=True)
        o = self.tmp / "other"
        o.mkdir()
        subprocess.run(["git", "init", "-q", str(o)], check=True)
        env = {k: v for k, v in os.environ.items() if k not in ("GIT_SSH", "GIT_SSH_COMMAND")}
        with mock.patch.dict(os.environ, env, clear=True):
            self.assertNotIn("GIT_SSH_COMMAND", vcs._net_env(r))
            self.assertIn("BatchMode=yes", vcs._net_env(o)["GIT_SSH_COMMAND"])  # kök başına önbellek
        vcs._SSH_BATCH.clear()


class Vcs(Base):
    def setUp(self):
        super().setUp()
        self.v = vault.init_vault(self.tmp / "v")
        vcs.init(self.v, NOW)

    def test_b2_satir_sonsuz_log_supheli(self):
        log = self.v / "log" / "2026-11-12.jsonl"
        log.write_text("", encoding="utf-8", newline="")
        vcs.commit(self.v, NOW, "x")
        with open(log, "ab") as f:
            f.write(b'{"forged": 1}')
        self.assertEqual(vcs.guarded(self.v), [])  # salt tarama tolere eder
        g = dict(vcs.working_suspects(self.v)["guarded"])
        self.assertIn("log/2026-11-12.jsonl", g)
        self.assertIn("newline", g["log/2026-11-12.jsonl"])

    def test_b15_pending_unicode(self):
        (self.v / "şifre notu.txt").write_text("x", encoding="utf-8", newline="")
        self.assertIn("şifre notu.txt", vcs.pending(self.v))


class Senkron(Base):
    def test_b19_kimlik_reddi_ve_maske(self):
        v = vault.init_vault(self.tmp / "v")
        vcs.init(v, NOW)
        for bad in ("https://tok@github.com/o/r.git", "https://u:p@github.com/o/r.git", "ssh://u:p@h/o/r.git"):
            with self.assertRaises(senkron.SyncError):
                senkron.set_remote(v, bad)
        self.assertEqual(senkron.set_remote(v, "ssh://git@github.com/o/r.git")["remote"], "origin")
        self.assertEqual(senkron.mask_url("https://u:p@h/x"), "https://***@h/x")
        self.assertEqual(senkron.mask_url("ssh://git@h/x"), "ssh://git@h/x")

    def test_b13_saat_dilimsiz_damga(self):
        self.assertEqual(senkron._age("2026-11-17T10:00:00Z", "2026-11-16T10:00:00"), 86400.0)

    def test_b3_gitfile_merge_tamamlanir(self):
        a = vault.init_vault(self.tmp / "a")
        vcs.init(a, NOW)
        bare = self.tmp / "r.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        senkron.set_remote(a, str(bare))
        br = git(a, "symbolic-ref", "--short", "HEAD").stdout.strip()
        self.assertTrue(senkron.run(a, NOW, push=True)["ok"])
        subprocess.run(["git", "-C", str(bare), "symbolic-ref", "HEAD", f"refs/heads/{br}"], check=True)
        b = self.tmp / "b"
        subprocess.run(["git", "clone", "-q", str(bare), str(b)], check=True)
        (b / "extra.txt").write_text("hi", encoding="utf-8", newline="")
        git(b, "add", "-A")
        git(b, "commit", "-qm", "b")
        git(b, "push", "-q", "origin", "HEAD")
        subprocess.run(["git", "init", "-q", "--separate-git-dir", str(self.tmp / "gd"), str(a)], check=True)
        self.assertTrue((a / ".git").is_file())
        res = senkron.run(a, NOW, push=False)
        self.assertTrue(res["merge"], res)
        self.assertNotEqual(git(a, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode, 0)
        self.assertEqual(git(a, "status", "--short").stdout.strip(), "")

    def test_b8_inceleme_kesilse_de_taban_kaydedilir(self):
        a = vault.init_vault(self.tmp / "a")
        vcs.init(a, NOW)
        bare = self.tmp / "r.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        senkron.set_remote(a, str(bare))
        br = git(a, "symbolic-ref", "--short", "HEAD").stdout.strip()
        senkron.run(a, NOW, push=True)
        subprocess.run(["git", "-C", str(bare), "symbolic-ref", "HEAD", f"refs/heads/{br}"], check=True)
        b = self.tmp / "b"
        subprocess.run(["git", "clone", "-q", str(bare), str(b)], check=True)
        (b / "extra.txt").write_text("hi", encoding="utf-8", newline="")
        git(b, "add", "-A")
        git(b, "commit", "-qm", "b")
        git(b, "push", "-q", "origin", "HEAD")
        with mock.patch.object(vcs, "inspect_range", side_effect=vcs.Deferred("bütçe")):
            with self.assertRaises(vcs.Deferred):
                senkron.run(a, NOW, push=False)
        head = git(a, "rev-parse", "HEAD").stdout.strip()
        self.assertEqual(vcs.trusted_base(a), head)


class Github(Base):
    def test_b10_scrub_sinirda(self):
        with mock.patch.dict(os.environ, {"GH_TOKEN": "ghp_" + "A" * 36}):
            out = github._scrub("x" * 390 + os.environ["GH_TOKEN"])
            self.assertNotIn("ghp_", out)

    def test_scrub_iki_belirtec(self):
        # İki değişken farklı değer taşıyınca ikisi de silinmeli (yalnız token()'ın seçtiği değil).
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_" + "B" * 36, "GH_TOKEN": "ghp_" + "C" * 36}):
            out = github._scrub(f"hata {os.environ['GITHUB_TOKEN']} ve {os.environ['GH_TOKEN']}")
            self.assertNotIn("ghp_", out)
            self.assertEqual(out.count("***"), 2)

    def test_b5_slug_bicimleri(self):
        for u in ("ssh://git@github.com:22/o/r.git", "ssh://git@ssh.github.com:443/o/r.git",
                  "https://github.com:443/o/r.git", "git@ssh.github.com:o/r.git", "git://github.com/o/r.git",
                  "https://github.com/o/r.git", "git@github.com:o/r"):
            self.assertEqual(github.remote_slug(u), "o/r", u)
        self.assertIsNone(github.remote_slug("https://gitlab.com/o/r.git"))
        self.assertIsNone(github.remote_slug("/tmp/x.git"))

    def test_b18_slug_nokta(self):
        for s in ("../..", "./x", "o/.."):
            with self.assertRaises(github.GithubError):
                github.split_slug(s)

    def test_b4_gh_kimliksiz_token_rest_yoluna_duser(self):
        from .helpers import fake_cli
        d = self.tmp / "bin"
        d.mkdir()
        fake_cli(
            d, "gh",
            'case "$1" in auth) exit 1;; api) echo "HTTP 404 Not Found" >&2; exit 1;; esac\nexit 1\n',
            'import sys\n'
            'if sys.argv[1:2] == ["api"]:\n'
            '    sys.stderr.write("HTTP 404 Not Found\\n")\n'
            'sys.exit(1)\n',
        )
        calls = []
        with mock.patch.dict(os.environ, {"PATH": f"{d}{os.pathsep}{os.environ['PATH']}", "GH_TOKEN": "ghp_x"}):
            with mock.patch.object(github, "_rest", side_effect=lambda m, p, b=None: calls.append(p) or
                                   {"private": True, "size": 1}):
                st = github.repo_state("o", "r")
        self.assertEqual(st["durum"], "var")
        self.assertEqual(calls, ["/repos/o/r"])

    def test_b18_clone_hedef_dosya(self):
        f = self.tmp / "dosya"
        f.write_text("x", encoding="utf-8", newline="")
        with self.assertRaises(github.GithubError):
            github.clone("o/r", f)


class Guncelleme(Base):
    def test_b11_depo_newline(self):
        self.assertFalse(guncelleme.depo_gecerli("https://example.com/a/b\n"))
        self.assertTrue(guncelleme.depo_gecerli("https://example.com/a/b"))

    def test_b12_xdg_bos_ya_da_goreli(self):
        for val in ("", "goreli/yol"):
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": val, "XDG_CACHE_HOME": val}):
                self.assertTrue(guncelleme._ayar_yolu().is_absolute())
                self.assertTrue(guncelleme._durum_yolu().is_absolute())


class Backup(Base):
    def test_b6_b7_sembolik_bag_ve_kendini_icerme(self):
        v = vault.init_vault(self.tmp / "v")
        out = self.tmp / "dis.txt"
        out.write_text("dışarıda", encoding="utf-8", newline="")
        (v / "notes" / "link.md").symlink_to(out)
        dest = v / "yedek.tgz"
        backup.create(v, dest, NOW)
        r = backup.create(v, dest, NOW)
        with tarfile.open(dest) as tar:
            names = tar.getnames()
        self.assertNotIn("notes/link.md", names)
        self.assertNotIn("yedek.tgz", names)
        self.assertFalse(Path(str(dest) + ".tmp").exists())
        res = backup.canary(dest, self.tmp / "restore", NOW)
        self.assertNotEqual(res["exit_code"], 10, res.get("error"))
        self.assertEqual(r["files"], len([n for n in names if n != "MANIFEST.json"]))


if __name__ == "__main__":
    unittest.main()
