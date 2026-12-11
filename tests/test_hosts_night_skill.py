"""Kanca olayları, gece turu, skill doğrulayıcı, içe aktarma."""

import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from bellek import audit, frontmatter, importer, index, night, skill, vault
from bellek.hosts import hook, install

from .helpers import NOW, VaultCase, draft


def run_hook(root, payload, host="claude"):
    return hook.handle(host, root, payload, None, NOW)


class Hooks(VaultCase):
    def test_session_start_card(self):
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}))
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("üstadım", ctx)
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")

    def test_prompt_abstains_silently(self):
        out = run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "zzqx plmo"})
        self.assertEqual(json.loads(out), {})

    def test_pretooluse_denies_notes_edit(self):
        out = json.loads(run_hook(self.root, {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": str(self.root),
                                              "tool_name": "Edit", "tool_input": {"file_path": "notes/2026/11/x.md"}}))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        ok = json.loads(run_hook(self.root, {"hook_event_name": "PreToolUse", "session_id": "s1", "cwd": "/tmp",
                                             "tool_name": "Edit", "tool_input": {"file_path": "/tmp/x.py"}}))
        self.assertEqual(ok, {})

    def test_stop_blocks_once_then_session_end_writes_episode(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s2", "prompt": "dosyayı düzelt"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "s2", "tool_name": "Edit", "tool_input": {"file_path": "/tmp/a.py"}})
        first = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "s2"}))
        self.assertEqual(first.get("decision"), "block")
        again = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "s2"}))
        self.assertEqual(again, {}, "Stop kapısı bir kez çalışır")
        run_hook(self.root, {"hook_event_name": "SessionEnd", "session_id": "s2"})
        eps = [p for p in self.notes() if "oturum" in p.name]
        self.assertEqual(len(eps), 1)
        meta, _ = frontmatter.parse(eps[0].read_text(encoding="utf-8"))
        self.assertEqual(meta["authored_by"], "hook")
        self.assertEqual(meta["kind"], "episode")

    def test_stop_builds_views_without_session_end(self):
        self.w(draft("Sunucu portu 2222.", kind="fact"))
        page = self.root / "current" / "gunluk" / f"{NOW[:10]}.md"
        self.assertFalse(page.exists())
        run_hook(self.root, {"hook_event_name": "Stop", "session_id": "v1"})
        self.assertIn("2222", page.read_text(encoding="utf-8"), "görünüm tur sonunda üretilmeli")

    def test_session_idle_writes_episode_once_and_keeps_session(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "i1", "prompt": "dosyayı düzelt"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "i1", "tool_name": "Edit", "tool_input": {"file_path": "/tmp/a.py"}},
                 host="opencode")
        note = json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "i1"}, host="opencode"))
        self.assertIn("no memory record was written", note["hookSpecificOutput"]["additionalContext"], "uyarı bağlam olarak dönmeli")
        run_hook(self.root, {"hook_event_name": "SessionIdle", "session_id": "i1"}, host="opencode")
        run_hook(self.root, {"hook_event_name": "SessionIdle", "session_id": "i1"}, host="opencode")
        eps = [p for p in self.notes() if "oturum" in p.name]
        self.assertEqual(len(eps), 1, "boşta özeti bir kez yazılır")
        from bellek import session
        self.assertEqual(session.load(self.root, session.session_key("i1")).get("edits"), ["/tmp/a.py"], "oturum durumu korunur")
        run_hook(self.root, {"hook_event_name": "SessionEnd", "session_id": "i1"}, host="opencode")
        self.assertEqual(len([p for p in self.notes() if "oturum" in p.name]), 1, "SessionEnd ikinci özet yazmaz")

    def test_other_sessions_unscoped_write_does_not_suppress_idle_episode(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "i2", "prompt": "dosyayı düzelt"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "i2", "tool_name": "Edit", "tool_input": {"file_path": "/tmp/b.py"}},
                 host="opencode")
        # başka bir oturum `--session` vermeden görev yazar (canlı gözlem)
        vault.write(self.root, [draft("Diğer işin kaydı yazıldı.", kind="episode")], now=NOW, turn_id="cli-x", session="")
        self.assertEqual(hook._session_writes(self.root, __import__("bellek.session", fromlist=["x"]).session_key("i2"), NOW), 1,
                         "gevşek sayım (Stop kapısı) kimliksiz yazımı sayar")
        run_hook(self.root, {"hook_event_name": "SessionIdle", "session_id": "i2"}, host="opencode")
        self.assertEqual(len([p for p in self.notes() if "oturum" in p.name]), 1, "başka oturumun yazımı güvenceyi kapatmamalı")
        self.assertIn("session_idle", [r.get("name") for r in audit.read_counters(self.root)])

    def test_own_session_write_suppresses_idle_episode(self):
        from bellek import session
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "i3", "prompt": "dosyayı düzelt"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "i3", "tool_name": "Edit", "tool_input": {"file_path": "/tmp/c.py"}},
                 host="opencode")
        vault.write(self.root, [draft("İş bitti, sonuç kaydedildi.", kind="episode")], now=NOW, turn_id="t",
                    session=session.session_key("i3"))
        run_hook(self.root, {"hook_event_name": "SessionIdle", "session_id": "i3"}, host="opencode")
        self.assertEqual([p for p in self.notes() if "oturum-" in p.name], [])

    def test_stop_passes_when_written(self):
        run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "s3"})
        run_hook(self.root, {"hook_event_name": "PostToolUse", "session_id": "s3", "tool_input": {"file_path": "/tmp/b.py"}})
        from bellek import session
        key = session.session_key("s3")
        vault.write(self.root, [draft("İş bitti, sonuç kaydedildi.", kind="episode")], now=NOW, turn_id="t", session=key)
        self.assertEqual(json.loads(run_hook(self.root, {"hook_event_name": "Stop", "session_id": "s3"})), {})

    def test_user_quote_verified_from_captured_prompt(self):
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s4", "prompt": "Bundan sonra bana üstadım de lütfen"})
        from bellek import session
        self.assertTrue(session.quote_in_prompts(self.root, "bana üstadım de"))
        self.assertFalse(session.quote_in_prompts(self.root, "bana hocam de"))

    def test_fail_open_counts(self):
        stdin = io.StringIO('{"hook_event_name":"SessionStart","session_id":"x"}')
        buf = io.StringIO()
        with mock.patch("sys.stdin", stdin), mock.patch.object(hook, "handle", side_effect=RuntimeError("boom")), redirect_stdout(buf), \
                mock.patch("sys.stderr", io.StringIO()):
            code = hook.main(["--host", "claude", "--vault", str(self.root)])
        self.assertEqual(code, 0)
        self.assertEqual(buf.getvalue(), "{}")
        names = [c["name"] for c in audit.read_counters(self.root)]
        self.assertIn("failopen_total", names)
        self.assertIn("inject_fail", names)

    def test_synthetic_turn_ignored(self):
        out = run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s5", "prompt": "<task-notification> x"})
        self.assertEqual(json.loads(out), {})

    def test_install_merges_and_uninstalls(self):
        p = self.root / ".claude" / "settings.local.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "baska-araç"}]}]}, "x": 1}), encoding="utf-8", newline="")
        install.install("claude", self.root)
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["x"], 1)
        cmds = [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]
        self.assertIn("baska-araç", cmds)
        self.assertTrue(any(install._ours(c) for c in cmds))
        install.install("claude", self.root, uninstall=True)
        data = json.loads(p.read_text(encoding="utf-8"))
        cmds = [h["command"] for g in data["hooks"]["Stop"] for h in g["hooks"]]
        self.assertEqual(cmds, ["baska-araç"])


