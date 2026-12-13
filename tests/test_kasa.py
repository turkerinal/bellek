"""S-129 / S-130: kasa klasörü `~/bellek-vault`, eski `~/bellek`'ten seçici, otomatik ve geri alınabilir taşıma,
motor deposu ve kasa izi korumaları."""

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
            "BELLEK_GUNCELLEME": "0", "BELLEK_SYSTEMCTL": "0"}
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
        for k in ("BELLEK_VAULT", "YONLENDIRICI_AYAR_DIZINI", "BELLEK_SERVIS_AYAR"):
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
        """S-130: `kasa tasi` onay sormaz (TASI yok); `--kuru` yalnız planı gösterir. S-131: taşıma doğrulanınca
        eski klasör silinir; `--eski-kalsin` bırakır."""
        env = {**os.environ}
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi", "--kuru"], capture_output=True,
                           text=True, cwd=str(self.old), env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Eski klasörde olduğu gibi kalacaklar", r.stdout)
        self.assertFalse(self.new.exists())
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi", "--eski-kalsin"],
                           capture_output=True, text=True, cwd=str(self.old), env=env, timeout=300,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("taşındı:", r.stdout)
        self.assertTrue(vault.is_vault(self.new))
        self.assertEqual(kasa.tasindi(self.old)["yeni"], str(self.new.resolve()))
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "temizle"], capture_output=True,
                           text=True, cwd=str(self.new), env=env, timeout=300, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("silindi", r.stdout)
        self.assertFalse(self.old.exists())
        self.assertTrue((self.new / self.rec.path).is_file())

    def test_cli_move_deletes_old_folder(self):
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi"], capture_output=True,
                           text=True, cwd=str(self.old), env={**os.environ}, timeout=300, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("doğrulandıktan sonra silindi", r.stdout)
        self.assertFalse(self.old.exists())
        self.assertTrue((self.new / self.rec.path).is_file())


