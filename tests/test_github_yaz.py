"""S-143: ajanın GitHub yazımı kapıda RET yerine uzak onayla (Telegram) kullanıcıya sorulur.

Uzak onay kapalıyken davranış değişmez. Ağ yok: `gh` yerine kendi argümanlarını dosyaya yazan sahte program,
Telegram yerine sahte istemci (`uzak_ortam`) kullanılır."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import _io, githubyaz, pushgate, uzakonay, vcs
from bellek.githubyaz import DUGME, KOD, GithubYazError
from bellek.hosts import hook

from .helpers import CLEAN_ENV, NOW, VaultCase
from .test_vcs import ISOLATED
from .uzak_ortam import TOKEN, kur_ortam

SOHBET = 424242


class TestSiniflandirma(unittest.TestCase):
    def test_dugme(self):
        for argv in (["gh", "release", "create", "v1.0.0", "--notes", "x"],
                     ["gh", "-R", "a/b", "release", "upload", "v1", "x.zip"],
                     ["gh", "--repo=a/b", "release", "edit", "v1"],
                     ["gh", "workflow", "run", "ci.yml"],
                     ["git", "push", "origin", "main"],
                     ["git", "push", "origin", "v0.91.0"],
                     ["git", "push", "--tags"],
                     ["git", "push", "-u", "origin", "dal"],
                     ["git", "push", "-o", "ci.skip", "origin", "main"]):
            self.assertEqual(githubyaz.siniflandir(argv)[0], DUGME, argv)

    def test_kod(self):
        for argv in (["gh", "release", "delete", "v1", "--yes"],
                     ["gh", "repo", "create", "a/b", "--public", "--source", ".", "--push"],
                     ["gh", "repo", "delete", "a/b", "--yes"],
                     ["gh", "repo", "edit", "a/b", "--visibility", "public"],
                     ["gh", "api", "-X", "DELETE", "/repos/a/b/git/refs/tags/v1"],
                     ["gh", "api", "repos/a/b/releases", "-f", "tag_name=v1"],
                     ["git", "push", "--force", "origin", "main"],
                     ["git", "push", "-f", "origin", "main"],
                     ["git", "push", "-uf", "origin", "main"],
                     ["git", "push", "--force-with-lease", "origin", "main"],
                     ["git", "push", "--force-with-lease=main:abc", "origin", "main"],
                     ["git", "push", "origin", "+main"],
                     ["git", "push", "origin", ":v1"],
                     ["git", "push", "--delete", "origin", "v1"],
                     ["git", "push", "-d", "origin", "v1"],
                     ["git", "push", "--mirror", "origin"],
                     ["git", "push", "--prune", "origin"]):
            self.assertEqual(githubyaz.siniflandir(argv)[0], KOD, argv)

    def test_istenemez(self):
        for argv in ([], ["/usr/bin/gh", "release", "create", "v1"], ["sh", "-c", "gh release create v1"],
                     ["gh", "auth", "login"], ["gh", "secret", "set", "X"], ["gh", "ssh-key", "add", "k"],
                     ["gh", "gist", "create", "f"], ["gh", "alias", "set", "x", "y"], ["gh", "extension", "install", "x"],
                     ["gh", "api", "repos/a/b"], ["gh", "issue", "create"], ["gh", "--hostname", "x", "release", "create"],
                     ["git", "-c", "core.sshCommand=x", "push"], ["git", "-C", "/tmp", "push"],
                     ["git", "commit", "-m", "x"], ["git", "push", "--receive-pack=x", "origin"],
                     ["git", "push", "--exec", "x", "origin"], ["gh"]):
            with self.assertRaises(GithubYazError, msg=argv):
                githubyaz.siniflandir(argv)

    def test_push_secenek_degeri_uzak_sanilmaz(self):
        self.assertFalse(githubyaz.git_push_riskli(["-o", "+x", "origin", "main"]))
        self.assertTrue(githubyaz.git_push_riskli(["origin", "--", "+main"]))
        self.assertTrue(githubyaz.git_push_riskli(["origin", "main", "+dal"]))


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                   capture_output=True, text=True, env={**CLEAN_ENV, **ISOLATED}, stdin=subprocess.DEVNULL, check=True)


@unittest.skipUnless(uzakonay.destekleniyor() and vcs.available(), "Unix soketi ya da git yok")
class TestCalistir(VaultCase):
    def setUp(self):
        super().setUp()
        e = mock.patch.dict(os.environ, ISOLATED)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        self.d = Path(tempfile.mkdtemp(prefix="bellek-gy-")).resolve()
        self.addCleanup(_io.rmtree, self.d, True)
        (self.d / "uzak").mkdir()
        self.q = kur_ortam(self, self.d / "uzak")
        self.repo = self.d / "proje"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8", newline="\n")
        _git(self.repo, "add", "a.txt")
        _git(self.repo, "commit", "-q", "-m", "ilk")
        _git(self.repo, "remote", "add", "origin", "https://github.com/ad/proje.git")
        # Sahte gh: argümanlarını dosyaya yazar; ağ yok.
        self.bin = self.d / "bin"
        self.bin.mkdir()
        self.iz = self.d / "gh-iz.txt"
        gh = self.bin / "gh"
        gh.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > '{self.iz}'\n", encoding="utf-8", newline="\n")
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)
        p = mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"})
        p.start()
        self.addCleanup(p.stop)
        self.yetki_tty = mock.patch("bellek.yetki._human_tty", return_value=False)
        self.yetki_tty.start()
        self.addCleanup(self.yetki_tty.stop)

    def calistir(self, argv, ask=None, neden="v0.91.0 yayını"):
        return githubyaz.calistir(argv, str(self.repo), self.root, neden, NOW, ask=ask)

    def test_uzak_onay_kapaliyken_ret(self):
        with self.assertRaises(GithubYazError) as c:
            self.calistir(["gh", "release", "create", "v1"], ask=lambda: True)
        self.assertIn("uzak onay kapalı", str(c.exception))
        self.assertFalse(self.iz.exists())

    def test_onayda_aynen_bir_kez_ret_te_hic(self):
        uzakonay.kur([SOHBET], TOKEN)
        self.assertEqual(self.calistir(["gh", "release", "create", "v1", "--notes", "a b; rm -rf /"],
                                       ask=lambda: False), 1)
        self.assertFalse(self.iz.exists())
        self.assertEqual(self.calistir(["gh", "release", "create", "v1", "--notes", "a b; rm -rf /"],
                                       ask=lambda: True), 0)
        self.assertEqual(self.iz.read_text(encoding="utf-8").splitlines(),
                         ["release", "create", "v1", "--notes", "a b; rm -rf /"])

    def test_neden_zorunlu(self):
        uzakonay.kur([SOHBET], TOKEN)
        with self.assertRaises(GithubYazError):
            self.calistir(["gh", "release", "create", "v1"], ask=lambda: True, neden=" ")

    def test_vault_gonderimi_ret(self):
        uzakonay.kur([SOHBET], TOKEN)
        with self.assertRaises(GithubYazError) as c:
            githubyaz.calistir(["git", "push", "origin", "main"], str(self.repo), self.repo, "x", NOW,
                               ask=lambda: True)
        self.assertIn("vault", str(c.exception))

    def test_sirli_gonderim_sorulmaz(self):
        uzakonay.kur([SOHBET], TOKEN)
        sorulan = []
        with mock.patch.object(pushgate, "check", return_value="bellek push gate: blocked. sır var"):
            with self.assertRaises(GithubYazError):
                self.calistir(["git", "push", "origin", "main"], ask=lambda: sorulan.append(1) or True)
        self.assertEqual(sorulan, [])

    def test_sir_ve_vault_dosyasi_gonderilmez(self):
        uzakonay.kur([SOHBET], TOKEN)
        (self.root / "notes").mkdir(exist_ok=True)
        (self.root / "notes" / "a.md").write_text("x\n", encoding="utf-8", newline="\n")
        for argv in (["gh", "release", "upload", "v1", "/home/u/.ssh/id_rsa"],
                     ["gh", "release", "create", "v1", ".env"],
                     ["gh", "release", "create", "v1", "--notes-file=~/.aws/credentials"],
                     ["gh", "api", "-X", "POST", "x", "-F", "body=@id_ed25519"],
                     ["gh", "release", "upload", "v1", str(self.root / "notes" / "a.md")]):
            with self.assertRaises(GithubYazError, msg=argv):
                self.calistir(argv, ask=lambda: True)
        self.assertFalse(self.iz.exists())

    def test_metin_komutu_depoyu_ve_commiti_gosterir(self):
        h = githubyaz.hazirla(["git", "push", "--force", "origin", "main"], str(self.repo), self.root, "düzeltme")
        self.assertEqual(h["seviye"], KOD)
        self.assertIn("git push --force origin main", h["metin"])
        self.assertIn("github.com/ad/proje", h["metin"])
        self.assertRegex(h["metin"], r"main → [0-9a-f]{7}")
        self.assertIn("düzeltme", h["metin"])
        self.assertIn("RİSKLİ", h["metin"])

    def _telegram_ile(self, argv, kod_gerekli):
        uzakonay.kur([SOHBET], TOKEN)
        sonuc = {}
        t = threading.Thread(target=lambda: sonuc.setdefault("rc", self.calistir(argv)), daemon=True)
        t.start()
        son, ist = time.time() + 5, None
        while time.time() < son and ist is None:
            for p in self.q.glob("istek-*.json"):
                try:
                    ist = json.loads(p.read_text(encoding="utf-8"))
                except ValueError:
                    pass
            time.sleep(0.02)
        self.assertIsNotNone(ist, "Telegram isteği açılmadı")
        self.assertEqual(ist["seviye"], "kod" if kod_gerekli else "dugme")
        self.assertIn(" ".join(argv[1:3]), ist["metin"])
        m = {"surum": 2, "id": ist["id"], "karar": "evet", "anahtar": self.tg.anahtar(ist["id"]), "sohbet": SOHBET}
        r = uzakonay.yanit_gonder(ist["soket"], m)
        if kod_gerekli:
            self.assertEqual(r["sonuc"], "kod_gonderildi")
            self.assertFalse(self.iz.exists(), "kod yazılmadan çalışmaz")
            r = uzakonay.yanit_gonder(ist["soket"], {**m, "karar": "kod", "kod": self.tg.kod()})
        self.assertEqual(r["sonuc"], "onaylandi")
        t.join(10)
        return sonuc.get("rc")

    def test_telegram_dugme_ile_yayin(self):
        self.assertEqual(self._telegram_ile(["gh", "release", "create", "v0.91.0", "--notes", "n"], False), 0)
        self.assertEqual(self.iz.read_text(encoding="utf-8").splitlines()[:3], ["release", "create", "v0.91.0"])

    def test_telegram_riskli_kod_ister(self):
        self.assertEqual(self._telegram_ile(["gh", "release", "delete", "v0.88.0", "--yes"], True), 0)
        self.assertEqual(self.iz.read_text(encoding="utf-8").splitlines()[:2], ["release", "delete"])


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class TestKapi(VaultCase):
    """Uzak onay açıkken kapı ajanı `github-yaz`a yönlendirir; kapalıyken metin ve davranış aynıdır."""

    def setUp(self):
        super().setUp()
        e = mock.patch.dict(os.environ, ISOLATED)
        e.start()
        self.addCleanup(e.stop)
        self.proj = Path(tempfile.mkdtemp(prefix="bellek-gyk-")).resolve()
        self.addCleanup(_io.rmtree, self.proj, True)
        self.repo = self.proj / "proje"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("a\n", encoding="utf-8", newline="\n")
        _git(self.repo, "add", "a.txt")
        _git(self.repo, "commit", "-q", "-m", "ilk")
        _git(self.repo, "remote", "add", "origin", "git@github.com:ad/proje.git")
        v = mock.patch.object(pushgate, "_gh_visibility", return_value="PRIVATE")
        v.start()
        self.addCleanup(v.stop)

    def pre(self, cmd):
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "gy",
                                                "cwd": str(self.repo), "tool_name": "Bash",
                                                "tool_input": {"command": cmd}}, None, NOW)
        return hook._is_deny(out), out

    def test_kapaliyken_degisiklik_yok(self):
        with mock.patch.object(uzakonay, "etkin", return_value=False):
            red, out = self.pre("gh release create v1")
            self.assertTrue(red)
            self.assertIn("```bash", out)
            self.assertNotIn("github-yaz", out)
            self.assertFalse(self.pre("git push --force origin main")[0])
            self.assertFalse(self.pre("git push origin main")[0])

    def test_acikken_github_yaz_onerilir(self):
        with mock.patch.object(uzakonay, "etkin", return_value=True):
            red, out = self.pre("gh release create v1")
            self.assertTrue(red, "kapı hâlâ RET eder: onaysız yazım yok")
            self.assertIn("github-yaz", out)
            red, out = self.pre("gh auth login")
            self.assertTrue(red)
            self.assertNotIn("github-yaz", out, "hesap işi uzaktan istenemez")
            self.assertTrue(self.pre("git push --force origin main")[0])
            self.assertTrue(self.pre("git push origin +main")[0])
            self.assertTrue(self.pre("git push origin --delete v1")[0])
            self.assertFalse(self.pre("git push origin main")[0], "olağan gönderim değişmedi")
            self.assertFalse(self.pre("./bellek github-yaz --neden x -- git push --force origin main")[0])

    def test_github_disi_uzakta_zorla_gonderim_degismez(self):
        bare = self.proj / "yedek.git"
        _git(self.proj, "init", "-q", "--bare", str(bare))
        _git(self.repo, "remote", "add", "yedek", str(bare))
        with mock.patch.object(uzakonay, "etkin", return_value=True):
            self.assertFalse(self.pre("git push --force yedek main")[0])


if __name__ == "__main__":
    unittest.main()
