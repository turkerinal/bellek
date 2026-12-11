"""Proje deposu gönderim kapısı (`pushgate`): vault dışı depoda `git push` öncesi gizlilik taraması.

Uzak açık (GitHub PUBLIC) ya da görünürlüğü bilinmiyorsa gönderilecek commit'ler taranır; sır varsa RET.
Yerel yol uzağı ve GitHub PRIVATE taranmaz. Ağ yok: `gh` sorgusu taklit edilir."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import _io, audit, pushgate, shellgate, vcs
from bellek.hosts import hook

from .helpers import CLEAN_ENV, NOW, VaultCase
from .test_vcs import ISOLATED

GH = "ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
                          capture_output=True, text=True, env={**CLEAN_ENV, **ISOLATED}, stdin=subprocess.DEVNULL,
                          check=True)


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class PushGate(VaultCase):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        self.proj = Path(tempfile.mkdtemp(prefix="bellek-pg-")).resolve()
        self.addCleanup(_io.rmtree, self.proj, True)
        self.repo = self.proj / "proje"
        self.repo.mkdir()
        _git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "README.md").write_text("merhaba\n", encoding="utf-8", newline="\n")
        _git(self.repo, "add", "README.md")
        _git(self.repo, "commit", "-q", "-m", "ilk")

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def remote(self, url, name="origin"):
        _git(self.repo, "remote", "add", name, url)

    def add_secret(self):
        (self.repo / "ayar.txt").write_text(f"token = {GH}\n", encoding="utf-8", newline="\n")
        _git(self.repo, "add", "ayar.txt")
        _git(self.repo, "commit", "-q", "-m", "ayar")

    def pre(self, cmd, cwd=None):
        return hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "pg",
                                                 "cwd": str(cwd or self.repo), "tool_name": "Bash",
                                                 "tool_input": {"command": cmd}}, None, NOW)

    # ---- çözümleme
    def test_push_calls_resolves_repo(self):
        calls = shellgate.push_calls(f"cd {self.repo} && git push origin main", str(self.proj))
        self.assertEqual(calls, [(self.repo, ["origin", "main"])])
        self.assertEqual(shellgate.push_calls(f"git -C {self.repo} push", "/"), [(self.repo, [])])
        self.assertEqual(shellgate.push_calls(f"bash -c 'cd {self.repo}; git push -u origin x'", "/"),
                         [(self.repo, ["-u", "origin", "x"])])
        self.assertEqual(shellgate.push_calls("git status; git log", str(self.repo)), [])
        self.assertEqual(shellgate.push_calls('cd "$YOK" && git push', "/"), [(None, [])])
        bos = self.proj / "depo-degil"
        bos.mkdir()
        self.assertEqual(shellgate.push_calls("git push", str(bos)), [], "depo dışında git zaten başarısız")

    def test_visibility(self):
        self.assertEqual(pushgate.visibility("/srv/yedek.git"), "local")
        self.assertEqual(pushgate.visibility("file:///srv/yedek.git"), "local")
        self.assertEqual(pushgate.visibility("https://gitlab.example.invalid/a/b.git"), "unknown")
        self.assertEqual(pushgate.visibility(None), "unknown")
        self.assertEqual(pushgate.github_slug("git@github.com:ad/depo.git"), "ad/depo")
        self.assertEqual(pushgate.github_slug("https://github.com/ad/depo"), "ad/depo")
        with mock.patch.object(pushgate, "_gh_visibility", return_value="PRIVATE"):
            self.assertEqual(pushgate.visibility("https://github.com/ad/depo.git"), "private")
        with mock.patch.object(pushgate, "_gh_visibility", return_value="PUBLIC"):
            self.assertEqual(pushgate.visibility("https://github.com/ad/depo.git"), "public")
        # gh yok / ağ yok / zaman aşımı: kapalı hata → bilinmiyor (taranır)
        with mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired("gh", 5)):
            self.assertEqual(pushgate.visibility("https://github.com/ad/depo.git"), "unknown")
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("gh")):
            self.assertEqual(pushgate.visibility("https://github.com/ad/depo.git"), "unknown")

    # ---- kapı kararı
    def test_unknown_remote_with_secret_blocked(self):
        self.remote("https://git.example.invalid/ad/proje.git")
        self.add_secret()
        out = self.pre("git push origin main")
        self.assertTrue(hook._is_deny(out), out)
        self.assertIn("push gate", out)
        self.assertIn("ayar.txt", out)
        self.assertNotIn(GH, out, "sır değeri iletiye basılmaz")
        self.assertTrue(any(c["name"] == "gate_blocked" and c["labels"].get("reason") == "push_secret"
                            for c in audit.read_counters(self.root)))

    def test_public_github_with_secret_blocked_private_allowed(self):
        self.remote("git@github.com:ad/proje.git")
        self.add_secret()
        with mock.patch.object(pushgate, "_gh_visibility", return_value="PUBLIC"):
            self.assertTrue(hook._is_deny(self.pre("git push")))
        with mock.patch.object(pushgate, "_gh_visibility", return_value=None):
            self.assertTrue(hook._is_deny(self.pre("git push")), "görünürlük bilinmiyor: taranır")
        with mock.patch.object(pushgate, "_gh_visibility", return_value="PRIVATE"):
            self.assertFalse(hook._is_deny(self.pre("git push")))

    def test_clean_repo_and_local_remote_pass(self):
        self.remote("https://git.example.invalid/ad/proje.git")
        self.assertFalse(hook._is_deny(self.pre("git push origin main")), "temiz depo geçer")
        self.add_secret()
        bare = self.proj / "yedek.git"
        _git(self.proj, "init", "-q", "--bare", str(bare))
        self.remote(str(bare), name="yedek")
        self.assertFalse(hook._is_deny(self.pre("git push yedek main")), "yerel yedek uzağı açık değil")
        self.assertTrue(hook._is_deny(self.pre("git push origin main")))
        self.assertTrue(hook._is_deny(self.pre(f"git push https://git.example.invalid/x.git main")), "doğrudan URL")

    def test_only_unpushed_commits_scanned(self):
        # Sır zaten uzakta (izleme dalı gösteriyor): yeniden gönderilecek nesne yok, RET yok.
        self.remote("https://git.example.invalid/ad/proje.git")
        self.add_secret()
        head = _git(self.repo, "rev-parse", "HEAD").stdout.strip()
        _git(self.repo, "update-ref", "refs/remotes/origin/main", head)
        self.assertFalse(hook._is_deny(self.pre("git push origin main")))

    def test_unresolvable_repo_blocked_and_non_push_untouched(self):
        out = self.pre('cd "$BILINMEYEN" && git push')
        self.assertTrue(hook._is_deny(out))
        self.assertIn("git -C", out)
        self.add_secret()
        self.remote("https://git.example.invalid/ad/proje.git")
        self.assertFalse(hook._is_deny(self.pre("git status && git log --oneline")))
