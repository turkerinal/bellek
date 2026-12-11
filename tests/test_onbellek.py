"""Önbellek dostu bağlam (2026-12-07 DeepSeek/OpenCode ölçümü).

1. Kart oturumlar arasında BYTE-AYNIDIR: oturum kimliği kartın içinde değil, kartın ARDINDAKİ ayrı küçük blokta
   (OpenCode: `bellek-oturum` entry'si; öteki hostlar: bağlam metninin en sonu). Yeni oturumun ilk turu kart
   önekini sağlayıcı önbelleğinden okuyabilir.
2. Tur bağlamı yalnız bu oturumda henüz gösterilmemiş kayıtları taşır; içeriği değişen (yerine yazılan) kayıt
   yeni sayılır.
"""

import json
import shutil
import subprocess
import textwrap
import unittest

from bellek import constants as C
from bellek import index, inject, session
from bellek.hosts import hook, install

from .helpers import NOW, VaultCase, draft


def _hso(root, sid, host):
    out = json.loads(hook.handle(host, root, {"hook_event_name": "SessionStart", "session_id": sid,
                                              "cwd": str(root)}, None, NOW))
    return out["hookSpecificOutput"]


class StableCard(VaultCase):
    def test_session_context_is_identical_across_sessions(self):
        for kind in ("empty", "full"):
            if kind == "full":
                self.w(draft("Kısa yanıt tercih edilir.", kind="preference"),
                       draft("Testleri iki kez koşma.", kind="lesson", extra={"pattern": "iki", "why_wrong": "yavaş"}))
            a, _ = inject.session_context(self.root, "global", now=NOW, session=f"aaaa{kind}", turn_id="t1")
            b, _ = inject.session_context(self.root, "global", now=NOW, session=f"bbbb{kind}", turn_id="t2")
            self.assertEqual(a, b, kind)
            self.assertNotIn(f"aaaa{kind}", a)

    def test_hook_card_prefix_identical_and_session_id_at_end(self):
        self.w(draft("Kısa yanıt tercih edilir.", kind="preference"))
        for host in ("claude", "codex", "opencode"):
            k1, k2 = session.session_key(f"{host}-1"), session.session_key(f"{host}-2")
            c1 = _hso(self.root, f"{host}-1", host)["additionalContext"]
            c2 = _hso(self.root, f"{host}-2", host)["additionalContext"]
            self.assertTrue(c1.endswith(inject.session_block(k1)), host)
            self.assertTrue(c2.endswith(inject.session_block(k2)), host)
            self.assertIn(f"Session id: {k1}.", c1)
            p1 = c1[: -len(inject.session_block(k1))]
            p2 = c2[: -len(inject.session_block(k2))]
            self.assertEqual(p1, p2, f"{host}: kart + kurallar oturumlar arasında byte-aynı olmalı")
            self.assertNotIn(k1, p1)

    def test_opencode_gets_card_and_session_separately(self):
        h1 = _hso(self.root, "o-1", "opencode")
        h2 = _hso(self.root, "o-2", "opencode")
        self.assertEqual(h1["bellekCard"], h2["bellekCard"])
        k1 = session.session_key("o-1")
        self.assertEqual(h1["bellekSession"], inject.session_block(k1))
        # Eski eklenti yalnız additionalContext okur: bilgi orada da tam.
        self.assertEqual(h1["additionalContext"], h1["bellekCard"] + "\n\n" + h1["bellekSession"])
        self.assertNotIn("bellekCard", _hso(self.root, "c-1", "claude"), "Claude Code şemasına alan eklenmez")

    def test_manual_mode_also_stable(self):
        from bellek import views
        views.save_prefs(self.root, mode="manuel")
        c1 = _hso(self.root, "m-1", "claude")["additionalContext"]
        c2 = _hso(self.root, "m-2", "claude")["additionalContext"]
        k1, k2 = session.session_key("m-1"), session.session_key("m-2")
        self.assertIn("manual mode", c1)
        self.assertEqual(c1[: -len(inject.session_block(k1))], c2[: -len(inject.session_block(k2))])

    def test_tail_budget_includes_session_block(self):
        self.assertEqual(inject.max_tail_chars(self.root),
                         len(inject.card_rules(self.root, "p" * 64, None, None)) + 2
                         + len(inject.session_block("x" * 12)))
        self.assertLessEqual(C.get("card_budget_chars") + 2 + inject.max_tail_chars(self.root),
                             C.get("hook_output_max_chars"), "oturum bloğu kanca tavanında kırpılmamalı")


NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node yok")
class OpenCodePluginEntries(VaultCase):
    def test_card_entry_identical_and_session_entry_after_it(self):
        install.setup(self.root)
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        plugin = json.dumps(str(self.root / ".opencode/plugins/bellek.js"))
        d = json.dumps(str(self.root))
        script = f"""
            const mod = await import({plugin})
            const reg = {{}}, puts = []
            const ctx = {{ directory: {d},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}),
                instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }}, remove: async (x) => {{ puts.push({{ ...x, value: null }}) }} }} }} }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => ({{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise(() => {{}}) }}) }}) }} }}
            await mod.default.setup(ctx)
            await reg.prompt({{ sessionID: "a1", prompt: {{ text: "merhaba dünya" }} }})
            await reg.prompt({{ sessionID: "a2", prompt: {{ text: "merhaba dünya" }} }})
            // 1.x yolu (sistem dizisi): oturum bloğu kartın hemen ardından gelir
            const hooks = await mod.default.server({{ directory: {d} }})
            await hooks["chat.message"]({{ sessionID: "v1" }}, {{ parts: [{{ type: "text", text: "merhaba" }}] }})
            const out = {{ system: [] }}
            await hooks["experimental.chat.system.transform"]({{ sessionID: "v1" }}, out)
            console.log(JSON.stringify({{ puts, v1: out.system }}))
            process.exit(0)
        """
        p = self.tmp / "run.mjs"
        p.write_text(textwrap.dedent(script), encoding="utf-8", newline="")
        r = subprocess.run([NODE, "--no-warnings", str(p)], capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        by = {sid: [x for x in out["puts"] if x["sessionID"] == sid] for sid in ("a1", "a2")}
        for sid, ps in by.items():
            keys = [x["key"] for x in ps]
            self.assertEqual(keys[:2], ["bellek-kart", "bellek-oturum"], sid)
            self.assertEqual(ps[1]["value"], inject.session_block(session.session_key(sid)))
            self.assertNotIn(session.session_key(sid), ps[0]["value"])
        self.assertEqual(by["a1"][0]["value"], by["a2"][0]["value"], "kart entry'si oturumlar arasında byte-aynı")
        self.assertIn("üstadım", by["a1"][0]["value"])
        v1 = out["v1"]
        self.assertIn("üstadım", v1[0])
        self.assertEqual(v1[1], inject.session_block(session.session_key("v1")))

    def test_tracker_is_bounded(self):
        """Uzun açık sunucuda izleyici büyümez: boşta kalmış en eski oturum düşer (geri gelirse kartı yeniden alır);
        bekleyen turu ya da boşta zamanlayıcısı olan oturum düşmez."""
        install.setup(self.root)
        plugin = json.dumps(str(self.root / ".opencode/plugins/bellek.js"))
        d = json.dumps(str(self.root))
        script = f"""
            process.env.BELLEK_MAX_SESSIONS = "2"
            process.env.BELLEK_IDLE_MS = "1000"
            const mod = await import({plugin})
            const reg = {{}}, puts = [], queue = []
            let wake = null
            const events = {{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise((r) => {{
              if (queue.length) r({{ value: queue.shift(), done: false }}); else wake = () => {{ wake = null; r({{ value: queue.shift(), done: false }}) }} }}) }}) }}
            const emit = (ev) => {{ queue.push(ev); wake?.() }}
            const ctx = {{ directory: {d},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}),
                instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }}, remove: async (x) => {{ puts.push({{ ...x, value: null }}) }} }} }} }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => events }} }}
            await mod.default.setup(ctx)
            const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
            for (const id of ["a1", "a2", "a3"]) {{
              await reg.prompt({{ sessionID: id, prompt: {{ text: "merhaba" }} }})
              emit({{ type: "session.execution.succeeded", data: {{ sessionID: id }} }})
            }}
            await sleep(2500)
            await reg.prompt({{ sessionID: "a4", prompt: {{ text: "merhaba" }} }}) // a1 ve a2 düşer
            await reg.prompt({{ sessionID: "a3", prompt: {{ text: "merhaba" }} }}) // a3 izleyicide: kart yeniden yazılmaz
            await reg.prompt({{ sessionID: "a1", prompt: {{ text: "merhaba" }} }}) // a1 geri gelir: kart yeniden
            const kart = (id) => puts.filter((p) => p.sessionID === id && p.key === "bellek-kart").length
            console.log(JSON.stringify({{ a1: kart("a1"), a3: kart("a3"), a4: kart("a4") }}))
            process.exit(0)
        """
        p = self.tmp / "run.mjs"
        p.write_text(textwrap.dedent(script), encoding="utf-8", newline="")
        r = subprocess.run([NODE, "--no-warnings", str(p)], capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertEqual(out, {"a1": 2, "a3": 1, "a4": 1})


if __name__ == "__main__":
    unittest.main()
