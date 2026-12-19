"""S-178: dışarı gönderen MCP araçları (e-posta, mesaj, paylaşım, yayın) kullanıcıya sorulur."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from bellek import gonderim, ortak
from bellek.hosts import hook

from .helpers import NOW, VaultCase


def _karar(out: str) -> dict:
    return json.loads(out).get("hookSpecificOutput", {}) if out.strip().startswith("{") else {}


class AdSezgisi(unittest.TestCase):
    def test_gonderen_araclar(self):
        for ad in ("mcp__gmail__send_message", "mcp__gmail__sendMessage", "mcp__slack__chat_postMessage",
                   "mcp__drive__share_file", "mcp__gmail__reply_to_thread", "mcp__gmail__forward_message",
                   "mcp__github__add_issue_comment", "mcp__x__publish_post", "mcp__drive__upload_file",
                   "mcp__gmail__batchSend"):
            self.assertTrue(gonderim.mcp_gonderir(ad), ad)

    def test_gondermeyen_araclar(self):
        for ad in ("mcp__gmail__search_threads", "mcp__gmail__get_thread", "mcp__gmail__create_draft",
                   "mcp__db__postgres_query", "mcp__masaustu__screenshot", "mcp__drive__read_file",
                   "mcp__gmail__list_labels", "Bash", "Write", "send_message", "mcp__sender__read_file"):
            self.assertFalse(gonderim.mcp_gonderir(ad), ad)


class Kanca(VaultCase):
    def pre(self, tool, host="claude", ti=None):
        return hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": "mg",
                                             "cwd": str(self.root), "tool_name": tool,
                                             "tool_input": ti or {"to": "x@example.invalid", "body": "merhaba"}},
                           None, NOW)

    def test_claude_gonderim_kullaniciya_sorulur(self):
        k = _karar(self.pre("mcp__gmail__send_message"))
        self.assertEqual(k.get("permissionDecision"), "ask", k)
        self.assertIn("dışarı", k.get("permissionDecisionReason", ""))

    def test_claude_okuma_araci_sorulmaz(self):
        self.assertEqual(_karar(self.pre("mcp__gmail__search_threads", ti={"query": "x"})), {})

    def test_codex_gonderim_reddedilir(self):
        k = _karar(self.pre("mcp__gmail__send_message", host="codex"))
        self.assertEqual(k.get("permissionDecision"), "deny", k)

    def test_agy_ic_mcp_cagrisi_reddedilir(self):
        out = hook.handle("agy", self.root, {"hookEventName": "PreToolUse", "conversationId": "c1",
                                             "cwd": str(self.root),
                                             "toolCall": {"id": "1", "name": "call_mcp_tool",
                                                          "args": {"ServerName": "gmail", "ToolName": "send_message",
                                                                   "Arguments": {"to": "x@example.invalid"}}}},
                          None, NOW)
        self.assertEqual(json.loads(out).get("decision"), "deny", out)


class OpenCodeIzinleri(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.cfg = self.home / ".config"
        self.vault = Path(self.tmp.name) / "vault"
        self.vault.mkdir(parents=True)
        self.oc = self.cfg / "opencode" / "opencode.json"
        self.oc.parent.mkdir(parents=True)

    def _yaz(self, data):
        self.oc.write_text(json.dumps(data), encoding="utf-8", newline="")

    def _uygula(self):
        return ortak.uygula(self.home, self.cfg, self.vault,
                            run=lambda argv: SimpleNamespace(returncode=0, stdout="", stderr=""))

    def test_mcp_varsa_sorma_kurallari_eklenir_ve_tekrarlanmaz(self):
        self._yaz({"policies": [{"action": "skill.use", "resource": "docx", "effect": "deny"}],
                   "mcp": {"gmail": {"type": "remote", "url": "https://example.invalid/mcp"}}})
        res = self._uygula()
        self.assertEqual(res["izin"], ["dışarı gönderen MCP araçları sorulur → opencode"])
        self.assertTrue(any("izin:" in x for x in ortak.ozet(res)))
        veri = json.loads(self.oc.read_text(encoding="utf-8"))
        kurallar = veri["permissions"]
        self.assertIn({"action": "*_send*", "resource": "*", "effect": "ask"}, kurallar)
        self.assertTrue(all(k["effect"] == "ask" and k["resource"] == "*" for k in kurallar))
        self.assertEqual(veri["policies"], [{"action": "skill.use", "resource": "docx", "effect": "deny"}])
        self.assertEqual(self._uygula()["izin"], [])
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["permissions"], kurallar)

    def test_kullanicinin_kurali_korunur_sonrasina_eklenir(self):
        mevcut = {"action": "shell", "resource": "git push *", "effect": "deny"}
        self._yaz({"permissions": [mevcut], "mcp": {"servers": {"gmail": {"url": "https://example.invalid/mcp"}}}})
        self._uygula()
        kurallar = json.loads(self.oc.read_text(encoding="utf-8"))["permissions"]
        self.assertEqual(kurallar[0], mevcut)
        self.assertGreater(len(kurallar), 1)

    def test_mcp_yoksa_dokunulmaz(self):
        self._yaz({"providers": {}})
        self._uygula()
        self.assertNotIn("permissions", json.loads(self.oc.read_text(encoding="utf-8")))

    def test_liste_olmayan_permissions_ezilmez(self):
        self._yaz({"permissions": {"bash": "ask"}, "mcp": {"gmail": {"url": "https://example.invalid/mcp"}}})
        res = self._uygula()
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["permissions"], {"bash": "ask"})
        self.assertTrue(any("permissions" in h for h in res["hatalar"]), res["hatalar"])


if __name__ == "__main__":
    unittest.main()
