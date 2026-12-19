"""bellek ortak: CLI'lar arası MCP/skill eşitleme ve stdio↔HTTP MCP köprüsü."""

import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

from bellek import ortak
from bellek.edge.mcp_kopru import Kopru


def _yaz(p: Path, data) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), encoding="utf-8", newline="")


def _skill(kok: Path, ad: str, govde: str = "Bir iş yapar.") -> Path:
    d = kok / ad
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(f"---\nname: {ad}\ndescription: {govde}\n---\n{govde}\n", encoding="utf-8", newline="")
    return d


class Ortam(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.cfg = self.home / ".config"
        self.vault = Path(self.tmp.name) / "vault"
        self.vault.mkdir(parents=True)
        self.y = ortak.yollar(self.home, self.cfg)
        self.cagrilar = []

    def run_sahte(self, argv):
        self.cagrilar.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def oc(self, servers):
        _yaz(self.y["opencode"], {"$schema": "x", "mcp": {"servers": servers}, "compaction": {"auto": True}})

    def uygula(self):
        return ortak.uygula(self.home, self.cfg, self.vault, run=self.run_sahte, lanc=["/py", "/motor/bellek"])


class MCPTest(Ortam):
    def test_stdio_opencode_dan_agy_ve_claude_a(self):
        self.oc({"masa": {"type": "local", "command": ["/bin/masa", "--live"], "environment": {"MOD": "tam"}}})
        _yaz(self.y["agy"], {"mcpServers": {}})
        res = self.uygula()
        self.assertTrue(res["ok"], res["hatalar"])
        ag = json.loads(self.y["agy"].read_text(encoding="utf-8"))
        self.assertEqual(ag["mcpServers"]["masa"], {"command": "/bin/masa", "args": ["--live"], "env": {"MOD": "tam"}})
        argv = self.cagrilar[0]
        self.assertEqual(argv[1:6], ["mcp", "add-json", "-s", "user", "masa"])
        self.assertEqual(json.loads(argv[6]), {"type": "stdio", "command": "/bin/masa", "args": ["--live"], "env": {"MOD": "tam"}})

    def test_var_olan_ustune_yazilmaz_farki_bildirir(self):
        self.oc({"x": {"type": "local", "command": ["/bin/a"]}})
        _yaz(self.y["agy"], {"mcpServers": {"x": {"command": "/bin/b"}}})
        _yaz(self.y["claude"], {"mcpServers": {"x": {"type": "stdio", "command": "/bin/a", "args": []}}})
        res = self.uygula()
        self.assertEqual(json.loads(self.y["agy"].read_text(encoding="utf-8"))["mcpServers"]["x"], {"command": "/bin/b"})
        self.assertEqual(self.cagrilar, [])
        self.assertIn("farkli", [r["durum"] for r in res["plan"]["mcp"]["rapor"]])

    def test_ters_yon_claude_dan_opencode_a_bicim_korunur(self):
        self.oc({})
        _yaz(self.y["claude"], {"mcpServers": {"cb": {"type": "stdio", "command": "/bin/cb", "args": ["-q"], "env": {}}}})
        _yaz(self.y["agy"], {"mcpServers": {"cb": {"command": "/bin/cb", "args": ["-q"]}}})
        self.uygula()
        oc = json.loads(self.y["opencode"].read_text(encoding="utf-8"))
        self.assertEqual(oc["mcp"]["servers"]["cb"], {"type": "local", "command": ["/bin/cb", "-q"]})
        self.assertEqual(oc["compaction"], {"auto": True})  # başka anahtara dokunulmaz

    def test_kapali_ve_oauth_kapali_eslenir(self):
        self.oc({"g": {"type": "remote", "url": "https://g/mcp", "oauth": {"client_id": "x"}},
                 "k": {"type": "local", "command": ["/bin/k"], "disabled": True}})
        res = self.uygula()
        self.assertTrue(res["ok"], res["hatalar"])
        self.assertFalse(self.cagrilar)
        self.assertEqual(len(res["eklenen"]), 6)
        cl = json.loads(self.y["claude"].read_text(encoding="utf-8"))
        yerel = cl["projects"][str(self.vault.resolve())]
        self.assertEqual(set(yerel["disabledMcpServers"]), {"g", "k"})
        self.assertNotIn("oauth", yerel["mcpServers"]["g"])
        self.assertTrue(json.loads(self.y["agy"].read_text(encoding="utf-8"))["mcpServers"]["k"]["disabled"])
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_duz_gizli_anahtar_kopyalanmaz(self):
        self.oc({"w": {"type": "remote", "url": "http://127.0.0.1:8000/mcp", "headers": {"Authorization": "Bearer s3cr3t"}},
                 "e": {"type": "local", "command": ["/bin/e"], "environment": {"API_KEY": "abc"}}})
        res = self.uygula()
        self.assertEqual(res["eklenen"], [])
        self.assertEqual(self.cagrilar, [])
        self.assertFalse(self.y["agy"].exists() and "s3cr3t" in self.y["agy"].read_text(encoding="utf-8"))
        self.assertTrue(all(r["durum"] == "gizli-duz" for r in res["plan"]["mcp"]["rapor"]))

    def test_dosya_basvurulu_baslik_claude_yardimci_agy_kopru(self):
        self.oc({"w": {"type": "remote", "url": "http://127.0.0.1:8000/mcp",
                       "headers": {"Authorization": "Bearer {file:~/.secrets/w}"}}})
        _yaz(self.y["agy"], {"mcpServers": {}})
        self.uygula()
        g = json.loads(self.cagrilar[0][6])
        self.assertNotIn("headers", g)
        self.assertIn("mcp-baslik", g["headersHelper"])
        self.assertIn("{file:~/.secrets/w}", g["headersHelper"])
        ag = json.loads(self.y["agy"].read_text(encoding="utf-8"))["mcpServers"]["w"]
        self.assertEqual(ag["command"], "/py")
        self.assertEqual(ag["args"][:4], ["/motor/bellek", "mcp-kopru", "--url", "http://127.0.0.1:8000/mcp"])
        # geri okununca ortak biçim aynı: tekrar uygulamak bir şey eklemez, fark da bildirmez
        _yaz(self.y["claude"], {"mcpServers": {"w": g}})
        self.cagrilar.clear()
        res = self.uygula()
        self.assertEqual(res["eklenen"], [])
        self.assertEqual([r for r in res["plan"]["mcp"]["rapor"] if r["ad"] == "w"], [])

    def test_bozuk_dosyaya_dokunulmaz(self):
        self.oc({"m": {"type": "local", "command": ["/bin/m"]}})
        self.y["agy"].parent.mkdir(parents=True, exist_ok=True)
        self.y["agy"].write_text("{bozuk", encoding="utf-8", newline="")
        res = self.uygula()
        self.assertEqual(self.y["agy"].read_text(encoding="utf-8"), "{bozuk")
        self.assertIn("agy", res["plan"]["mcp"]["okunamayan"])

    def test_dislama(self):
        self.oc({"m": {"type": "local", "command": ["/bin/m"]}})
        _yaz(self.y["ayar"], {"haric_mcp": ["m"]})
        self.assertEqual(self.uygula()["eklenen"], [])



class OrtakBesHost(Ortam):
    def toml(self, metin):
        p = self.y["codex"]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(metin, encoding="utf-8", newline="")

    def test_codex_kapali_kaynak_ve_hermes_tur(self):
        self.toml('[mcp_servers."ornek.x"]\ncommand = "tool"\nenabled = false\nargs = ["merhaba"]\n')
        _yaz(self.y["hermes"], {"mcp_servers": {}})
        self.oc({})
        res = self.uygula()
        self.assertTrue(res["ok"], res["hatalar"])
        self.assertEqual(len(res["eklenen"]), 4)
        self.assertFalse(self.cagrilar)
        oc = json.loads(self.y["opencode"].read_text(encoding="utf-8"))["mcp"]["servers"]
        self.assertTrue(oc["ornek.x"]["disabled"])
        self.assertFalse(json.loads(self.y["hermes"].read_text(encoding="utf-8"))["mcp_servers"]["ornek.x"]["enabled"])
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_hermes_yaml_yorumlar_kalir(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("isteğe bağlı PyYAML kurulu değil")
        p = self.y["hermes"]
        p.parent.mkdir(parents=True)
        p.write_text('# keep\nmcp_servers:\n  h:\n    command: tool\n    enabled: false\nmodel: abc\n', encoding="utf-8", newline="")
        self.oc({"b": {"type": "local", "command": ["work"], "disabled": True}})
        res = self.uygula()
        self.assertTrue(res["ok"], res["hatalar"])
        self.assertIn("# keep", p.read_text(encoding="utf-8"))
        self.assertEqual(yaml.safe_load(p.read_text(encoding="utf-8"))["model"], "abc")
        self.assertFalse(yaml.safe_load(p.read_text(encoding="utf-8"))["mcp_servers"]["b"]["enabled"])
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_toml_yorum_izin_ve_sirlar(self):
        import tomllib
        eski = '# keep\n[features]\nhooks = true\n[mcp_servers.me]\ncommand = "keep"\nenabled = true\n'
        self.toml(eski)
        self.oc({"me": {"type": "local", "command": ["keep"], "disabled": True},
                 "w": {"type": "remote", "url": "https://example.org/mcp", "disabled": True,
                       "headers": {"Authorization": "Bearer {env:EXAMPLE}"}},
                 "a": {"type": "remote", "url": "https://example.org/a", "disabled": True,
                       "oauth": {"client_secret": "no-copy"}},
                 "b": {"type": "local", "command": ["bin", "--token", "no-copy"], "disabled": True}})
        res = self.uygula()
        self.assertTrue(res["ok"], res["hatalar"])
        raw = self.y["codex"].read_text(encoding="utf-8")
        self.assertTrue(raw.startswith(eski))
        data = tomllib.loads(raw)["mcp_servers"]
        self.assertTrue(data["me"]["enabled"])
        self.assertFalse(data["w"]["enabled"])
        self.assertIn("mcp-kopru", data["w"]["args"])
        self.assertEqual(data["a"], {"url": "https://example.org/a", "enabled": False})
        for host in ("codex", "agy", "claude"):
            self.assertNotIn("no-copy", self.y[host].read_text(encoding="utf-8"))
        self.assertIn("durum", {r["durum"] for r in res["plan"]["mcp"]["rapor"]})

    def test_bozuk_toml_ve_eksik_hermes(self):
        self.toml("[bozuk")
        self.oc({"b": {"type": "local", "command": ["b"], "disabled": True}})
        res = self.uygula()
        self.assertEqual(res["plan"]["mcp"]["okunamayan"], ["codex"])
        self.assertEqual(self.y["codex"].read_text(encoding="utf-8"), "[bozuk")
        self.assertFalse(self.y["hermes"].exists())

    def test_claude_kapali_kasa_olmadan_kuresel_acilmaz(self):
        self.oc({"k": {"type": "local", "command": ["k"], "enabled": False}})
        res = ortak.uygula(self.home, self.cfg, run=self.run_sahte)
        self.assertFalse(self.cagrilar)
        self.assertFalse(self.y["claude"].exists())
        self.assertIn("claude", {r["host"] for r in res["plan"]["mcp"]["rapor"]})

    def test_claude_yerel_kapali_kaynak(self):
        yerel = {"mcpServers": {"k": {"command": "tool"}}, "disabledMcpServers": ["k"]}
        _yaz(self.y["claude"], {"projects": {str(self.vault.resolve()): yerel}})
        self.uygula()
        self.assertFalse(json.loads(self.y["opencode"].read_text(encoding="utf-8"))["mcp"]["k"]["enabled"])
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_skill_iki_yon_ve_kasa_tek_hedef(self):
        k = _skill(self.home / ".codex/skills", "tasima")
        _skill(self.home / ".hermes/skills", "ters")
        _skill(self.vault / ".claude/skills", "kasa")
        res = self.uygula()
        self.assertEqual((self.home / ".hermes/skills/tasima").resolve(), k)
        self.assertTrue((self.home / ".agents/skills/ters").is_symlink())
        self.assertFalse((self.home / ".agents/skills/kasa").exists())
        self.assertEqual(len([x for x in res["plan"]["skill"]["ekle"] if x["ad"] == "kasa"]), 1)
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_hermes_kasa_skill_yerel_kalir(self):
        kay = _skill(self.vault / ".hermes/skills", "deneme")
        self.uygula()
        self.assertEqual((self.vault / ".agents/skills/deneme").resolve(), kay.resolve())
        self.assertFalse((self.home / ".agents/skills/deneme").exists())
        self.assertEqual(self.uygula()["eklenen"], [])

    def test_yerel_izin_kisitini_dusurmez(self):
        self.toml('[mcp_servers.x]\ncommand = "tool"\nenabled_tools = []\n')
        res = self.uygula()
        self.assertFalse(res["eklenen"])
        self.assertTrue(res["plan"]["mcp"]["rapor"])


class SkillTest(Ortam):
    def test_kuresel_skill_bag_ile_paylasilir(self):
        kaynak = _skill(self.home / ".claude" / "skills", "video")
        res = self.uygula()
        hedef = self.home / ".gemini" / "config" / "skills" / "video"
        self.assertTrue(hedef.is_symlink())
        self.assertEqual(hedef.resolve(), kaynak.resolve())
        self.assertIn("skill video → agy (kuresel)", res["eklenen"])

    def test_agents_kokundeki_claude_a_da_gider(self):
        _skill(self.home / ".agents" / "skills", "rapor")
        self.uygula()
        self.assertTrue((self.home / ".claude" / "skills" / "rapor" / "SKILL.md").is_file())

    def test_agy_skilli_agy_ye_bellek_onekliye_dokunulmaz(self):
        _skill(self.home / ".claude" / "skills", "agy")
        _skill(self.home / ".claude" / "skills", "bellek-x")
        self.uygula()
        sk = self.home / ".gemini" / "config" / "skills"
        self.assertFalse((sk / "agy").exists())
        self.assertFalse((sk / "bellek-x").exists())

    def test_senkron_yalniz_tasinabilir(self):
        s = self.home / ".claude" / "skills" / "synced" / "kova"
        _skill(s, "pdf")
        _skill(s, "docx", "Use mcp__docs__create to write.")
        res = self.uygula()
        self.assertTrue((self.home / ".claude" / "skills" / "pdf").is_symlink())
        self.assertFalse((self.home / ".claude" / "skills" / "docx").exists())
        self.assertIn("docx", [a["ad"] for a in res["plan"]["skill"]["atla"]])

    def test_opencode_yerel_yasak_korunur_tanim_paylasilir(self):
        _skill(self.home / ".agents" / "skills", "gizle")
        _yaz(self.y["opencode"], {"policies": [{"action": "skill.use", "resource": "gizle", "effect": "deny"}]})
        self.uygula()
        self.assertTrue((self.home / ".claude" / "skills" / "gizle").exists())
        self.assertEqual(json.loads(self.y["opencode"].read_text(encoding="utf-8"))["policies"][0]["effect"], "deny")

    def test_vault_kapsami_ve_bos_dizin(self):
        _skill(self.vault / ".claude" / "skills", "video-yap")
        (self.vault / ".claude" / "skills" / "bos").mkdir()
        self.uygula()
        self.assertTrue((self.vault / ".agents" / "skills" / "video-yap").is_symlink())
        self.assertFalse((self.vault / ".agents" / "skills" / "bos").exists())

    def test_sarkan_bag_temizlenir_tekrar_bos(self):
        kaynak = _skill(self.home / ".claude" / "skills", "gecici")
        self.uygula()
        import shutil
        shutil.rmtree(kaynak)
        res = self.uygula()
        self.assertEqual(len(res["temizlenen"]), 2)
        self.assertFalse((self.home / ".gemini" / "config" / "skills" / "gecici").is_symlink())
        self.assertEqual(self.uygula()["eklenen"], [])


class GeceTest(unittest.TestCase):
    """Gece turu eşitlemeyi kendiliğinden yapar (yalıtılmış HOME); BELLEK_ORTAK=0 kapatır."""

    def _kos(self, ortak_env: str | None):
        from unittest import mock
        from bellek import cli, vault
        with tempfile.TemporaryDirectory() as t:
            home = Path(t) / "home"
            root = vault.init_vault(Path(t) / "v")
            _skill(home / ".claude" / "skills", "rapor")
            env = {"HOME": str(home), "USERPROFILE": str(home), "XDG_CONFIG_HOME": str(home / ".config"), "BELLEK_ORTAK": ortak_env or ""}
            with mock.patch.dict(os.environ, env), mock.patch.object(Path, "home", lambda: home), \
                    mock.patch("sys.stdout", new_callable=io.StringIO):
                rc = cli.main(["night", "--vault", str(root)])
            return rc, (home / ".gemini" / "config" / "skills" / "rapor").is_symlink()

    def test_gece_esitler(self):
        self.assertEqual(self._kos(None), (0, True))

    def test_kapatilabilir(self):
        self.assertEqual(self._kos("0"), (0, False))


class BasvuruTest(unittest.TestCase):
    def test_dosya_ve_ortam(self):
        with tempfile.TemporaryDirectory() as t:
            f = Path(t) / "k"
            f.write_text("anahtar\n", encoding="utf-8", newline="")
            os.environ["ORTAK_TEST_X"] = "e"
            self.addCleanup(os.environ.pop, "ORTAK_TEST_X", None)
            os.environ["BELLEK_SECRET_DIRS"] = t  # G-08: geçici klasör izinli sır klasörü olarak verilir
            self.addCleanup(os.environ.pop, "BELLEK_SECRET_DIRS", None)
            self.assertEqual(ortak.basliklar([f"Authorization=Bearer {{file:{f}}}", "X={env:ORTAK_TEST_X}"]),
                             {"Authorization": "Bearer anahtar", "X": "e"})


class _Sunucu(BaseHTTPRequestHandler):
    beklenen = "Bearer anahtar"
    def log_message(self, *a):
        pass

    def do_POST(self):
        if self.headers.get("Authorization") != self.beklenen:
            self.send_response(401); self.end_headers(); return
        ileti = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "id" not in ileti:
            self.send_response(202); self.end_headers(); return
        if ileti["method"] == "initialize":
            govde = json.dumps({"jsonrpc": "2.0", "id": ileti["id"], "result": {"protocolVersion": "2025-06-18"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "oturum-1")
            self.send_header("Content-Length", str(len(govde)))
            self.end_headers(); self.wfile.write(govde); return
        ok = self.headers.get("Mcp-Session-Id") == "oturum-1" and self.headers.get("MCP-Protocol-Version") == "2025-06-18"
        veri = json.dumps({"jsonrpc": "2.0", "id": ileti["id"], "result": {"ok": ok}})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"event: message\ndata: {veri}\n\n".encode())

    def do_DELETE(self):
        self.send_response(200); self.end_headers()


class KopruTest(unittest.TestCase):
    def setUp(self):
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), _Sunucu)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.url = f"http://127.0.0.1:{self.srv.server_port}/mcp"

    def _kos(self, basliklar):
        cikis = io.StringIO()
        giris = io.StringIO("\n".join(json.dumps(m) for m in [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}]) + "\n")
        Kopru(self.url, basliklar, cikis=cikis).calis(giris)
        return {m["id"]: m for m in map(json.loads, cikis.getvalue().splitlines())}

    def test_oturum_surum_sse(self):
        y = self._kos({"Authorization": "Bearer anahtar"})
        self.assertEqual(y[1]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(y[2]["result"], {"ok": True})

    def test_yetkisizde_jsonrpc_hatasi_asili_kalmaz(self):
        y = self._kos({"Authorization": "Bearer yanlis"})
        self.assertIn("401", y[1]["error"]["message"])
        self.assertIn("401", y[2]["error"]["message"])


if __name__ == "__main__":
    unittest.main()