class EskiSilme(Base):
    """S-131: taşıma doğrulanınca eski klasör silinir; yeni kasada olmayan bir şey varsa silme ertelenir."""

    def tasi(self):
        kasa.uygula(self.old, None, NOW2)
        return self.new.resolve()

    def assert_kaldi(self, r, parca):
        self.assertEqual(r["durum"], "ertelendi", r)
        self.assertIn(parca, r["neden"])
        self.assertTrue(vault.is_vault(self.old), "eski klasöre dokunulmaz")
        self.assertTrue((self.old / self.rec.path).is_file())

    def test_deletes_old_after_verified_move(self):
        self.state()
        self.pointers()
        new = self.tasi()
        self.assertTrue(kasa.temizlik_gerekli())
        r = kasa.eski_sil(NOW2)
        self.assertEqual(r["durum"], "silindi", r)
        self.assertFalse(self.old.exists())
        self.assertEqual(list(self.home.glob(".bellek.siliniyor-*")), [], "geçici kopya kalmaz")
        self.assertIn(".index/sessions", r["silinen"])
        self.assertTrue((new / self.rec.path).is_file())
        self.assertTrue((new / ".index/llm_verdicts.json").is_file())
        d = kasa.denetle()
        self.assertTrue(d["ok"], d)
        self.assertTrue(any("silindi" in b for b in d["bilgiler"]))
        self.assertFalse(kasa.temizlik_gerekli())
        self.assertEqual(kasa.yeni_yer(self.old), new)
        self.assertEqual(kasa.eski_sil(NOW2)["durum"], "gerek_yok")
        with self.assertRaises(kasa.KasaError) as cm:
            kasa.geri(NOW2)
        self.assertIn("silindi", str(cm.exception))

    def test_untracked_or_changed_file_in_old_defers(self):
        self.tasi()
        self.put("notes/elle.md", "taşınmadı\n")
        self.assert_kaldi(kasa.eski_sil(NOW2), "izlemediği")
        (self.old / "notes/elle.md").unlink()
        (self.old / "AGENTS.md").write_text("eskide değişti\n", encoding="utf-8", newline="")
        self.assert_kaldi(kasa.eski_sil(NOW2), "değişen")
        git(self.old, "checkout", "--", "AGENTS.md")
        self.assertEqual(kasa.eski_sil(NOW2)["durum"], "silindi")

    def test_deferral_reason_is_recorded_and_shown(self):
        """0.81.1: ertelenen silmenin nedeni günlüğe yazılır; `denetle` ve `doctor` onu gösterir (eski motordan
        çalışan bir `update` alt sürecin çıktısını göstermez)."""
        new = self.tasi()
        self.put("notes/elle.md", "taşınmadı\n")
        self.assert_kaldi(kasa.eski_sil(NOW2), "izlemediği")
        d = kasa.denetle()
        satir = [b for b in d["bilgiler"] if "henüz duruyor" in b]
        self.assertEqual(len(satir), 1, d)
        self.assertIn("izlemediği", satir[0])
        self.assertIn(NOW2, satir[0])
        report = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(new, report)
        self.assertIn("izlemediği", report["info"]["eski_kasa"])
        (self.old / "notes/elle.md").unlink()
        self.assertEqual(kasa.eski_sil(NOW2)["durum"], "silindi")
        self.assertFalse(any("henüz duruyor" in b for b in kasa.denetle()["bilgiler"]))

    def test_log_lines_of_a_session_left_in_old_go_to_new(self):
        """0.81.1: eski klasörde açık kalan oturumun günlük ve sayaç satırları eski klasörü değiştirmez (silmeyi
        ertelemezdi), yeni kasaya eklenir; yeni kasa sağlam değilse satır düşer."""
        from bellek import audit
        self.assertEqual(audit._TASINDI, kasa.TASINDI)
        new = self.tasi()
        audit.count(self.old, NOW2, "lock_timeout", event="PreToolUse", host="claude")
        audit.log_event(self.old, NOW2, {"turn_id": "t", "op": "gate", "id": "-", "path": "-",
                                         "content_hash": "-", "policy_sha256": "-"})
        self.assertEqual(git(self.old, "status", "--porcelain", "--", "log").stdout.strip(), "", "eski klasör değişmez")
        self.assertIn("lock_timeout", (new / "log/counters.jsonl").read_text(encoding="utf-8"))
        self.assertIn('"op": "gate"', (new / f"log/{NOW2[:10]}.jsonl").read_text(encoding="utf-8"))
        self.assertEqual(kasa.eski_sil(NOW2)["durum"], "silindi")

    def test_log_line_dropped_when_new_vault_is_gone(self):
        from bellek import audit
        new = self.tasi()
        (new / ".bellek-vault").unlink()
        audit.count(self.old, NOW2, "lock_timeout", event="PreToolUse", host="claude")
        self.assertEqual(git(self.old, "status", "--porcelain", "--", "log").stdout.strip(), "")
        self.assertFalse((new / "log/counters.jsonl").exists()
                         and "lock_timeout" in (new / "log/counters.jsonl").read_text(encoding="utf-8"))

    def test_commit_only_in_old_defers(self):
        self.tasi()
        self.put("notes/eskide.md", "yalnız eskide\n")
        git(self.old, "add", "notes/eskide.md")
        git(self.old, "commit", "-qm", "eskide commit")
        self.assert_kaldi(kasa.eski_sil(NOW2), "yeni kasa")

    def test_stash_and_user_ignored_files_defer(self):
        self.tasi()
        (self.old / "AGENTS.md").write_text("saklı\n", encoding="utf-8", newline="")
        git(self.old, "stash", "-q")
        self.assert_kaldi(kasa.eski_sil(NOW2), "stash")
        git(self.old, "stash", "drop", "-q")
        (self.old / ".git/info").mkdir(exist_ok=True)
        (self.old / ".git/info/exclude").write_text("ozel/\n", encoding="utf-8", newline="")
        self.put("ozel/anahtar.txt", "kullanıcının yok saydığı dosya\n")
        self.assert_kaldi(kasa.eski_sil(NOW2), "yok sayılan")
        shutil.rmtree(self.old / "ozel")
        self.put("notes/x.md.bak.1", "motor yedeği\n")
        self.put(".index/hatalar.json", "[]\n")
        self.assertEqual(kasa.eski_sil(NOW2)["durum"], "silindi")

    def test_failed_check_or_opt_out_keeps_old(self):
        ptr = self.pointers()
        self.tasi()
        ptr["unit"].write_text(f"ExecStart={self.old}/bellek night\n", encoding="utf-8", newline="")
        self.assert_kaldi(kasa.eski_sil(NOW2), "denetim")
        ptr["unit"].write_text("ExecStart=x\n", encoding="utf-8", newline="")
        with mock.patch.dict(os.environ, {"BELLEK_KASA_ESKI_KALSIN": "1"}):
            self.assertEqual(kasa.eski_sil(NOW2)["durum"], "gerek_yok")
            self.assertFalse(kasa.temizlik_gerekli())
        self.assertTrue(self.old.is_dir())

    def test_process_in_old_folder_defers(self):
        self.tasi()
        with mock.patch.object(kasa, "kullanan_surecler", return_value=["opencode (pid 42)"]):
            self.assert_kaldi(kasa.eski_sil(NOW2), "opencode")
        if not Path("/proc/self/cwd").exists():
            self.skipTest("/proc yok")
        # Kardeş süreçler (aynı komut hattı) sayılmaz; bağımsız bir süreç (torun) sayılır.
        p = subprocess.Popen(["sh", "-c", "sleep 60; true"], cwd=str(self.old), start_new_session=True)
        try:
            for _ in range(50):
                bulunan = kasa.kullanan_surecler(self.old)
                if bulunan:
                    break
                import time
                time.sleep(0.1)
            self.assertTrue(any("sleep" in x for x in bulunan), bulunan)
            self.assertFalse(any(f"pid {p.pid}" in x for x in bulunan), "doğrudan çocuk kardeş sayılır")
        finally:
            import signal
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()
        self.assertEqual(kasa.kullanan_surecler(self.new), [], "bu sürecin kendisi sayılmaz")

    def test_rename_failure_changes_nothing_and_half_delete_resumes(self):
        self.tasi()
        with mock.patch.object(kasa.os, "rename", side_effect=PermissionError("kullanımda")):
            self.assert_kaldi(kasa.eski_sil(NOW2), "yeniden adlandırılamadı")
        self.assertNotIn("eski_cop", kasa._gunluk_oku())
        from bellek import _io
        with mock.patch.object(_io, "rmtree"):
            r = kasa.eski_sil(NOW2)
        self.assertEqual(r["durum"], "yarida", r)
        self.assertFalse(self.old.exists())
        cop = Path(r["cop"])
        self.assertTrue(cop.is_dir())
        self.assertTrue(kasa.temizlik_gerekli())
        r = kasa.eski_sil(NOW2)
        self.assertEqual(r["durum"], "silindi", r)
        self.assertFalse(cop.exists())

    def test_update_and_setup_helper_cleans_pending_old_folder(self):
        from bellek import cli
        new = self.tasi()
        rep = {"errors": [], "warnings": [], "info": {}}
        kasa.doktor(new, rep)
        self.assertIn("eski_kasa", rep["info"])
        baska = vault.init_vault(self.tmp / "baska").resolve()
        self.assertIsNone(cli._kasa_eski_temizle(baska), "başka kasanın güncellemesi dokunmaz")
        self.assertTrue(self.old.is_dir())
        r = cli._kasa_eski_temizle(new)
        self.assertEqual(r["durum"], "silindi", r)
        self.assertFalse(self.old.exists())
        self.assertIsNone(cli._kasa_eski_temizle(new))

    def test_setup_on_old_folder_moves_and_deletes(self):
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "setup", "--projects", str(self.proj),
                            "--no-vektor", "--no-gece", "--no-openchamber"], capture_output=True, text=True,
                           cwd=str(self.tmp), env={**os.environ}, timeout=600, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stdout[-800:] + r.stderr[-800:])
        self.assertIn("otomatik taşındı", r.stdout)
        self.assertIn("doğrulandıktan sonra silindi", r.stdout)
        self.assertFalse(self.old.exists())
        self.assertTrue((self.new / self.rec.path).is_file())

    def test_shared_step_of_older_updates_cleans_pending_old(self):
        """0.79/0.80 `update`'inin yeni motorla son çalıştırdığı `ortak --uygula` bekleyen eski klasörü siler."""
        new = self.tasi()
        env = {**os.environ, "BELLEK_ORTAK": ""}
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "ortak", "--uygula", "--json", "--vault",
                            str(self.old)], capture_output=True, text=True, cwd=str(self.tmp), env=env, timeout=300)
        self.assertTrue(self.old.is_dir(), "eski kasa adına çağrıldığında silmez")
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "ortak", "--uygula", "--json", "--vault",
                            str(new)], capture_output=True, text=True, cwd=str(self.tmp), env=env, timeout=300)
        self.assertEqual(json.loads(r.stdout)["kasa_eski"]["durum"], "silindi", r.stdout + r.stderr)
        self.assertFalse(self.old.exists())

    def test_update_finds_new_place_after_old_is_gone(self):
        new = self.tasi()
        kasa.eski_sil(NOW2)
        self.assertEqual(kasa.yeni_yer(self.old), new)
        self.assertIsNone(kasa.yeni_yer(new))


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