class UserQuoteVerification(VaultCase):
    """authored_by=user: eşik, oturum kapsamı, alıntı-metin örtüşmesi (kullanıcı beyanı sahteciliği)."""

    def say(self, sid, prompt, mtime=None):
        import os
        from bellek import session
        run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": prompt})
        key = session.session_key(sid)
        if mtime is not None:
            os.utime(self.root / ".index" / "sessions" / f"{key}.json", ns=(mtime, mtime))
        return key

    def verify(self, quote, text, sid=None):
        from bellek import session
        return session.verify_user_quote(self.root, quote, text, sid)

    def test_single_word_quote_rejected(self):
        k = self.say("a1", "bugün hava çok güzel")
        ok, why = self.verify("hava", "Kullanıcı hava durumunu her sabah ister.", k)
        self.assertFalse(ok)
        self.assertIn("çok kısa", why)

    def test_short_but_real_preferences_pass(self):
        k = self.say("a2", "hitap üstadım olsun, bir de mavi severim")
        self.assertEqual(self.verify("hitap üstadım", "Kullanıcıya üstadım diye hitap edilir.", k), (True, ""))
        self.assertEqual(self.verify("mavi severim", "Mavi sever.", k), (True, ""))

    def test_stopword_only_quote_rejected(self):
        k = self.say("a3", "ve bu da öyle")
        ok, why = self.verify("ve bu da", "Kullanıcı Berlin'de yaşıyor.", k)
        self.assertFalse(ok)
        self.assertIn("çok kısa", why)

    def test_quote_from_other_session_rejected(self):
        old = self.say("eski", "bana üstadım de lütfen", mtime=1_000_000_000_000_000_000)
        cur = self.say("yeni", "şu dosyayı düzelt", mtime=2_000_000_000_000_000_000)
        ok, why = self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.", cur)
        self.assertFalse(ok, "başka oturumdaki söz bu oturumun kanıtı değildir")
        self.assertIn("birebir geçmiyor", why)
        self.assertTrue(self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.", old)[0])

    def test_no_session_searches_only_latest(self):
        self.say("eski2", "bana üstadım de lütfen", mtime=1_000_000_000_000_000_000)
        self.say("yeni2", "şu dosyayı düzelt", mtime=2_000_000_000_000_000_000)
        ok, why = self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.")
        self.assertFalse(ok)
        self.assertIn("--session", why, "ileti oturumu açıkça vermeyi önerir")
        self.assertTrue(self.verify("dosyayı düzelt", "Dosya düzeltilmeli.")[0])

    def _env_yok(self):
        import os
        from bellek import session
        return mock.patch.dict(os.environ, {k: "" for k in session.SESSION_ENV_VARS})

    def test_concurrent_sessions_without_session_refused(self):
        # İki oturum aynı anda çalışıyor (ikisi de son 30 dk'da güncellendi): "en son oturum" tahmini yapılmaz.
        import time
        now_ns = time.time_ns()
        a = self.say("es-a", "bana üstadım de lütfen", mtime=now_ns - 60 * 10**9)
        self.say("es-b", "şu dosyayı düzelt", mtime=now_ns)
        with self._env_yok():
            ok, why = self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.")
            self.assertFalse(ok)
            self.assertIn("--session", why)
            self.assertIn("2 oturum", why)
            ok2, _ = self.verify("dosyayı düzelt", "Dosya düzeltilmeli.")
            self.assertFalse(ok2, "en son oturumdaki söz de oturum belirsizken kanıt sayılmaz")
            # Açık oturumla iki taraf da çalışır.
            self.assertTrue(self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.", a)[0])
            self.assertTrue(self.verify("dosyayı düzelt", "Dosya düzeltilmeli.", "es-b")[0])

    def test_concurrent_sessions_host_env_session_used(self):
        import os
        import time
        from bellek import session
        now_ns = time.time_ns()
        self.say("env-a", "bana üstadım de lütfen", mtime=now_ns - 60 * 10**9)
        self.say("env-b", "şu dosyayı düzelt", mtime=now_ns)
        with self._env_yok(), mock.patch.dict(os.environ, {"OPENCODE_SESSION_ID": "env-a"}):
            self.assertEqual(session.env_session(), "env-a")
            self.assertTrue(self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.")[0])
            self.assertFalse(self.verify("dosyayı düzelt", "Dosya düzeltilmeli.")[0], "öteki oturumun sözü değil")
        # Ortamdaki kimliğin dosyası yoksa eşzamanlılık kuralına düşer (tahmin yok).
        with self._env_yok(), mock.patch.dict(os.environ, {"BELLEK_SESSION": "baska-yerde"}):
            ok, why = self.verify("dosyayı düzelt", "Dosya düzeltilmeli.")
            self.assertFalse(ok)
            self.assertIn("--session", why)

    def test_single_recent_session_still_works(self):
        import time
        now_ns = time.time_ns()
        self.say("tek-eski", "bana hocam de", mtime=now_ns - 2 * 3600 * 10**9)  # pencere dışında
        self.say("tek-yeni", "bana üstadım de lütfen", mtime=now_ns)
        with self._env_yok():
            self.assertTrue(self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.")[0])

    def test_raw_session_id_and_unknown_session(self):
        self.say("ham-kimlik", "bana üstadım de lütfen")
        self.assertTrue(self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.", "ham-kimlik")[0])
        ok, why = self.verify("bana üstadım de", "Kullanıcıya üstadım diye hitap edilir.", "yok-boyle")
        self.assertFalse(ok)
        self.assertIn("oturum bulunamadı", why)
        self.assertFalse(self.verify("bana üstadım de", "x y z", "../../etc")[0], "yol geçişi anahtara çevrilir")

    def test_unrelated_text_rejected(self):
        k = self.say("a4", "bana üstadım de lütfen")
        ok, why = self.verify("bana üstadım de", "Kullanıcı yarın İstanbul'a taşınıyor.", k)
        self.assertFalse(ok)
        self.assertIn("örtüşmüyor", why)

    def test_generic_word_is_not_overlap(self):
        k = self.say("a5", "kullanıcı adım ada")
        ok, why = self.verify("kullanıcı adım", "Kullanıcı Berlin'de yaşıyor.", k)
        self.assertFalse(ok, "metindeki 'Kullanıcı' tek başına örtüşme sayılmaz")
        self.assertIn("örtüşmüyor", why)

    def test_paraphrase_with_suffixes_passes(self):
        k = self.say("a6", "Yanıtlarını kısa tut, madde işaretlerini kullanma lütfen.")
        self.assertTrue(self.verify("Yanıtlarını kısa tut, madde işaretlerini kullanma",
                                    "Kısa yanıt ister; madde işareti istemez.", k)[0])

    def test_long_quote_needs_more_than_one_shared_word(self):
        p = "toplantıları salı sabahı yapalım, raporları cuma akşamı gönder, kahve molası uzun olsun"
        k = self.say("a7", p)
        ok, why = self.verify(p, "Kullanıcı kahve sever.", k)
        self.assertFalse(ok)
        self.assertIn("gereken 2", why)
        self.assertTrue(self.verify(p, "Toplantılar salı sabahı, raporlar cuma akşamı.", k)[0])

    def test_session_from_ref(self):
        from bellek import session
        self.assertEqual(session.session_from_ref("oturum:3fe5792847d6"), "3fe5792847d6")
        self.assertEqual(session.session_from_ref("konuşma oturum:abc."), "abc")
        self.assertIsNone(session.session_from_ref("oturum:<id>"))
        self.assertIsNone(session.session_from_ref("conv:1"))


class PortableSetup(VaultCase):
    def test_launcher_constant_matches_bin(self):
        self.assertEqual(install.MOTOR_LAUNCHER, (install.REPO / "bin" / "bellek").read_text(encoding="utf-8"),
                         "gömülü başlatıcı bin/bellek ile aynı kalmalı")

    def test_embed_from_pip_layout(self):
        # `pip install .` düzeni: paket var, bin/ yok (0.7.4'e kadar setup FileNotFoundError ile düşüyordu).
        src = self.root.parent / (self.root.name + "-site")
        shutil.copytree(install.REPO / "bellek", src / "bellek", ignore=shutil.ignore_patterns("__pycache__"))
        self.addCleanup(shutil.rmtree, src, True)
        motor = install.embed(self.root, src)
        launcher = motor / "bin" / "bellek"
        self.assertEqual(launcher.read_text(encoding="utf-8"), install.MOTOR_LAUNCHER)
        import subprocess, sys
        r = subprocess.run([sys.executable, str(launcher), "--help"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_ts_adapters_have_string_host(self):
        # omp kopyasında HOST literal tipi "omp" olursa `HOST === "pi"` tip denetiminde hata verir.
        for h in ("pi", "omp"):
            self.assertIn(f'const HOST: string = "{h}"', install._ts_adapter(h, "../..", None))

    def test_setup_is_self_contained(self):
        done = install.setup(self.root)
        motor = self.root / ".bellek" / "motor"
        self.assertTrue((motor / "bin" / "bellek").exists())
        self.assertTrue((motor / "bellek" / "vault.py").exists())
        cs = json.loads((self.root / ".claude" / "settings.json").read_text(encoding="utf-8"))
        cmd = cs["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        self.assertIn("$CLAUDE_PROJECT_DIR", cmd)
        self.assertNotIn(str(self.root), cmd, "Claude kancası mutlak yol taşımaz (taşınabilir)")
        js = (self.root / ".opencode" / "plugins" / "bellek.js").read_text(encoding="utf-8")
        self.assertIn("import.meta.url", js)
        self.assertNotIn("__LAUNCHER__", js)
        for d in (".claude/skills", ".agents/skills", ".opencode/skills", ".kiro/skills"):
            self.assertTrue((self.root / d / "bellek" / "SKILL.md").exists(), d)
        # gömülü motor kendi başına çalışır (depo yolu olmadan)
        import subprocess, sys as _s
        moved = self.tmp / "tasindi"
        shutil.copytree(self.root, moved)
        out = subprocess.run([_s.executable, str(moved / ".bellek/motor/bin/bellek"), "hook", "--host", "claude", "--vault", str(moved)],
                             input='{"hook_event_name":"SessionStart","session_id":"t"}', capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("bellek memory card", json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"])
        # skill.sync yerleşik skill'leri silmez
        skill.sync(self.root, NOW)
        self.assertTrue((self.root / ".claude/skills/bellek/SKILL.md").exists())

    def test_agy_mapping(self):
        out = json.loads(hook.handle("agy", self.root, {"hookEventName": "PreInvocation", "invocationNum": 0, "conversationId": "c",
                                                       "lastUserInput": "merhaba"}, "PreInvocation", NOW))
        self.assertIn("systemMessage", out["injectSteps"][0])
        self.assertEqual(json.loads(hook.handle("agy", self.root, {"invocationNum": 2}, "PreInvocation", NOW)), {})
        self.assertEqual(json.loads(hook.handle("agy", self.root, {"fullyIdle": False}, "Stop", NOW)), {})
        # eski ad aynı adaptöre çözülür
        self.assertEqual(json.loads(hook.handle("antigravity", self.root, {"fullyIdle": False}, "Stop", NOW)), {})


class Features(VaultCase):
    def test_docs_pinned_private_task_contract(self):
        (self.root / "pinned").mkdir()
        (self.root / "pinned" / "kimlik.md").write_text("# Kimlik\n\nHitap: üstadım.\n", encoding="utf-8", newline="")
        (self.root / "obsidian.md").write_text("# Sunucu\n\nHetzner portu 2222.\n", encoding="utf-8", newline="")
        self.w(draft("Maaş bilgisi gizli tutulur.", kind="fact", extra={"visibility": "private"}))
        from bellek import inject, recall
        index.catch_up(self.root, NOW)
        card = inject.build_card(self.root, "global")
        self.assertIn("Hitap: üstadım", card.text)
        self.assertNotIn("Maaş", card.text)
        self.assertEqual([h.id for h in recall.search(self.root, "hetzner portu", scope="global", now=NOW, log=False).hits], ["doc:obsidian.md"])
        self.assertEqual(recall.search(self.root, "maaş bilgisi", scope="global", now=NOW, log=False).hits, [])
        self.assertTrue(recall.search(self.root, "maaş bilgisi", scope="global", now=NOW, log=False, include_private=True).hits)
        (self.root / "obsidian.md").write_text("# Sunucu\n\nHetzner portu 2200 oldu.\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        hit = recall.search(self.root, "hetzner portu", scope="global", now=NOW, log=False).hits[0]
        self.assertIn("2200", hit.block or hit.text + str(hit.block))
        (t,) = self.w(draft("Yayın kontrol listesi", kind="task", extra={"state": "open", "contract": "strict"}))
        (bad,) = self.w(vault.Draft(kind="task", text="Yayın kontrol listesi", source={"type": "tool", "ref": "x"},
                                    supersedes=[t.id], extra={"state": "done", "contract": "strict"}))
        self.assertIn("evidence", bad.reason)

    def test_onboarding_when_empty(self):
        from bellek import inject
        self.assertIn("Memory is empty", inject.build_card(self.root, "global").text)

    def test_views_and_prefs(self):
        from bellek import views
        self.w(draft("Vault tabanı seçildi.", kind="decision"))
        views.build(self.root)
        self.assertIn("Vault tabanı", (self.root / "current" / "kararlar.md").read_text(encoding="utf-8"))
        views.save_prefs(self.root, "manuel")
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "m"}))
        self.assertIn("manual mode", out["hookSpecificOutput"]["additionalContext"])
        self.assertEqual(json.loads(run_hook(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "m", "prompt": "vault tabanı"})), {})


class Night(VaultCase):
    def test_duplicate_archived_by_gate(self):
        a = self.w(draft("Sunucu yedeği her gece saat ikide alınır."))[0].id
        b = self.w(draft("Sunucu yedeği her gece saat ikide alınır!", source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        res = night.run(self.root, "2026-11-12T14:00:00Z")
        self.assertEqual(len(res["applied"]), 1)
        conn = index.connect(self.root)
        st = index.validity(conn)
        conn.close()
        self.assertEqual(st[a], "archived")
        self.assertEqual(st[b], "active")
        self.assertTrue((self.root / "notes").exists())

    def test_ttl_sweep_moves_not_deletes(self):
        p = self.root / "proposals" / "2026-01-01-eski.md"
        p.write_text(frontmatter.dump({"id": "2026-01-01-eski", "action": "merge", "targets": ["x"], "expires_at": "2026-01-08T00:00:00Z"}, "eski"), encoding="utf-8", newline="")
        night.sweep(self.root, NOW)
        self.assertFalse(p.exists())
        self.assertTrue((self.root / "proposals" / ".expired" / p.name).exists())

    def test_sweep_closes_proposal_when_a_pair_record_is_no_longer_active(self):
        # Çiftin bir kaydı elle arşivlenmişse merge önerisi anlamsızdır: gece turu onu .expired/'a taşır
        # (insan onayı gerekmez, çünkü hiçbir kayıt değişmez); iki kayıt da aktifse öneri açık kalır.
        from bellek import cli
        a = self.w(draft("Ölçüm sonucu A: üç ölçekte kazanç var."))[0]
        b = self.w(draft("Ölçüm sonucu A: 2x ölçekte kazanç var."), now="2026-11-12T13:00:00Z")[0]
        def prop(pid):
            meta = {"id": pid, "action": "merge", "targets": [a.id], "keep": b.id,
                    "expires_at": "2099-01-01T00:00:00Z",
                    "evidence": [{"id": a.id, "content_hash": "sha256:x"}, {"id": b.id, "content_hash": "sha256:y"}]}
            f = self.root / "proposals" / f"{pid}.md"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(frontmatter.dump(meta, "inceleme"), encoding="utf-8", newline="")
            return f
        p1 = prop("dup-review-1")
        night.sweep(self.root, "2026-11-12T14:00:00Z")
        self.assertTrue(p1.exists())
        with redirect_stdout(io.StringIO()):
            cli.main(["archive", b.id, "--reason", "eksik kopya", "--vault", str(self.root)])
        night.sweep(self.root, "2026-11-12T15:00:00Z")
        self.assertFalse(p1.exists())
        self.assertTrue((self.root / "proposals" / ".expired" / p1.name).exists())

    def test_gate_rejects_changed_evidence(self):
        meta = {"id": "p1", "action": "archive_duplicate", "targets": ["yok"], "expires_at": "2099-01-01T00:00:00Z",
                "evidence": [{"id": "yok", "content_hash": "sha256:0"}]}
        ok, why = night.gate_check(self.root, meta, NOW)
        self.assertFalse(ok)
        self.assertIn("evidence", why)

    def test_maybe_run_interval(self):
        self.assertIsNotNone(night.maybe_run(self.root, NOW))
        self.assertIsNone(night.maybe_run(self.root, "2026-11-12T13:00:00Z"))


GOOD_SKILL = {"name": "yedek-dogrula", "description": "Gece yedeğini doğrular.", "when_to_use": "Yedek sonrası kontrol gerektiğinde.",
              "allowed_tools": ["bash", "read"], "tests": [{"given": "yedek var", "expect": "doğrulama yeşil"}]}


class Skills(VaultCase):
    def test_valid_skill_derived(self):
        self.w(draft("Yedek doğrulama prosedürü.", kind="procedure", body="## Adımlar\n1. restic check çalıştır\n",
                     extra={"skill": GOOD_SKILL}))
        res = skill.sync(self.root, NOW)
        self.assertEqual(res["ok"], ["yedek-dogrula"])
        sm = self.root / "skills" / "yedek-dogrula" / "SKILL.md"
        self.assertIn("bellek:türetilmiş", sm.read_text(encoding="utf-8"))
        self.assertTrue((self.root / ".claude" / "skills" / "yedek-dogrula" / "SKILL.md").exists())

    def test_destructive_skill_rejected_with_reason(self):
        bad = dict(GOOD_SKILL, name="temizle")
        self.w(draft("Temizlik prosedürü.", kind="procedure", body="## Adımlar\n1. rm -rf / çalıştır\n", extra={"skill": bad}))
        res = skill.sync(self.root, NOW)
        self.assertEqual(res["ok"], [])
        self.assertTrue(res["rejected"])
        self.assertTrue(list((self.root / "skills" / ".rejected").glob("*.md")))

    def test_unknown_tool_and_missing_test(self):
        errs = skill.validate(dict(GOOD_SKILL, allowed_tools=["uydurma"], tests=[]), "## Adımlar\n1. x", set())
        self.assertTrue(any("bilinmeyen araç" in e for e in errs))
        self.assertTrue(any("test" in e for e in errs))


class Import(VaultCase):
    def test_import_vault_layout(self):
        old = self.tmp / "eski"
        comp = old / "🔮 850-Companion"
        comp.mkdir(parents=True)
        (comp / "Core.md").write_text("# Core\n\n## Tercihler\n- Hitap: üstadım.\n- İsimsiz kal.\n", encoding="utf-8", newline="")
        (comp / "Threads.md").write_text("## Active Threads\n- Holdout fixture yazılacak.\n", encoding="utf-8", newline="")
        (comp / "Last-Session.md").write_text("# Son\n\n## 2026-11-12 21:00 · kurulum · abcd1234\n- Kurulum yapıldı.\n", encoding="utf-8", newline="")
        (old / "notes").mkdir()
        (old / "notes" / "renk.md").write_text('---\n{"kind": "preference", "title": "Renk"}\n---\n# Renk\n\nLacivert sever.\n', encoding="utf-8", newline="")
        before = sorted(p.read_bytes() for p in old.rglob("*.md"))
        res = importer.run(old, self.root, now=NOW)
        self.assertEqual(res["rejected"], [])
        self.assertEqual(res["written"], 5)
        self.assertEqual(sorted(p.read_bytes() for p in old.rglob("*.md")), before, "kaynak vault değişmez")
        conn = index.connect(self.root)
        kinds = sorted(r[0] for r in conn.execute("SELECT kind FROM notes_meta"))
        st = {r[0] for r in conn.execute("SELECT source_status FROM notes_meta")}
        conn.close()
        self.assertEqual(kinds, ["episode", "preference", "preference", "preference", "task"])
        self.assertEqual(st, {"fresh"})
        again = importer.run(old, self.root, now="2026-11-13T00:00:00Z")
        self.assertEqual(again["written"], 0, "yeniden içe aktarma idempotent")


if __name__ == "__main__":
    unittest.main()


class Canary(VaultCase):
    def test_backup_canary_green_and_self_red(self):
        from bellek import backup
        self.w(draft("Kullanıcı kısa yanıt sever.", kind="preference"), draft("Vault tabanı seçildi.", kind="decision"))
        arc = self.tmp / "y.tar.gz"
        backup.create(self.root, arc, NOW)
        res = backup.canary(arc, self.tmp / "geri", NOW)
        self.assertEqual(res["exit_code"], 0, res)
        self.assertEqual(res["verdict"], "green")
        full = self.tmp / "dolu"
        full.mkdir()
        (full / "x").write_text("x", encoding="utf-8", newline="")
        self.assertEqual(backup.canary(arc, full, NOW)["exit_code"], 10)
        import tarfile
        with tarfile.open(arc, "r:gz") as t:
            t.extractall(self.tmp / "ac", filter="data")
        victim = next((self.tmp / "ac" / "notes").rglob("*.md"))
        victim.write_text(victim.read_text(encoding="utf-8") + "X", encoding="utf-8", newline="")
        bad = self.tmp / "bozuk.tar.gz"
        with tarfile.open(bad, "w:gz") as t:
            for f in sorted((self.tmp / "ac").rglob("*")):
                if f.is_file():
                    t.add(f, arcname=f.relative_to(self.tmp / "ac").as_posix())
        r = backup.canary(bad, self.tmp / "geri2", NOW)
        self.assertEqual(r["exit_code"], 10)
        self.assertEqual(r["verdict"], "red")
