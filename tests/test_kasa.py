"""S-129: kasa klasörü `~/bellek-vault`, eski `~/bellek`'ten seçici ve geri alınabilir taşıma, motor deposu ve
kasa izi korumaları."""

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import kasa, pushgate, senkron, vault, vcs
from bellek.hosts import hook

from .helpers import NOW, draft

REPO = Path(__file__).resolve().parents[1]
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": "", "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0"}
NOW2 = "2026-11-12T13:00:00Z"


def git(root, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-C", str(root), *args],
                          capture_output=True, text=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-kasa-"))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.cfgdir = self.home / ".config"
        env = {**ISOLATED, "HOME": str(self.home), "USERPROFILE": str(self.home), "XDG_CONFIG_HOME": str(self.cfgdir),
               "XDG_CACHE_HOME": str(self.home / ".cache"), "YONLENDIRICI_AYAR_DIZINI": ""}
        self._env = mock.patch.dict(os.environ, env)
        self._env.start()
        for k in ("BELLEK_VAULT", "YONLENDIRICI_AYAR_DIZINI"):
            os.environ.pop(k, None)
        self.old = vault.init_vault(self.home / "bellek").resolve()
        vcs.init(self.old, NOW)
        (rec,) = vault.write(self.old, [draft("kasa taşıma deneme notu")], now=NOW, turn_id="t")
        vcs.commit(self.old, NOW, "bellek: not")
        self.rec = rec
        self.new = (self.home / "bellek-vault")
        self.proj = self.home / "bellek-projects"
        self.proj.mkdir()
        self._cfg({"vault": str(self.old), "projects": str(self.proj)})

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _cfg(self, d):
        f = self.cfgdir / "bellek" / "config.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(d), encoding="utf-8", newline="")

    def cfg(self):
        return json.loads((self.cfgdir / "bellek" / "config.json").read_text(encoding="utf-8"))

    def put(self, rel, text, base=None):
        p = (base or self.old) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")
        return p

    def pointers(self):
        o = str(self.old)
        unit = self.put(".config/systemd/user/bellek-gece.service",
                        f"[Service]\nWorkingDirectory={o}\nExecStart={o}/bellek night --llm --vault {o}\n", self.home)
        claude = self.put(".claude/settings.json", json.dumps(
            {"hooks": {"SessionStart": [{"hooks": [{"command": f'python3 "{o}/.bellek/motor/bin/bellek" hook --host claude '
                                                               f'--vault "{o}"'}]}]}, "x": str(self.proj)}), self.home)
        tele = self.put(".config/telegram-yonlendirici/ayar.json",
                        json.dumps({"bellek_vault": o, "dizinler": [o, str(self.proj)]}), self.home)
        gece = self.put(".config/bellek/gece.json", json.dumps({"vault": o, "saat": "03:00"}), self.home)
        rc = self.put(".bashrc", f"export BELLEK_VAULT=~/bellek\nalias b='cd ~/bellek-projects'\n", self.home)
        return {"unit": unit, "claude": claude, "tele": tele, "gece": gece, "rc": rc}

    def state(self):
        self.put(".index/git-taban.json", '{"head": "x"}\n')
        self.put(".index/llm_verdicts.json", '{"a": 1}\n')
        self.put(".index/hatalar.json", '[]\n')
        self.put(".index/sessions/s1.json", '{}\n')
        self.put(".bellek/motor.prev/VERSION", "0.77.0\n")
        self.put(".bellek/extra/kurulu.json", "{}\n")
        self.put(".bellek/extra/depo/README.md", "önbellek\n")
        db = self.old / ".index" / "vektor.db"
        c = sqlite3.connect(str(db))
        c.execute("CREATE TABLE v (k TEXT)")
        c.execute("INSERT INTO v VALUES ('x')")
        c.commit()
        c.close()


class Paths(unittest.TestCase):
    def test_rewrite_keeps_sibling_names(self):
        home = Path.home()
        old, new = home / "bellek", home / "bellek-vault"
        txt = f"{old}\n{old}/notes\n{home}/bellek-projects/x\n{old}.json\n~/bellek/bellek doctor\n$HOME/bellek\n"
        out, n = kasa.yol_degistir(txt, old, new)
        self.assertEqual(n, 4)
        self.assertIn(f"{home}/bellek-projects/x", out)
        self.assertIn(f"{old}.json", out)
        self.assertIn("~/bellek-vault/bellek doctor", out)
        self.assertIn("$HOME/bellek-vault", out)
        self.assertNotIn(f"{old}/notes", out)

    def test_engine_repos(self):
        self.assertTrue(kasa.motor_deposu_mu("https://github.com/turkerinal/bellek.git"))
        self.assertTrue(kasa.motor_deposu_mu("git@github.com:turkerinal/bellek-extra.git"))
        self.assertTrue(kasa.motor_deposu_mu("https://github.com/TurkerInal/Bellek"))
        self.assertFalse(kasa.motor_deposu_mu("git@github.com:someone/bellek-vault.git"))
        self.assertFalse(kasa.motor_deposu_mu("/srv/yedek.git"))
        self.assertFalse(kasa.motor_deposu_mu(None))


class Plan(Base):
    def test_dry_run_lists_what_moves_and_what_stays(self):
        self.state()
        ptr = self.pointers()
        p = kasa.plan(self.old)
        self.assertEqual(p["engeller"], [])
        self.assertEqual(p["hedef"], str(self.new.parent.resolve() / "bellek-vault"))
        moved = {d["yol"] for d in p["tasinan_durum"]}
        self.assertEqual(moved, {".index/git-taban.json", ".index/llm_verdicts.json", ".index/vektor.db",
                                 ".bellek/extra/kurulu.json"})
        stays = {e["yol"] for e in p["geride"]}
        for g in (".index/hatalar.json", ".index/sessions", ".bellek/motor.prev", ".bellek/extra/depo"):
            self.assertIn(g, stays)
        self.assertFalse(stays & moved)
        kinds = {i["yol"]: i["tur"] for i in p["isaretciler"]}
        self.assertEqual(kinds[str(ptr["unit"])], "yaz")
        self.assertEqual(kinds[str(ptr["claude"])], "yaz")
        self.assertEqual(kinds[str(ptr["tele"])], "yaz")
        self.assertEqual(kinds[str(ptr["rc"])], "bildir")
        txt = kasa.plan_metni(p)
        self.assertIn("Eski klasörde olduğu gibi kalacaklar", txt)
        self.assertIn(".index/sessions", txt)
        self.assertIn("DOKUNULMAYACAK", txt)
        self.assertFalse(self.new.exists(), "kuru koşu hiçbir şey yazmaz")

    def test_refusals(self):
        self.put("notes/elle.md", "izlenmeyen\n")
        p = kasa.plan(self.old)
        self.assertTrue(any("izlemediği" in e for e in p["engeller"]))
        self.assertEqual(kasa.plan(self.old, izlenmeyen_kalsin=True)["engeller"], [])
        (self.old / "notes/elle.md").unlink()
        (self.old / "AGENTS.md").write_text("değişti\n", encoding="utf-8", newline="")
        self.assertTrue(any("commit edilmemiş" in e for e in kasa.plan(self.old)["engeller"]))
        git(self.old, "checkout", "--", "AGENTS.md")
        self.new.mkdir()
        (self.new / "x").write_text("dolu", encoding="utf-8", newline="")
        self.assertTrue(any("boş değil" in e for e in kasa.plan(self.old)["engeller"]))
        self.assertTrue(any("içinde" in e for e in kasa.plan(self.old, self.old / "alt")["engeller"]))
        self.assertTrue(any("kasası değil" in e for e in kasa.plan(self.tmp)["engeller"]))


class Move(Base):
    def test_move_copies_memory_and_state_leaves_rest_rewrites_pointers(self):
        self.state()
        ptr = self.pointers()
        git(self.old, "remote", "add", "origin", "https://example.com/u/bellek-vault.git")
        git(self.old, "tag", "v-deneme")
        head = git(self.old, "rev-parse", "HEAD").stdout.strip()
        r = kasa.uygula(self.old, None, NOW2)
        new = self.new.resolve()
        self.assertEqual(r["yeni"], str(new))
        self.assertTrue(vault.is_vault(new))
        self.assertEqual(git(new, "rev-parse", "HEAD").stdout.strip(), head)
        self.assertEqual(git(new, "remote", "get-url", "origin").stdout.strip(), "https://example.com/u/bellek-vault.git")
        self.assertIn("v-deneme", git(new, "tag").stdout)
        self.assertEqual(git(new, "status", "--porcelain").stdout, "")
        self.assertTrue((new / self.rec.path).is_file())
        self.assertTrue((new / ".index/git-taban.json").is_file())
        self.assertTrue((new / ".index/llm_verdicts.json").is_file())
        c = sqlite3.connect(str(new / ".index/vektor.db"))
        self.assertEqual(c.execute("SELECT k FROM v").fetchall(), [("x",)])
        c.close()
        for rel in (".index/hatalar.json", ".index/sessions/s1.json", ".bellek/motor.prev", ".bellek/extra/depo"):
            self.assertFalse((new / rel).exists(), rel)
            self.assertTrue((self.old / rel).exists(), f"eski klasörde kalır: {rel}")
        self.assertTrue((self.old / self.rec.path).is_file(), "eski klasörden hiçbir şey silinmez")
        self.assertEqual(kasa.tasindi(self.old)["yeni"], str(new))
        # ayar dosyaları
        self.assertEqual(self.cfg()["vault"], str(new))
        self.assertEqual(self.cfg()["vault_eski"], str(self.old))
        self.assertEqual(self.cfg()["projects"], str(self.proj))
        u = ptr["unit"].read_text(encoding="utf-8")
        self.assertIn(f"--vault {new}", u)
        self.assertNotIn(f"{self.old}/", u)
        cl = json.loads(ptr["claude"].read_text(encoding="utf-8"))
        self.assertIn(str(new / ".bellek/motor/bin/bellek"), cl["hooks"]["SessionStart"][0]["hooks"][0]["command"])
        self.assertEqual(cl["x"], str(self.proj))
        tl = json.loads(ptr["tele"].read_text(encoding="utf-8"))
        self.assertEqual(tl, {"bellek_vault": str(new), "dizinler": [str(new), str(self.proj)]})
        self.assertEqual(json.loads(ptr["gece"].read_text(encoding="utf-8"))["vault"], str(new))
        self.assertIn("BELLEK_VAULT=~/bellek\n", ptr["rc"].read_text(encoding="utf-8"), "kabuk ayarına dokunulmaz")
        j = json.loads(kasa.gunluk_yolu().read_text(encoding="utf-8"))
        self.assertEqual(j["durum"], "tamam")
        for k in j["dosyalar"]:
            self.assertTrue(Path(k["yedek"]).is_file(), k)
        d = kasa.denetle()
        self.assertTrue(d["ok"], d)
        self.assertTrue(any(".bashrc" in b for b in d["bilgiler"]))
        # ikinci kez taşınmaz
        with self.assertRaises(kasa.KasaError):
            kasa.uygula(self.old, self.tmp / "baska", NOW2)

    def test_rollback_brings_new_commits_and_restores_pointers(self):
        ptr = self.pointers()
        before = ptr["unit"].read_text(encoding="utf-8")
        kasa.uygula(self.old, None, NOW2)
        new = self.new.resolve()
        (rec,) = vault.write(new, [draft("taşımadan sonra yazılan not")], now=NOW2, turn_id="t2")
        vcs.commit(new, NOW2, "bellek: yeni yerde not")
        r = kasa.geri(NOW2)
        self.assertEqual(r["kasa"], str(self.old))
        self.assertTrue((self.old / rec.path).is_file(), "yeni kasadaki commit eskiye alındı")
        self.assertEqual(git(self.old, "rev-parse", "HEAD").stdout, git(new, "rev-parse", "HEAD").stdout)
        self.assertEqual(ptr["unit"].read_text(encoding="utf-8"), before)
        self.assertEqual(self.cfg()["vault"], str(self.old))
        self.assertIsNone(kasa.tasindi(self.old))
        self.assertEqual(kasa.tasindi(new)["yeni"], str(self.old))
        self.assertTrue(new.is_dir(), "geri almada da hiçbir klasör silinmez")
        self.assertTrue(kasa.denetle()["ok"])

    def test_rollback_skips_files_changed_after_move(self):
        ptr = self.pointers()
        kasa.uygula(self.old, None, NOW2)
        ptr["claude"].write_text('{"elle": true}', encoding="utf-8", newline="")
        r = kasa.geri(NOW2)
        self.assertTrue(any("settings.json" in x for x in r["elle"]))
        self.assertEqual(ptr["claude"].read_text(encoding="utf-8"), '{"elle": true}')

    def test_moved_vault_refuses_commands_and_silences_hooks(self):
        kasa.uygula(self.old, None, NOW2)
        env = {**os.environ, "PATH": os.environ.get("PATH", "")}
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "status"], capture_output=True, text=True,
                           cwd=str(self.old), env=env, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("taşındı", r.stderr)
        self.assertIn(str(self.new.resolve()), r.stderr)
        self.assertEqual(hook.handle("claude", self.old, {"hook_event_name": "SessionStart"}, None, NOW2), "")
        rep = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(self.old, rep)
        self.assertTrue(any("taşındı" in e for e in rep["errors"]))

    def test_cli_moves_without_prompt(self):
        """S-130: `kasa tasi` onay sormaz (TASI yok); `--kuru` yalnız planı gösterir."""
        env = {**os.environ}
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi", "--kuru"], capture_output=True,
                           text=True, cwd=str(self.old), env=env, timeout=120)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Eski klasörde olduğu gibi kalacaklar", r.stdout)
        self.assertFalse(self.new.exists())
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi"], capture_output=True,
                           text=True, cwd=str(self.old), env=env, timeout=300, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(vault.is_vault(self.new))
        self.assertEqual(kasa.tasindi(self.old)["yeni"], str(self.new.resolve()))


