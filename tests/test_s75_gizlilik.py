"""S-75: vault senkronunda gizlilik denetimi platformdan bağımsızdır (B-5 kararı). Ağ KULLANILMAZ: deneme taklit edilir."""

import subprocess
import unittest
from unittest import mock

from bellek import github, senkron

from .test_otosenkron import NOW, Base, git


class Siniflama(unittest.TestCase):
    def test_network_vs_local(self):
        for u in ("https://gitlab.com/a/b.git", "ssh://git@host:2222/a/b.git", "git@gitea.ev:a/b.git",
                  "git://host/a.git", "http://ic.sunucu/a.git"):
            self.assertTrue(senkron.is_network_url(u), u)
        for u in ("/srv/depo.git", "file:///srv/depo.git", "./depo", "../depo", "~/depo", "", None):
            self.assertFalse(senkron.is_network_url(u), u)

    def test_probe_url_drops_user_and_ssh_port(self):
        self.assertEqual(senkron.anon_probe_url("git@gitlab.com:a/b.git"), "https://gitlab.com/a/b.git")
        self.assertEqual(senkron.anon_probe_url("ssh://git@host:2222/a/b.git"), "https://host/a/b.git")
        self.assertEqual(senkron.anon_probe_url("https://kisi@host:8443/a/b.git"), "https://host:8443/a/b.git")
        self.assertEqual(senkron.anon_probe_url("git://host/a.git"), "git://host/a.git")

    def test_probe_isolates_credentials(self):
        seen = {}

        def fake(cmd, **kw):
            seen.update(cmd=cmd, env=kw["env"])
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: could not read Username: terminal prompts disabled")
        with mock.patch.object(senkron.subprocess, "run", fake), \
                mock.patch.dict("os.environ", {"GH_TOKEN": "x", "GIT_ASKPASS": "/bin/echo", "HOME": "/home/k"}):
            self.assertIs(senkron.anonim_okunur("https://gitlab.com/a/b.git"), False)
        self.assertIn("credential.helper=", seen["cmd"])
        self.assertEqual(seen["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertNotIn("GH_TOKEN", seen["env"])
        self.assertEqual(seen["env"]["GIT_ASKPASS"], "")
        self.assertNotEqual(seen["env"]["HOME"], "/home/k")  # ~/.netrc ve global ayar okunmaz

    def test_anon_env_isolates_userprofile_on_nt(self):
        iso = r"C:\bellek-iso"
        with mock.patch.dict("os.environ", {"HOME": "/home/k", "USERPROFILE": r"C:\Users\k",
                                            "HOMEDRIVE": "C:", "HOMEPATH": r"\Users\k", "GH_TOKEN": "x"},
                             clear=False), \
                mock.patch.object(senkron.os, "name", "nt"):
            env_nt = senkron._anon_env(iso)
        self.assertEqual(env_nt["HOME"], iso)
        self.assertEqual(env_nt["USERPROFILE"], iso)
        self.assertNotIn("HOMEDRIVE", env_nt)
        self.assertNotIn("HOMEPATH", env_nt)
        self.assertNotIn("GH_TOKEN", env_nt)

        with mock.patch.dict("os.environ", {"HOME": "/home/k"}, clear=True), \
                mock.patch.object(senkron.os, "name", "posix"):
            env_posix = senkron._anon_env("/tmp/bellek-iso")
        self.assertEqual(env_posix["HOME"], "/tmp/bellek-iso")
        self.assertNotIn("USERPROFILE", env_posix)

    def test_probe_outcomes(self):
        def run_with(rc, err):
            with mock.patch.object(senkron.subprocess, "run",
                                   return_value=subprocess.CompletedProcess([], rc, "", err)):
                return senkron.anonim_okunur("https://host/a/b.git")
        self.assertIs(run_with(0, ""), True)
        self.assertIs(run_with(128, "remote: HTTP Basic: Access denied"), False)
        self.assertIs(run_with(128, "fatal: repository 'x' not found"), False)
        self.assertIsNone(run_with(128, "fatal: unable to access: Could not resolve host: host"))


class Karar(Base):
    URL = "git@gitlab.com:sahip/depo.git"

    def test_non_github_public_is_refused(self):  # eskiden "yerel" sayılıp gönderiliyordu
        with mock.patch.object(senkron, "anonim_okunur", return_value=True):
            k = senkron.gizlilik_karari(self.root, self.URL, NOW)
        self.assertFalse(k["ok"])
        self.assertTrue(k["public"])
        self.assertEqual(k["nasil"], "anonim")

    def test_non_github_private_is_allowed_and_cached(self):
        with mock.patch.object(senkron, "anonim_okunur", return_value=False) as p:
            k1 = senkron.gizlilik_karari(self.root, self.URL, NOW)
            k2 = senkron.gizlilik_karari(self.root, self.URL, NOW)
        self.assertEqual((k1["ok"], k1["nasil"], k2["nasil"]), (True, "anonim", "onbellek"))
        self.assertEqual(p.call_count, 1)

    def test_non_github_unknown_is_refused(self):
        with mock.patch.object(senkron, "anonim_okunur", return_value=None):
            k = senkron.gizlilik_karari(self.root, self.URL, NOW)
        self.assertFalse(k["ok"])
        self.assertEqual(k["nasil"], "bilinmiyor")

    def test_github_api_down_falls_back_to_probe(self):
        url = "https://github.com/sahip/depo.git"
        with mock.patch.object(github, "repo_is_private", return_value=None), \
                mock.patch.object(senkron, "anonim_okunur", return_value=True):
            k = senkron.gizlilik_karari(self.root, url, NOW)
        self.assertFalse(k["ok"])
        self.assertTrue(k["public"])

    def test_manual_push_is_checked_too(self):
        self.write("Elle gönderim gizlilik denetimi.")
        senkron.set_remote(self.root, str(self.bare))
        public = {"ok": False, "nasil": "anonim", "slug": "url:x", "private": False, "public": True}
        with mock.patch.object(senkron, "gizlilik_karari", return_value=public):
            res = senkron.run(self.root, NOW, push=True)
        self.assertFalse(res["ok"])
        self.assertFalse(res.get("push"))
        self.assertIn("HERKESE AÇIK", res["push_hata"])
        tip = git(self.bare, "rev-parse", "--verify", "-q", f"refs/heads/{self.branch}")
        self.assertNotEqual(tip.returncode, 0)  # uzak depoya hiçbir şey gitmedi


if __name__ == "__main__":
    unittest.main()
