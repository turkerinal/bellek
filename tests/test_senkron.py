"""Çok cihazlı senkron (S-59): iki vault kopyası + yerel çıplak (bare) depo.

Gerçek uzak depoya AĞ YOKTUR: "uzak" temp dizindeki yerel bir bare depodur. Testler bütün
senaryoyu (fetch, merge, log birleşimi, indeks tazeleme, push, tahrifat tespiti) bu depo üzerinde
koşar; D2'nin istisnası yalnız `bellek sync` komutudur ve testte push açıkça istenir.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import doctor, frontmatter, index, recall, senkron, vault, vcs

from .helpers import NOW, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}
IDENT = ("-c", "user.name=test", "-c", "user.email=test@localhost")


def git(root, *args):
    return subprocess.run(["git", *IDENT, "-C", str(root), *args], capture_output=True, text=True)


def ids(root):
    index.catch_up(Path(root), NOW)
    conn = index.connect(Path(root))
    try:
        return {r[0] for r in conn.execute("SELECT id FROM notes_meta WHERE kind != 'doc'")}
    finally:
        conn.close()


def note_files(root):
    return {p.relative_to(root).as_posix() for p in (Path(root) / "notes").rglob("*.md")}


def day_log(root):
    files = sorted((Path(root) / "log").glob("????-??-??.jsonl"))
    assert len(files) == 1, files
    return files[0]


def lines(path):
    return [ln for ln in Path(path).read_text(encoding="utf-8").splitlines() if ln.strip()]


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class SyncCase(unittest.TestCase):
    """A vault'u + yerel bare "uzak" + ondan klonlanmış B cihazı."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-senkron-"))
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        self.a = vault.init_vault(self.tmp / "a")
        vcs.init(self.a, NOW)
        self.bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
        self.assertEqual(senkron.set_remote(self.a, str(self.bare))["remote"], "origin")
        self.branch = git(self.a, "symbolic-ref", "--short", "HEAD").stdout.strip()
        res = senkron.run(self.a, NOW, push=True)
        self.assertTrue(res["ok"] and res["push"], res)
        subprocess.run(["git", "-C", str(self.bare), "symbolic-ref", "HEAD", f"refs/heads/{self.branch}"],
                       check=True)
        self.b = self.tmp / "b"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(self.b)], check=True)
        self.remote_tip = self.tip()

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ---------------------------------------------------------------- yardımcılar
    def tip(self):
        r = git(self.bare, "rev-parse", f"refs/heads/{self.branch}")
        return r.stdout.strip() if r.returncode == 0 else None

    def write(self, root, text, turn="t"):
        (rec,) = vault.write(Path(root), [draft(text)], now=NOW, turn_id=turn)
        vcs.commit(Path(root), NOW, f"bellek: {text}")
        return rec

    def sync(self, root, push=True, **kw):
        return senkron.run(Path(root), NOW, push=push, **kw)

    def doctor_errors(self, root):
        return doctor.check(Path(root), NOW)["errors"]


