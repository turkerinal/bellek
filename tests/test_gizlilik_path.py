"""`bellek gizlilik --path <dizin>`: vault dışında herhangi bir git deposunda push öncesi gizlilik taraması."""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import _io, cli, constants as C, gizlilik, vault, vcs

from .helpers import CLEAN_ENV
from .test_vcs import ISOLATED

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
GH = "ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    env = {**CLEAN_ENV, **ISOLATED}
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=test", "-c", "user.email=test@example.invalid", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        env=env, stdin=subprocess.DEVNULL, check=check,
    )


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class GizlilikPathTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-gp-")).resolve()
        self.addCleanup(_io.rmtree, self.tmp, True)
        self.fake_home = self.tmp / "fake-home"
        self.fake_home.mkdir()

    def make_repo(self, name: str, files: dict[str, str] | None = None, *, commit: bool = True) -> Path:
        repo = self.tmp / name
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
        if files:
            for rel, content in files.items():
                p = repo / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8", newline="")
            _git(repo, "add", "-A")
            if commit:
                _git(repo, "commit", "-qm", "ilk")
        return repo

    def commit_file(self, repo: Path, rel: str, content: str, msg: str = "degisiklik") -> None:
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", msg)

    def run_cli(self, *args: str, cwd: Path | None = None, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
        env = {
            **CLEAN_ENV,
            **ISOLATED,
            "HOME": str(self.fake_home), "USERPROFILE": str(self.fake_home),
            "XDG_CONFIG_HOME": str(self.fake_home / ".config"),
            "BELLEK_VAULT": "",
        }
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [sys.executable, str(BIN), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=60, cwd=str(cwd or self.tmp), env=env, stdin=subprocess.DEVNULL,
        )

    def test_clean_repo_without_any_vault(self):
        repo = self.make_repo("ornek-proje", {"README.md": "# Merhaba\n", "app.py": "print('ok')\n"})
        r = self.run_cli("gizlilik", "--path", str(repo))
        self.assertEqual(r.returncode, 0, r.stderr)
        header = r.stdout.splitlines()[0]
        self.assertIn("TEMİZ", header)
        self.assertIn("ornek-proje", header)
        self.assertNotIn(str(self.tmp), r.stdout)
        self.assertNotIn(str(self.tmp), r.stderr)

        rj = self.run_cli("gizlilik", "--path", str(repo), "--json")
        self.assertEqual(rj.returncode, 0, rj.stderr)
        data = json.loads(rj.stdout)
        self.assertTrue(data["ok"])
        self.assertTrue(data["repo"])
        self.assertEqual(data["root"], "ornek-proje")
        self.assertNotIn(str(self.tmp), rj.stdout)

    def test_secret_in_project_repo_exits_1_without_leaking_value(self):
        repo = self.make_repo("sirli-proje", {"ayar.txt": f"token={GH}\n"})
        r = self.run_cli("gizlilik", "--path", str(repo))
        self.assertEqual(r.returncode, 1, r.stderr)
        header = r.stdout.splitlines()[0]
        self.assertIn("SORUN", header)
        self.assertIn("sirli-proje", header)
        self.assertIn("ayar.txt:1 (github_token)", r.stdout)
        self.assertNotIn(GH, r.stdout)
        self.assertNotIn(GH, r.stderr)
        self.assertNotIn(str(self.tmp), r.stdout)

        rj = self.run_cli("gizlilik", "--path", str(repo), "--json")
        self.assertEqual(rj.returncode, 1, rj.stderr)
        data = json.loads(rj.stdout)
        self.assertFalse(data["ok"])
        self.assertEqual(data["secrets"][0]["path"], "ayar.txt")
        self.assertNotIn(GH, rj.stdout)

    def test_deleted_secret_in_history_and_staged_secret_caught(self):
        repo = self.make_repo("gecmis-proje", {"gizli.txt": f"{GH}\n"})
        (repo / "gizli.txt").unlink()
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "sil")
        r = self.run_cli("gizlilik", "--path", str(repo), "--json")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(json.loads(r.stdout)["secrets"][0]["path"], "gizli.txt")

        # Henüz commit olmayan yeni depoda staged sır da yakalanır.
        staged = self.make_repo("staged-proje", {"s.txt": f"{GH}\n"}, commit=False)
        rs = self.run_cli("gizlilik", "--path", str(staged), "--json")
        self.assertEqual(rs.returncode, 1, rs.stderr)
        self.assertEqual(json.loads(rs.stdout)["secrets"][0]["path"], "s.txt")

    def test_abs_paths_and_emails_counted(self):
        fake_path = "/" + "home/ornek/proje/a.txt"
        fake_mail = "kisi" + "@" + "example.com"
        repo = self.make_repo("yol-proje", {"not.txt": f"yol: {fake_path}\nposta: {fake_mail}\n"})
        r = self.run_cli("gizlilik", "--path", str(repo), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["abs_paths"], 1)
        self.assertEqual(data["emails"], 1)

    def test_subdirectory_scans_toplevel_and_names_repo_basename(self):
        repo = self.make_repo("kok-depo", {"ust.txt": f"{GH}\n", "src/alt/temiz.py": "x = 1\n"})
        sub = repo / "src" / "alt"
        r = self.run_cli("gizlilik", "--path", str(sub))
        self.assertEqual(r.returncode, 1, r.stderr)
        header = r.stdout.splitlines()[0]
        self.assertIn("kok-depo", header)
        self.assertNotIn("depo: alt", header)
        self.assertIn("ust.txt:1 (github_token)", r.stdout)
        self.assertNotIn(str(self.tmp), r.stdout)

        # Göreli `--path .` alt dizinden çağrıldığında yine depo kökünün taban adını basar.
        r_dot = self.run_cli("gizlilik", "--path", ".", cwd=sub)
        self.assertEqual(r_dot.returncode, 1, r_dot.stderr)
        self.assertIn("depo: kok-depo", r_dot.stdout.splitlines()[0])

    def test_linked_worktree_scanned_at_toplevel(self):
        repo = self.make_repo("ana-depo", {"a.txt": "temiz\n"})
        wt = self.tmp / "is-agaci"
        _git(repo, "worktree", "add", "-q", "-b", "dal", str(wt))
        self.commit_file(wt, "s.txt", f"{GH}\n", "sir")
        sub = wt / "alt"
        sub.mkdir()
        r = self.run_cli("gizlilik", "--path", str(sub))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("depo: is-agaci", r.stdout.splitlines()[0])
        self.assertIn("s.txt:1 (github_token)", r.stdout)

    def test_vault_is_not_touched_or_scanned_when_path_is_used(self):
        vroot = self.tmp / "gizli-vault"
        vroot.mkdir()
        vault.init_vault(vroot)
        _git(vroot, "init", "-q")
        self.commit_file(vroot, "vault-sir.txt", f"{GH}\n", "vault sir")
        cfg_dir = self.fake_home / ".config" / "bellek"
        cfg_dir.mkdir(parents=True)
        (cfg_dir / "config.json").write_text(json.dumps({"vault": str(vroot)}), encoding="utf-8", newline="")

        def snapshot(root: Path) -> dict[str, tuple[int, int]]:
            return {
                p.relative_to(root).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size)
                for p in sorted(root.rglob("*")) if p.is_file()
            }

        before = snapshot(vroot)
        clean = self.make_repo("temiz-proje", {"main.py": "print(42)\n"})
        r = self.run_cli("gizlilik", "--path", str(clean), extra_env={"BELLEK_VAULT": str(vroot)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("TEMİZ", r.stdout)
        self.assertIn("depo: temiz-proje", r.stdout.splitlines()[0])
        self.assertEqual(snapshot(vroot), before, "vault dosyalarına hiç dokunulmamalı")

    def test_non_repo_and_invalid_paths_exit_2_and_never_report_temiz(self):
        plain = self.tmp / "duz-klasor"
        plain.mkdir()
        (plain / "a.txt").write_text("merhaba\n", encoding="utf-8", newline="")
        bare = self.tmp / "ciplak.git"
        bare.mkdir()
        _git(bare, "init", "--bare", "-q")
        repo = self.make_repo("normal-depo", {"a.txt": "ok\n"})
        a_file = repo / "a.txt"
        missing = self.tmp / "olmayan-klasor"

        for target, needle in (
            (str(plain), "git deposu değil"),
            (str(missing), "dizin bulunamadı"),
            (str(a_file), "dizin değil"),
            ("", "boş olamaz"),
            (str(bare), "çalışma ağacı değil"),
            (str(repo / ".git"), "çalışma ağacı değil"),
        ):
            r = self.run_cli("gizlilik", "--path", target)
            self.assertEqual(r.returncode, 2, f"{target!r}: out={r.stdout!r} err={r.stderr!r}")
            self.assertIn(needle, r.stderr, target)
            self.assertNotIn("TEMİZ", r.stdout + r.stderr, target)
            self.assertNotIn(str(self.tmp), r.stdout + r.stderr, target)

        # --path ile --vault birlikte reddedilir.
        rb = self.run_cli("gizlilik", "--path", str(repo), "--vault", str(self.tmp / "v"))
        self.assertEqual(rb.returncode, 2)
        self.assertIn("--vault", rb.stderr)

    def test_non_repo_vault_without_path_exits_2_never_temiz(self):
        vroot = self.tmp / "gitsiz-vault"
        vroot.mkdir()
        vault.init_vault(vroot)
        r = self.run_cli("gizlilik", extra_env={"BELLEK_VAULT": str(vroot)})
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("git deposu değil", r.stderr)
        self.assertNotIn("TEMİZ", r.stdout + r.stderr)
        self.assertNotIn(str(self.tmp), r.stderr)

    def test_git_dir_env_cannot_hijack_path_scan(self):
        dirty = self.make_repo("kirli-depo", {"s.txt": f"{GH}\n"})
        clean = self.make_repo("temiz-depo", {"a.txt": "temiz\n"})
        plain = self.tmp / "depo-degil"
        plain.mkdir()
        hijack = {"GIT_DIR": str(dirty / ".git"), "GIT_WORK_TREE": str(dirty)}

        r_plain = self.run_cli("gizlilik", "--path", str(plain), extra_env=hijack)
        self.assertEqual(r_plain.returncode, 2, r_plain.stdout + r_plain.stderr)
        self.assertNotIn("TEMİZ", r_plain.stdout + r_plain.stderr)

        r_clean = self.run_cli("gizlilik", "--path", str(clean), extra_env=hijack)
        self.assertEqual(r_clean.returncode, 0, r_clean.stdout + r_clean.stderr)
        self.assertIn("depo: temiz-depo", r_clean.stdout.splitlines()[0])

    def test_gonderilecek_works_with_path_for_origin_single_and_multi_remotes(self):
        # 1. origin uzağı + takip dalı: eski sır atlanır, yeni sır yakalanır.
        repo = self.make_repo("uzak-proje", {"eski.txt": f"{GH}\n"})
        _git(repo, "remote", "add", "origin", "https://example.invalid/proje.git")
        _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        self.commit_file(repo, "yeni.txt", "temiz\n", "temiz ek")

        r_inc = self.run_cli("gizlilik", "--path", str(repo), "--gonderilecek", "--json")
        self.assertEqual(r_inc.returncode, 0, r_inc.stderr)
        d_inc = json.loads(r_inc.stdout)
        self.assertTrue(d_inc["ok"])
        self.assertEqual(d_inc["kapsam"], "gönderilecek (origin)")

        # Bayrak sırası ters de çalışır (`--gonderilecek` sonraki `--path` bayrağını yutmaz).
        r_rev = self.run_cli("gizlilik", "--gonderilecek", "--path", str(repo), "--json")
        self.assertEqual(r_rev.returncode, 0, r_rev.stderr)
        self.assertEqual(json.loads(r_rev.stdout)["kapsam"], "gönderilecek (origin)")

        # Tam tarama eski sırrı yine yakalar.
        self.assertEqual(self.run_cli("gizlilik", "--path", str(repo)).returncode, 1)

        # Yeni commit'teki sır --gonderilecek ile yakalanır.
        self.commit_file(repo, "yeni.txt", f"anahtar={GH}\n", "yeni sir")
        r_new = self.run_cli("gizlilik", "--path", str(repo), "--gonderilecek", "--json")
        self.assertEqual(r_new.returncode, 1, r_new.stderr)
        self.assertEqual([s["path"] for s in json.loads(r_new.stdout)["secrets"]], ["yeni.txt"])

        # 2. Tek uzak `origin` değilse (ör. `upstream`) otomatik seçilir.
        single = self.make_repo("tek-uzak", {"eski.txt": f"{GH}\n"})
        _git(single, "remote", "add", "upstream", "https://example.invalid/up.git")
        _git(single, "update-ref", "refs/remotes/upstream/main", "HEAD")
        r_single = self.run_cli("gizlilik", "--path", str(single), "--gonderilecek", "--json")
        self.assertEqual(r_single.returncode, 0, r_single.stderr)
        self.assertEqual(json.loads(r_single.stdout)["kapsam"], "gönderilecek (upstream)")

        # 3. Birden çok uzak (origin yok): adsız çağrı exit 2 + doğru bayrak ipucu; adlı çağrı çalışır.
        multi = self.make_repo("cok-uzak", {"eski.txt": f"{GH}\n"})
        _git(multi, "remote", "add", "fork", "https://example.invalid/fork.git")
        _git(multi, "remote", "add", "upstream", "https://example.invalid/up.git")
        _git(multi, "update-ref", "refs/remotes/upstream/main", "HEAD")
        r_amb = self.run_cli("gizlilik", "--path", str(multi), "--gonderilecek")
        self.assertEqual(r_amb.returncode, 2)
        self.assertIn("--gonderilecek", r_amb.stderr)
        self.assertNotIn("--remote", r_amb.stderr)
        r_named = self.run_cli("gizlilik", "--path", str(multi), "--gonderilecek", "upstream", "--json")
        self.assertEqual(r_named.returncode, 0, r_named.stderr)
        self.assertEqual(json.loads(r_named.stdout)["kapsam"], "gönderilecek (upstream)")

        # 4. Uzak yok veya bilinmeyen uzak -> exit 2 (vault'a özgü `bellek git remote` ipucu yok).
        no_rem = self.make_repo("uzaksiz", {"a.txt": "ok\n"})
        r_no = self.run_cli("gizlilik", "--path", str(no_rem), "--gonderilecek")
        self.assertEqual(r_no.returncode, 2)
        self.assertIn("uzak depo tanımlı değil", r_no.stderr)
        self.assertNotIn("bellek git remote", r_no.stderr)

        r_bad = self.run_cli("gizlilik", "--path", str(multi), "--gonderilecek", "yok")
        self.assertEqual(r_bad.returncode, 2)
        self.assertIn("uzak depo yok: yok", r_bad.stderr)

        # 5. Uzak var ama izleme dalı yok (ilk gönderim): tam geçmişe düşer, sırrı yakalar.
        first = self.make_repo("ilk-push", {"s.txt": f"{GH}\n"})
        _git(first, "remote", "add", "origin", "https://example.invalid/first.git")
        r_first = self.run_cli("gizlilik", "--path", str(first), "--gonderilecek", "--json")
        self.assertEqual(r_first.returncode, 1, r_first.stderr)
        self.assertEqual(json.loads(r_first.stdout)["kapsam"], "tam geçmiş")

    def test_truncated_scan_with_path_exits_2(self):
        repo = self.make_repo("tavan-proje", {"a.txt": "bir\n", "b.txt": "iki\n"})
        new = {k: dict(v) for k, v in C.CONSTANTS.items()}
        new["gizlilik_max_blobs"]["value"] = 1
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(C.CONSTANTS, new), mock.patch.dict(os.environ, ISOLATED), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["gizlilik", "--path", str(repo)])
        self.assertEqual(rc, 2, out.getvalue() + err.getvalue())
        header = out.getvalue().splitlines()[0]
        self.assertIn("SORUN", header)
        self.assertIn("depo: tavan-proje", header)
        self.assertIn("KISMİ", header)
        self.assertNotIn("TEMİZ", header)
        self.assertNotIn(str(self.tmp), out.getvalue())

    def test_broken_git_ls_files_failure_not_reported_clean(self):
        repo = self.make_repo("bozuk-proje")
        orig = gizlilik._git

        def bad(root, *a, **k):
            if a and a[0] == "ls-files":
                return subprocess.CompletedProcess(["git", *a], 128, b"", b"fatal")
            return orig(root, *a, **k)

        with mock.patch.object(gizlilik, "_git", bad):
            rep = gizlilik.push_check(repo)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["scanned"]["truncated"])


if __name__ == "__main__":
    unittest.main()