class AutoMove(Base):
    """S-130 / S-131: eski `~/bellek` kasasının kurulum ve güncelleme akışında sorusuz ve güvenli taşınması; eski geliştirme
    kopyasından kurtarılan ek sınamalar."""

    def test_otomatik_tasi_moves_legacy_vault_without_prompt(self):
        self.state()
        ptr = self.pointers()
        r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "tasindi", r)
        new = self.new.resolve()
        self.assertEqual(r["yeni"], str(new))
        self.assertTrue(vault.is_vault(new))
        self.assertTrue((new / self.rec.path).is_file())
        self.assertTrue((self.old / self.rec.path).is_file(), "eski klasör silinmez")
        t = kasa.tasindi(self.old)
        self.assertEqual(t["yeni"], str(new))
        self.assertTrue(t.get("otomatik"))
        self.assertEqual(self.cfg()["vault"], str(new))
        self.assertEqual(self.cfg()["vault_eski"], str(self.old))
        self.assertIn(f"--vault {new}", ptr["unit"].read_text(encoding="utf-8"))
        j = json.loads(kasa.gunluk_yolu().read_text(encoding="utf-8"))
        self.assertTrue(j.get("otomatik"))
        self.assertTrue(kasa.denetle()["ok"])
        # İkinci çağrı sessizce atlar (eşgüçlü).
        r2 = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r2["durum"], "gerek_yok")

    def test_otomatik_tasi_skips_custom_path_and_other_config_vault(self):
        custom = vault.init_vault(self.tmp / "ozel-kasa").resolve()
        vcs.init(custom, NOW)
        r = kasa.otomatik_tasi(custom, NOW2)
        self.assertEqual(r["durum"], "gerek_yok")
        self.assertFalse(self.new.exists())
        self._cfg({"vault": str(custom), "projects": str(self.proj)})
        r2 = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r2["durum"], "gerek_yok")
        self.assertIn("başka bir kasayı", r2["neden"])
        self.assertFalse(self.new.exists())

    def test_otomatik_tasi_respects_env_opt_out(self):
        with mock.patch.dict(os.environ, {"BELLEK_KASA_OTO": "0"}):
            r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "gerek_yok")
        self.assertIn("BELLEK_KASA_OTO=0", r["neden"])
        self.assertFalse(self.new.exists())

    def test_otomatik_tasi_respects_user_rollback(self):
        r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "tasindi")
        kasa.geri(NOW2)
        self.assertIsNone(kasa.tasindi(self.old))
        self.assertEqual(self.cfg()["vault"], str(self.old))
        # Geri alındıktan sonra otomatik geçiş kullanıcı kararını ezmez.
        r2 = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r2["durum"], "gerek_yok")
        self.assertIn("geri alınmış", r2["neden"])
        self.assertIsNone(kasa.tasindi(self.old))

    def test_otomatik_tasi_defers_safely_on_blockers(self):
        # İzlenmeyen dosya sessizce bırakılmaz; otomatik taşıma ertelenir.
        untracked = self.put("notes/elle-not.md", "veri kaybolmasın\n")
        r = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r["durum"], "ertelendi")
        self.assertFalse(self.new.exists())
        self.assertIsNone(kasa.tasindi(self.old))
        untracked.unlink()
        # Commit edilmemiş değişiklik: ertelenir.
        orig = (self.old / "AGENTS.md").read_text(encoding="utf-8")
        (self.old / "AGENTS.md").write_text(orig + "\ndeğişti\n", encoding="utf-8", newline="")
        r2 = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r2["durum"], "ertelendi")
        self.assertFalse(self.new.exists())
        git(self.old, "checkout", "--", "AGENTS.md")
        # Dolu hedef: üzerine yazılmaz, ertelenir.
        self.new.mkdir()
        (self.new / "dolu.txt").write_text("x\n", encoding="utf-8", newline="")
        r3 = kasa.otomatik_tasi(self.old, NOW2)
        self.assertEqual(r3["durum"], "ertelendi")
        self.assertIn("boş değil", r3["neden"])
        self.assertIsNone(kasa.tasindi(self.old))

    def test_cli_oto_flag_and_idempotency(self):
        env = {**os.environ}
        r = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi", "--oto", "--json",
                            "--vault", str(self.old)], capture_output=True, text=True, cwd=str(self.home),
                           env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertEqual(d["durum"], "tasindi")
        self.assertEqual(d["yeni"], str(self.new.resolve()))
        r2 = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "kasa", "tasi", "--oto", "--json",
                             "--vault", str(self.old)], capture_output=True, text=True, cwd=str(self.home),
                            env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertEqual(json.loads(r2.stdout)["durum"], "gerek_yok")

    def test_update_triggers_auto_move_and_check_is_readonly(self):
        from bellek.hosts import install
        install.setup(self.old, ("claude",))
        vcs.commit(self.old, NOW, "bellek: kurulum", trusted=vcs.ENGINE_WRITES)
        ptr = self.pointers()
        env = {**os.environ, "BELLEK_OPENCHAMBER": "0", "BELLEK_ORTAK": "0"}
        # `--check` salt okunurdur: kasayı taşımaz.
        rc = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "update", "--check", "--from", str(REPO),
                             "--vault", str(self.old)], capture_output=True, text=True, cwd=str(self.old),
                            env=env, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertFalse(self.new.exists())
        # Gerçek `update`: motoru gömer, commit eder, eski `~/bellek` kasasını otomatik taşır.
        ru = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "update", "--from", str(REPO),
                             "--vault", str(self.old)], capture_output=True, text=True, cwd=str(self.old),
                            env=env, timeout=180, stdin=subprocess.DEVNULL)
        self.assertEqual(ru.returncode, 0, f"out={ru.stdout}\nerr={ru.stderr}")
        self.assertIn("otomatik taşındı", ru.stdout)
        new = self.new.resolve()
        self.assertTrue(vault.is_vault(new))
        self.assertTrue((new / self.rec.path).is_file())
        # S-131: taşıma doğrulanınca eski klasör silinir; yeni yer günlükten bulunur.
        self.assertFalse(self.old.exists(), "eski klasör doğrulanınca silinir")
        self.assertEqual(kasa.yeni_yer(self.old), new)
        self.assertEqual(self.cfg()["vault"], str(new))
        self.assertIn(f"--vault {new}", ptr["unit"].read_text(encoding="utf-8"))
        self.assertTrue(kasa.denetle()["ok"])
        # Eski klasör silindiği için geri alma reddedilir.
        with self.assertRaises(kasa.KasaError) as cm:
            kasa.geri(NOW2)
        self.assertIn("silindi", str(cm.exception))

    def test_update_defers_auto_move_safely_when_target_nonempty(self):
        from bellek.hosts import install
        install.setup(self.old, ("claude",))
        vcs.commit(self.old, NOW, "bellek: kurulum", trusted=vcs.ENGINE_WRITES)
        self.new.mkdir()
        (self.new / "var.txt").write_text("dolu\n", encoding="utf-8", newline="")
        env = {**os.environ, "BELLEK_OPENCHAMBER": "0", "BELLEK_ORTAK": "0"}
        ru = subprocess.run([sys.executable, str(REPO / "bin/bellek"), "update", "--from", str(REPO),
                             "--vault", str(self.old)], capture_output=True, text=True, cwd=str(self.old),
                            env=env, timeout=180, stdin=subprocess.DEVNULL)
        self.assertEqual(ru.returncode, 0, f"out={ru.stdout}\nerr={ru.stderr}")
        self.assertIn("otomatik taşıma ertelendi", ru.stdout)
        self.assertIsNone(kasa.tasindi(self.old))
        self.assertEqual((self.new / "var.txt").read_text(encoding="utf-8"), "dolu\n")

    def test_guncelleme_uygula_follows_moved_vault_for_doctor(self):
        from bellek import guncelleme
        src = self.tmp / "src"
        (src / ".git").mkdir(parents=True)
        (self.old / ".bellek" / "motor").mkdir(parents=True, exist_ok=True)
        (self.old / ".bellek" / "motor" / "SOURCE").write_text(f"{src}\n", encoding="utf-8", newline="")
        calls = []

        def fake_run(cmd, **kw):
            calls.append((cmd, kw.get("cwd")))
            if "remote" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="origin\n", stderr="")
            if "tag" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="v0.80.0\n", stderr="")
            if "cat-file" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="commit\n", stderr="")
            if "rev-parse" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout="a" * 40 + "\n", stderr="")
            if "update" in cmd:
                # `update` adımı eski kasayı yeni yere taşıdı (simülasyon).
                (self.new / ".bellek" / "motor" / "bin").mkdir(parents=True, exist_ok=True)
                (self.new / ".bellek" / "motor" / "bin" / "bellek").write_text("#!/bin/sh\n", encoding="utf-8",
                                                                               newline="")
                (self.old / kasa.TASINDI).write_text(json.dumps({"yeni": str(self.new.resolve()), "otomatik": True}),
                                                     encoding="utf-8", newline="")
                return subprocess.CompletedProcess(cmd, 0, stdout="updated\n", stderr="")
            return subprocess.CompletedProcess(cmd, 0, stdout="TAMAM\n", stderr="")

        with mock.patch.dict(os.environ, {"BELLEK_GUNCELLEME_IMZA_ZORUNLU": ""}):
            res = guncelleme.uygula(self.old, run=fake_run)
        self.assertTrue(res["tamam"], res)
        self.assertEqual(res.get("kasa_yeni"), str(self.new.resolve()))
        doc_cmd, doc_cwd = calls[-1]
        self.assertEqual(doc_cmd[-3:], ["doctor", "--vault", str(self.new.resolve())])
        self.assertEqual(doc_cwd, str(self.new.resolve()))
        self.assertEqual(Path(doc_cmd[1]), self.new.resolve() / ".bellek" / "motor" / "bin" / "bellek")

    def test_git_config_temiz_ve_ek_isaretciler_cevrilir(self):
        dal = git(self.old, "symbolic-ref", "--short", "HEAD").stdout.strip()
        git(self.old, "remote", "add", "origin", "https://example.invalid/ozel/kasa.git")
        git(self.old, "config", f"branch.{dal}.remote", "origin")
        git(self.old, "config", f"branch.{dal}.merge", f"refs/heads/{dal}")
        servis_ayar = self.put(".config/bellek-servis/ayar.json",
                               json.dumps({"vault": str(self.old)}), self.home)
        asistan_md = self.put(".config/opencode/agents/asistan.md",
                              f"dizin: {self.old}\n", self.home)

        kasa.uygula(self.old, self.new, NOW, otomatik=True)

        cfg_text = (self.new / ".git" / "config").read_text(encoding="utf-8")
        self.assertNotIn("bellek-tasima-kaynak", cfg_text)
        remotes = git(self.new, "config", "--get-all", f"branch.{dal}.remote").stdout.splitlines()
        self.assertEqual(remotes, ["origin"])
        merges = git(self.new, "config", "--get-all", f"branch.{dal}.merge").stdout.splitlines()
        self.assertEqual(merges, [f"refs/heads/{dal}"])
        filemodes = git(self.new, "config", "--get-all", "core.filemode").stdout.splitlines()
        self.assertLessEqual(len(filemodes), 1)

        self.assertEqual(json.loads(servis_ayar.read_text(encoding="utf-8"))["vault"], str(self.new.resolve()))
        self.assertEqual(asistan_md.read_text(encoding="utf-8"), f"dizin: {self.new.resolve()}\n")
        self.assertEqual(kasa.eski_satirlar(asistan_md.read_text(encoding="utf-8"), self.old), [])


