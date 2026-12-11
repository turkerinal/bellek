"""Her host adaptörü GERÇEKTEN çalıştırılır: kurulumun yazdığı dosya/komut, hostun kullanacağı
biçimde koşulur (Node altında sahte host nesnesi, kabukta hooks.json komutu, Python'da Hermes ctx).

Bu testler host uygulamasının kendisinin dosyayı yüklediğini kanıtlamaz (o canlı kanaryadır);
adaptör kodunun hostun API sözleşmesiyle uçtan uca çalıştığını kanıtlar.
"""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import textwrap
import unittest

from bellek import importer, index
from bellek.hosts import install

from .helpers import CLEAN_ENV, NOW, VaultCase, claude_hook_shell, draft

NODE = shutil.which("node")


class AdapterCase(VaultCase):
    def setUp(self):
        super().setUp()
        install.setup(self.root)
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))

    def node(self, script: str) -> dict:
        p = self.tmp / "run.mjs"
        p.write_text(textwrap.dedent(script), encoding="utf-8", newline="")
        r = subprocess.run([NODE, "--experimental-strip-types", "--no-warnings", str(p)], capture_output=True, text=True, timeout=90)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return json.loads(r.stdout.strip().splitlines()[-1])

    def shell(self, cmd: str, payload: dict, cwd=None, claude=False) -> str:
        # Claude Code'un kabuğu belgeli (Windows'ta Git Bash); diğer hostlarınki Windows'ta doğrulanmadı.
        args, use_shell = claude_hook_shell(cmd) if claude else (cmd, True)
        r = subprocess.run(args, shell=use_shell, input=json.dumps(payload), capture_output=True, text=True, timeout=60,
                           cwd=cwd or self.root, env={**CLEAN_ENV, "CLAUDE_PROJECT_DIR": str(self.root)})
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return r.stdout