class Otomatik(Base):
    """S-130: eski varsayılan `~/bellek` kasası kurulum/güncellemede sorusuz taşınır; riskte ertelenir."""

    def test_candidate_rules(self):
        self.assertEqual(kasa.otomatik_aday(self.old), (True, ""))
        with mock.patch.dict(os.environ, {"BELLEK_KASA_OTO": "0"}):
            self.assertFalse(kasa.otomatik_aday(self.old)[0])
        baska = vault.init_vault(self.tmp / "baska").resolve()
        self.assertFalse(kasa.otomatik_aday(baska)[0], "yalnız eski varsayılan yol")
        self._cfg({"vault": str(baska)})
        self.assertIn("config.json", kasa.otomatik_aday(self.old)[1])

    def test_auto_move_defers_when_risky_and_moves_when_clean(self):
        (self.old / "AGENTS.md").write_text("değişti\n", encoding="utf-8", newline="")
        r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "ertelendi")
        self.assertFalse(self.new.exists())
        self.assertIsNone(kasa.tasindi(self.old))
        git(self.old, "checkout", "--", "AGENTS.md")
        r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "tasindi", r)
        self.assertTrue(kasa.tasindi(self.old)["otomatik"])
        self.assertEqual(kasa.otomatik_tasi(self.old, NOW2)["durum"], "gerek_yok")

    def test_rolled_back_move_is_not_repeated(self):
        kasa.uygula(self.old, None, NOW2)
        kasa.geri(NOW2)
        self.assertIn("geri alınmış", kasa.otomatik_aday(self.old)[1])


    def test_index_maps_old_vault_paths(self):
        from bellek import index
        kasa.uygula(self.old, None, NOW2)
        new = self.new.resolve()
        p = index.resolve_file_ref(new, str(self.old / "AGENTS.md"), remap=True)
        self.assertEqual(p, new / "AGENTS.md")
        q = index.resolve_file_ref(new, str(self.proj / "x.md"), remap=True)
        self.assertEqual(q, self.proj / "x.md")


