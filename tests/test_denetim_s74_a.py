"""S-74 denetim A: regresyon testleri (şema regex'leri, frontmatter NaN, CLI dayanıklılığı)."""

import argparse
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bellek import cli, frontmatter, night, schema

from .helpers import NOW, ONAY_ANI, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
ROOT = Path(__file__).resolve().parents[1]


class Sema(unittest.TestCase):
    def test_a1_sondaki_satir_sonu_reddedilir(self):  # A-1
        self.assertIsNone(schema.SCOPE_RE.match("proje\n"))
        self.assertIsNone(schema.ID_RE.match("2026-01-01-abc\n"))
        self.assertIsNone(schema.ISO_RE.match("2026-01-01T00:00:00Z\n"))
        self.assertIsNotNone(schema.SCOPE_RE.match("proje"))
        # due: gerçek tarih olmalı; sondaki satır sonu da geçmez (Draft one_line'a rağmen doğrudan doğrulama).
        for due in ("2026-02-30", "2026-13-01", "2026-12-01\n", "dün"):
            with self.assertRaises(schema.ValidationError):
                schema.validate(self._meta(due=due), "")

    def _meta(self, **extra):  # schema.validate için asgari geçerli kayıt
        m = {"kind": "task", "id": "2026-01-01-deneme", "scope": "global", "text": "deneme",
             "status": "active", "created": "2026-01-01T00:00:00Z", "valid_from": "2026-01-01T00:00:00Z",
             "authored_by": "agent", "state": "open",
             "source": {"type": "tool", "ref": "x:y"}}
        m["source"]["hash"] = schema.source_hash(m["source"])
        m.update(extra)
        return m

    def test_a2_quote_tipi_validation_error(self):  # A-2
        for field, value in (("quote", 5), ("quote", ["a"]), ("hash", 5), ("verified_at", 5)):
            src = {"type": "tool", "ref": "x:y", "hash": "h"}
            src[field] = value
            with self.assertRaises(schema.ValidationError, msg=field):
                schema._validate_source(src)
        schema.validate(self._meta(due="2026-12-01T09:00:00Z"), "")

    def test_a2_gecerli_kayit(self):  # A-2 (regresyon: doğrulayıcı sağlam kaydı reddetmesin)
        schema.validate(self._meta(), "")


class Frontmatter(unittest.TestCase):
    def test_a10_nan_reddedilir(self):  # A-10
        with self.assertRaises(ValueError):
            frontmatter.dump({"a": float("nan")}, "")
        with self.assertRaises(frontmatter.FrontmatterError):
            frontmatter.parse('---\n{"a": NaN}\n---\n')
        with self.assertRaises(frontmatter.FrontmatterError):
            frontmatter.parse('---\n{"a": Infinity}\n---\n')
        self.assertEqual(frontmatter.parse('---\n{"a": 1}\n---\nx\n')[0], {"a": 1})