@unittest.skipUnless(NODE, "node yok")
class NodeAdapters(AdapterCase):
    def _pi_like(self, rel: str) -> dict:
        return self.node(f"""
            const mod = await import({json.dumps(str(self.root / rel))})
            const handlers = {{}}
            mod.default({{ on: (ev, fn) => {{ handlers[ev] = fn }} }})
            const ctx = {{ cwd: {json.dumps(str(self.root))}, sessionManager: {{ getSessionId: () => "s1", getEntries: () => [] }} }}
            await handlers.session_start({{}}, ctx)
            const r = await handlers.before_agent_start({{ prompt: "nasıl hitap etmeliyim", systemPrompt: "SİSTEM" }}, ctx)
            const outside = await handlers.before_agent_start({{ prompt: "x" }}, {{ ...ctx, cwd: "/tmp" }})
            await handlers.session_shutdown({{}}, ctx)
            console.log(JSON.stringify({{ events: Object.keys(handlers), content: r?.message?.content ?? r?.systemPrompt ?? "", sys: r?.systemPrompt ?? null, outside: outside ?? null }}))
        """)

    def test_pi_extension(self):
        out = self._pi_like(".pi/extensions/bellek.ts")
        self.assertIn("üstadım", out["content"])
        self.assertTrue(out["sys"] and out["sys"].startswith("SİSTEM"), "Pi'de bağlam sistem istemine zincirlenir")
        self.assertIsNone(out["outside"], "vault dışında bağlam enjekte edilmez")
        for ev in ("session_start", "before_agent_start", "tool_result", "session_before_compact", "session_shutdown"):
            self.assertIn(ev, out["events"])

    def test_omp_hook(self):
        out = self._pi_like(".omp/hooks/pre/bellek.ts")
        self.assertIn("üstadım", out["content"])

    def test_opencode_stop_note_next_turn_and_idle_episode(self):
        out = self.node(f"""
            process.env.BELLEK_IDLE_MS = "1200"
            const mod = await import({json.dumps(str(self.root / ".opencode/plugins/bellek.js"))})
            const reg = {{}}, puts = [], queue = []
            let wake = null
            const events = {{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise((r) => {{
              if (queue.length) r({{ value: queue.shift(), done: false }}); else wake = () => {{ wake = null; r({{ value: queue.shift(), done: false }}) }} }}) }}) }}
            const emit = (ev) => {{ queue.push(ev); wake?.() }}
            const ctx = {{ directory: {json.dumps(str(self.root))},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}),
                instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }}, remove: async (x) => {{ puts.push({{ ...x, value: null }}) }} }} }} }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => events }} }}
            await mod.default.setup(ctx)
            const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
            await reg.prompt({{ sessionID: "p1", prompt: {{ text: "dosyayı düzelt" }} }})
            await reg["tool.execute.after"]({{ sessionID: "p1", tool: "write", input: {{ path: "/tmp/a.py", content: "x" }}, status: "completed" }})
            emit({{ type: "session.execution.succeeded", data: {{ sessionID: "p1" }} }})
            await sleep(600)
            const before = puts.length
            await reg.prompt({{ sessionID: "p1", prompt: {{ text: "devam" }} }})
            const turn = puts.slice(before).filter((p) => p.key === "bellek-tur").map((p) => p.value).join("\\n")
            await reg.prompt({{ sessionID: "p1", prompt: {{ text: "devam" }} }})
            const turn2 = puts.filter((p) => p.key === "bellek-tur").map((p) => p.value || "").pop() || ""
            emit({{ type: "session.execution.succeeded", data: {{ sessionID: "p1" }} }})
            await sleep(2600)
            console.log(JSON.stringify({{ turn, turn2 }}))
            process.exit(0)
        """)
        self.assertIn("end of the previous turn", out["turn"])
        self.assertIn("no memory record was written", out["turn"])
        self.assertNotIn("end of the previous turn", out["turn2"], "uyarı bir kez taşınır")
        eps = [p for p in (self.root / "notes").rglob("*.md") if "oturum" in p.name]
        self.assertEqual(len(eps), 1, "boşta kalınca otomatik özet yazılmalı")

    def test_opencode_v2_gelistirme_modu(self):
        # S-96: git deposundaki ilk kod düzenlemesi `bellek-gelistirme` girdisini turun ortasında yazar; test komutu
        # kancaya iletilir ve tur sonu notu düşmez; test komutu olmayan kabuk çağrısı süreç açmaz.
        repo = self.tmp / "depo"
        (repo / ".git").mkdir(parents=True)
        py = str(repo / "a.py")
        out = self.node(f"""
            const mod = await import({json.dumps(str(self.root / ".opencode/plugins/bellek.js"))})
            const reg = {{}}, puts = []
            const ctx = {{ directory: {json.dumps(str(self.root))},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}),
                instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }}, remove: async (x) => {{ puts.push({{ ...x, value: null }}) }} }} }} }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => ({{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise(() => {{}}) }}) }}) }} }}
            await mod.default.setup(ctx)
            await reg.prompt({{ sessionID: "g1", prompt: {{ text: "kodu düzelt" }} }})
            await reg["tool.execute.after"]({{ sessionID: "g1", tool: "edit", input: {{ filePath: {json.dumps(py)} }}, status: "completed" }})
            const dev = puts.filter((p) => p.key === "bellek-gelistirme").map((p) => p.value)
            await reg["tool.execute.after"]({{ sessionID: "g1", tool: "edit", input: {{ filePath: {json.dumps(py)} }}, status: "completed" }})
            const dev2 = puts.filter((p) => p.key === "bellek-gelistirme").length
            await reg["tool.execute.after"]({{ sessionID: "g1", tool: "bash", input: {{ command: "python3 -m pytest -q" }}, status: "completed" }})
            console.log(JSON.stringify({{ dev, dev2 }}))
            process.exit(0)
        """)
        self.assertEqual(len(out["dev"]), 1)
        self.assertIn("bellek development mode", out["dev"][0])
        self.assertEqual(out["dev2"], 1, "protokol bir kez yazılır")
        from bellek import session
        st = session.load(self.root, session.session_key("g1"))
        self.assertNotIn("dev_dirty", st, "test komutu eklentiden kancaya ulaşmalı")
        self.assertEqual(st.get("dev_repos"), [str(repo)])

    def test_opencode_pre_tool_gate_v1_and_v2(self):
        """0.7.3: OpenCode'da araç çalışmadan önce kapı (canlı API: 2.x `tool.hook("execute.before")`, araç adı
        `shell`/`write`, girdi `{command}`/`{path}`; hata fırlatmak aracı durdurur)."""
        out = self.node(f"""
            const mod = await import({json.dumps(str(self.root / ".opencode/plugins/bellek.js"))})
            const reg = {{}}
            const ctx = {{ directory: {json.dumps(str(self.root))},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}) }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => ({{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise(() => {{}}) }}) }}) }} }}
            await mod.default.setup(ctx)
            const tryv2 = async (tool, input) => {{ try {{ await reg["tool.execute.before"]({{ sessionID: "g", tool, input }}); return "izin" }} catch (e) {{ return "ret:" + e.message }} }}
            const hooks = await mod.default.server({{ directory: {json.dumps(str(self.root))} }})
            const tryv1 = async (tool, args) => {{ try {{ await hooks["tool.execute.before"]({{ sessionID: "g", tool }}, {{ args }}); return "izin" }} catch (e) {{ return "ret:" + e.message }} }}
            console.log(JSON.stringify({{
              shell_notes: await tryv2("shell", {{ command: "echo x > notes/a.md" }}),
              write_notes: await tryv2("write", {{ path: "notes/b.md", content: "x" }}),
              edit_policy: await tryv2("edit", {{ path: "policy.json", oldString: "a", newString: "b" }}),
              shell_ok: await tryv2("shell", {{ command: "echo ok > serbest.txt" }}),
              shell_workdir: await tryv2("shell", {{ command: "touch a.md", workdir: "notes" }}),
              write_ok: await tryv2("write", {{ path: "serbest.txt", content: "x" }}),
              read_notes: await tryv2("read", {{ path: "notes/a.md" }}),
              v1_bash: await tryv1("bash", {{ command: "rm log/x" }}),
              v1_write: await tryv1("write", {{ filePath: "notes/c.md", content: "x" }}),
              v1_ok: await tryv1("bash", {{ command: "ls" }}),
            }}))
            process.exit(0)
        """)
        for k in ("shell_notes", "write_notes", "edit_policy", "shell_workdir", "v1_bash", "v1_write"):
            self.assertTrue(out[k].startswith("ret:bellek gate"), (k, out[k]))
        for k in ("shell_ok", "write_ok", "read_notes", "v1_ok"):
            self.assertEqual(out[k], "izin", k)

    def test_opencode_v1_and_v2(self):
        out = self.node(f"""
            const mod = await import({json.dumps(str(self.root / ".opencode/plugins/bellek.js"))})
            const hooks = await mod.default.server({{ directory: {json.dumps(str(self.root))} }})
            await hooks["chat.message"]({{ sessionID: "o1" }}, {{ parts: [{{ type: "text", text: "nasıl hitap etmeliyim" }}] }})
            const out = {{ system: [] }}
            await hooks["experimental.chat.system.transform"]({{ sessionID: "o1" }}, out)
            const reg = {{}}
            const ctx = {{ directory: {json.dumps(str(self.root))},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}) }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => ({{ [Symbol.asyncIterator]: () => ({{ next: () => new Promise(() => {{}}) }}) }}) }} }}
            const cleanup = await mod.default.setup(ctx)
            await reg.prompt({{ sessionID: "o2", prompt: {{ text: "nasıl hitap etmeliyim" }} }})
            const ev = {{ sessionID: "o2", system: [] }}
            await reg.context(ev)
            // 2.x + instruction entry: bağlam entry'ye gider, sistem dizisi önbellek için sabit kalır
            const puts = [], reg2 = {{}}
            const ctx2 = {{ ...ctx, session: {{ ...ctx.session, hook: (n, f) => {{ reg2[n] = f }},
              instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }}, remove: async (x) => {{ puts.push({{ ...x, removed: true }}) }} }} }} }},
              tool: {{ hook: () => {{}} }} }}
            await mod.default.setup(ctx2)
            await reg2.prompt({{ sessionID: "o3", prompt: {{ text: "nasıl hitap etmeliyim" }} }})
            const ev3 = {{ sessionID: "o3", system: [] }}
            await reg2.context(ev3)
            const n1 = puts.length
            await reg2.prompt({{ sessionID: "o3", prompt: {{ text: "nasıl hitap etmeliyim" }} }})
            const n2 = puts.length
            // entry yazımı başarısızsa sistem dizisine geri düşülür
            const reg3 = {{}}
            const ctx3 = {{ ...ctx2, session: {{ ...ctx2.session, hook: (n, f) => {{ reg3[n] = f }},
              instructions: {{ entry: {{ put: async () => {{ throw new Error("yok") }} }} }} }} }}
            await mod.default.setup(ctx3)
            await reg3.prompt({{ sessionID: "o4", prompt: {{ text: "nasıl hitap etmeliyim" }} }})
            const ev4 = {{ sessionID: "o4", system: [] }}
            await reg3.context(ev4)
            console.log(JSON.stringify({{ v1: out.system.join("\\n"), v2: ev.system.map(x => x.text).join("\\n"),
              e_sys: ev3.system.length, e_keys: puts.map(p => p.key), e_text: puts.map(p => p.value || "").join("\\n"),
              e_same: n2 - n1, fb: ev4.system.map(x => x.text).join("\\n") }}))
            process.exit(0)
        """)
        self.assertIn("üstadım", out["v1"])
        self.assertIn("üstadım", out["v2"])
        self.assertEqual(out["e_sys"], 0)
        self.assertEqual(out["e_keys"][0], "bellek-kart")
        self.assertIn("üstadım", out["e_text"])
        self.assertEqual(out["e_same"], 0, "aynı bağlam tekrar yazılmamalı")
        self.assertIn("üstadım", out["fb"])

    def test_bellek_kanca_zero_silences_opencode_pi_and_omp(self):
        out = self.node(f"""
            process.env.BELLEK_KANCA = "0"
            const oc = await import({json.dumps(str(self.root / ".opencode/plugins/bellek.js"))})
            const v1 = await oc.default.server({{ directory: {json.dumps(str(self.root))} }})
            const reg = {{}}, puts = []
            const ctx = {{ directory: {json.dumps(str(self.root))},
              session: {{ hook: (n, f) => {{ reg[n] = f }}, get: async () => ({{}}),
                instructions: {{ entry: {{ put: async (x) => {{ puts.push(x) }} }} }} }},
              tool: {{ hook: (n, f) => {{ reg["tool." + n] = f }} }},
              event: {{ subscribe: () => {{ throw new Error("subscribe olmamali") }} }} }}
            await oc.default.setup(ctx)
            const piMod = await import({json.dumps(str(self.root / ".pi/extensions/bellek.ts"))})
            const piEvents = []
            piMod.default({{ on: (ev) => {{ piEvents.push(ev) }} }})
            const ompMod = await import({json.dumps(str(self.root / ".omp/hooks/pre/bellek.ts"))})
            const ompEvents = []
            ompMod.default({{ on: (ev) => {{ ompEvents.push(ev) }} }})
            console.log(JSON.stringify({{
              v1Keys: Object.keys(v1),
              v2Keys: Object.keys(reg),
              puts: puts.length,
              piEvents,
              ompEvents,
            }}))
            process.exit(0)
        """)
        # G-03: BELLEK_KANCA=0 yalnız bağlam/kayıt kancalarını susturur; PreToolUse kapısı (tool.execute.before) kalır.
        self.assertEqual(out["v1Keys"], ["tool.execute.before"])
        self.assertEqual(out["v2Keys"], ["tool.execute.before"])
        self.assertEqual(out["puts"], 0)
        self.assertEqual(out["piEvents"], [])
        self.assertEqual(out["ompEvents"], [])