class Protection(Base):
    def test_sync_refuses_engine_remote(self):
        git(self.old, "remote", "add", "origin", "https://github.com/turkerinal/bellek.git")
        with self.assertRaises(senkron.SyncError) as cm:
            senkron.run(self.old, NOW, kontrol=True)
        self.assertIn("motorunun kendi deposu", str(cm.exception))
        gz = senkron.gizlilik_karari(self.old, "https://github.com/turkerinal/bellek.git", NOW)
        self.assertFalse(gz["ok"])
        self.assertTrue(gz["motor_deposu"])
        rep = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(self.old, rep)
        self.assertTrue(any("motorunun kendi" in e for e in rep["errors"]), rep)
        self.assertIn("kasa_adi", rep["info"])

    def test_vault_trace(self):
        self.assertIsNotNone(kasa.kasa_izi(self.old))
        d = self.tmp / "kod"
        d.mkdir()
        git(d, "init", "-q")
        (d / "app.py").write_text("print(1)\n", encoding="utf-8", newline="")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "x")
        self.assertIsNone(kasa.kasa_izi(d))
        (d / "policy.json").write_text("{}\n", encoding="utf-8", newline="")
        (d / "notes/2026/01").mkdir(parents=True)
        (d / "notes/2026/01/a.md").write_text("x\n", encoding="utf-8", newline="")
        git(d, "add", "-A")
        git(d, "commit", "-qm", "y")
        self.assertIn("policy.json", kasa.kasa_izi(d))

    def test_pushgate_blocks_vault_like_repo_to_public(self):
        d = self.tmp / "kopya"
        subprocess.run(["git", "clone", "-q", str(self.old), str(d)], check=True, capture_output=True)
        git(d, "remote", "set-url", "origin", "https://github.com/someone/notlar.git")
        with mock.patch.object(pushgate, "visibility", return_value="public"):
            why = pushgate.check(f"git -C {d} push origin HEAD", str(self.tmp), None)
        self.assertIsNotNone(why)
        self.assertIn("personal bellek vault", why)
        with mock.patch.object(pushgate, "visibility", return_value="private"):
            self.assertIsNone(pushgate.check(f"git -C {d} push origin HEAD", str(self.tmp), None))

    def test_release_scan_flags_vault_files(self):
        spec = importlib.util.spec_from_file_location("yayin_gizlilik", REPO / "scripts" / "yayin_gizlilik.py")
        yg = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(yg)
        self.assertIsNotNone(yg.kasa_izi([".bellek-vault", "README.md"]))
        self.assertIsNotNone(yg.kasa_izi(["policy.json", "notes/2026/11/a.md"]))
        self.assertIsNone(yg.kasa_izi(["bellek/cli.py", "tests/fixtures/notes/2026/a.md", "policy.json"]))
        self.assertIsNone(yg.kasa_izi([f for f in subprocess.run(
            ["git", "-C", str(REPO), "ls-files"], capture_output=True, text=True).stdout.splitlines()]),
            "motor deposunun kendisi temiz")


if __name__ == "__main__":
    unittest.main()
