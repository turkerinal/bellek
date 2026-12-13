"""G-05: `guncelleme uygula` dalın ucunu değil, en yüksek vX.Y.Z etiketini alır; imzalı etiket doğrulanır; fark özeti
gösterilir. Gerçek git depoları kullanılır; yalnız vault'taki `update`/`doctor` adımları sahte koşturulur."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from bellek import guncelleme

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.test", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.test", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
           "LC_ALL": "C"}


def git(cwd, *args):
    r = subprocess.run(["git", *args], cwd=cwd, env=GIT_ENV, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, (args, r.stderr)
    return r.stdout.strip()


class TagPin(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-g05-"))
        self.up = self.tmp / "upstream"
        self.up.mkdir()
        git(self.up, "init", "-q", "-b", "main")
        (self.up / "a.txt").write_text("v1\n", encoding="utf-8", newline="")
        git(self.up, "add", "a.txt")
        git(self.up, "commit", "-q", "-m", "v1")
        git(self.up, "tag", "v1.0.0")
        self.src = self.tmp / "src"
        git(self.tmp, "clone", "-q", str(self.up), str(self.src))
        self.root = self.tmp / "vault"
        (self.root / ".bellek" / "motor").mkdir(parents=True)
        (self.root / ".bellek" / "motor" / "SOURCE").write_text(f"{self.src}\n", encoding="utf-8", newline="")
        self.calls: list[list[str]] = []
        self._old_env = os.environ.get("BELLEK_GUNCELLEME_IMZA_ZORUNLU")
        os.environ.pop("BELLEK_GUNCELLEME_IMZA_ZORUNLU", None)

    def tearDown(self):
        if self._old_env is not None:
            os.environ["BELLEK_GUNCELLEME_IMZA_ZORUNLU"] = self._old_env
        else:
            os.environ.pop("BELLEK_GUNCELLEME_IMZA_ZORUNLU", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def release(self, ver, content, tag=True, msg=None):
        (self.up / "a.txt").write_text(content, encoding="utf-8", newline="")
        git(self.up, "commit", "-q", "-am", f"surum {ver}")
        if tag:
            if msg is None:
                git(self.up, "tag", f"v{ver}")
            else:
                git(self.up, "tag", "-a", f"v{ver}", "-m", msg)

    def run_fn(self, verify_ok=None):
        """Git komutları GERÇEK koşar; vault'ta `update`/`doctor` (başlatıcı) sahte; `verify-tag` istenirse sahte."""
        def run(cmd, **kw):
            self.calls.append(list(cmd))
            if cmd[:1] == ["git"]:
                if verify_ok is not None and "verify-tag" in cmd:
                    return subprocess.CompletedProcess(cmd, 0 if verify_ok else 1, stdout="", stderr="imza")
                kw = {k: v for k, v in kw.items() if k in ("capture_output", "text", "encoding", "errors", "stdin", "timeout")}
                return subprocess.run(cmd, env=GIT_ENV, **kw)
            return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")
        return run

    def head(self):
        return git(self.src, "rev-parse", "HEAD")

    def test_pins_to_highest_tag_not_branch_tip(self):
        self.release("1.1.0", "v1.1\n")
        self.release("1.2.0", "v1.2\n")
        git(self.up, "tag", "v1.3.0-rc1")                       # ön sürüm etiketi yok sayılır
        tag_commit = git(self.up, "rev-parse", "v1.2.0^{commit}")
        self.release("9.9.9", "SALDIRGAN KODU\n", tag=False)    # etiketsiz dal ucu: alınmamalı
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertTrue(res["tamam"], res)
        self.assertEqual(self.head(), tag_commit)
        self.assertEqual((self.src / "a.txt").read_text(encoding="utf-8"), "v1.2\n")
        self.assertEqual(res["etiket"], "v1.2.0")
        self.assertFalse(any("pull" in c for c in self.calls), "dal ucunu çeken `git pull` kalmamalı")

    def test_diff_summary_is_shown(self):
        self.release("1.1.0", "v1.1\n")
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertTrue(res["tamam"], res)
        adimlar = {a["adim"]: a for a in res["adimlar"]}
        self.assertIn("a.txt", adimlar["fark özeti"]["cikti"])
        self.assertIn("surum 1.1.0", adimlar["fark özeti"]["cikti"])
        self.assertEqual(res["imza"], "imzasız")

    def test_no_release_tag_stops(self):
        git(self.src, "tag", "-d", "v1.0.0")
        git(self.up, "tag", "-d", "v1.0.0")
        old = self.head()
        self.release("2.0.0", "x\n", tag=False)
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertFalse(res["tamam"])
        self.assertEqual(self.head(), old)
        self.assertFalse(any(c[-3:-1] == ["update", "--vault"] for c in self.calls))

    def test_signed_tag_failing_verification_stops_before_checkout(self):
        old = self.head()
        sig = "-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----"
        self.release("1.1.0", "v1.1\n", msg=f"surum\n{sig}")
        res = guncelleme.uygula(self.root, run=self.run_fn(verify_ok=False))
        self.assertFalse(res["tamam"])
        self.assertEqual(self.head(), old, "imza doğrulanamayan etikete geçilmemeli")
        self.assertTrue(any("verify-tag" in c for c in self.calls))
        self.assertFalse(any(c[-3:-1] == ["update", "--vault"] for c in self.calls))

    def test_signed_tag_passing_verification_is_taken(self):
        sig = "-----BEGIN PGP SIGNATURE-----\n\nAAAA\n-----END PGP SIGNATURE-----"
        self.release("1.1.0", "v1.1\n", msg=f"surum\n{sig}")
        res = guncelleme.uygula(self.root, run=self.run_fn(verify_ok=True))
        self.assertTrue(res["tamam"], res)
        self.assertEqual(res["imza"], "doğrulandı")

    def test_unsigned_refused_when_signature_required(self):
        os.environ["BELLEK_GUNCELLEME_IMZA_ZORUNLU"] = "1"
        old = self.head()
        self.release("1.1.0", "v1.1\n")
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertFalse(res["tamam"])
        self.assertEqual(self.head(), old)

    def test_diverged_local_clone_is_kept_and_updated_from_local_head(self):
        """Ayrışmış klon: etikete geçilmez, reset/merge yok; yerel commit korunur, update yerel HEAD'den + UYARI."""
        (self.src / "yerel.txt").write_text("yerel\n", encoding="utf-8", newline="")
        git(self.src, "add", "yerel.txt")
        git(self.src, "commit", "-q", "-m", "yerel")
        local = self.head()
        self.release("1.1.0", "v1.1\n")
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertTrue(res["tamam"], res)
        self.assertEqual(self.head(), local)
        self.assertTrue(any("ayrışmış" in u for u in res["uyarilar"]))
        self.assertFalse(any("reset" in c or "merge" in c and "--ff-only" in c for c in self.calls))

    def test_already_at_latest_tag_still_runs_update_and_doctor(self):
        res = guncelleme.uygula(self.root, run=self.run_fn())
        self.assertTrue(res["tamam"], res)
        self.assertEqual([a["adim"] for a in res["adimlar"]][-2:], ["update", "doctor"])


if __name__ == "__main__":
    unittest.main()
