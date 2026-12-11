"""S-73: bağlama giren metin İngilizce ve nettir.

Kayıt içerikleri (kullanıcı verisi) çevrilmez; iskelet metinleri (üstbilgi, bölüm başlıkları, kuyruk,
AGENTS bloğu, skill'ler, kanca iletileri) İngilizcedir ve Türkçe'ye özgü harf taşımaz.
"""

import json
import re
import unittest

from bellek import inject, recall, session, vault
from bellek.hosts import hook, skills_builtin

from .helpers import NOW, VaultCase, draft

TR = re.compile("[ğüşıöçĞÜŞİÖÇ]")
LANG = "Reply in the user's preferred reply language"


def run_hook(root, payload, host="claude"):
    return hook.handle(host, root, payload, None, NOW)


class CardIsEnglish(VaultCase):
    def test_header_and_sections_english_and_apply(self):
        self.w(draft("Prefers short answers.", kind="preference"),
               draft("Never run tests twice.", kind="lesson", extra={"pattern": "twice", "why_wrong": "slow"}),
               draft("Ship the release.", kind="task", extra={"state": "open", "due": "2026-12-01"}),
               draft("Use sqlite.", kind="decision"),
               draft("Session summary.", kind="episode"))
        text = inject.build_card(self.root, "global").text
        self.assertTrue(text.startswith("bellek memory card:"))
        self.assertIn("Apply the user preferences and rules below", text)
        self.assertIn("current message wins", text)
        self.assertNotIn("talimat değil", text)
        titles = [ln for ln in text.splitlines() if ln.startswith("## ")]
        self.assertEqual(titles, ["## User preferences (apply these)", "## Rules and lessons (apply these)",
                                  "## Open tasks", "## Recent decisions", "## Recent sessions (history only)"])
        self.assertIn("scope: global", text)
        self.assertIn(" · due 2026-12-01", text)
        self.assertEqual(TR.findall(text), [], "kayıtlar İngilizce yazıldı: iskelet Türkçe harf taşımamalı")

    def test_scaffolding_has_no_turkish_letters(self):
        parts = {"HEADER": inject.HEADER, "ONBOARDING": inject.ONBOARDING, "CLIP": inject.CLIP_SUFFIX,
                 "titles": " ".join(inject.SECTION_TITLES.values()),
                 "tail-agents-host": inject.card_tail(self.root, "k" * 12, "global", str(self.root), "claude"),
                 "tail-other-host": inject.card_tail(self.root, "k" * 12, "global", None, "codex"),
                 "AGENTS_BLOCK": vault.AGENTS_BLOCK, "LANGUAGE_RULE": vault.LANGUAGE_RULE,
                 "PROJE_GIT": vault.PROJE_GIT, "KULLANICI_KOMUT": vault.KULLANICI_KOMUT}
        for name, text in skills_builtin.SKILLS.items():
            # Marker satırı kod tarafından aranan sabittir; `sürdür:` devret çıktısının gerçek etiketidir.
            parts[f"skill:{name}"] = text.replace("<!-- bellek:yerleşik skill -->", "").replace("sürdür:", "")
        for name, text in parts.items():
            self.assertEqual(TR.findall(text), [], name)
        self.assertEqual(set(inject.SECTION_TITLES), {n for n, _ in inject.SECTIONS})

    def test_onboarding_uses_session_key(self):
        self.assertIn("--ref session:abc123abc123", inject.build_card(self.root, "global", session_key="abc123abc123").text)
        self.assertIn("--ref session:<SESSION_ID>", inject.build_card(self.root, "global").text)

    def test_status_heuristic_accepts_english(self):
        self.assertTrue(inject._first_sentence("Intro text. Status: shipped on friday. More.").startswith("Status: shipped"))
        self.assertTrue(inject._first_sentence("Giriş. Durum: bitti. Fazla.").startswith("Durum: bitti"))

    def test_omitted_line_english(self):
        self.w(*[draft(f"Preference {i}: " + "x" * 150, kind="preference") for i in range(80)])
        text = inject.build_card(self.root, "global").text
        self.assertRegex(text, r"\(\+\d+ more records not shown; search: `\./bellek recall \"<words>\"`\)")


class RecallIsEnglish(VaultCase):
    def test_recall_line_and_prompt_header(self):
        self.w(draft("The tea preference is green tea.", kind="preference"))
        res = recall.search(self.root, "tea preference", scope="global", now=NOW, log=False)
        self.assertTrue(res.hits)
        line = res.hits[0].render()
        self.assertIn("confidence ", line)
        self.assertNotIn("güven", line)
        text, _ = inject.prompt_context(self.root, "tea preference", "global", now=NOW, session="s", turn_id="t")
        self.assertIn("records related to this message", text)
        self.assertIn("current message wins", text)
        self.assertEqual(TR.findall(text), [])

    def test_stale_source_marker_english(self):
        from bellek.recall import Hit
        h = Hit(id="x", kind="fact", scope="global", text="a b", score=1.0, confidence=0.5,
                source_status="stale", created=NOW)
        self.assertIn("(fact, source: stale, confidence 0.50)", h.render())


