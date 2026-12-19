"""Push öncesi gizlilik (M24): izlenen içerikte sır/yol/e-posta raporu, günlük yol politikası,
devir çıktısının nota sığdırılması. Sır DEĞERİ hiçbir çıktıda görünmez."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, constants as C, doctor, gizlilik, index, vcs
from bellek.hosts import devir

from .helpers import NOW, VaultCase, draft
from .test_vcs import ISOLATED, git

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
GH = "ghp_" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


class GitCase(VaultCase):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        self.addCleanup(self._env.stop)
        vcs.init(self.root, NOW)

    def commit_all(self, msg):
        git(self.root, "add", "-A")
        r = subprocess.run(["git", "-C", str(self.root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                            "commit", "-qm", msg], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8", newline="")

    def cli(self, *args, code=0):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), *args, "--json"], capture_output=True, text=True,
                           timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout)


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class PushCheck(GitCase):
    def test_clean_repo_is_ok(self):
        rep = gizlilik.push_check(self.root)
        self.assertTrue(rep["repo"])
        self.assertTrue(rep["ok"], rep)
        self.assertEqual((rep["secrets"], rep["abs_paths"]), ([], 0))
        self.assertFalse(rep["scanned"]["truncated"])

    def test_secret_reported_without_value(self):
        self.put("sizinti.txt", f"anahtar: {GH}\n")
        self.commit_all("sızıntı")
        rep = gizlilik.push_check(self.root)
        self.assertFalse(rep["ok"])
        self.assertEqual([(s["path"], s["pattern"]) for s in rep["secrets"]], [("sizinti.txt", "github_token")])
        self.assertEqual(rep["secrets"][0]["line"], 1)
        self.assertNotIn(GH, json.dumps(rep, ensure_ascii=False), "sır değeri rapora girmemeli")
        out = self.cli("gizlilik", code=1)
        self.assertNotIn(GH, json.dumps(out, ensure_ascii=False))
        self.assertEqual(out["secrets"][0]["path"], "sizinti.txt")

    def test_secret_in_history_survives_deletion(self):
        self.put("sizinti.txt", f"{GH}\n")
        self.commit_all("sızıntı")
        (self.root / "sizinti.txt").unlink()
        self.commit_all("sil")
        rep = gizlilik.push_check(self.root)
        self.assertFalse(rep["ok"], "silinen dosya geçmişte kalır")
        self.assertEqual(rep["secrets"][0]["path"], "sizinti.txt")

    def test_absolute_home_paths_and_emails_counted(self):
        home = Path(os.path.expanduser("~"))
        self.put("gunluk.txt", f"kaynak {home}/proje/a.txt\nikinci /home/baska/b.txt\nkişi: kisi@example.com\n")
        self.commit_all("yollar")
        rep = gizlilik.push_check(self.root)
        self.assertTrue(rep["ok"], "mutlak yol/e-posta sır değil; yalnız raporlanır")
        self.assertEqual(rep["abs_paths"], 2)
        self.assertEqual(rep["emails"], 1)
        self.assertEqual(rep["abs_examples"], [{"path": "gunluk.txt", "line": 1}, {"path": "gunluk.txt", "line": 2}])
        self.assertEqual(rep["email_examples"], [{"path": "gunluk.txt", "line": 3}])

    def test_scan_bounds_reported_not_silent(self):
        self.put("a.txt", "bir\n")
        self.commit_all("a")
        new = {k: dict(v) for k, v in C.CONSTANTS.items()}
        new["gizlilik_max_blobs"]["value"] = 1
        with mock.patch.dict(C.CONSTANTS, new):
            rep = gizlilik.push_check(self.root)
        self.assertTrue(rep["scanned"]["truncated"])
        self.assertFalse(rep["ok"], "kısmi tarama 'temiz' demez")
        self.assertEqual(rep["secrets"], [])

    def test_doctor_info_exposes_report_and_warns_on_secret(self):
        self.put("sizinti.txt", f"{GH}\n")
        self.commit_all("sızıntı")
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["gizlilik"]["secrets"][0]["path"], "sizinti.txt")
        self.assertTrue(any("gizlilik" in w for w in rep["warnings"]), rep["warnings"])
        self.assertNotIn(GH, json.dumps(rep, ensure_ascii=False))


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class PushCheckIncremental(GitCase):
    """S-91: gönderim kapısı yalnız uzağa gitmemiş nesneleri tarar; tam geçmiş tavanı aşınca kapı kilitlenmez."""

    def fake_remote_ref(self, rev="HEAD", remote="origin", branch="master"):
        git(self.root, "update-ref", f"refs/remotes/{remote}/{branch}", rev)

    def test_pushed_secret_not_rescanned_but_new_secret_caught(self):
        self.put("eski.txt", f"{GH}\n")
        self.commit_all("eski sızıntı (zaten uzakta)")
        self.fake_remote_ref()
        self.put("yeni.txt", "temiz\n")
        self.commit_all("yeni")
        rep = gizlilik.push_check(self.root, remote="origin")
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["kapsam"], "gönderilecek (origin)")
        self.put("yeni.txt", f"anahtar {GH}\n")
        self.commit_all("yeni sızıntı")
        rep = gizlilik.push_check(self.root, remote="origin")
        self.assertFalse(rep["ok"])
        self.assertEqual([s["path"] for s in rep["secrets"]], ["yeni.txt"])
        # Tam tarama ikisini de görür.
        full = gizlilik.push_check(self.root)
        self.assertEqual(sorted(s["path"] for s in full["secrets"]), ["eski.txt", "yeni.txt"])

    def test_nothing_to_push_is_clean_not_full_scan(self):
        self.put("eski.txt", f"{GH}\n")
        self.commit_all("eski")
        self.fake_remote_ref()
        rep = gizlilik.push_check(self.root, remote="origin")
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["scanned"]["blobs"], 0)

    def test_no_remote_ref_falls_back_to_full_history(self):
        self.put("eski.txt", f"{GH}\n")
        self.commit_all("eski")
        rep = gizlilik.push_check(self.root, remote="origin")
        self.assertEqual(rep["kapsam"], "tam geçmiş")
        self.assertFalse(rep["ok"], "ilk gönderimde tam geçmiş taranır")

    def test_full_history_over_cap_does_not_block_incremental(self):
        for i in range(3):
            self.put(f"d{i}.txt", f"içerik {i}\n")
            self.commit_all(f"c{i}")
        self.fake_remote_ref()
        self.put("son.txt", "son\n")
        self.commit_all("son")
        new = {k: dict(v) for k, v in C.CONSTANTS.items()}
        new["gizlilik_max_blobs"]["value"] = 2
        with mock.patch.dict(C.CONSTANTS, new):
            self.assertTrue(gizlilik.push_check(self.root)["scanned"]["truncated"])
            rep = gizlilik.push_check(self.root, remote="origin")
        self.assertTrue(rep["ok"], rep)
        self.assertFalse(rep["scanned"]["truncated"])

    def test_cli_gonderilecek_flag(self):
        git(self.root, "remote", "add", "origin", "https://example.invalid/x.git")
        self.put("eski.txt", f"{GH}\n")
        self.commit_all("eski")
        self.fake_remote_ref()
        out = self.cli("gizlilik", "--gonderilecek")
        self.assertTrue(out["ok"])
        self.cli("gizlilik", code=1)


class LogPaths(VaultCase):
    def rows(self):
        return list(audit.iter_log(self.root))

    def test_log_event_stores_relative_or_tilde_path(self):
        home = os.path.expanduser("~")
        audit.log_event(self.root, NOW, {"turn_id": "t", "op": "gate", "id": "gate:a",
                                         "path": str(self.root / "notes" / "x.md"), "content_hash": "-",
                                         "policy_sha256": "p"})
        audit.log_event(self.root, NOW, {"turn_id": "t", "op": "gate", "id": "gate:b",
                                         "path": f"{home}/proje/gizli.txt", "content_hash": "-",
                                         "policy_sha256": "p"})
        rows = self.rows()
        self.assertEqual([r["path"] for r in rows], ["notes/x.md", "~/proje/gizli.txt"])
        self.assertNotIn(home, json.dumps(rows, ensure_ascii=False))

    def test_provenance_and_doctor_still_pass_after_normalized_rows(self):
        (w,) = self.w(draft("Günlük yolu göreli kalır."))
        audit.log_event(self.root, NOW, {"turn_id": "t", "op": "gate", "id": "gate:x",
                                         "path": str(self.root / w.path), "content_hash": "-",
                                         "policy_sha256": "p"})
        index.rebuild(self.root, NOW)
        conn = index.connect(self.root)
        try:
            self.assertIn(w.id, [r["id"] for r in conn.execute("SELECT id FROM notes_meta")])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM unverified").fetchone()[0], 0)
        finally:
            conn.close()
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["errors"], [])
        self.assertEqual(rep["info"]["tampered"], [])


class DevirCap(unittest.TestCase):
    def sonuc(self, text):
        return devir.Sonuc(to="claude", source="opencode", ok=True, text=text, session="s-1",
                           exit_code=0, seconds=1.0, extra={"mode": "oku"})

    def test_output_capped_by_constant(self):
        text = "baş" + ("x" * 9000) + "SON"
        new = {k: dict(v) for k, v in C.CONSTANTS.items()}
        new["devir_output_chars"]["value"] = 100
        with mock.patch.dict(C.CONSTANTS, new):
            d = devir.episode_draft(self.sonuc(text), "uzun çıktı", "global")
        self.assertIn("çıktı kesildi", d.body)
        self.assertNotIn("SON", d.body, "tam çıktı nota girmemeli")
        self.assertLess(len(d.body), 2000)

    def test_default_cap_is_bounded(self):
        d = devir.episode_draft(self.sonuc("y" * 20000), "çok uzun", "global")
        self.assertIn("çıktı kesildi", d.body)
        self.assertEqual(d.body.count("y"), C.get("devir_output_chars"))


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class GunlukSurumleri(GitCase):
    """2026-12-19: `log/counters.jsonl` 1 MiB'yi geçince her sürüm tavanı aştı, tarama kısmi kaldı, senkron durdu.
    Eklenerek büyüyen günlüğün eski sürümleri en büyük sürümün bayt öneki ise ayrıca taranmaz; önek değilse kapsanmaz."""

    SATIR = '{"labels": {}, "name": "stale_oran", "ts": "2026-12-19T00:00:00Z", "value": 0.0}\n'

    def buyut(self, n, ek=""):
        metin = ""
        for i in range(n):
            metin += self.SATIR * 20
            self.put("log/counters.jsonl", metin + (ek if i == n - 1 else ""))
            self.commit_all(f"c{i}")

    def tara(self):
        with mock.patch.object(gizlilik.filescan, "MAX_BYTES", 4096):
            return gizlilik.push_check(self.root)

    def test_eklenerek_buyuyen_gunluk_tam_taranir(self):
        self.buyut(8)
        rep = self.tara()
        self.assertFalse(rep["scanned"]["truncated"], rep["scanned"])
        self.assertTrue(rep["ok"])

    def test_eklenen_kisimdaki_sir_bulunur(self):
        self.buyut(8, ek='{"labels": {"x": "' + GH + '"}, "name": "stale_oran", "ts": "t", "value": 0}\n')
        rep = self.tara()
        self.assertFalse(rep["ok"])
        self.assertEqual([s["path"] for s in rep["secrets"]], ["log/counters.jsonl"])

    def test_onek_olmayan_eski_surum_kapsanmaz(self):
        self.put("log/counters.jsonl", self.SATIR * 60 + '{"k": "' + GH + '"}\n')
        self.commit_all("sirli")
        self.put("log/counters.jsonl", self.SATIR * 120)  # yeniden yazıldı: eski sürüm önek değil
        self.commit_all("temiz")
        rep = self.tara()
        self.assertFalse(rep["ok"], "sırlı eski sürüm ya taranmalı ya da tarama kısmi sayılmalı")