class Attributes(SyncCase):
    def test_union_rule_written_effective_and_tracked(self):
        attrs = (self.a / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("log/*.jsonl merge=union", attrs)
        self.assertIn(".gitattributes", git(self.a, "ls-files").stdout)
        eff = git(self.a, "check-attr", "merge", "--", "log/2026-01-01.jsonl").stdout.strip()
        self.assertTrue(eff.endswith(": union"), eff)
        # Depo yerel ayarı birleşim sürücüsünü EZEMEZ: tanımlıysa senkron reddeder (komut çalıştırır).
        self.assertNotEqual(git(self.a, "config", "--local", "--get", "merge.union.driver").returncode, 0)
        self.write(self.b, "B sürücü feneri.")
        self.write(self.a, "A sürücü limanı.")
        self.sync(self.a, push=True)
        git(self.b, "config", "--local", "merge.union.driver", "sh -c 'echo HIJACK > %A'")
        try:
            with self.assertRaises(senkron.SyncError) as ctx:
                self.sync(self.b, push=False)
            self.assertIn("merge.union.driver", str(ctx.exception))
            self.assertEqual(vcs.pending(self.b), [])
        finally:
            git(self.b, "config", "--local", "--unset", "merge.union.driver")

    def test_state_file_is_ignored(self):
        self.assertIn(".index/", (self.a / ".gitignore").read_text(encoding="utf-8"))
        tracked = git(self.a, "ls-files").stdout.splitlines()
        self.assertFalse(any(t.startswith((".index/", ".locks/")) for t in tracked))

    def test_set_remote_rejects_command_transport(self):
        with self.assertRaises(senkron.SyncError):
            senkron.set_remote(self.a, "ext::sh -c 'echo pwn'")
        self.assertIn("GİZLİ", senkron.set_remote(self.a, "https://example.invalid/private.git")["uyari"])

    def test_cli_remote_requires_terminal(self):
        env = {**os.environ, "BELLEK_VAULT": str(self.a)}
        env.pop("CLAUDECODE", None)
        env.pop("CODEX_SANDBOX", None)
        r = subprocess.run([sys.executable, str(BIN), "git", "remote", "https://example.invalid/x.git"],
                           capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("etkileşimli terminal", r.stderr)
        self.assertEqual(senkron.remote_url(self.a, "origin"), str(self.bare))

    def test_union_bytes_keeps_duplicates_and_both_sides(self):
        ours = b'{"n": 1}\n{"n": 2}\n'
        theirs = b'{"n": 2}\n{"n": 3}\n'
        # Ortak taban: {"n": 2}. İki tarafın da eklediği eşit satır çoğaltılmaz, taban çoğaltılmaz.
        merged = senkron.union_bytes(ours, theirs, b'{"n": 2}\n').splitlines()
        self.assertEqual(merged, [b'{"n": 1}', b'{"n": 2}', b'{"n": 3}'])
        # Taban bilinmiyorsa (saf birleşim): iki tarafın aynı satırı sayıca korunur.
        plain = senkron.union_bytes(ours, theirs).splitlines()
        self.assertEqual(sorted(plain), sorted([b'{"n": 1}', b'{"n": 2}', b'{"n": 2}', b'{"n": 3}']))


class TwoDevices(SyncCase):
    def test_birlestirme_commiti_iki_cihazi_birbirine_dondurmez(self):
        """S-201: tek dal modunda içeriksiz birleştirme commit'i gönderilirse öteki cihaz yine birleştirir, sonsuza dek sürer."""
        rec = self.write(self.b, "B fener.")
        for r in (self.a, self.b):
            senkron.record(r, NOW, {"ok": True, "push": True})
        gonderim = 0
        for _ in range(4):
            for r in (self.b, self.a):
                res = self.sync(r, sayac_bekle=True)
                self.assertTrue(res["ok"], res)
                gonderim += bool(res["push"])
        self.assertIn(rec.id, ids(self.a))
        self.assertEqual(gonderim, 1)
        self.write(self.a, "A liman.")  # gerçek değişiklik beklemez
        self.assertTrue(self.sync(self.a, sayac_bekle=True)["push"])

    def test_sync_merges_notes_logs_index_and_recall(self):
        ra = self.write(self.a, "A cihazından liman kaydı.")
        self.sync(self.a, push=True)
        tip_before = self.tip()
        rb = self.write(self.b, "B cihazından fener kaydı.")

        # Gönderim onaysız yapılmaz: B getirir/birleştirir, uzak uç A'da kalır.
        res = self.sync(self.b, push=False)
        self.assertTrue(res["ok"] and res["merge"], res)
        self.assertFalse(res["push"])
        self.assertIn("push", res["push_engellendi"])
        self.assertEqual(self.tip(), tip_before)
        self.assertEqual(res["bulgu_sayisi"], 0, res["bulgular"])

        self.sync(self.b, push=True)
        self.assertNotEqual(self.tip(), tip_before)
        res = self.sync(self.a, push=True)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual(res["bulgu_sayisi"], 0, res["bulgular"])

        # Notlar iki cihazda da aynı (kimlik kümesi ve dosya yolları).
        self.assertEqual(ids(self.a), ids(self.b))
        self.assertEqual(note_files(self.a), note_files(self.b))
        self.assertEqual(ids(self.a), {ra.id, rb.id})

        # Aynı gün dosyası iki cihazın satırlarını taşır; iki cihazda satır çokluğu aynıdır.
        la, lb = lines(day_log(self.a)), lines(day_log(self.b))
        self.assertEqual(sorted(la), sorted(lb))
        paths = {json.loads(x)["path"] for x in la if json.loads(x).get("op") == "write"}
        self.assertEqual(paths, {f"notes/2026/11/{Path(ra.path).name}", f"notes/2026/11/{Path(rb.path).name}"})

        # Sağlık: iki cihazda da HATA yok, gelen commit'ler tahrifat sayılmıyor.
        self.assertEqual(self.doctor_errors(self.a), [])
        self.assertEqual(self.doctor_errors(self.b), [])
        self.assertEqual(vcs.history_check(self.a), [])
        self.assertEqual(git(self.a, "rev-parse", "HEAD").stdout.strip(), self.tip())

        # Recall iki cihazın notunu da bulur.
        for root in (self.a, self.b):
            index.catch_up(root, NOW)
            liman = recall.search(root, "liman", scope="global", now=NOW, mode="explicit")
            fener = recall.search(root, "fener", scope="global", now=NOW, mode="explicit")
            self.assertEqual([h.id for h in liman.hits], [ra.id])
            self.assertEqual([h.id for h in fener.hits], [rb.id])

        # Cihaz kimliği commit iletisinde iz bırakır (S-59): merge commit'i de damgalı.
        body = git(self.a, "log", "-1", "--format=%B").stdout
        self.assertIn("Bellek-Cihaz:", body)

    def test_dry_run_changes_nothing(self):
        self.write(self.a, "A kuru liman.")
        self.sync(self.a, push=True)
        self.write(self.b, "B kuru fener.")
        head_b, tip = git(self.b, "rev-parse", "HEAD").stdout.strip(), self.tip()
        res = self.sync(self.b, kontrol=True)
        self.assertTrue(res["ok"])
        self.assertGreaterEqual(res["geri"], 1)
        self.assertEqual(git(self.b, "rev-parse", "HEAD").stdout.strip(), head_b)
        self.assertEqual(self.tip(), tip)
        self.assertEqual(git(self.b, "status", "--porcelain").stdout.strip(), "")

    def test_cli_sync_refuses_push_when_auto_explicitly_off(self):
        """0.95.0: TTY şartı kalktı; gönderimi yalnız `senkron.otomatik=false` (açık kapatma) engeller."""
        self.write(self.a, "A terminal limanı.")
        self.sync(self.a, push=True)
        tip_before = self.tip()
        self.write(self.b, "B terminal feneri.")
        senkron.otomatik_yaz(self.b, False, "origin")
        vcs.commit(self.b, NOW, "bellek: otomatik kapalı", trusted=(vcs.POLICY_FILE,))
        env = {**os.environ, "BELLEK_VAULT": str(self.b)}
        env.pop("CLAUDECODE", None)
        env.pop("CODEX_SANDBOX", None)
        r = subprocess.run([sys.executable, str(BIN), "sync"], capture_output=True, text=True,
                           timeout=120, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertIn("otomatik senkron kapalı", r.stdout)
        self.assertEqual(self.tip(), tip_before)  # ajan/başsız oturum göndermedi
        self.assertNotEqual(git(self.b, "rev-parse", "HEAD").stdout.strip(), self.tip())
        self.assertEqual(self.doctor_errors(self.b), [])

    def test_conflict_outside_log_aborts_cleanly(self):
        self.write(self.a, "A çakışma limanı.")
        pin = self.a / "pinned" / "Core.md"
        pin.parent.mkdir(parents=True, exist_ok=True)
        pin.write_text("A sürümü\n", encoding="utf-8", newline="")
        vcs.commit(self.a, NOW, "bellek: pinned A")
        self.sync(self.a, push=True)
        self.write(self.b, "B çakışma feneri.")
        pin_b = self.b / "pinned" / "Core.md"
        pin_b.parent.mkdir(parents=True, exist_ok=True)
        pin_b.write_text("B sürümü\n", encoding="utf-8", newline="")
        vcs.commit(self.b, NOW, "bellek: pinned B")
        tip = self.tip()

        with self.assertRaises(senkron.SyncError) as ctx:
            self.sync(self.b, push=False)
        self.assertIn("çakışma", str(ctx.exception))
        self.assertIn("pinned/Core.md", str(ctx.exception))
        # Yarım birleşme bırakılmadı, uzak depoya hiçbir şey gitmedi.
        self.assertFalse((self.b / ".git" / "MERGE_HEAD").exists())
        self.assertEqual(vcs.pending(self.b), [])
        self.assertEqual(self.tip(), tip)
        self.assertEqual(pin_b.read_text(encoding="utf-8"), "B sürümü\n")


class Tamper(SyncCase):
    def _synced_pair(self):
        ra = self.write(self.a, "A denetim limanı.")
        self.sync(self.a, push=True)
        rb = self.write(self.b, "B denetim feneri.")
        self.sync(self.b, push=True)
        self.sync(self.a, push=True)
        return ra, rb

    def test_remote_commits_do_not_alarm_but_local_edits_do(self):
        ra, _ = self._synced_pair()
        self.assertEqual(self.doctor_errors(self.a), [])
        self.assertEqual(vcs.history_check(self.a), [])
        self.assertEqual(vcs.trusted_base(self.a), git(self.a, "rev-parse", "HEAD").stdout.strip())

        # Yerel elle düzenleme (D14) hâlâ yakalanır: içerik değişir, dosya adı/id aynı kalır.
        p = self.a / ra.path
        meta, body = frontmatter.parse(p.read_text(encoding="utf-8"))
        meta["text"] = "Elle değiştirilmiş liman kaydı."
        p.write_text(frontmatter.dump(meta, body), encoding="utf-8", newline="")
        rep = doctor.check(self.a, NOW)
        self.assertEqual(rep["info"]["tampered"], [ra.path])
        self.assertTrue(rep["errors"])
        git(self.a, "checkout", "--", ra.path)
        self.assertEqual(self.doctor_errors(self.a), [])

    def test_unauthorized_local_commit_still_detected_after_sync(self):
        ra, _ = self._synced_pair()
        # Geçerli frontmatter'lı ama log karşılığı OLMAYAN not: elle `git commit` (kapı dışı yol).
        src = self.a / ra.path
        raw = src.read_text(encoding="utf-8").replace(ra.id, "2026-11-15-elle-sahte")
        fake = self.a / "notes" / "2026" / "11" / "2026-11-15-elle-sahte.md"
        fake.write_text(raw, encoding="utf-8", newline="")
        self.assertEqual(git(self.a, "add", "-A").returncode, 0)
        self.assertEqual(git(self.a, "commit", "-qm", "elle sahte kayıt").returncode, 0)
        rep = doctor.check(self.a, NOW)
        joined = " ".join(rep["errors"])
        self.assertIn("motor dışı commit", joined)
        self.assertIn(fake.relative_to(self.a).as_posix(), joined)
        # Bulgu kalıcıdır: geçmiş yeniden yazılmadıkça açık kayıt durur.
        self.assertTrue([e for e in rep["info"]["history"] if e["kind"] != vcs.TABAN])


class ProvenanceCursor(SyncCase):
    def test_middle_insert_re_reads_log_and_keeps_notes_verified(self):
        (rec,) = vault.write(self.a, [draft("İmleç sınaması limanı.")], now=NOW, turn_id="t")
        self.sync(self.a, push=False)
        idx = index.connect(self.a)
        try:
            index.sync_provenance(idx, self.a)
            idx.commit()
            name = day_log(self.a).name
            (off, want) = idx.execute("SELECT offset, prefix_sha256 FROM log_cursor WHERE file=?",
                                      (name,)).fetchone()
            self.assertEqual(off, day_log(self.a).stat().st_size)
            self.assertEqual(want, hashlib.sha256(day_log(self.a).read_bytes()[:off]).hexdigest())
        finally:
            idx.close()

        # Birleşim (union) satırı ARADAN sokar: bayt imleci artık aynı yeri göstermez.
        p = day_log(self.a)
        old = p.read_bytes().splitlines(keepends=True)
        p.write_bytes(b"".join([old[0], *old]))  # başa aynı satırın bir kopyası
        index.catch_up(self.a, NOW)
        self.assertEqual(index.unverified(self.a), [])
        self.assertIn(rec.id, ids(self.a))
        idx = index.connect(self.a)
        try:
            (off, want) = idx.execute("SELECT offset, prefix_sha256 FROM log_cursor WHERE file=?",
                                      (p.name,)).fetchone()
            self.assertEqual(off, p.stat().st_size)
            self.assertEqual(want, hashlib.sha256(p.read_bytes()).hexdigest())
        finally:
            idx.close()
        self.assertTrue(doctor.check(self.a, NOW)["ok"])


if __name__ == "__main__":
    unittest.main()


class PushPrivacyGate(SyncCase):
    """S-60: gizlilik taraması temiz değilse push yapılmaz; uzak depo değişmez."""

    def test_push_refused_when_privacy_check_fails(self):
        from bellek import gizlilik
        self.write(self.a, "Gönderilmeyecek kayıt.")
        before = self.tip()
        fake = {"ok": False, "secrets": [{"path": "pinned/x.md", "line": 3, "pattern": "github_token"}],
                "abs_paths": 0, "emails": 0, "scanned": {}}
        with mock.patch.object(gizlilik, "push_check", return_value=fake):
            res = self.sync(self.a, push=True)
        self.assertFalse(res["ok"])
        self.assertIn("gizlilik", res["push_hata"])
        self.assertEqual(self.tip(), before)
        res = self.sync(self.a, push=True)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertNotEqual(self.tip(), before)

    def sil(self, rev):
        oid = git(self.a, "rev-parse", rev).stdout.strip()
        p = self.a / ".git" / "objects" / oid[:2] / oid[2:]
        p.chmod(0o644)
        p.unlink()

    def surum(self, metin):
        (self.a / "belge.txt").write_text(metin, encoding="utf-8", newline="")
        git(self.a, "add", "belge.txt")
        self.assertEqual(git(self.a, "commit", "-qm", "belge").returncode, 0)

    def test_gonderilmis_gecmisteki_kayip_gonderimi_durdurmaz(self):  # S-186
        self.surum("bir\n")
        self.surum("iki\n")
        self.assertTrue(self.sync(self.a, push=True)["push"])
        before = self.tip()
        self.sil(f"refs/remotes/origin/{self.branch}~1:belge.txt")
        self.surum("uc\n")
        res = self.sync(self.a, push=True)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertNotEqual(self.tip(), before)

    def test_gonderilecekteki_kayip_nedeni_ve_onarimi_ile_durur(self):  # S-186
        self.surum("bir\n")
        self.surum("iki\n")
        before = self.tip()
        self.sil("HEAD~1:belge.txt")
        res = self.sync(self.a, push=True)
        self.assertFalse(res["ok"])
        self.assertEqual(self.tip(), before)
        ileti = res["push_hata"][:300]  # senkron durumunda bu kadarı saklanır
        for parca in ("1 nesne kayıp", "git fetch --refetch", "git hash-object -w"):
            self.assertIn(parca, ileti)
        self.assertEqual(res["gizlilik"]["kayip"]["yollar"], ["belge.txt"])


class LeftoverDoesNotBlock(SyncCase):
    """Commit'e girmeyen tek bir korumalı dosya (ör. onay bekleyen başlatıcı) bütün senkronu durduruyordu: canlı
    vault'ta 63 deneme başarısız oldu, uzak yedek ~14 saat geride kaldı. Kalan dosya gelen değişikliklere değmiyorsa
    senkron çeker ve gönderir; dosya commit dışı kalır ve sonuçta raporlanır. Değiyorsa eskisi gibi durur."""

    def _tamper(self, root):
        p = Path(root) / "policy.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["yerel_deneme"] = True
        p.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="")

    def test_disjoint_leftover_syncs_and_reports(self):
        self.write(self.b, "B cihazından fener kaydı.")
        self.sync(self.b, push=True)
        ra = self.write(self.a, "A cihazından liman kaydı.")
        self._tamper(self.a)
        res = self.sync(self.a, push=True)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual(res["commit_disi"], ["policy.json"])
        self.assertEqual(git(self.a, "rev-parse", "HEAD").stdout.strip(), self.tip())
        self.assertIn(ra.id, ids(self.a))
        self.assertEqual(vcs.pending(self.a), ["policy.json"], "kurcalanmış dosya commit'e girmez")
        self.assertNotIn("yerel_deneme", git(self.a, "show", "HEAD:policy.json").stdout)

    def test_overlapping_leftover_still_stops(self):
        p = self.b / "pinned" / "Core.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("B\n", encoding="utf-8", newline="")
        vcs.commit(self.b, NOW, "bellek: pinned B")
        self.sync(self.b, push=True)
        q = self.a / "pinned" / "Core.md"
        q.parent.mkdir(parents=True, exist_ok=True)
        q.write_text("A\n", encoding="utf-8", newline="")
        with mock.patch.object(vcs, "commit", return_value={"committed": False}):
            with self.assertRaises(senkron.SyncError) as ctx:
                self.sync(self.a, push=True)
        self.assertIn("commit dışı", str(ctx.exception))
        self.assertEqual(q.read_text(encoding="utf-8"), "A\n")


@unittest.skipUnless(os.name == "posix", "sembolik bağlantı POSIX'te sınanır")
class GelenBaglanti(SyncCase):
    """Uzaktan gelen yeni sembolik bağlantı birleştirilmez: sonraki yazımlar onu izleyip kasa dışına yazardı."""

    def test_gelen_sembolik_baglanti_birlestirilmez(self):
        dis = self.tmp / "kasa-disi"
        dis.mkdir()
        os.symlink(dis, self.b / "notes-2027")
        git(self.b, "add", "-A")
        self.assertEqual(git(self.b, "commit", "-q", "-m", "bağlantı").returncode, 0)
        self.assertEqual(git(self.b, "push", "-q", "origin", self.branch).returncode, 0)
        with self.assertRaises(senkron.SyncError) as cm:
            self.sync(self.a, push=False)
        self.assertIn("sembolik bağlantı", str(cm.exception))
        self.assertFalse((self.a / "notes-2027").is_symlink())
        self.assertEqual(git(self.a, "status", "--porcelain").stdout.strip(), "")