class ServisTazeleKorumasi(unittest.TestCase):
    """BELLEK_SYSTEMCTL=0 iken gerçek `systemctl --user` hiç çağrılmaz (canlı Telegram servisi korunur)."""

    def test_systemctl_kapaliyken_cagrilmaz(self):
        kayit = [{"yol": "/x/.config/systemd/user/bellek-gece.service", "ne": "systemd birimi"},
                 {"yol": "/x/.config/telegram-yonlendirici/ayar.json", "ne": "Telegram yönlendirici ayarı"}]
        with mock.patch.dict(os.environ, {"BELLEK_SYSTEMCTL": "0"}), \
                mock.patch("bellek.gece.systemd_user_dir", return_value=Path("/x/.config/systemd/user")), \
                mock.patch.object(kasa.shutil, "which", return_value="/usr/bin/systemctl"), \
                mock.patch.object(kasa.subprocess, "run") as run:
            kasa._servisleri_tazele(kayit)
        run.assert_not_called()

    def test_systemctl_acikken_cagrilir(self):
        kayit = [{"yol": "/x/.config/telegram-yonlendirici/ayar.json", "ne": "Telegram yönlendirici ayarı"}]
        env = {k: v for k, v in os.environ.items() if k != "BELLEK_SYSTEMCTL"}
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("bellek.gece.systemd_user_dir", return_value=Path("/x/.config/systemd/user")), \
                mock.patch.object(kasa.shutil, "which", return_value="/usr/bin/systemctl"), \
                mock.patch.object(kasa.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            kasa._servisleri_tazele(kayit)
        run.assert_called_once()
        self.assertIn("try-restart", run.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
