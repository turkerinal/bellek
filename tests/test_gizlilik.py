"""Push öncesi gizlilik (M24): izlenen içerikte sır/yol/e-posta raporu, günlük yol politikası,
devir çıktısının nota sığdırılması. Sır DEĞERİ hiçbir çıktıda görünmez."""

import json
import os
import subprocess
import sys
import time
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
class TekTekOkuma(GitCase):
    """Nesneler tek tek okunur: yüzlerce günlük sürümü aynı anda belleğe alınmaz, eksik okuma temiz sayılmaz."""

    def gunluk_gecmisi(self, surum, boy):
        """`log/counters.jsonl`'i `surum` kez büyütür (`fast-import`: yüzlerce ayrı commit'ten hızlı)."""
        satir = b'{"labels": {}, "name": "stale_oran", "ts": "2026-12-19T00:00:00Z", "value": 0.0}\n'
        parca = satir * (boy // surum // len(satir))
        girdi = []
        for i in range(1, surum + 1):
            veri = parca * i
            girdi.append(b"commit refs/heads/gunluk\ncommitter t <t@example.invalid> %d +0000\ndata 1\nx\n"
                         b"M 100644 inline log/counters.jsonl\ndata %d\n%s\n" % (1700000000 + i, len(veri), veri))
        r = subprocess.run(["git", "-C", str(self.root), "fast-import", "--quiet"], input=b"".join(girdi), capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return len(parca) * surum

    def nesne(self, rel):
        oid = git(self.root, "rev-parse", f"HEAD:{rel}")
        return self.root / ".git" / "objects" / oid[:2] / oid[2:]

    def test_tepe_bellek_surum_sayisiyla_buyumez(self):
        import tracemalloc
        boy = self.gunluk_gecmisi(120, 2 << 20)  # toplam ~120 MiB, en büyük sürüm 2 MiB
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        rep = gizlilik.push_check(self.root)
        tepe = tracemalloc.get_traced_memory()[1]
        self.assertFalse(rep["scanned"]["truncated"], rep["scanned"])
        self.assertTrue(rep["ok"])
        self.assertLess(tepe, boy * 8, "sürümler tek tek bırakılmıyor")

    def test_kayip_nesne_kismi_sayilir(self):
        self.put("a.txt", "bir\n")
        self.put("b.txt", "iki\n")
        self.commit_all("x")
        gercek = gizlilik._blob_sizes
        yok = "1" * 40

        def ekli(root, oids, *a):
            return {**gercek(root, oids, *a), yok: 4}
        nesneler = gizlilik._tracked_objects

        def nesne_ekli(*a):
            o, k = nesneler(*a)
            return {**o, yok: {"kayip.txt"}}, k
        with mock.patch.object(gizlilik, "_blob_sizes", ekli), mock.patch.object(gizlilik, "_tracked_objects", nesne_ekli):
            rep = gizlilik.push_check(self.root)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["scanned"]["truncated"])

    def test_bozuk_nesne_kismi_sayilir(self):
        self.put("a.txt", "bir\n" * 500)
        self.commit_all("x")
        p = self.nesne("a.txt")
        ham = p.read_bytes()
        p.chmod(0o644)
        p.write_bytes(ham[:-12] + b"\0" * 12)
        rep = gizlilik.push_check(self.root)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["scanned"]["truncated"])

    def test_gunluk_okunamazsa_eski_surum_kapsanmaz(self):
        self.gunluk_gecmisi(5, 1 << 16)

        def yarim(root, oids):
            for o in oids[:3]:
                yield o, b""
            raise gizlilik._OkumaHatasi
        objects, _ = gizlilik._tracked_objects(self.root, None, gizlilik._Eksik())
        with mock.patch.object(gizlilik, "_blob_akisi", yarim):
            kapsanan, buyuk = gizlilik._gunluk_onekleri(self.root, objects, gizlilik._blob_sizes(self.root, list(objects)))
        self.assertEqual((kapsanan, len(buyuk)), (set(), 1))

    def test_yanitsiz_git_suresi_dolunca_kesilir(self):
        asil = subprocess.Popen

        def takili(cmd, **k):
            return asil([sys.executable, "-c", "import time; time.sleep(60)"], **k)
        with mock.patch.object(gizlilik.vcs, "TIMEOUT", 0.1), mock.patch.object(gizlilik.subprocess, "Popen", takili):
            bas = time.monotonic()
            with self.assertRaises(gizlilik._OkumaHatasi):
                list(gizlilik._blob_akisi(self.root, ["1" * 40]))
            self.assertLess(time.monotonic() - bas, 20)

    def test_tarama_suresi_git_suresine_sayilmaz(self):
        for i in range(3):
            self.put(f"s{i}.txt", f"{i}\n" * 60000)
        self.commit_all("x")
        oids = [git(self.root, "rev-parse", f"HEAD:s{i}.txt") for i in range(3)]
        with mock.patch.object(gizlilik.vcs, "TIMEOUT", 0.7):
            okunan = []
            for oid, _ in gizlilik._blob_akisi(self.root, oids):
                okunan.append(oid)
                time.sleep(1.2)
        self.assertEqual(okunan, oids)


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class KayipNesne(GitCase):
    """S-186: depoda kayıp nesne varken tarama temiz demez; okunabilen kısım yine taranır."""

    def g(self, *a):
        r = subprocess.run(["git", "-c", "user.name=test", "-c", "user.email=test@example.invalid", "-c",
                            "protocol.file.allow=always", "-C", str(self.root), *a], capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def sil(self, rev):
        oid = self.g("rev-parse", rev)
        p = self.root / ".git" / "objects" / oid[:2] / oid[2:]
        p.chmod(0o644)
        p.unlink()

    def surumler(self):
        """`f.txt`in iki sürümü; ilk commit'te sonradan silinen bir sır."""
        self.put("f.txt", "bir\n")
        self.put("sir.txt", f"anahtar: {GH}\n")
        self.commit_all("bir")
        (self.root / "sir.txt").unlink()
        self.put("f.txt", "iki\n")
        self.commit_all("iki")

    def gonderilmis(self):
        self.put("eski.txt", "eski\n")
        self.commit_all("eski")
        self.put("eski.txt", "yeni\n")
        self.commit_all("yeni")
        self.g("update-ref", "refs/remotes/origin/main", "HEAD")
        self.put("gidecek.txt", "gidecek\n")
        self.commit_all("gidecek")

    def kismi(self, rep, *neden):
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["scanned"]["truncated"])
        self.assertEqual(rep["kismi_neden"], list(neden))

    def test_gecmiste_kayip_kismi_ve_kalani_taranir(self):
        self.surumler()
        self.sil("HEAD~1:f.txt")
        rep = gizlilik.push_check(self.root)
        self.kismi(rep, "kayip_nesne")
        self.assertEqual(rep["kayip"], {"nesne": 1, "yollar": ["f.txt"]})
        self.assertEqual([s["path"] for s in rep["secrets"]], ["sir.txt"], "geçmişin okunabilen kısmı taranmalı")
        self.assertIn("git fetch --refetch", gizlilik.onarim(rep))

    def test_kayip_agac_ve_commit_kismi(self):
        for rev in ("HEAD~1^{tree}", "HEAD~1"):
            with self.subTest(rev):
                self.surumler()
                self.sil(rev)
                rep = gizlilik.push_check(self.root)
                self.assertFalse(rep["ok"])
                self.assertIn("kayip_nesne", rep["kismi_neden"])

    def test_gonderilmis_gecmisteki_kayip_kapiyi_kilitlemez(self):
        self.gonderilmis()
        for rev in ("HEAD~2:eski.txt", "HEAD~2^{tree}", "HEAD~1^{tree}"):  # sonuncusu: fark alınamaz, yollar ağaçtan
            with self.subTest(rev):
                self.sil(rev)
                kapi = gizlilik.push_check(self.root, remote="origin")
                self.assertTrue(kapi["ok"], kapi)
                self.assertNotIn("kismi_neden", kapi)
                self.assertFalse(gizlilik.push_check(self.root)["ok"], "tam denetim kaybı bildirmeli")

    def test_ust_agac_kayipken_tehlikeli_ad_yine_bulunur(self):
        self.gonderilmis()
        self.put("a-kopya.txt", "ayni icerik\n")
        self.put("id_rsa", "ayni icerik\n")
        self.commit_all("tehlikeli")
        self.sil("refs/remotes/origin/main^{tree}")
        rep = gizlilik.push_check(self.root, remote="origin")
        self.assertIn("id_rsa", [s["path"] for s in rep["secrets"]])

    def test_gonderilecekteki_kayip_kapiyi_durdurur(self):
        self.gonderilmis()
        self.sil("HEAD:gidecek.txt")
        rep = gizlilik.push_check(self.root, remote="origin")
        self.kismi(rep, "kayip_nesne")
        self.assertEqual(rep["kayip"]["yollar"], ["gidecek.txt"])

    def commitsiz(self):
        yeni = self.root.parent / "commitsiz"
        yeni.mkdir()
        self.root = yeni
        self.g("init", "-q")
        self.put("a.txt", "bir\n")

    def test_commitsiz_depo_indeksten_taranir(self):
        self.commitsiz()
        self.put("sir.txt", f"anahtar: {GH}\n")
        self.g("add", "-A")
        rep = gizlilik.push_check(self.root)
        self.assertEqual([s["path"] for s in rep["secrets"]], ["sir.txt"])
        self.assertFalse(rep["scanned"]["truncated"])
        self.g("rm", "-q", "--cached", "sir.txt")
        self.assertTrue(gizlilik.push_check(self.root)["ok"])

    def test_indekste_kayip_kismi(self):
        self.commitsiz()
        self.put("b.txt", "iki\n")
        self.g("add", "-A")
        self.sil(":a.txt")
        rep = gizlilik.push_check(self.root)
        self.kismi(rep, "kayip_nesne")
        self.assertEqual((rep["kayip"]["yollar"], rep["scanned"]["blobs"]), (["a.txt"], 1))

    def test_alt_modul_kayip_sayilmaz(self):
        self.put("klasor/a.txt", "bir\n")
        self.commit_all("kaynak")
        kaynak = self.root
        self.commitsiz()
        self.g("submodule", "add", "-q", str(kaynak), "alt")
        self.g("add", "-A")
        self.assertTrue(gizlilik.push_check(self.root)["ok"], "commit'siz")
        self.commit_all("alt")
        rep = gizlilik.push_check(self.root)
        self.assertTrue(rep["ok"], rep)
        self.assertNotIn("kayip", rep)

    def test_sig_klon_temiz(self):
        self.put("f.txt", "bir\n")
        self.commit_all("bir")
        self.put("f.txt", "iki\n")
        self.commit_all("iki")
        sig = self.root.parent / "sig"
        self.g("clone", "-q", "--depth", "1", self.root.as_uri(), str(sig))
        self.assertTrue((sig / ".git" / "shallow").is_file())
        rep = gizlilik.push_check(sig)
        self.assertTrue(rep["ok"], rep)
        self.assertNotIn("kismi_neden", rep)

    def test_git_hatalari_kismi(self):
        self.surumler()
        asil = gizlilik._git
        for komut in ("rev-list", "log"):
            with self.subTest(komut):
                def bozuk(root, *a, _k=komut, **k):
                    return subprocess.CompletedProcess(a, 128, b"", b"") if a[0] == _k else asil(root, *a, **k)
                with mock.patch.object(gizlilik, "_git", bozuk):
                    rep = gizlilik.push_check(self.root)
                self.kismi(rep, "git_hatasi")
                self.assertGreater(rep["scanned"]["blobs"], 0, "okunabilen kısım taranmalı")

    def test_yalniz_yedek_dal_varken_commitsiz_sayilir(self):
        self.commitsiz()
        self.commit_all("x")
        self.g("branch", "-m", gizlilik.BACKUP_PREFIX + "x")
        self.g("symbolic-ref", "HEAD", "refs/heads/dogmamis")
        self.assertTrue(gizlilik.push_check(self.root)["ok"])

    def test_komut_ve_doctor_nedeni_ve_onarimi_yazar(self):
        self.put("f.txt", "bir\n")
        self.commit_all("bir")
        self.put("f.txt", "iki\n")
        self.commit_all("iki")
        self.sil("HEAD~1:f.txt")
        r = subprocess.run([sys.executable, str(BIN), "gizlilik"], capture_output=True, text=True, encoding="utf-8",
                           timeout=60, env={**os.environ, "BELLEK_VAULT": str(self.root), "PYTHONUTF8": "1"},
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("KISMİ: depoda 1 nesne kayıp", r.stdout)
        self.assertNotIn("tavan", r.stdout)
        self.assertIn("git hash-object -w", r.stdout)
        uyari = [u for u in doctor.check(self.root, NOW)["warnings"] if "yarım kaldı" in u]
        self.assertEqual(len(uyari), 1)
        self.assertIn("f.txt", uyari[0])

    def test_private_kasada_gonderilecek_temizligi_kaybi_ortmez(self):
        from bellek import senkron
        self.gonderilmis()
        self.g("remote", "add", "origin", "https://example.invalid/x.git")
        self.sil("HEAD~2:eski.txt")
        import contextlib
        import io
        from bellek import cli
        cikti = io.StringIO()
        with mock.patch.object(senkron, "private_dogrulama", return_value={"slug": "x/y", "ts": NOW}), \
                contextlib.redirect_stdout(cikti):
            rc = cli.main(["gizlilik", "--vault", str(self.root)])
        self.assertEqual(rc, 2, cikti.getvalue())
        self.assertIn("gizlilik: SORUN", cikti.getvalue())
        self.assertIn("gönderilecek nesneler (origin): TEMİZ", cikti.getvalue())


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


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class NonFFMergeTree(GitCase):
    """Dallı modda yönetici uydu dalını non-FF merge edip yeni blob eklemeden push ederken
    `rev-list --objects` yalnız yeni alt-dizin tree nesnesini döndürür; bu `git_hatasi` sayılmamalı."""

    def _non_ff_kur(self) -> Path:
        ayna = self.root.parent / "ayna.git"
        ayna.mkdir()
        subprocess.run(["git", "-C", str(ayna), "init", "--bare", "-q", "-b", "master"], check=True)
        git(self.root, "branch", "-M", "master")
        self.put("cihazlar/yonetici.json", '{"id":"y"}\n')
        self.commit_all("ilk")
        git(self.root, "remote", "add", "ayna", str(ayna))
        git(self.root, "push", "-q", "-u", "ayna", "master")

        uydu = self.root.parent / "uydu"
        subprocess.run(["git", "clone", "-q", "-o", "ayna", str(ayna), str(uydu)], check=True)
        for k, v in (("user.name", "U"), ("user.email", "u@example.invalid")):
            subprocess.run(["git", "-C", str(uydu), "config", k, v], check=True)
        subprocess.run(["git", "-C", str(uydu), "checkout", "-q", "-b", "cihaz/c-uydu"], check=True)
        (uydu / "cihazlar/uydu.json").write_text('{"id":"u"}\n', encoding="utf-8", newline="")
        subprocess.run(["git", "-C", str(uydu), "add", "-A"], check=True)
        subprocess.run(["git", "-C", str(uydu), "commit", "-q", "-m", "uydu"], check=True)
        subprocess.run(["git", "-C", str(uydu), "push", "-q", "-u", "ayna", "cihaz/c-uydu"], check=True)

        self.put("cihazlar/yonetici2.json", '{"id":"y2"}\n')
        self.commit_all("yonetici")
        git(self.root, "push", "-q", "ayna", "master")

        git(self.root, "fetch", "-q", "ayna")
        git(self.root, "-c", "user.name=test", "-c", "user.email=test@example.invalid",
            "merge", "-q", "--no-ff", "--no-edit", "ayna/cihaz/c-uydu")
        return ayna

    def test_yalniz_tree_varken_temiz(self):
        self._non_ff_kur()
        rev = git(self.root, "rev-list", "--objects", "--all", "--not", "--remotes=ayna")
        self.assertIn(" cihazlar", rev, "önkoşul: rev-list yalnız yeni alt-dizin tree nesnesini vermeli")
        rep = gizlilik.push_check(self.root, remote="ayna")
        self.assertTrue(rep["ok"], rep)
        self.assertFalse(rep["scanned"]["truncated"], rep)
        self.assertNotIn("kismi_neden", rep)
        self.assertEqual(rep["scanned"]["blobs"], 0)
        git(self.root, "push", "-q", "ayna", "master")

    def test_cat_file_hata_ve_bozuk_cikti_hala_yakalanir(self):
        self._non_ff_kur()
        rev = git(self.root, "rev-list", "--objects", "--all", "--not", "--remotes=ayna")
        self.assertIn(" cihazlar", rev)
        asil = gizlilik._git
        for ad, sahte, beklenen in (
            ("rc_128", lambda a: subprocess.CompletedProcess(a, 128, b"", b"fatal"), "git_hatasi"),
            ("bozuk_satir", lambda a: subprocess.CompletedProcess(a, 0, b"deadbeef ambiguous\n", b""), "git_hatasi"),
            ("eksik_nesne", lambda a: subprocess.CompletedProcess(a, 0, b"deadbeef missing\n", b""), "kayip_nesne"),
        ):
            with self.subTest(ad):
                def bozuk(root, *a, _s=sahte, **k):
                    return _s(a) if a[0] == "cat-file" else asil(root, *a, **k)
                with mock.patch.object(gizlilik, "_git", bozuk):
                    rep = gizlilik.push_check(self.root, remote="ayna")
                self.assertFalse(rep["ok"], rep)
                self.assertTrue(rep["scanned"]["truncated"], rep)
                self.assertIn(beklenen, rep.get("kismi_neden", []))

    def test_non_ff_merge_sonrasi_yeni_blob_sir_yakalanir(self):
        self._non_ff_kur()
        self.put("cihazlar/sizinti.txt", f"token={GH}\n")
        self.commit_all("sir")
        rep = gizlilik.push_check(self.root, remote="ayna")
        self.assertFalse(rep["ok"], rep)
        self.assertEqual([s["path"] for s in rep["secrets"]], ["cihazlar/sizinti.txt"])
