"""Varsayılan düzen (0.79.0, S-129): hedef verilmezse vault `~/bellek-vault` (eski kurulumun `~/bellek`'i
tanınır), proje çalışma klasörü yanındaki `bellek-projects/`; yapılandırma yalnız kendi vault'u için yazılır."""

import json
import os
import subprocess
import sys
import tempfile
import shutil
import unittest
from pathlib import Path
from unittest import mock

from bellek import vault

from .helpers import CLEAN_ENV, fake_cli

REPO = Path(__file__).resolve().parents[1]


class Layout(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-layout-"))
        self.home = self.tmp / "home"
        self.bindir = self.tmp / "bin"
        self.home.mkdir()
        self.bindir.mkdir()
        # Hermetik PATH: makinedeki gerçek opencode/claude/systemctl sızmasın.
        if sys.platform != "win32":
            for tool in ("python3", "sh", "env", "git", "dirname"):
                src = shutil.which(tool)
                if src:
                    (self.bindir / tool).symlink_to(src)
        base = {**CLEAN_ENV, "PATH": f"{self.bindir}{os.pathsep}{CLEAN_ENV['PATH']}"} if sys.platform == "win32" else {"PATH": str(self.bindir)}
        self.env = {
            **base,
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "TMPDIR": str(self.tmp),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
        }

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_b(self, *a, cwd=None):
        return subprocess.run([sys.executable, str(REPO / "bin/bellek"), *a], capture_output=True, text=True,
                              timeout=180, env=self.env, cwd=str(cwd or self.home))

    def cfg(self):
        return json.loads((self.home / ".config/bellek/config.json").read_text(encoding="utf-8"))

    def test_default_setup_creates_vault_and_projects(self):
        r = self.run_b("setup", "--host", "claude", "--no-git")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        v, proj = self.home / "bellek-vault", self.home / "bellek-projects"
        self.assertTrue(vault.is_vault(v))
        self.assertFalse((self.home / "bellek").exists())
        self.assertTrue(proj.is_dir())
        self.assertEqual(self.cfg(), {"vault": str(v.resolve()), "projects": str(proj.resolve())})
        d = self.run_b("projects", "dir", cwd=self.tmp)  # vault dışından: yapılandırmadan bulunur
        self.assertEqual(d.stdout.strip(), str(proj.resolve()), d.stderr)
        self.assertIn("projects dir", (v / "AGENTS.md").read_text(encoding="utf-8"))

    def test_default_refuses_nonempty_non_vault(self):
        (self.home / "bellek-vault").mkdir()
        (self.home / "bellek-vault" / "README.md").write_text("klon\n", encoding="utf-8", newline="")
        r = self.run_b("setup", "--host", "claude", "--no-git")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("dolu ve vault değil", r.stderr)
        self.assertFalse(vault.is_vault(self.home / "bellek-vault"))

    def test_engine_clone_named_bellek_is_left_alone(self):
        """Motorun kaynak klonu ~/bellek'te olsa da (S-129) yeni kasa ~/bellek-vault'a kurulur; klona dokunulmaz."""
        (self.home / "bellek").mkdir()
        (self.home / "bellek" / "README.md").write_text("motor klonu\n", encoding="utf-8", newline="")
        r = self.run_b("setup", "--host", "claude", "--no-git")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertTrue(vault.is_vault(self.home / "bellek-vault"))
        self.assertEqual(sorted(x.name for x in (self.home / "bellek").iterdir()), ["README.md"])

    def test_legacy_vault_at_bellek_keeps_working(self):
        """Git'siz eski kurulum (`--no-git`): ~/bellek zaten kasa ise setup onu kullanır, otomatik taşıma
        git olmadığı için güvenle ertelenir ve ~/bellek-vault açılmaz."""
        old = vault.init_vault(self.home / "bellek")
        r = self.run_b("setup", "--host", "claude", "--no-git")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertIn("otomatik taşıma ertelendi", r.stdout)
        self.assertFalse((self.home / "bellek-vault").exists())
        self.assertEqual(self.cfg()["vault"], str(old.resolve()))

    def test_setup_auto_migrates_legacy_git_vault(self):
        """S-130: git'le izlenen mevcut ~/bellek kasasında `setup` (hedefsiz) çalışınca sorusuz ~/bellek-vault'a taşınır."""
        from bellek import kasa, vcs
        old = vault.init_vault(self.home / "bellek").resolve()
        vcs.init(old, "2026-11-12T12:00:00Z")
        r = self.run_b("setup", "--host", "claude")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        new = (self.home / "bellek-vault").resolve()
        self.assertIn("otomatik taşındı", r.stdout)
        self.assertTrue(vault.is_vault(new))
        self.assertFalse(old.exists(), "S-131: doğrulanan taşımadan sonra eski klasör silinir")
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(kasa.yeni_yer(old), new)
        self.assertEqual(self.cfg()["vault"], str(new))
        self.assertEqual(self.cfg()["vault_eski"], str(old))
        den = self.run_b("kasa", "denetle", cwd=new)
        self.assertEqual(den.returncode, 0, den.stdout + den.stderr)
        self.assertIn("TAMAM", den.stdout)

    def test_setup_explicit_bellek_vault_migrates_legacy_instead_of_duplicating(self):
        """INSTALL.md: `setup ~/bellek-vault` mevcut ~/bellek kasasını görünce ikinci boş kasa açmaz, taşır."""
        from bellek import kasa, vcs
        old = vault.init_vault(self.home / "bellek").resolve()
        (rec,) = vault.write(old, [vault.Draft(kind="fact", scope="global", text="eski kasa kaydı",
                                               source={"type": "tool", "ref": "t:1"})],
                             now="2026-11-12T12:00:00Z", turn_id="t1")
        vcs.init(old, "2026-11-12T12:00:00Z")
        r = self.run_b("setup", str(self.home / "bellek-vault"), "--projects", str(self.home / "bellek-projects"),
                       "--host", "claude")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        new = (self.home / "bellek-vault").resolve()
        self.assertTrue((new / rec.path).is_file(), "eski kasadaki kayıt yeni kasaya taşındı")
        self.assertFalse(old.exists(), "S-131: doğrulanan taşımadan sonra eski klasör silinir")
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(kasa.yeni_yer(old), new)
        self.assertEqual(self.cfg()["vault"], str(new))
        # İkinci `setup ~/bellek-vault` eşgüçlüdür.
        r2 = self.run_b("setup", str(self.home / "bellek-vault"), "--projects", str(self.home / "bellek-projects"),
                        "--host", "claude")
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("otomatik taşındı", r2.stdout)

    def test_setup_explicit_bellek_migrates_existing_and_env_opt_out_keeps_it(self):
        from bellek import kasa, vcs
        old = vault.init_vault(self.home / "bellek").resolve()
        vcs.init(old, "2026-11-12T12:00:00Z")
        # BELLEK_KASA_OTO=0 ile otomatik taşıma kapalı: eski kasa yerinde güncellenir, ikinci kasa açılmaz.
        env_off = {**self.env, "BELLEK_KASA_OTO": "0"}
        r0 = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "setup", str(self.home / "bellek-vault"),
                             "--host", "claude"], capture_output=True, text=True, timeout=180, env=env_off,
                            cwd=str(self.home))
        self.assertEqual(r0.returncode, 0, r0.stderr)
        self.assertFalse((self.home / "bellek-vault").exists())
        self.assertIsNone(kasa.tasindi(old))
        # Kapatma kalkınca `setup ~/bellek` mevcut kasayı otomatik taşır.
        r1 = self.run_b("setup", str(old), "--host", "claude")
        self.assertEqual(r1.returncode, 0, f"out={r1.stdout}\nerr={r1.stderr}")
        self.assertTrue(vault.is_vault(self.home / "bellek-vault"))
        with mock.patch.dict(os.environ, self.env):
            self.assertEqual(kasa.yeni_yer(old), (self.home / "bellek-vault").resolve())

    def test_setup_global_auto_migrates_hooks_and_second_setup_stays(self):
        """S-130 / S-131: kurulu CLI varken `setup` köprü ayarını yeni yola yedekleyip çevirir; eski klasör silindiği için
        `kasa geri` reddedilir ve ikinci `setup` yeni kasada kalır."""
        from bellek import kasa, vcs
        fake_cli(self.bindir, "claude", "exit 0\n")
        old = vault.init_vault(self.home / "bellek").resolve()
        vcs.init(old, "2026-11-12T12:00:00Z")
        r = self.run_b("setup", "--host", "claude", "--global")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        new = (self.home / "bellek-vault").resolve()
        cset = self.home / ".claude" / "settings.json"
        self.assertIn(str(new), cset.read_text(encoding="utf-8"))
        self.assertNotIn(f"{old}/", cset.read_text(encoding="utf-8"))
        den = self.run_b("kasa", "denetle", cwd=new)
        self.assertEqual(den.returncode, 0, den.stdout + den.stderr)
        self.assertFalse(old.exists(), "S-131: doğrulanan taşımadan sonra eski klasör silinir")
        with mock.patch.dict(os.environ, self.env):
            with self.assertRaises(kasa.KasaError) as cm:
                kasa.geri("2026-11-12T13:00:00Z")
        self.assertIn("silindi", str(cm.exception))
        r2 = self.run_b("setup", "--host", "claude", "--global")
        self.assertEqual(r2.returncode, 0, f"out={r2.stdout}\nerr={r2.stderr}")
        self.assertNotIn("otomatik taşındı", r2.stdout)
        self.assertFalse(old.exists())
        self.assertEqual(self.cfg()["vault"], str(new))

    def test_config_vault_is_reused(self):
        v = vault.init_vault(self.tmp / "ozel-yer")
        (self.home / ".config/bellek").mkdir(parents=True)
        (self.home / ".config/bellek/config.json").write_text(json.dumps({"vault": str(v)}), encoding="utf-8",
                                                              newline="")
        r = self.run_b("setup", "--host", "claude", "--no-git", "--no-projects")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertFalse((self.home / "bellek-vault").exists())

    def test_setup_inside_vault_uses_it(self):
        v = vault.init_vault(self.tmp / "hafiza")
        r = self.run_b("setup", "--host", "claude", "--no-git", cwd=v)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertFalse((self.home / "bellek").exists())
        self.assertFalse((self.home / "bellek-vault").exists())
        self.assertTrue((self.tmp / "bellek-projects").is_dir())

    def test_config_of_other_vault_is_kept(self):
        other = {"vault": str(self.tmp / "baska")}
        (self.home / ".config/bellek").mkdir(parents=True)
        (self.home / ".config/bellek/config.json").write_text(json.dumps(other), encoding="utf-8", newline="")
        r = self.run_b("setup", str(self.tmp / "ikinci"), "--host", "claude", "--no-git",
                       "--projects", str(self.tmp / "p"))
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertEqual(self.cfg(), other)
        self.assertTrue((self.tmp / "p").is_dir())

    def test_no_projects(self):
        r = self.run_b("setup", str(self.tmp / "v"), "--host", "claude", "--no-git", "--no-projects")
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertFalse((self.tmp / "bellek-projects").exists())