class SessionRef(VaultCase):
    def test_session_alias_and_legacy(self):
        self.assertEqual(session.session_from_ref("session:3fe5792847d6"), "3fe5792847d6")
        self.assertEqual(session.session_from_ref("oturum:3fe5792847d6"), "3fe5792847d6")
        self.assertEqual(session.session_from_ref("chat session:abc."), "abc")
        self.assertIsNone(session.session_from_ref("session:<SESSION_ID>"))
        self.assertIsNone(session.session_from_ref("bellek-hook:claude:session:abc"))

    def test_session_ref_resolves_user_quote(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "sid-x",
                             "prompt": "Please always answer in short sentences."})
        key = session.session_key("sid-x")
        sid = session.session_from_ref(f"session:{key}")
        self.assertEqual(sid, key)
        ok, why = session.verify_user_quote(self.root, "always answer in short sentences",
                                            "User wants short sentences.", sid)
        self.assertTrue(ok, why)


class EchoWithNewMarkers(VaultCase):
    def test_clipped_line_with_source_marker_is_echo(self):
        from bellek import index
        text = "Decision: " + " ".join(["detail"] * 60)
        (d,) = self.w(draft(text, kind="decision"))
        clipped = " ".join(["Decision:"] + ["detail"] * 40)
        line = f"- [{d.id}] {clipped}{inject.CLIP_SUFFIX} (source: stale)"
        conn = index.connect(self.root)
        try:
            inject.record_injection(conn, NOW, "s", "t", [(d.id, line)], {d.id: text})
        finally:
            conn.close()
        for i, variant in enumerate((f"{clipped}{inject.CLIP_SUFFIX} (source: stale)", f"{clipped}{inject.CLIP_SUFFIX}",
                                     f"{clipped} (source: stale)", clipped)):
            (r,) = self.w(draft(variant, kind="decision", authored_by="hook", source={"type": "tool", "ref": f"t:e{i}"}))
            self.assertEqual(r.status, "rejected", variant[-40:])
            self.assertIn("injection_echo", r.reason)

    def test_old_markers_still_recognised(self):
        vis = "Karar metni ayrıntı ayrıntı […kesildi] (kaynak:stale)"
        got = inject._visible_variants("n1", f"- [n1] {vis}")
        self.assertEqual(got, [])  # yeni işaret yok: eski satır kesilmiş sayılmaz (satır biçimi değişmedi)
        line = f"- [n1] Karar metni ayrıntı{inject.CLIP_SUFFIX} (kaynak:stale)"
        self.assertIn("Karar metni ayrıntı", inject._visible_variants("n1", line))


class LanguageRuleOnce(VaultCase):
    def test_agents_host_in_vault_gets_rule_via_agents_block_only(self):
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual(agents.count(LANG), 1)
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s1",
                                              "cwd": str(self.root)}))
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(ctx.count(LANG), 0, "AGENTS.md zaten yüklü: kuyrukta tekrarlanmaz")
        self.assertIn("Session id:", ctx)

    def test_non_agents_host_gets_rule_via_tail_once(self):
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s2",
                                              "cwd": str(self.root)}, host="codex"))
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(ctx.count(LANG), 1)

    def test_agents_host_outside_vault_gets_rule_via_tail_once(self):
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s3",
                                              "cwd": str(self.tmp)}))
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"].count(LANG), 1)


class HookMessagesEnglish(VaultCase):
    def test_gate_and_update_notice_are_english(self):
        out = json.loads(run_hook(self.root, {"hook_event_name": "PreToolUse", "session_id": "g",
                                              "tool_name": "Write", "cwd": str(self.root),
                                              "tool_input": {"file_path": str(self.root / "notes" / "x.md")}}))
        reason = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertTrue(reason.startswith("bellek gate: blocked"))
        self.assertIn("Do NOT retry", reason)
        self.assertEqual(TR.findall(reason), [])

    def test_stop_gate_reason_is_english(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "st", "prompt": "edit something"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "st", "tool_name": "Write",
                             "tool_input": {"file_path": "/tmp/x.txt"}})
        out = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "st"}))
        self.assertIn("no memory record was written", out["reason"])
        self.assertIn("Choose ONE", out["reason"])
        self.assertEqual(TR.findall(out["reason"]), [])


if __name__ == "__main__":
    unittest.main()


class SkillDilTercihi(unittest.TestCase):
    """Skill metni kalıcı yanıt dili tercihiyle çatışmaz (2026-12-07, @y6kv)."""

    def test_skill_tercih_dilini_onceler(self):
        from bellek.hosts import skills_builtin
        metin = " ".join(str(v) for v in vars(skills_builtin).values() if isinstance(v, str))
        self.assertIn("reply language their preferences set", metin)
