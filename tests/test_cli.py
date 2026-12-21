"""CLI uçtan uca: gerçek süreç, gerçek çıkış kodları, JSON çıktı sözleşmesi."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from .helpers import VaultCase

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


class Cli(VaultCase):
    def run_cli(self, *args, code=0, json_out=False):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])], capture_output=True,
                           text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout

    def test_recall_empty_results_guide_the_user(self):
        from .helpers import draft
        self.w(draft("Bakır ada iskelesi cuma günleri kapalı."))
        for query, options, hint in (
            ("...", [], "kelime yazın"),
            ("zümrüt", [], "Başka bir kelime"),
            ("Meteoroloji tahmin çizelgesi (Bakır Ada)", [], "daha açık"),
            ("Bakır ada", ["--limit", "0"], "--limit"),
        ):
            with self.subTest(query=query):
                out = self.run_cli("recall", query, "--no-vector", *options)
                self.assertIn(hint, out)
                self.assertEqual(len(out.splitlines()), 1)
        self.assertIn("no_candidates", self.run_cli("recall", "zümrüt", "--no-vector", "--explain"))
        data = self.run_cli("recall", "zümrüt", "--no-vector", json_out=True)
        self.assertEqual((data["hits"], data["reason"]), ([], "no_candidates"))

    def test_full_lifecycle(self):
        out = self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2222.", "--source-type", "tool", "--ref", "cli:1",
                           "--entity", "sunucu", "--attribute", "port", "--tag", "ssh", json_out=True)
        a = out[0]["id"]
        b = self.run_cli("write", "--kind", "fact", "--text", "Sunucu portu 2200.", "--source-type", "tool", "--ref", "cli:2",
                         "--entity", "sunucu", "--attribute", "port", json_out=True)[0]
        self.assertEqual(b["superseded"], [a])
        rec = self.run_cli("recall", "sunucu portu", json_out=True)
        self.assertEqual([h["id"] for h in rec["hits"]], [b["id"]])
        self.assertEqual(rec["candidates"], rec["returned"] + rec["omitted"])
        show = self.run_cli("show", a, json_out=True)
        self.assertEqual(show["derived"]["state"], "superseded")
        self.assertEqual(show["derived"]["superseded_by"], [b["id"]])
        self.run_cli("dispute", b["id"], "--reason", "yanlış ölçüm")
        self.assertEqual(self.run_cli("show", a, json_out=True)["derived"]["state"], "active")
        self.run_cli("restore", b["id"], "--reason", "doğruymuş")
        self.assertEqual(self.run_cli("show", b["id"], json_out=True)["derived"]["state"], "active")
        old = self.run_cli("recall", "sunucu portu", "--as-of", "2000-01-01T00:00:00Z", json_out=True)
        self.assertEqual(old["hits"], [])

    def _user_write(self, text, quote, *extra, code=0):
        return self.run_cli("write", "--kind", "preference", "--text", text, "--source-type", "user", "--authored-by", "user",
                            "--quote", quote, *extra, code=code, json_out=True)

    def test_user_authorship_quote_rules(self):
        from bellek import session
        from bellek.hosts import hook
        hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "cli-s1",
                                          "prompt": "bugün hava güzel; bundan sonra bana üstadım de"}, None, "2026-11-12T12:00:00Z")
        key = session.session_key("cli-s1")
        # S-165: doğrulanamayan kullanıcı alıntısı reddedilmez, kayıt AJAN kaydına düşer (kullanıcı beyanı sayılmaz).
        def ajan_mi(res):
            self.assertEqual(res["status"], "written", res)
            txt = (self.root / res["path"]).read_text(encoding="utf-8")
            self.assertIn("\"authored_by\": \"agent\"", txt)
            self.assertIn("\"type\": \"tool\"", txt)
        # Saldırı: tek kelimelik alıntıyla söylenmemiş iddia.
        ajan_mi(self._user_write("Kullanıcı yarın İstanbul'a taşınıyor.", "hava", "--ref", f"oturum:{key}")[0])
        # Saldırı: gerçek söz ama metinle ilgisiz.
        ajan_mi(self._user_write("Kullanıcı yarın Ankara'ya taşınıyor.", "bana üstadım de", "--ref", f"oturum:{key}")[0])
        # Saldırı: var olmayan oturum.
        ajan_mi(self._user_write("Kullanıcıya efendi diye hitap edilir.", "bana üstadım de", "--ref", "x",
                                 "--session", "000000000000")[0])
        # Meşru: ref'teki oturum, --session ile ve hiç oturum verilmeden (etkin oturum).
        (ok,) = self._user_write("Kullanıcıya üstadım diye hitap edilir.", "bana üstadım de", "--ref", f"oturum:{key}")
        self.assertEqual(ok["status"], "written", ok)
        (ok,) = self._user_write("Hitap: üstadım.", "bana üstadım de", "--ref", "konusma", "--session", key)
        self.assertEqual(ok["status"], "written", ok)
        (ok,) = self._user_write("Üstadım diye hitap tercih edilir.", "bana üstadım de", "--ref", "konusma")
        self.assertEqual(ok["status"], "written", ok)

    def test_exit_codes(self):
        self.run_cli("write", "--kind", "fact", "--text", "x y z", "--source-type", "tool", "--ref", "", code=3)
        self.run_cli("write", "--kind", "uydurma", "--text", "x", "--source-type", "tool", "--ref", "a", code=2)
        self.run_cli("show", "2026-01-01-yok", code=1)

    def test_tasks_receipt_recap_views_prefs(self):
        self.run_cli("task", "add", "Fixture yaz", "--due", "2026-11-01", "--owner", "ajan", "--strict")
        tid = self.run_cli("task", "list", json_out=True)[0]["id"]
        self.run_cli("task", "set", tid, "--state", "blocked")
        tid2 = self.run_cli("task", "list", json_out=True)[0]["id"]
        self.run_cli("task", "done", tid2, code=3)
        self.run_cli("task", "done", tid2, "--evidence", "README.md")
        self.assertEqual(self.run_cli("task", "list", json_out=True), [])
        self.assertEqual(self.run_cli("task", "list", "--all", json_out=True)[0]["task_state"], "done")
        (self.root / "x.py").write_text("print(1)\n", encoding="utf-8", newline="")
        self.run_cli("write", "--kind", "episode", "--text", "İş bitti")
        recap = self.run_cli("recap", "--days", "3650", json_out=True)
        self.assertTrue(any(r["kind"] == "episode" and r["text"] == "İş bitti" for r in recap))
        self.assertEqual(self.run_cli("receipt", "--summary", "x"), "")  # S-165: kaldırıldı, iş durmaz
        self.assertEqual(self.run_cli("prefs", "ekonomik", json_out=True)["card_chars"], 1200)

    def test_task_add_body_kept_through_state_change(self):
        """Adımlar `task add --body` ile yazılır; not elle düzenlenmez, durum değişince gövde korunur, doctor temiz."""
        self.run_cli("task", "add", "Laptopta güncelle", "--body", "1. etiketi gönder\n2. güncelle")
        tid = self.run_cli("task", "list", json_out=True)[0]["id"]
        self.assertIn("2. güncelle", self.run_cli("show", tid, json_out=True)["body"])
        (self.root / "adim.md").write_text("dosyadan adım\n", encoding="utf-8", newline="")
        self.run_cli("task", "add", "Dosyalı iş", "--body-file", str(self.root / "adim.md"))
        self.run_cli("task", "set", tid, "--state", "waiting")
        rows = {r["text"]: r["id"] for r in self.run_cli("task", "list", json_out=True)}
        self.assertIn("2. güncelle", self.run_cli("show", rows["Laptopta güncelle"], json_out=True)["body"])
        self.assertIn("dosyadan adım", self.run_cli("show", rows["Dosyalı iş"], json_out=True)["body"])
        self.assertTrue(self.run_cli("doctor", json_out=True)["ok"])

    def test_doctor_status_backup_canary_export(self):
        self.run_cli("write", "--kind", "decision", "--text", "Vault tabanı seçildi.", "--source-type", "tool", "--ref", "cli:k")
        self.run_cli("write", "--kind", "preference", "--text", "Kısa yanıt sever.", "--source-type", "tool", "--ref", "cli:p")
        self.assertTrue(self.run_cli("doctor", json_out=True)["ok"])
        self.assertIn("counters", self.run_cli("status", json_out=True))
        self.run_cli("write", "--kind", "fact", "--text", "x" * 600, "--source-type", "tool", "--ref", "cli:uzun", code=3)
        st = self.run_cli("status", json_out=True)
        self.assertEqual(st["write_rejected_by_code"], {"text_too_long": 1})
        self.assertIn("write_rejected: 1 (text_too_long 1)", self.run_cli("status", "--detay"))
        arc = self.tmp / "y.tar.gz"
        self.run_cli("backup", "--out", str(arc))
        res = self.run_cli("canary", str(arc), "--target", str(self.tmp / "geri"), json_out=True)
        self.assertEqual(res["verdict"], "green")

    def test_gate_and_projects(self):
        self.run_cli("gate", "notes/2026/11/a.md", code=1)
        self.run_cli("gate", "scratch.md")
        self.run_cli("projects", "add", "proje-a", "--path", str(self.tmp / "a"))
        self.assertIn("proje-a", self.run_cli("projects", "list", json_out=True))

    def test_index_rebuild_status(self):
        self.run_cli("write", "--kind", "fact", "--text", "İndeks testi.", "--source-type", "tool", "--ref", "cli:i")
        self.assertEqual(self.run_cli("index", "rebuild", json_out=True)["indexed"], 1)
        st = self.run_cli("index", "status", json_out=True)
        self.assertEqual(st["notes"], st["disk"])

    def test_init_vault_flag(self):
        cwd = self.tmp / "init-cwd"
        cwd.mkdir()
        agents = cwd / "AGENTS.md"
        agents.write_text("# proje\n", encoding="utf-8", newline="")
        target = self.tmp / "init-target"
        env = {k: v for k, v in os.environ.items() if k not in ("BELLEK_VAULT", "CLAUDECODE")}
        r = subprocess.run([sys.executable, str(BIN), "init", "--vault", str(target)],
                           cwd=cwd, capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((target / ".bellek-vault").is_file())
        self.assertFalse((cwd / ".bellek-vault").exists())
        self.assertEqual(agents.read_text(encoding="utf-8"), "# proje\n")

        a, b = self.tmp / "init-a", self.tmp / "init-b"
        r2 = subprocess.run([sys.executable, str(BIN), "init", str(a), "--vault", str(b)],
                            cwd=cwd, capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r2.returncode, 2, f"{r2.stdout} {r2.stderr}")
        self.assertFalse(a.exists())
        self.assertFalse(b.exists())
        self.assertFalse((cwd / ".bellek-vault").exists())

        same = self.tmp / "init-same"
        r3 = subprocess.run([sys.executable, str(BIN), "init", str(same), "--vault", str(same)],
                            cwd=cwd, capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue((same / ".bellek-vault").is_file())

    def test_prefs_atomic_recovery_and_lock(self):
        from unittest import mock
        from bellek import locking, views

        # 1) Bozuk prefs.json kurtarılır ve prefs.json.bad olarak saklanır
        corrupt = '{\n  "mode": '
        (self.root / "prefs.json").write_text(corrupt, encoding="utf-8", newline="")
        res = views.save_prefs(self.root, mode="ekonomik")
        self.assertEqual(res["mode"], "ekonomik")
        self.assertEqual((self.root / "prefs.json.bad").read_text(encoding="utf-8"), corrupt)
        self.assertEqual(views.load_prefs(self.root)["mode"], "ekonomik")

        # 2) Atomik yazım: geçici dosya yazımı kesilirse mevcut prefs.json bozulmaz
        before = (self.root / "prefs.json").read_text(encoding="utf-8")
        orig_write = Path.write_text

        def boom(path_self, data, *a, **kw):
            if path_self.name == "prefs.json":
                orig_write(path_self, data[:6], *a, **kw)
                raise OSError("yarıda kesildi")
            if ".prefs.json." in path_self.name:
                raise OSError("yarıda kesildi")
            return orig_write(path_self, data, *a, **kw)

        with mock.patch.object(Path, "write_text", boom):
            with self.assertRaises(OSError):
                views.save_prefs(self.root, mode="normal")
        self.assertEqual((self.root / "prefs.json").read_text(encoding="utf-8"), before)

        # 3) cmd_prefs yazma kilidini tutar
        with locking.WriteLock(self.root / ".locks" / "write.lock"):
            self.run_cli("prefs", "normal", code=75)

    def test_unique_temp_names_on_atomic_writes(self):
        from unittest import mock
        from bellek import backup, extra, guncelleme
        from bellek.hosts import install as hinstall

        seen: list[str] = []
        orig_replace = os.replace

        def spy_replace(src, dst):
            seen.append(Path(src).name)
            return orig_replace(src, dst)

        with mock.patch("os.replace", side_effect=spy_replace):
            # 1) hosts.install._write
            p1 = self.tmp / "h.json"
            seen.clear()
            hinstall._write(p1, "a")
            hinstall._write(p1, "b")
            self.assertEqual(len(seen), 2, "hosts.install._write os.replace kullanmalı")
            self.assertNotEqual(seen[0], seen[1], "hosts.install._write benzersiz geçici ad kullanmalı")

            # 2) extra._yaz
            p2 = self.tmp / "e.json"
            seen.clear()
            extra._yaz(p2, {"a": 1})
            extra._yaz(p2, {"a": 2})
            self.assertEqual(len(seen), 2)
            self.assertNotEqual(seen[0], seen[1], "extra._yaz benzersiz geçici ad kullanmalı")

            # 3) backup.create
            arc = self.tmp / "b.tar.gz"
            seen.clear()
            backup.create(self.root, arc, "2026-12-04T00:00:00Z")
            backup.create(self.root, arc, "2026-12-04T00:00:00Z")
            self.assertEqual(len(seen), 2, "backup.create os.replace kullanmalı")
            self.assertNotEqual(seen[0], seen[1], "backup.create benzersiz geçici ad kullanmalı")

            # 4) guncelleme.ayar_yaz & durum_yaz
            env = {"XDG_CONFIG_HOME": str(self.tmp / "gcfg"), "XDG_CACHE_HOME": str(self.tmp / "gcache")}
            with mock.patch.dict(os.environ, env):
                seen.clear()
                guncelleme.ayar_yaz(kontrol=True)
                guncelleme.ayar_yaz(kontrol=False)
                self.assertEqual(len(seen), 2)
                self.assertNotEqual(seen[0], seen[1], "guncelleme.ayar_yaz benzersiz geçici ad kullanmalı")

                seen.clear()
                guncelleme.durum_yaz({"x": 1})
                guncelleme.durum_yaz({"x": 2})
                self.assertEqual(len(seen), 2)
                self.assertNotEqual(seen[0], seen[1], "guncelleme.durum_yaz benzersiz geçici ad kullanmalı")


if __name__ == "__main__":
    unittest.main()


class KaldirilanKomutlar(unittest.TestCase):
    """S-160: kaldırılan komut ya da seçenek motoru durdurmaz; ileti verilir, çıkış 0."""

    def _calis(self, *argv):
        import contextlib
        import io
        from bellek import cli
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, err.getvalue()

    def test_kaldirilan_komut_sifirla_doner(self):
        for argv in (("kasa", "tasi"), ("sistem",), ("serve",), ("import-vault", "x"), ("backfill",),
                     ("advise", "@abcd"), ("ders", "sina"), ("skill", "denetle"), ("karar", "sina", "--oneri", "x")):
            rc, err = self._calis(*argv)
            self.assertEqual(rc, 0, argv)
            self.assertIn("0.104.0'da kaldırıldı", err)

    def test_pin_komutu_kaldirildi(self):
        for op in ("kur", "durum", "kaldir"):
            rc, err = self._calis("pin", op)
            self.assertEqual(rc, 0)
            self.assertIn("0.105.0'da kaldırıldı", err)

    def test_0_106_0_kaldirilanlar(self):
        for argv in (("kullanim", "--days", "3"), ("github-yaz", "--neden", "x", "--", "gh", "repo", "view"),
                     ("ses", "durum")):
            rc, err = self._calis(*argv)
            self.assertEqual(rc, 0, argv)
            self.assertIn("0.106.0'da kaldırıldı", err)
        self.assertIn("ses` ek paketidir", self._calis("ses", "kur")[1])

    def test_eski_pin_kurulumu_doctorda_soylenir(self):
        from unittest import mock
        from bellek import doctor
        rep = {"warnings": []}
        with mock.patch("bellek.doctor.os.path.lexists", side_effect=lambda y: y == "/etc/bellek-pin.json"):
            doctor._eski_pin(rep)
        self.assertEqual(len(rep["warnings"]), 1)
        self.assertIn("sudo rm -rf /etc/bellek-pin.json", rep["warnings"][0])

    def test_kaldirilan_secenek_yok_sayilir(self):
        from bellek import cli
        self.assertEqual(cli._kaldirilan(["prefs", "--sistem-kontrol", "off", "--json"])[0], ["prefs", "--json"])
        self.assertEqual(cli._kaldirilan(["prefs", "--sistem-kontrol=on"])[0], ["prefs"])

    def test_yazim_hatasinda_oneri(self):
        with self.assertRaises(SystemExit) as cm:
            self._calis("recal", "x")
        self.assertEqual(cm.exception.code, 2)
