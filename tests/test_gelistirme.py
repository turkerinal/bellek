"""S-96 geliştirme modu: ilk kod düzenlemesinde protokol, son testten sonra değişen kodda tur sonu hatırlatması."""

import json
import re
import unittest
from pathlib import Path
from unittest import mock

from bellek import gelistirme, index, projects
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

PLUGIN = Path(__file__).resolve().parents[1] / "bellek" / "hosts" / "opencode_plugin.js"


def run(root, payload, host="claude"):
    out = hook.handle(host, root, payload, None, NOW)
    return json.loads(out) if out.strip().startswith("{") else out


def ctx(out):
    return (out.get("hookSpecificOutput") or {}).get("additionalContext", "")


class Base(VaultCase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "depo"
        (self.repo / ".git").mkdir(parents=True)
        (self.repo / "src").mkdir()
        self.py = str(self.repo / "src" / "a.py")
        self.md = str(self.repo / "README.md")

    def edit(self, sid, path, host="claude", tool="Edit", plugin_dev=True):
        key = "filePath" if host == "opencode" else "file_path"
        extra = {"plugin_dev": 1} if host == "opencode" and plugin_dev else {}
        return run(self.root, {"hook_event_name": "PostToolUse", "session_id": sid, "cwd": str(self.root),
                               "tool_name": tool, "tool_input": {key: path}, **extra}, host)

    def bash(self, sid, cmd, host="codex", tool="Bash"):
        extra = {"plugin_dev": 1} if host == "opencode" else {}
        return run(self.root, {"hook_event_name": "PostToolUse", "session_id": sid, "cwd": str(self.root),
                               "tool_name": tool, "tool_input": {"command": cmd}, **extra}, host)

    def stop(self, sid, host="codex", **kw):
        return run(self.root, {"hook_event_name": "Stop", "session_id": sid, "cwd": str(self.root), **kw}, host)


class Siniflama(unittest.TestCase):
    def test_test_komutlari(self):
        evet = ["pytest -q", "python3 -m pytest tests/x.py", "python3 -m unittest discover -s tests -t .",
                "cd a && npm test", "npm run test -- --watch=false", "pnpm test", "yarn test", "cargo test --all",
                "go test ./...", "make check", "make -j4 test", "./run-tests.sh", "bash scripts/test.sh",
                "systemd-run --user --scope timeout 900 python3 -m unittest", "npx vitest run", "tox -e py312",
                "mvn -q test", "./gradlew build test", "deno test", "ctest --output-on-failure"]
        hayir = ["ls tests", "git commit -m 'test ekle'", "echo pytest-like", "cat tests/test_a.py", "grep -n test x",
                 "git log", "python3 setup.py", "make", "npm install", "attestation"]
        for c in evet:
            self.assertTrue(gelistirme.is_test_command(c), c)
        for c in hayir:
            self.assertFalse(gelistirme.is_test_command(c), c)

    def test_kod_dosyasi(self):
        self.assertTrue(gelistirme.is_code("/x/a.py"))
        self.assertTrue(gelistirme.is_code("B.TSX"))
        self.assertFalse(gelistirme.is_code("/x/README.md"))
        self.assertFalse(gelistirme.is_code("/x/pyproject.toml"))

    def test_eklenti_kalibi_python_ile_ayni(self):
        js = PLUGIN.read_text(encoding="utf-8")
        m = re.search(r"const TEST_RE = new RegExp\(String\.raw`([^`]*)`\)", js)
        self.assertIsNotNone(m, "eklentide TEST_RE yok")
        self.assertEqual(m.group(1), gelistirme.TEST_RE_SRC, "eklenti ve Python test kalıbı ayrıştı")


class Protokol(Base):
    def test_ilk_kod_duzenlemesinde_bir_kez(self):
        first = ctx(self.edit("p1", self.py))
        self.assertIn("bellek development mode", first)
        self.assertIn(str(self.repo), first)
        self.assertEqual(ctx(self.edit("p1", str(self.repo / "src" / "b.py"))), "", "aynı depoda ikinci kez girmez")

    def test_belge_ve_depo_disi_acmaz(self):
        self.assertEqual(ctx(self.edit("p2", self.md)), "")
        self.assertEqual(ctx(self.edit("p2", str(self.tmp / "yok" / "a.py"))), "", "git deposu değil")
        self.assertEqual(ctx(self.edit("p2", str(self.root / "araclar" / "x.py"))), "", "vault içi")

    def test_sikistirma_sonrasi_yeniden(self):
        self.assertTrue(ctx(self.edit("p3", self.py)))
        run(self.root, {"hook_event_name": "SessionStart", "session_id": "p3", "source": "compact"})
        self.assertIn("bellek development mode", ctx(self.edit("p3", self.py)))

    def test_kapatilabilir(self):
        (self.root / "prefs.json").write_text(json.dumps({"gelistirme": False}), encoding="utf-8", newline="")
        self.assertEqual(ctx(self.edit("p4", self.py)), "")
        self.assertNotIn("after the last test run", json.dumps(self.stop("p4")))
        (self.root / "prefs.json").unlink()
        with mock.patch.dict("os.environ", {"BELLEK_GELISTIRME": "0"}):
            self.assertEqual(ctx(self.edit("p5", self.py)), "")

    def test_proje_kurallari_oturum_kapsami_baskaysa(self):
        projects.add(self.root, "depo", [str(self.repo)], "Depo", NOW)
        self.w(draft("Depoda testler MemoryMax ile koşulur.", kind="lesson", scope="depo",
                     extra={"pattern": "sınırsız", "why_wrong": "oom"}),
               draft("Global kural kartta zaten var.", kind="lesson", extra={"pattern": "x", "why_wrong": "y"}))
        index.rebuild(self.root, NOW)
        out = ctx(self.edit("p6", self.py))
        self.assertIn("Rules of project `depo`", out)
        self.assertIn("MemoryMax", out)
        self.assertNotIn("Global kural", out, "global kayıt kartta zaten var")
        # Oturum zaten proje kapsamındaysa kurallar kartta: tekrar edilmez.
        out2 = run(self.root, {"hook_event_name": "PostToolUse", "session_id": "p7", "cwd": str(self.repo),
                               "tool_name": "Edit", "tool_input": {"file_path": self.py}})
        self.assertIn("bellek development mode", ctx(out2))
        self.assertNotIn("Rules of project", ctx(out2))

    def test_agy_sonraki_tura_tasir(self):
        out = run(self.root, {"hook_event_name": "PostToolUse", "session_id": "p8", "cwd": str(self.root),
                              "tool_name": "write_file", "tool_input": {"file_path": self.py}}, "agy")
        self.assertNotIn("injectSteps", json.dumps(out))
        from bellek import session
        st = session.load(self.root, session.session_key("p8"))
        self.assertIn("bellek development mode", st.get("agy_note", ""))


class TestKapisi(Base):
    def test_codex_testsiz_degisiklik_bir_kez_hatirlatir_engellemez(self):
        # S-161: hatırlatma turu durdurmaz; kullanıcıya görünen not olarak düşer.
        self.edit("t1", self.py, host="codex")
        first = self.stop("t1")
        self.assertIn("after the last test run", json.dumps(first))
        self.assertNotIn("after the last test run", first.get("reason", ""))
        second = self.stop("t1")
        self.assertNotIn("after the last test run", json.dumps(second, ensure_ascii=False), "aynı bölümde bir kez")

    def test_test_kosunca_temizlenir_yeni_degisiklik_yeni_bolum(self):
        self.edit("t2", self.py, host="codex")
        self.bash("t2", "python3 -m pytest -q")
        self.assertNotIn("after the last test run", json.dumps(self.stop("t2")))
        self.edit("t2", self.py, host="codex")
        self.assertIn("after the last test run", json.dumps(self.stop("t2")))

    def test_test_disi_komut_temizlemez(self):
        self.edit("t3", self.py, host="codex")
        self.bash("t3", "ls tests")
        self.assertIn("after the last test run", json.dumps(self.stop("t3")))

    def test_belge_degisikligi_tetiklemez(self):
        self.edit("t4", self.md, host="codex")
        self.assertNotIn("after the last test run", json.dumps(self.stop("t4")))

    def test_opencode_engellemez_sonraki_tura_not(self):
        self.edit("t5", self.py, host="opencode")
        out = self.stop("t5", host="opencode")
        self.assertNotIn("decision", out)
        self.assertIn("previous turn ended with code changed", ctx(out))
        self.bash("t5", "npm test", host="opencode", tool="bash")
        self.edit("t5", self.py, host="opencode")
        self.assertIn("previous turn ended", ctx(self.stop("t5", host="opencode")))

    def test_eski_opencode_eklentisi_yanlis_alarm_vermez(self):
        # Eklenti sunucu açılışında yüklenir: motor güncel, eklenti eski olabilir. Eski eklenti test komutunu
        # yollamaz; iz tutulsaydı testler koşsa bile her tur "test koşmadı" denirdi.
        self.edit("t7", self.py, host="opencode", plugin_dev=False)
        self.assertNotIn("after the last test run", json.dumps(self.stop("t7", host="opencode")))

    def test_bilinmeyen_host_atlanir(self):
        run(self.root, {"hook_event_name": "PostToolUse", "session_id": "t6", "cwd": str(self.root),
                        "tool_name": "write_file", "tool_input": {"file_path": self.py}}, "agy")
        out = run(self.root, {"hook_event_name": "Stop", "session_id": "t6", "cwd": str(self.root)}, "agy")
        self.assertNotIn("after the last test run", json.dumps(out))

    def _transcript(self, *uses):
        p = self.tmp / "t.jsonl"
        lines = [json.dumps({"type": "user", "message": {"content": "x"}})]
        for i, (name, inp) in enumerate(uses):
            lines.append(json.dumps({"type": "assistant", "message": {"content": [
                {"type": "text", "text": "..."}, {"type": "tool_use", "id": f"tu{i}", "name": name, "input": inp}]}}))
        lines.append("{bozuk satır")
        p.write_text("\n".join(lines), encoding="utf-8", newline="")
        return str(p)

    def test_claude_dokumden_okur(self):
        t = self._transcript(("Edit", {"file_path": self.py}), ("Bash", {"command": "pytest"}),
                             ("Edit", {"file_path": self.py}))
        out = self.stop("c1", host="claude", transcript_path=t)
        self.assertIn("after the last test run", out.get("systemMessage", ""))
        self.assertNotIn("after the last test run", out.get("reason", ""))
        self.assertNotIn("after the last test run", json.dumps(self.stop("c1", host="claude", transcript_path=t)))

    def test_claude_test_sonda_ise_gecer(self):
        t = self._transcript(("Edit", {"file_path": self.py}), ("Bash", {"command": "cargo test"}),
                             ("Edit", {"file_path": self.md}))
        self.assertNotIn("after the last test run", json.dumps(self.stop("c2", host="claude", transcript_path=t)))

    def test_claude_yineleyen_kayitlari_okumaz(self):
        # Canlıda döküm araç çağrılarını `api-request-blob` satırında sonradan yineler: test sonrası sayılmamalı.
        t = self._transcript(("Edit", {"file_path": self.py}), ("Bash", {"command": "pytest"}))
        with open(t, "a", encoding="utf-8") as f:
            f.write("\n" + json.dumps({"type": "api-request-blob", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": "tu0", "name": "Edit", "input": {"file_path": self.py}}]}}))
        self.assertNotIn("after the last test run", json.dumps(self.stop("c5", host="claude", transcript_path=t)))

    def test_claude_dokum_yoksa_atlar(self):
        self.edit("c3", self.py)
        self.assertNotIn("after the last test run", json.dumps(self.stop("c3", host="claude")))

    def test_hafiza_kapisi_sonraki_stopta(self):
        # Test hatırlatması not olarak düşer; "kayıt yok" kapısı aynı Stop'ta çalışmaya devam eder.
        t = self._transcript(("Edit", {"file_path": self.py}))
        run(self.root, {"hook_event_name": "PostToolUse", "session_id": "c4", "cwd": str(self.root),
                        "tool_name": "Edit", "tool_input": {"file_path": self.py}})
        first = self.stop("c4", host="claude", transcript_path=t)
        self.assertIn("after the last test run", first.get("systemMessage", ""))
        self.assertIn("no memory record", first["reason"])
        second = self.stop("c4", host="claude", transcript_path=t, stop_hook_active=True)
        self.assertEqual(second, {})


if __name__ == "__main__":
    unittest.main()