class AgentsRefresh(unittest.TestCase):
    def test_refresh_rewrites_stale_block_keeps_user_text(self):
        from bellek.hosts import install
        tmp = Path(tempfile.mkdtemp(prefix="bellek-agents-"))
        try:
            root = vault.init_vault(tmp / "v")
            a = root / "AGENTS.md"
            a.write_text("# Benim\n\nkendi notum\n\n" + vault.AGENTS_BLOCK.replace("projects dir", "ESKI"), encoding="utf-8", newline="")
            changed = install.refresh_hosts(root, [])
            self.assertIn(str(a), changed)
            txt = a.read_text(encoding="utf-8")
            self.assertIn("projects dir", txt)
            self.assertNotIn("ESKI", txt)
            self.assertIn("kendi notum", txt)
            self.assertEqual(install.refresh_hosts(root, []), [], "aynı içerik yeniden yazılmaz")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SetupGlobalBridge(unittest.TestCase):
    """setup --global: yalnız makinede kurulu host CLI'leri için global köprü + .bak yedekleri."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-setup-global-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.bindir = self.tmp / "bin"
        self.home.mkdir()
        self.bindir.mkdir()
        # Hermetik PATH: /usr/bin içinde gerçek claude/opencode olabileceği için yalnız gerekli araçlar bağlanır.
        if sys.platform != "win32":
            for tool in ("python3", "sh", "env", "git", "dirname"):
                src = shutil.which(tool)
                if src:
                    (self.bindir / tool).symlink_to(src)
        base = {**CLEAN_ENV, "PATH": f"{self.bindir}{os.pathsep}{CLEAN_ENV['PATH']}"} if sys.platform == "win32" else {"PATH": str(self.bindir)}
        self.env = {
            **base,
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "TMPDIR": str(self.tmp),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
            "BELLEK_GLOBAL": "",  # yalıtılmış HOME: varsayılan köprü burada sınanır
        }

    def _add_fake_cli(self, name: str):
        return fake_cli(self.bindir, name, "exit 0\n")

    def _run_b(self, *args):
        return subprocess.run(
            [sys.executable, str(REPO / "bin" / "bellek"), *args],
            capture_output=True, text=True, timeout=60, env=self.env, cwd=str(self.home),
        )

    def test_setup_global_bridges_only_present_cli_with_backup(self):
        self._add_fake_cli("claude")
        orig = '{"existingKey": 1}\n'
        cset = self.home / ".claude" / "settings.json"
        cset.parent.mkdir(parents=True)
        cset.write_text(orig, encoding="utf-8", newline="")

        r = self._run_b("setup", str(self.home / "bellek"), "--projects", str(self.home / "bellek-projects"), "--no-git", "--global")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        self.assertIn("claude", r.stdout)
        self.assertIn("bellek install --host claude --global --uninstall", r.stdout)

        data = json.loads(cset.read_text(encoding="utf-8"))
        self.assertEqual(data.get("existingKey"), 1)
        self.assertIn("hooks", data)
        cmd = data["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("hook --host claude", cmd)
        self.assertIn(str(Path(".bellek/motor/bin/bellek")), cmd)
        bak = self.home / ".claude" / "settings.json.bak.1"
        self.assertTrue(bak.is_file())
        self.assertEqual(bak.read_text(encoding="utf-8"), orig)

        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".config" / "opencode").exists())
        self.assertFalse((self.home / ".gemini").exists())

    def test_setup_global_detects_by_config_dir_and_keeps_agy_rules(self):
        hooks_path = self.home / ".gemini" / "config" / "hooks.json"
        hooks_path.parent.mkdir(parents=True)
        orig = json.dumps({"foreign": {"SessionStart": [{"type": "command", "command": "true"}]}}) + "\n"
        hooks_path.write_text(orig, encoding="utf-8", newline="")
        (self.home / ".config" / "opencode").mkdir(parents=True)

        r = self._run_b("setup", str(self.home / "bellek"), "--no-projects", "--no-git", "--global")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        self.assertIn("bellek install --host agy --global --uninstall", r.stdout)
        self.assertIn("bellek install --host opencode --global --uninstall", r.stdout)

        gdata = json.loads(hooks_path.read_text(encoding="utf-8"))
        self.assertIn("foreign", gdata)
        self.assertIn("bellek", gdata)
        self.assertIn("--bridge", gdata["bellek"]["SessionStart"][0]["command"])
        self.assertTrue((self.home / ".gemini" / "config" / "hooks.json.bak.1").is_file())
        self.assertTrue((self.home / ".config" / "opencode" / "plugins" / "bellek.js").is_file())
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".codex").exists())

    def test_setup_bridges_by_default_without_flag(self):
        """S-122: ajanın sorusuz kurulumu da küresel köprüyü kendiliğinden kurar (sihirbazdaki varsayılanla aynı)."""
        self._add_fake_cli("claude")
        r = self._run_b("setup", str(self.home / "bellek"), "--no-projects", "--no-git", "--sorusuz")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        self.assertIn("bellek install --host claude --global --uninstall", r.stdout)
        self.assertIn("hooks", json.loads((self.home / ".claude" / "settings.json").read_text(encoding="utf-8")))

    def test_setup_no_global_flag_and_env_skip_bridge(self):
        self._add_fake_cli("claude")
        for extra, env in ((["--no-global"], {}), ([], {"BELLEK_GLOBAL": "0"})):
            home = self.home / "bellek"
            shutil.rmtree(home, ignore_errors=True)
            r = subprocess.run([sys.executable, str(REPO / "bin" / "bellek"), "setup", str(home), "--no-projects",
                                "--no-git", "--sorusuz", *extra], capture_output=True, text=True, timeout=60,
                               env={**self.env, **env}, cwd=str(self.home))
            self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
            self.assertFalse((self.home / ".claude").exists(), (extra, env))

    def test_setup_global_touches_nothing_when_no_cli_present(self):
        r = self._run_b("setup", str(self.home / "bellek"), "--no-projects", "--no-git", "--global")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        self.assertFalse((self.home / ".claude").exists())
        self.assertFalse((self.home / ".codex").exists())
        self.assertFalse((self.home / ".config" / "opencode").exists())
        self.assertFalse((self.home / ".gemini").exists())

    def test_setup_global_corrupt_host_config_is_fail_open_and_bridges_others(self):
        from bellek import audit
        cset = self.home / ".claude" / "settings.json"
        cset.parent.mkdir(parents=True)
        cset.write_text("{bozuk json", encoding="utf-8", newline="")
        self._add_fake_cli("agy")

        r = self._run_b("setup", str(self.home / "bellek"), "--no-projects", "--no-git", "--global")
        self.assertEqual(r.returncode, 0, f"out={r.stdout}\nerr={r.stderr}")
        self.assertEqual(cset.read_text(encoding="utf-8"), "{bozuk json")
        self.assertTrue((self.home / ".gemini" / "config" / "hooks.json").is_file())
        counters = audit.read_counters(self.home / "bellek")
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "setup:global" for c in counters))


if __name__ == "__main__":
    unittest.main()


class OtomatikDuzeltme(unittest.TestCase):
    """S-122: kanıtla çelişen eski kaydı ajan sormadan düzeltir; yetki artıran/tercih gevşeten düzeltmede sorar."""

    def test_agents_block_tells_agent_to_fix_stale_records_without_asking(self):
        b = vault.AGENTS_BLOCK
        self.assertIn("contradicts something you measured", b)
        self.assertIn("without asking", b.split("contradicts something you measured")[1].split("\n")[0])
        self.assertIn("--supersedes", b)
        self.assertIn("gives you more authority or loosens a user preference", b)