class HookSilence(AdapterCase):
    """S-108: BELLEK_KANCA=0 tüm kanca girişlerini her olayda anında susturur."""

    def test_hook_main_and_handle_silent_for_every_event(self):
        import contextlib, io
        from unittest import mock
        from bellek import cli, session
        from bellek.hosts import hook

        # Önce bir düzenleme bırak ki Stop normalde engellemek istesin ve SessionEnd özet yazmak istesin.
        sk = session.session_key("kanca-0-sess")
        st = session.load(self.root, sk)
        st["edits"] = [str(self.root / "scratch" / "a.py")]
        session.save(self.root, st)
        notes_before = self.notes()

        events = [
            ("claude", "SessionStart", {"hook_event_name": "SessionStart", "session_id": "kanca-0-sess", "source": "startup", "cwd": str(self.root)}),
            ("claude", "UserPromptSubmit", {"hook_event_name": "UserPromptSubmit", "session_id": "kanca-0-sess", "prompt": "nasıl hitap etmeliyim", "cwd": str(self.root)}),
            ("claude", "PreToolUse", {"hook_event_name": "PreToolUse", "session_id": "kanca-0-sess", "tool_name": "Write", "tool_input": {"file_path": str(self.root / "notes" / "x.md")}, "cwd": str(self.root)}),
            ("claude", "PostToolUse", {"hook_event_name": "PostToolUse", "session_id": "kanca-0-sess", "tool_name": "Write", "tool_input": {"file_path": "/tmp/z.py"}, "cwd": str(self.root)}),
            ("claude", "PreCompact", {"hook_event_name": "PreCompact", "session_id": "kanca-0-sess", "cwd": str(self.root)}),
            ("claude", "Stop", {"hook_event_name": "Stop", "session_id": "kanca-0-sess", "cwd": str(self.root)}),
            ("claude", "SessionIdle", {"hook_event_name": "SessionIdle", "session_id": "kanca-0-sess", "cwd": str(self.root)}),
            ("claude", "SessionEnd", {"hook_event_name": "SessionEnd", "session_id": "kanca-0-sess", "cwd": str(self.root)}),
            ("agy", "PreInvocation", {"hookEventName": "PreInvocation", "conversationId": "kanca-0-sess", "invocationNum": 0, "lastUserInput": "hitap", "cwd": str(self.root)}),
            ("agy", "PreToolUse", {"hookEventName": "PreToolUse", "conversationId": "kanca-0-sess", "toolCall": {"name": "write_file", "args": {"Path": str(self.root / "notes" / "x.md")}}, "cwd": str(self.root)}),
            ("kiro", "SessionStart", {"session_id": "kanca-0-sess", "cwd": str(self.root)}),
        ]
        with mock.patch.dict(os.environ, {"BELLEK_KANCA": "0"}):
            for host, ev, payload in events:
                if ev == "PreToolUse":
                    continue  # G-03: kapı BELLEK_KANCA=0 ile kapanmaz (aşağıdaki test)
                out_buf, err_buf = io.StringIO(), io.StringIO()
                with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), \
                        contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
                    rc = hook.main(["--host", host, "--vault", str(self.root), "--event", ev])
                self.assertEqual(rc, 0, (host, ev))
                self.assertEqual(out_buf.getvalue(), "", (host, ev))
                self.assertEqual(err_buf.getvalue(), "", (host, ev))
                # cli.main(["hook", ...]) ve hook.handle doğrudan çağrıda da susar.
                self.assertEqual(hook.handle(host, self.root, payload, ev, NOW), "", (host, ev))
                out_c = io.StringIO()
                with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(out_c):
                    self.assertEqual(cli.main(["hook", "--host", host, "--vault", str(self.root), "--event", ev]), 0)
                self.assertEqual(out_c.getvalue(), "", (host, ev))
        self.assertEqual(self.notes(), notes_before, "BELLEK_KANCA=0 iken hiçbir kayıt yazılmamalı")

    def test_pretooluse_gate_survives_kanca_zero(self):
        """G-03: BELLEK_KANCA=0 bağlam/kayıt kancalarını susturur ama PreToolUse kapısını KAPATMAZ (belge ve kod uyumlu)."""
        import contextlib, io
        from unittest import mock
        from bellek import cli
        from bellek.hosts import hook

        target = str(self.root / "notes" / "x.md")
        claude = {"hook_event_name": "PreToolUse", "session_id": "g03", "tool_name": "Write",
                  "tool_input": {"file_path": target}, "cwd": str(self.root)}
        agy = {"hookEventName": "PreToolUse", "conversationId": "g03",
               "toolCall": {"name": "write_file", "args": {"Path": target}}, "cwd": str(self.root)}
        for host, payload in (("claude", claude), ("agy", agy)):
            with mock.patch.dict(os.environ, {"BELLEK_KANCA": "0"}):
                out = hook.handle(host, self.root, payload, "PreToolUse", NOW)
                self.assertIn("deny", out, (host, out))
                for entry in ("hook", "cli"):
                    buf = io.StringIO()
                    args = ["--host", host, "--vault", str(self.root), "--event", "PreToolUse"]
                    with mock.patch("sys.stdin", io.StringIO(json.dumps(payload))), contextlib.redirect_stdout(buf):
                        rc = hook.main(args) if entry == "hook" else cli.main(["hook", *args])
                    self.assertEqual(rc, 0)
                    self.assertIn("deny", buf.getvalue(), (host, entry))
        # Aynı ortamda bağlam olayı yine susar.
        with mock.patch.dict(os.environ, {"BELLEK_KANCA": "0"}):
            self.assertEqual(hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "g03",
                                                               "cwd": str(self.root)}, "SessionStart", NOW), "")

    def test_portable_bootstrap_runs_gate_when_kanca_zero(self):
        codex = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
        cmds = [h["command"] for ev in codex.values() for g in ev for h in g["hooks"]]
        self.assertTrue(cmds)
        for c in cmds:
            self.assertNotIn("BELLEK_KANCA", c, "taşınabilir önyükleyici kapıyı BELLEK_KANCA ile atlamamalı")

    def test_hermes_and_portable_bootstrap_silent_when_kanca_zero(self):
        from unittest import mock
        # Hermes eklentisi
        path = self.root / ".hermes/plugins/bellek/__init__.py"
        spec = importlib.util.spec_from_file_location("bellek_hermes_silent", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        reg = {}
        with mock.patch.dict(os.environ, {"BELLEK_KANCA": "0"}):
            mod.register(type("Ctx", (), {"register_hook": lambda self, n, f: reg.__setitem__(n, f)})())
            self.assertEqual(reg, {})
            hooks = mod.make_hooks()
            self.assertIsNone(hooks["pre_llm_call"](session_id="h0", is_first_turn=True, user_message="hitap"))
            self.assertIsNone(hooks["on_session_finalize"](session_id="h0"))
        # Taşınabilir önyükleyici (codex/kiro/agy)
        codex_cmd = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        r = subprocess.run(codex_cmd, shell=True, input='{"hook_event_name":"SessionStart","session_id":"x"}',
                           capture_output=True, text=True, timeout=30, cwd=self.root,
                           env={**CLEAN_ENV, "BELLEK_KANCA": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")


class ClaudeSettings(AdapterCase):
    def test_permissions_launcher_automemory(self):
        cs = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertIn("Bash(./bellek:*)", cs["permissions"]["allow"])
        self.assertIs(cs["autoMemoryEnabled"], False)
        lp = self.root / ("bellek.cmd" if sys.platform == "win32" else "bellek")
        self.assertTrue(lp.is_file())
        if sys.platform != "win32":
            self.assertTrue(os.access(lp, os.X_OK))
        r = subprocess.run([str(lp), "card"], cwd=self.root, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("üstadım", r.stdout)
        agents = (self.root / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("MEMORY.md", agents)
        install.setup(self.root)  # ikinci kurulum: blok yenilenir, çoğalmaz, izinler tekrarlanmaz
        self.assertEqual((self.root / "AGENTS.md").read_text(encoding="utf-8").count("bellek:start"), 1)
        cs2 = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(cs2["permissions"]["allow"].count("Bash(./bellek:*)"), 1)
        from bellek import gate
        self.assertFalse(gate.decide(self.root, "policy", {"target": "bellek"}).permit)


class CommandAdapters(AdapterCase):
    def test_claude_portable_command(self):
        cmd = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        from bellek import vault

        def ctx(payload):
            out = json.loads(self.shell(cmd, payload, claude=True))
            return out["hookSpecificOutput"]["additionalContext"]

        # S-65: Claude Code vault kökünde (CLAUDE.md → @AGENTS.md) kuralı zaten yükler: kuyrukta TEKRARLANMAZ.
        root_ctx = ctx({"hook_event_name": "SessionStart", "session_id": "c", "cwd": str(self.root)})
        self.assertIn("üstadım", root_ctx)
        self.assertNotIn(vault.PROJE_GIT, root_ctx)
        self.assertNotIn(vault.KULLANICI_KOMUT, root_ctx)
        # S-68: AGENTS.md ajan üretimi kayıt örneğini ve --help yönlendirmesini içerir
        self.assertIn("--authored-by agent", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("./bellek write --help", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn("at most 500 characters", (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn(vault.PROJE_GIT, (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        self.assertIn(vault.KULLANICI_KOMUT, (self.root / "AGENTS.md").read_text(encoding="utf-8"))
        # Alt dizin de yukarı yürüyerek AGENTS.md'yi bulur: kökle aynı davranış.
        sub = self.root / "alt"
        sub.mkdir()
        sub_ctx = ctx({"hook_event_name": "SessionStart", "session_id": "c-alt", "cwd": str(sub)})
        self.assertNotIn(vault.PROJE_GIT, sub_ctx)
        self.assertNotIn(vault.KULLANICI_KOMUT, sub_ctx)
        # cwd YOK: varsayım yapılmaz, kurallar kuyrukta KALIR (yanlış varsayım kuralı düşürürdü).
        nocwd = ctx({"hook_event_name": "SessionStart", "session_id": "c-yok"})
        self.assertIn(vault.PROJE_GIT, nocwd)
        self.assertIn(vault.KULLANICI_KOMUT, nocwd)
        # Başka dizinde açılan oturum AGENTS.md'yi görmez: kurallar kuyrukta KALIR.
        other = self.tmp / "proje"
        other.mkdir(exist_ok=True)
        other_ctx = ctx({"hook_event_name": "SessionStart", "session_id": "c2", "cwd": str(other)})
        self.assertIn(vault.PROJE_GIT, other_ctx)
        self.assertIn(vault.KULLANICI_KOMUT, other_ctx)

    def test_hosts_without_verified_agents_md_always_get_rules(self):
        """S-65: yalnız claude/opencode AGENTS.md'yi yüklediği DOĞRULANMIŞ hostlardır; ötekiler (codex,
        kiro, antigravity, hermes, pi, omp…) vault kökünde bile kuralları kuyrukta alır."""
        from bellek import vault
        codex = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        ctx = json.loads(self.shell(codex, {"hook_event_name": "SessionStart", "session_id": "x",
                                            "cwd": str(self.root)}))["hookSpecificOutput"]["additionalContext"]
        self.assertIn(vault.PROJE_GIT, ctx)
        self.assertIn(vault.KULLANICI_KOMUT, ctx)
        kiro = json.loads((self.root / ".kiro/hooks/bellek.json").read_text(encoding="utf-8"))
        kcmd = next(h["action"]["command"] for h in kiro["hooks"] if h["trigger"] == "SessionStart")
        kout = self.shell(kcmd, {"session_id": "k", "cwd": str(self.root)})
        self.assertIn(vault.PROJE_GIT, kout)
        self.assertIn(vault.KULLANICI_KOMUT, kout)

    def test_codex_hooks_json(self):
        hooks = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertIn("hooks = true", (self.root / ".codex/config.toml").read_text(encoding="utf-8"))
        out = json.loads(self.shell(hooks["UserPromptSubmit"][0]["hooks"][0]["command"],
                                    {"hook_event_name": "UserPromptSubmit", "session_id": "x", "prompt": "üstadım hitap"}))
        self.assertIn("üstadım", out["hookSpecificOutput"]["additionalContext"])
        deny = json.loads(self.shell(hooks["PreToolUse"][0]["hooks"][0]["command"],
                                     {"hook_event_name": "PreToolUse", "session_id": "x", "cwd": str(self.root),
                                      "tool_name": "apply_patch", "tool_input": {"path": "notes/a.md"}}))
        self.assertEqual(deny["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_kiro_plain_text(self):
        spec = json.loads((self.root / ".kiro/hooks/bellek.json").read_text(encoding="utf-8"))
        cmd = next(h["action"]["command"] for h in spec["hooks"] if h["trigger"] == "SessionStart")
        out = self.shell(cmd, {"session_id": "k"})
        self.assertIn("üstadım", out)
        self.assertFalse(out.lstrip().startswith("{"), "Kiro düz metin bekler")

    def test_agy_inject_steps(self):
        spec = json.loads((self.root / ".agents/hooks.json").read_text(encoding="utf-8"))["bellek"]
        out = json.loads(self.shell(spec["SessionStart"][0]["command"], {"conversationId": "g", "hookEventName": "SessionStart"}))
        self.assertIn("üstadım", out["injectSteps"][0]["systemMessage"]["systemMessage"])

    def test_hermes_plugin(self):
        path = self.root / ".hermes/plugins/bellek/__init__.py"
        self.assertIn("pre_llm_call", (self.root / ".hermes/plugins/bellek/plugin.yaml").read_text(encoding="utf-8"))
        spec = importlib.util.spec_from_file_location("bellek_hermes_test", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        reg = {}
        mod.register(type("Ctx", (), {"register_hook": lambda self, n, f: reg.__setitem__(n, f)})())
        res = reg["pre_llm_call"](session_id="h1", is_first_turn=True, user_message="nasıl hitap etmeliyim", platform="cli")
        self.assertIn("üstadım", res["context"])
        self.assertIsNone(reg["on_session_finalize"](session_id="h1"))

    def test_windows_python_choice(self):
        install.install("claude", self.root, portable=True, python="py -3")
        cmd = json.loads((self.root / ".claude/settings.json").read_text(encoding="utf-8"))["hooks"]["Stop"][0]["hooks"][0]["command"]
        self.assertTrue(cmd.startswith("py -3 "))


class Portability(AdapterCase):
    """Taşınan vault'ta hiçbir host yeniden kurulum istemez; gömülü motordan setup motoru silmez."""

    def _cmds(self, root) -> dict:
        codex = json.loads((root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
        kiro = json.loads((root / ".kiro/hooks/bellek.json").read_text(encoding="utf-8"))["hooks"]
        ag = json.loads((root / ".agents/hooks.json").read_text(encoding="utf-8"))["bellek"]
        return {"codex": codex["UserPromptSubmit"][0]["hooks"][0]["command"],
                "kiro": next(h["action"]["command"] for h in kiro if h["trigger"] == "SessionStart"),
                "agy": ag["PreInvocation"][0]["command"]}

    def test_no_absolute_paths_in_host_configs(self):
        for f in (".claude/settings.json", ".codex/hooks.json", ".kiro/hooks/bellek.json",
                  ".agents/hooks.json", ".opencode/plugins/bellek.js"):
            self.assertNotIn(str(self.root), (self.root / f).read_text(encoding="utf-8"), f)

    def test_moved_vault_hooks_work_from_subdir(self):
        moved = self.tmp / "taşındı ve boşluk"
        shutil.copytree(self.root, moved)
        shutil.rmtree(self.root)  # eski konum yok: mutlak yol kalsaydı kanca boş dönerdi
        sub = moved / "projects" / "alt"
        sub.mkdir(parents=True, exist_ok=True)
        cmds = self._cmds(moved)
        payloads = {"codex": {"hook_event_name": "UserPromptSubmit", "session_id": "x", "prompt": "üstadım hitap"},
                    "kiro": {"session_id": "k"},
                    "agy": {"invocationNum": 0, "conversationId": "g", "lastUserInput": "merhaba"}}
        for host, cmd in cmds.items():
            out = self.shell(cmd, payloads[host], cwd=sub)
            self.assertIn("üstadım", out, host)

    def test_outside_vault_is_silent(self):
        for host, cmd in self._cmds(self.root).items():
            out = self.shell(cmd, {"session_id": "d", "prompt": "x"}, cwd=self.tmp)
            self.assertEqual(out, "", host)

    def test_reinstall_does_not_duplicate(self):
        install.setup(self.root)
        hooks = json.loads((self.root / ".codex/hooks.json").read_text(encoding="utf-8"))["hooks"]
        self.assertEqual(len(hooks["SessionStart"]), 1)

    def test_setup_from_embedded_motor_keeps_motor(self):
        import sys as _s
        motor = self.root / ".bellek/motor"
        source = (motor / "SOURCE").read_text(encoding="utf-8")
        fake_home = self.tmp / "home"
        fake_home.mkdir(exist_ok=True)
        env = {
            **os.environ,
            "HOME": str(fake_home), "USERPROFILE": str(fake_home),
            "XDG_CONFIG_HOME": str(self.tmp / "cfg"),
            "XDG_DATA_HOME": str(self.tmp / "data"),
            "XDG_CACHE_HOME": str(self.tmp / "cache"),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
        }
        r = subprocess.run(
            [_s.executable, str(motor / "bin/bellek"), "setup", str(self.root),
             "--no-vektor", "--no-gece", "--no-openchamber"],
            capture_output=True, text=True, timeout=120, env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertTrue((motor / "bin/bellek").exists())
        self.assertTrue((motor / "bellek/vault.py").exists())
        self.assertEqual((motor / "SOURCE").read_text(encoding="utf-8"), source, "asıl kaynak korunmalı")
        out = subprocess.run([_s.executable, str(motor / "bin/bellek"), "--version"], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)


class UpdateRollback(AdapterCase):
    def test_update_check_update_rollback(self):
        chk = install.update(self.root, check_only=True)
        self.assertEqual(chk["status"], "up_to_date")
        res = install.update(self.root)
        self.assertEqual(res["status"], "updated")
        self.assertTrue((self.root / ".bellek/motor.prev/bin/bellek").exists())
        (self.root / ".bellek/motor/VERSION").write_text("bozuk\n", encoding="utf-8", newline="")
        rb = install.rollback(self.root)
        self.assertNotEqual(rb["version"], "bozuk")

    def test_update_smoke_session_does_not_consume_one_time_notes(self):
        from unittest import mock
        # S-111: güncelleme duman testi gerçek bir oturum değildir; tek seferlik sistem notunu tüketmemeli.
        import subprocess as sp
        real = sp.run
        seen = {}
        def spy(cmd, *a, **kw):
            if "hook" in cmd:
                seen["env"] = kw.get("env")
            return real(cmd, *a, **kw)
        with mock.patch("subprocess.run", side_effect=spy):
            res = install.update(self.root)
        self.assertEqual(res["status"], "updated")
        self.assertIsNotNone(seen.get("env"))
        self.assertEqual(seen["env"].get("BELLEK_SISTEM"), "0")

    def test_cli_update_writes_version_record(self):
        from bellek import __version__
        (self.root / ".bellek/motor/VERSION").write_text("0.0.1\n", encoding="utf-8", newline="")  # eski motor gibi görünsün

        def upd():
            r = subprocess.run([sys.executable, str(install.REPO / "bin" / "bellek"), "update", "--vault", str(self.root), "--json"],
                               capture_output=True, text=True, timeout=180)
            self.assertEqual(r.returncode, 0, r.stderr[-800:])
            return json.loads(r.stdout)

        def version_records():
            conn = index.connect(self.root)
            try:
                st = index.validity(conn)
                rows = conn.execute("SELECT id, source_status FROM notes_meta WHERE entity='bellek' AND attribute='sürüm'").fetchall()
            finally:
                conn.close()
            return [(r["id"], r["source_status"]) for r in rows if st.get(r["id"]) == "active"]

        res = upd()
        self.assertTrue(res["version_record"].startswith("written:"), res)
        active = version_records()
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0][1], "fresh")
        from bellek import vault as V
        meta, _, _ = V.read_note(self.root, active[0][0])
        self.assertEqual(meta["source"]["quote"], __version__)
        self.assertIn("önceki sürüm 0.0.1", meta["text"])
        res2 = upd()  # aynı sürüm: yeni kayıt yazılmaz
        self.assertNotIn("version_record", res2)
        self.assertEqual(version_records(), active)

    def test_broken_update_rolls_back(self):
        bad = self.tmp / "bozuk-kaynak"
        shutil.copytree(install.REPO / "bellek", bad / "bellek")
        (bad / "bin").mkdir()
        shutil.copy2(install.REPO / "bin" / "bellek", bad / "bin" / "bellek")
        (bad / "bellek" / "hosts" / "hook.py").write_text("raise SystemExit(3)\n", encoding="utf-8", newline="")
        res = install.update(self.root, bad)
        self.assertEqual(res["status"], "rolled_back")
        out = subprocess.run([sys.executable, str(self.root / ".bellek/motor/bin/bellek"), "card", "--vault", str(self.root)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_refresh_does_not_touch_unchanged_files(self):
        # Aynı içeriği yeniden yazmak OpenCode'da eklentiyi yeniden yükletir ve açık oturumlara
        # SessionEnd gönderir; ayar yedekleri de her tazelemede birikirdi.
        install.refresh_hosts(self.root)
        plugin = self.root / ".opencode/plugins/bellek.js"
        settings = self.root / ".claude/settings.json"
        m1, m2 = plugin.stat().st_mtime_ns, settings.stat().st_mtime_ns
        baks = sorted(p.name for p in self.root.rglob("*.bak.*"))
        changed = install.refresh_hosts(self.root)
        self.assertEqual(changed, [])
        self.assertEqual((plugin.stat().st_mtime_ns, settings.stat().st_mtime_ns), (m1, m2))
        self.assertEqual(sorted(p.name for p in self.root.rglob("*.bak.*")), baks, "değişmeyen dosya için yedek alınmaz")
        plugin.write_text("// eski .bellek/motor\n", encoding="utf-8", newline="")
        self.assertEqual(install.refresh_hosts(self.root), [str(plugin)])

    def test_update_refreshes_installed_hosts_only(self):
        plugin = self.root / ".opencode/plugins/bellek.js"
        fresh = plugin.read_text(encoding="utf-8")
        plugin.write_text("// eski eklenti, .bellek/motor\n", encoding="utf-8", newline="")
        skill = self.root / ".opencode/skills/bellek/SKILL.md"
        skill.write_text("eski\n", encoding="utf-8", newline="")
        (self.root / ".kiro/hooks/bellek.json").unlink()  # kullanıcı kiro'yu kaldırmış
        res = install.update(self.root)
        self.assertEqual(res["status"], "updated")
        self.assertEqual(plugin.read_text(encoding="utf-8"), fresh, "eklenti yeni motorla yeniden yazılmalı")
        self.assertNotEqual(skill.read_text(encoding="utf-8"), "eski\n")
        self.assertFalse((self.root / ".kiro/hooks/bellek.json").exists(), "kurulmamış host kurulmamalı")
        self.assertIn(str(plugin), res["refreshed"])

    def test_absolute_install_is_not_converted(self):
        plugin = self.root / ".opencode/plugins/bellek.js"
        install.install("opencode", self.root, portable=False)  # mutlak yollu geliştirici kurulumu
        before = plugin.read_text(encoding="utf-8")
        self.assertNotIn("opencode", install.installed_hosts(self.root))
        install.refresh_hosts(self.root)
        self.assertEqual(plugin.read_text(encoding="utf-8"), before)

    def test_refresh_keeps_custom_python(self):
        install.setup(self.root, python="/usr/bin/python3")
        self.assertEqual(install.installed_python(self.root), "/usr/bin/python3")
        install.refresh_hosts(self.root)
        self.assertIn("/usr/bin/python3", (self.root / ".claude/settings.json").read_text(encoding="utf-8"))
        install.setup(self.root)
        self.assertIsNone(install.installed_python(self.root))

    def test_failed_host_refresh_rolls_back_and_restores_hosts(self):
        bad = self.tmp / "bozuk-tazeleme"
        shutil.copytree(install.REPO / "bellek", bad / "bellek")
        (bad / "bin").mkdir()
        shutil.copy2(install.REPO / "bin" / "bellek", bad / "bin" / "bellek")
        p = bad / "bellek" / "hosts" / "install.py"
        p.write_text(p.read_text(encoding="utf-8") + "\n\ndef refresh_hosts(vault, hosts=None):\n"
                     "    (Path(vault) / '.opencode/plugins/bellek.js').write_text('// yarım')\n"
                     "    raise SystemExit(4)\n", encoding="utf-8", newline="")
        plugin = self.root / ".opencode/plugins/bellek.js"
        good = plugin.read_text(encoding="utf-8")
        res = install.update(self.root, bad)
        self.assertEqual(res["status"], "rolled_back")
        self.assertIn("host tazeleme", res["error"])
        self.assertEqual(plugin.read_text(encoding="utf-8"), good, "eski motor şablonuna dönülmeli")


class Companion(AdapterCase):
    def test_starters_and_card(self):
        for n in ("Core.md", "Kurallar.md", "Last-Session.md", "Threads.md"):
            self.assertTrue((self.root / "pinned" / n).exists(), n)
        from bellek import inject
        index.catch_up(self.root, NOW)
        self.assertIn("Pinned notes", inject.build_card(self.root, "global").text)

    def test_import_companion_and_top_card_excerpt(self):
        (self.root / "pinned" / "Kurallar.md").write_text("# Kurallar\n\n- Kullanıcının kendi kuralı.\n", encoding="utf-8", newline="")
        old = self.tmp / "eski"
        comp = old / "🔮 850-Companion"
        comp.mkdir(parents=True)
        (comp / "Core.md").write_text("# Core\n\n- Hitap: üstadım.\n", encoding="utf-8", newline="")
        (comp / "Last-Session.md").write_text("# Son oturum\n\n## 2026-11-12 23:55 · yeni · a\nYENİ KART içeriği.\n\n## 2026-11-11 10:00 · eski · b\nESKİ KART içeriği.\n", encoding="utf-8", newline="")
        (comp / "Journal.md").write_text("# Journal\n\n## 2026-11-10\ngözlem\n", encoding="utf-8", newline="")
        res = importer.run(old, self.root, now=NOW, companion=True)
        self.assertIn("pinned/Last-Session.md", res["companion"])
        self.assertIn("companion/Journal.md", res["companion"])
        index.catch_up(self.root, NOW)
        from bellek import inject
        card = inject.build_card(self.root, "global").text
        pin_line = next(ln for ln in card.splitlines() if ln.startswith("- [doc:pinned/Last-Session.md]"))
        self.assertIn("YENİ KART", pin_line)
        self.assertNotIn("ESKİ KART", pin_line, "sabit belgeden yalnız en üst kart girer")
        self.assertIn("Kullanıcının kendi kuralı", (self.root / "pinned" / "Kurallar.md").read_text(encoding="utf-8"),
                      "kullanıcının dokunduğu dosya korunur")
        again = importer.run(old, self.root, now="2026-11-13T00:00:00Z", companion=True)
        self.assertEqual(again["companion"], [], "var olan hedefin üzerine yazılmaz")


if __name__ == "__main__":
    unittest.main()