class Cli(VaultCase):
    def cli(self, *args, env_extra=None, cwd=None):
        env = {**os.environ, "BELLEK_VAULT": str(self.root), **(env_extra or {})}
        env.pop("CLAUDECODE", None)
        return subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                              env=env, stdin=subprocess.DEVNULL, cwd=cwd)

    def test_a4_bozuk_config_dusurmez(self):  # A-4
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bellek" / "config.json"
            cfg.parent.mkdir()
            for bad in ("{bad", "[]"):
                cfg.write_text(bad, encoding="utf-8", newline="")
                env = {**os.environ, "XDG_CONFIG_HOME": d}
                env.pop("BELLEK_VAULT", None)
                r = subprocess.run([sys.executable, str(BIN), "card"], capture_output=True, text=True, env=env,
                                   stdin=subprocess.DEVNULL, cwd=d, timeout=60)
                self.assertNotIn("Traceback", r.stderr)
                self.assertIn("vault bulunamadı", r.stderr)
                self.assertEqual(r.stderr.count("okunamadı"), 1, r.stderr)  # bozuk dosya başına bir uyarı

    def test_config_non_string_vault_or_projects_clean_exit_1(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bellek" / "config.json"
            cfg.parent.mkdir()
            env = {**os.environ, "XDG_CONFIG_HOME": d}
            env.pop("BELLEK_VAULT", None)
            # Non-string vault
            cfg.write_text(json.dumps({"vault": 123}), encoding="utf-8", newline="")
            r = subprocess.run([sys.executable, str(BIN), "status"], capture_output=True, text=True, env=env,
                               stdin=subprocess.DEVNULL, cwd=d, timeout=60)
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertNotIn("iç hata", r.stderr)
            self.assertIn("metin", r.stderr)
            # Non-string projects
            cfg.write_text(json.dumps({"vault": str(self.root), "projects": ["a"]}), encoding="utf-8", newline="")
            r2 = subprocess.run([sys.executable, str(BIN), "projects", "dir", "--vault", str(self.root)],
                                capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, cwd=d, timeout=60)
            self.assertEqual(r2.returncode, 1, r2.stderr)
            self.assertNotIn("iç hata", r2.stderr)
            self.assertIn("metin", r2.stderr)
            # Valid string config still works
            cfg.write_text(json.dumps({"vault": str(self.root), "projects": str(Path(d) / "projs")}), encoding="utf-8", newline="")
            r3 = subprocess.run([sys.executable, str(BIN), "projects", "dir", "--vault", str(self.root)],
                                capture_output=True, text=True, env=env, stdin=subprocess.DEVNULL, cwd=d, timeout=60)
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(r3.stdout.strip(), str(Path(d) / "projs"))

    def test_a5_init_default_digerlerini_korur(self):  # A-5
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bellek" / "config.json"
            cfg.parent.mkdir()
            v = Path(d) / "v"
            cfg.write_text(json.dumps({"vault": str(v), "projects": "/tmp/p", "x": 1}), encoding="utf-8", newline="")
            env = {**os.environ, "XDG_CONFIG_HOME": d}
            env.pop("BELLEK_VAULT", None)
            subprocess.run([sys.executable, str(BIN), "init", str(v), "--default"], env=env, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=60)
            got = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(got["projects"], "/tmp/p")
            self.assertEqual(got["x"], 1)

    def test_a5_baska_vaultta_projects_duser_digerleri_kalir(self):  # A-5
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / "bellek" / "config.json"
            cfg.parent.mkdir()
            v2 = Path(d) / "v2"
            cfg.write_text(json.dumps({"vault": str(Path(d) / "eski"), "projects": "/tmp/eski-p", "x": 1}), encoding="utf-8", newline="")
            env = {**os.environ, "XDG_CONFIG_HOME": d}
            env.pop("BELLEK_VAULT", None)
            subprocess.run([sys.executable, str(BIN), "init", str(v2), "--default"], env=env, capture_output=True,
                           stdin=subprocess.DEVNULL, timeout=60)
            got = json.loads(cfg.read_text(encoding="utf-8"))
            self.assertEqual(got, {"vault": str(v2), "x": 1})  # eski vault'un projects'i taşınmaz

    def test_a6_eksik_arguman_ve_dosya(self):  # A-6
        for args in (("task", "add"), ("task", "done"), ("projects", "add")):
            r = self.cli(*args)
            self.assertEqual(r.returncode, 2, (args, r.stderr))
            self.assertNotIn("Traceback", r.stderr)
        r = self.cli("write", "--kind", "fact", "--text", "metin uzun yeter", "--source-type", "tool", "--ref", "x:1",
                     "--body-file", "/yok/dosya")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        r = self.cli("write", "--kind", "procedure", "--text", "metin uzun yeter", "--source-type", "tool", "--ref", "x:2",
                     "--skill-json", "/yok/skill.json")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)
        bad = Path(self.tmp) / "bozuk-skill.json"
        bad.write_text("{bozuk", encoding="utf-8", newline="")
        r = self.cli("write", "--kind", "procedure", "--text", "metin uzun yeter", "--source-type", "tool", "--ref", "x:3",
                     "--skill-json", str(bad))
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("Traceback", r.stderr)

    def test_a9_export_bozuk_not_atlar(self):  # A-9
        self.cli("write", "--kind", "fact", "--text", "dışa aktarılacak kayıt", "--source-type", "tool", "--ref", "x:1")
        bad = self.root / "notes" / "2026" / "01"
        bad.mkdir(parents=True, exist_ok=True)
        (bad / "2026-01-01-bozuk.md").write_text("frontmatter yok", encoding="utf-8", newline="")
        (bad / "2026-01-02-ikili.md").write_bytes(b"\xff\xfe bozuk")
        r = self.cli("export")
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("dışa aktarılacak", r.stdout)
        self.assertEqual(r.returncode, 1)

    def test_a11_kinds_kirpilir_ve_denetlenir(self):  # A-11
        self.assertEqual(self.cli("recall", "deneme", "--kinds", "fact, lesson").returncode, 0)
        r = self.cli("recall", "deneme", "--kinds", "yokturbu")
        self.assertEqual(r.returncode, 2)

    def test_a14_bozuk_sayac_status_dusurmez(self):  # A-14
        log = self.root / "log"
        log.mkdir(exist_ok=True)
        (log / "counters.jsonl").write_text(
            '{"name":"x","value":"abc"}\n{"value":1}\n{"name":"ok","value":2}\n"bozuk"\n[1]\n'
            '{"name":"y","value":1,"labels":"metin"}\n', encoding="utf-8", newline="")
        r = self.cli("status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ok: 2", r.stdout)

    def test_a1_due_gercek_tarih_ister(self):  # A-1
        r = self.cli("task", "add", "Geçersiz vade", "--due", "2026-02-30")
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        ok = self.cli("task", "add", "Geçerli vade", "--due", "2026-12-01")
        self.assertEqual(ok.returncode, 0, ok.stderr)


class Proposals(VaultCase):
    """A-7: `proposals/.expired/` yoksa (temiz klon) onay kararı yazıldıktan sonra çökmemeli."""

    BASE = "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."
    MID = "Sunucu yedeği her gece restic ile alınır."

    def test_a7_expired_yoksa_da_onay_tasir(self):  # A-7
        self.w(draft(self.BASE))
        self.w(draft(self.MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")
        night.run(self.root, "2026-11-12T14:00:00Z")
        (meta, p), = night.list_proposals(self.root)
        exp = self.root / "proposals" / ".expired"
        if exp.exists():
            shutil.rmtree(exp)  # boş klasör git'te izlenmez: klonlanan vault'ta yok
        args = argparse.Namespace(vault=str(self.root), op="approve", id=meta["id"], reason="aynı olgu", cmd="proposals",
                                  json=False, session="")
        with mock.patch.object(cli, "_interactive_human", return_value=True), \
                mock.patch.object(cli, "find_vault", return_value=self.root), \
                mock.patch.object(cli, "utcnow", return_value=ONAY_ANI), \
                mock.patch.object(cli, "_autocommit"), redirect_stdout(io.StringIO()):
            code = cli.cmd_proposals(args)
        self.assertEqual(code, 0)
        self.assertFalse(p.exists())
        self.assertTrue((exp / p.name).exists())


class Canary(VaultCase):
    def cli(self, *args):
        return subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                              env={**os.environ, "BELLEK_VAULT": str(self.root)}, stdin=subprocess.DEVNULL)

    def test_a12_gecici_dizin_temizlenir(self):  # A-12
        self.w(draft("Kanarya için bir kayıt."))
        self.w(draft("Kanarya kararı.", kind="decision"), now="2026-11-12T13:00:00Z")
        self.w(draft("Kanarya tercihi.", kind="preference"), now="2026-11-12T13:00:01Z")
        arc = self.tmp / "y.tar.gz"
        self.cli("backup", "--out", str(arc))
        tmpdir = Path(tempfile.gettempdir())
        before = {p.name for p in tmpdir.glob("bellek-kanarya-*")}
        r = self.cli("canary", str(arc))
        self.assertEqual(r.returncode, 0, r.stderr)
        after = {p.name for p in tmpdir.glob("bellek-kanarya-*")}
        self.assertEqual(after - before, set())

    def test_a12_self_test_notsuz_arsivde_dusmez(self):  # A-12
        arc = self.tmp / "bos.tar.gz"
        (self.tmp / "MANIFEST.json").write_text('{"files": {}}', encoding="utf-8", newline="")
        with tarfile.open(arc, "w:gz") as t:
            t.add(self.tmp / "MANIFEST.json", arcname="MANIFEST.json")
        r = self.cli("canary", str(arc), "--self-test")
        self.assertEqual(r.returncode, 1, (r.stdout, r.stderr))
        self.assertNotIn("Traceback", r.stderr)
        self.assertIn("notes/", r.stderr)


class Backfill(VaultCase):
    def test_f8_dizin_adi_sanitize_edilir(self):  # F-8
        proj = Path(self.tmp) / "a.b"
        proj.mkdir()
        home = Path(self.tmp) / "home"
        # Kodla aynı kural: harf/rakam dışı her karakter "-" olur (tempfile adı `_` içerebilir; eski sürüm yalnız `/` ve `.`
        # dönüştürüyordu ve rastgele adda aralıklı 0 verirdi).
        d = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(proj.resolve()))
        d.mkdir(parents=True)
        lines = [{"type": "user", "sessionId": "abc12345", "cwd": str(proj), "timestamp": "2026-11-10T10:00:00Z",
                  "message": {"role": "user", "content": "Oturumdan içe aktarılacak istem"}}]
        (d / "s.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8", newline="")
        env = {**os.environ, "BELLEK_VAULT": str(self.root), "HOME": str(home), "USERPROFILE": str(home)}
        r = subprocess.run([sys.executable, str(BIN), "backfill", "--json"], capture_output=True, text=True,
                           env=env, stdin=subprocess.DEVNULL, cwd=proj, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["written"], 1, r.stdout)


class FixtureRun(unittest.TestCase):
    def test_a8_eksik_dosya_traceback_vermez(self):  # A-8
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "fixture_run.py"), "--no-manifest",
                            "--cases", "/yok/c.json", "--corpus", "/yok/k.json"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 15)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
