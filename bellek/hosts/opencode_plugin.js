// bellek OpenCode eklentisi — `bellek install --host opencode` tarafından yazılır.
// Fail-open: her taşıma hatası "bağlam yok" demektir, asla bozuk tur değil; hata
// Python tarafında sayılır (failopen_total). 1.x (server) ve 2.x (setup) API'lerini karşılar.
import { execFile } from "node:child_process"
import { realpathSync } from "node:fs"
import * as nodePath from "node:path"
import * as nodeUrl from "node:url"

const PYTHON = process.env.BELLEK_PYTHON || "__PYTHON__"
const LAUNCHER = "__LAUNCHER__"
const VAULT = process.env.BELLEK_VAULT || "__VAULT__"
const EDIT_TOOLS = new Set(["edit", "write", "patch", "apply_patch", "multiedit"])
// S-96 geliştirme modu: yalnız test çalıştıran kabuk komutu kancaya gider (her komut için süreç açılmaz).
// Kalıp bellek/gelistirme.py TEST_RE_SRC ile BİREBİR aynıdır (tests/test_gelistirme.py denetler).
const SHELL_TOOLS = new Set(["bash", "shell"])
const TEST_RE = new RegExp(String.raw`(?:^|[\s;&|(/])(?:pytest|py\.test|tox|nox|jest|vitest|mocha|ava|rspec|phpunit|ctest|unittest|nextest|cargo\s+test|go\s+test|deno\s+test|bun\s+test|swift\s+test|dotnet\s+test|mvn\s+(?:-\S+\s+)*(?:test|verify)|gradlew?\s+(?:\S+\s+)*test|(?:npm|pnpm|yarn)\s+(?:run\s+)?test|make\s+(?:\S+\s+)*(?:test|check)|[\w./-]*tests?\.sh)(?=$|[\s;&|):])`)
// OpenCode/OpenChamber oturumları kapanmadan açık kalır; SessionEnd'in yazma garantisi bu kadar
// boşluktan sonra SessionIdle ile verilir (LLM çağrısı yok, tek Python süreci). Sıcak tutma pingleri
// (session generate) kanca tetiklemez, sayacı da sıfırlamaz: kullanıcı gerçekten boştadır.
const IDLE_MS = Math.max(1000, Number(process.env.BELLEK_IDLE_MS) || 30 * 60 * 1000)
const silenced = () => process.env.BELLEK_KANCA === "0"
// OpenCode/OpenChamber sunucusu günlerce açık kalır, oturumlar çoğu zaman silinmez: izleyici sınırlıdır.
// En uzun süredir sessiz (boşta zamanlayıcısı ve bekleyen turu olmayan) oturum düşürülür; geri gelirse kartı yeniden alır.
const MAX_SESSIONS = Math.max(2, Number(process.env.BELLEK_MAX_SESSIONS) || 256)

function hookOut(payload) {
  if (silenced()) return Promise.resolve({})
  return new Promise((resolve) => {
    try {
      const child = execFile(PYTHON, [LAUNCHER, "hook", "--host", "opencode", "--vault", VAULT],
        { timeout: 6000, maxBuffer: 4 * 1024 * 1024, windowsHide: true,
          env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONDONTWRITEBYTECODE: "1" } },
        (error, stdout) => {
          try {
            const o = error ? null : JSON.parse(String(stdout || "{}"))?.hookSpecificOutput
            resolve(o && typeof o === "object" ? o : {})
          } catch { resolve({}) }
        })
      child.on("error", () => resolve({}))
      child.stdin.on("error", () => {})
      child.stdin.end(JSON.stringify(payload))
    } catch { resolve({}) }
  })
}

const str = (v) => (typeof v === "string" ? v : "")

async function hook(payload) { return str((await hookOut(payload)).additionalContext) }

// Önbellek (2026-12-07): kart oturumdan bağımsızdır (byte-aynı), oturum kimliği ayrı küçük blokta gelir ve
// kartın ARDINDAN yazılır. Eski Python yalnız additionalContext döndürürse hepsi kartta kalır (bilgi kaybı yok).
async function cardOf(payload) {
  const o = await hookOut(payload)
  const card = str(o.bellekCard), session = str(o.bellekSession)
  return card && session ? { card, session } : { card: str(o.additionalContext), session: "" }
}

// Kapı (0.7.3): araç çalışmadan önce bellek'in PreToolUse kararı. Yalnız yazabilen araçlar sorulur (kabuk,
// düzenleme araçları, yazma adlı araçlar); RET'te hata fırlatılır: OpenCode aracı çalıştırmaz, model gerekçeyi görür.
// Python kapısı karar üretemezse kendisi fail-closed karar verir; süreç başlatılamaz, düşer ya da zaman aşımına uğrarsa
// aynı kural burada uygulanır (S-188): vault içine düzenleme RET, kabuk ve vault dışı düzenleme geçer.
const GATE_TOOLS = new Set(["shell", "bash", "execute", ...EDIT_TOOLS])
const GATE_NAME = /(write|edit|patch|delete|remove|move|rename|create|append|replace)/i

function gate(payload) {
  // BELLEK_KANCA=0 kapıyı kapatmaz (G-03): yalnız bağlam/kayıt kancaları susar.
  return new Promise((resolve) => {
    try {
      const child = execFile(PYTHON, [LAUNCHER, "hook", "--host", "opencode", "--vault", VAULT],
        { timeout: 6000, maxBuffer: 1024 * 1024, windowsHide: true,
          env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONDONTWRITEBYTECODE: "1" } },
        (error, stdout) => {
          try {
            if (error) return resolve(null)
            const d = JSON.parse(String(stdout || "{}"))?.hookSpecificOutput
            resolve(d?.permissionDecision === "deny" ? String(d.permissionDecisionReason || "bellek gate: blocked") : "")
          } catch { resolve(null) }
        })
      child.on("error", () => resolve(null))
      child.stdin.on("error", () => {})
      child.stdin.end(JSON.stringify(payload))
    } catch { resolve(null) } // null: karar alınamadı
  })
}

// Karar alınamadığında (D7). Alan adları bellek/hosts/kanca.py PATH_KEYS ile aynıdır (tests/test_kanca_hizli.py denetler).
const PATH_KEYS = ["file_path", "notebook_path", "path", "filePath", "filename", "filepath", "target", "target_path",
  "target_file", "destination", "dest", "new_path", "old_path", "source", "source_path", "uri", "destination_path", "absolute_path"]
const LIST_KEYS = ["paths", "files", "edits", "target_files", "file_paths"]
const PATCH_KEYS = ["patchText", "patch_text", "patch", "input", "command"]
const PATCH_HEAD = /^\*\*\* (?:(?:Add|Update|Delete) File|Move to): (.+)$/gm

function editTargets(input) {
  const out = []
  const add = (o) => { for (const k of PATH_KEYS) if (typeof o?.[k] === "string" && o[k]) out.push(o[k]) }
  add(input)
  for (const k of LIST_KEYS) for (const x of Array.isArray(input[k]) ? input[k] : []) {
    if (typeof x === "string") { if (x && k !== "edits") out.push(x) } else add(x)
  }
  for (const k of PATCH_KEYS) for (const m of str(input[k]).matchAll(PATCH_HEAD)) out.push(m[1].trim())
  return out
}

function realPath(p) { // henüz olmayan dosyada var olan en yakın üst dizin çözülür
  try { return realpathSync(p) } catch {
    const up = nodePath.dirname(p)
    return up === p ? p : nodePath.join(realPath(up), nodePath.basename(p))
  }
}

function insideVault(target, cwd) {
  try {
    const p = /^file:/i.test(target) ? nodeUrl.fileURLToPath(target) : target
    const rel = nodePath.relative(realPath(VAULT).toLowerCase(), realPath(nodePath.resolve(cwd || VAULT, p)).toLowerCase())
    return rel !== ".." && !rel.startsWith(".." + nodePath.sep) && !nodePath.isAbsolute(rel)
  } catch { return true }
}

function failClosed(name, input, cwd) {
  const targets = editTargets(input)
  const edits = EDIT_TOOLS.has(name.toLowerCase())
  if (!edits && !(name.includes("_") && GATE_NAME.test(name) && targets.length)) return ""
  if (targets.length && !targets.some((t) => insideVault(t, cwd))) return ""
  return "bellek gate: could not reach a decision (the gate process failed); blocked to be safe (fail-closed). Files outside the " +
    "vault are not affected. Do instead: run `./bellek doctor` and tell the user what it reports. Do NOT try to bypass the gate; " +
    "only the user can remove the hook."
}

async function preTool(id, tool, input, cwd) {
  const name = String(tool || "")
  if (!GATE_TOOLS.has(name.toLowerCase()) && !GATE_NAME.test(name)) return
  const args = input && typeof input === "object" ? input : {}
  const reason = await gate({ hook_event_name: "PreToolUse", session_id: id || "anon", cwd, tool_name: name, tool_input: args })
    ?? failClosed(name, args, cwd)
  if (reason) throw new Error(reason)
}

// apply_patch yolu alan olarak değil yama metninde (`patchText`) taşır; hook yamanın başlıklarını okur.
function toolInput(args) {
  const patch = args?.patchText || args?.patch_text
  if (typeof patch === "string" && patch.includes("*** Begin Patch")) return { patch }
  return { file_path: args?.filePath || args?.file_path || args?.path || "" }
}

function tracker(parentOf, cwd, onEvict = () => {}) {
  const sessions = new Map()
  const trim = (keep) => {
    for (const [id, s] of sessions) {
      if (sessions.size <= MAX_SESSIONS) return
      if (id === keep || s.idle || s.awaitingStop) continue
      sessions.delete(id)
      onEvict(id)
    }
  }
  const send = (event, id, extra = {}) => hook({ hook_event_name: event, session_id: id, cwd, ...extra })
  const start = async (s, id, source) => {
    const c = await cardOf({ hook_event_name: "SessionStart", session_id: id, cwd, source })
    s.card = c.card
    s.session = c.session
  }
  const get = (id) => { const s = sessions.get(id); return s && !s.child ? s : undefined }
  return {
    sessions, get,
    async prompt(id, text) {
      if (typeof id !== "string" || !id) return
      if (!sessions.has(id)) {
        let child = false
        try { child = Boolean(await parentOf(id)) } catch {}
        sessions.set(id, { child, card: null, session: "", dev: "", turn: "", pending: "", idle: null })
        trim(id)
      }
      const s = sessions.get(id)
      sessions.delete(id); sessions.set(id, s) // en son kullanılan sona: düşürme en eskiden başlar
      if (s.child) return
      s.run = {}
      s.step = ""
      if (s.idle) { clearTimeout(s.idle); s.idle = null }
      if (s.card === null) await start(s, id, "startup")
      const turn = await send("UserPromptSubmit", id, { prompt: text })
      // Engelleme yüzeyi yok: tur sonu uyarısı (dosya değişti, kayıt yok) bir sonraki turun bağlamına
      // BİR KEZ eklenir. Tur bağlamı zaten her tur değişir; ek maliyet yalnız uyarının kendi tokenları.
      s.turn = [s.pending && `bellek — note from the end of the previous turn: ${s.pending}`, turn].filter(Boolean).join("\n\n")
      s.pending = ""
      s.awaitingStop = true
      return s
    },
    // dev: geliştirme protokolü (S-96) ilk kod düzenlemesinden sonra oturum boyunca kalır (tur bağlamı her tur değişir).
    // Sıra önbellek içindir: oturumdan bağımsız kart önce, oturum kimliği hemen ardından, değişkenler en sonda.
    context(id) { const s = get(id); return s ? [s.card, s.session, s.dev, s.turn, s.step].filter(Boolean) : [] },
    async tool(id, tool, args) {
      const s = get(id)
      const name = String(tool || "").toLowerCase()
      if (!s) return
      if (EDIT_TOOLS.has(name)) {
        const ctx = await send("PostToolUse", id, { tool_name: tool, tool_input: toolInput(args), plugin_dev: 1 })
        if (ctx) s.dev = [s.dev, ctx].filter(Boolean).join("\n\n")
      } else if (SHELL_TOOLS.has(name) && typeof args?.command === "string" && TEST_RE.test(args.command)) {
        await send("PostToolUse", id, { tool_name: tool, tool_input: { command: args.command }, plugin_dev: 1 })
      }
    },
    // S-165: OpenCode girdileri (kart dahil) sıkıştırmada korunur (ölçüm 2026-12-19); kart yeniden istenmez,
    // yalnız oturumun ilgili-kayıt tekrar süzgeci sıfırlanır (PreCompact).
    async compact(id) { const s = get(id); if (s) s.step = await send("PreCompact", id) },
    async stop(id, succeeded = false) {
      const s = get(id)
      if (!s || !s.awaitingStop) return
      s.awaitingStop = false
      const run = s.run
      const handoff = succeeded && run.ready === true
      run.ready = false
      const out = await hookOut({ hook_event_name: "Stop", session_id: id, cwd, handoff })
      if (run !== s.run || s.ended) return
      const note = str(out.additionalContext)
      if (note) s.pending = note
      if (s.idle) clearTimeout(s.idle)
      if (handoff && !note && str(out.bellekStep)) return out.bellekStep
      s.idle = setTimeout(() => { s.idle = null; if (!s.ended) send("SessionIdle", id) }, IDLE_MS)
      s.idle.unref?.()
    },
    async end(id) {
      const s = get(id)
      if (s?.idle) { clearTimeout(s.idle); s.idle = null }
      if (s && !s.ended) { s.ended = true; await send("SessionEnd", id) }
      sessions.delete(id)
    },
  }
}

export const Bellek = async ({ client, directory } = {}) => {
  // BELLEK_KANCA=0: bağlam/kayıt kancaları susar, PreToolUse kapısı (tool.execute.before) kalır (G-03).
  if (silenced()) return { "tool.execute.before": async (input, output) => { await preTool(input?.sessionID, input?.tool, output?.args ?? input?.args, directory) } }
  const t = tracker(async (id) => (await client?.session?.get?.({ path: { id } }))?.data?.parentID, directory)
  return {
    "chat.message": async (input, output) => {
      const text = (output?.parts || []).filter((p) => p?.type === "text" && !p.synthetic && typeof p.text === "string").map((p) => p.text).join("\n")
      await t.prompt(input?.sessionID, text)
    },
    "experimental.chat.system.transform": async (input, output) => {
      if (Array.isArray(output?.system)) output.system.push(...t.context(input?.sessionID))
    },
    "tool.execute.before": async (input, output) => { await preTool(input?.sessionID, input?.tool, output?.args ?? input?.args, directory) },
    "tool.execute.after": async (input, output) => { await t.tool(input?.sessionID, input?.tool, output?.metadata?.args || input?.args) },
    "experimental.session.compacting": async (input) => { await t.compact(input?.sessionID) },
    event: async ({ event } = {}) => {
      if (event?.type === "session.idle") await t.stop(event.properties?.sessionID)
      else if (event?.type === "session.deleted") await t.end(event.properties?.info?.id)
    },
  }
}

// 2.x: idle önce de gelebilir; sonucu yalnız execution olayından al.
const TURN_END = new Set(["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"])

// 2.x: bağlam oturumun instruction entry'lerine yazılır. İlk değer sistem tarafına girer,
// sonraki değişiklikler konuşmaya kronolojik ek olarak düşer: önceki önek (ve önbellek)
// bozulmaz, Claude Agent gibi sistem dizisini erken okuyan sağlayıcılar da bağlamı alır.
// Entry API'si yoksa ya da yazım başarısızsa eski yola (sistem dizisine ekleme) düşülür.
const ENTRY_CARD = "bellek-kart"
const ENTRY_TURN = "bellek-tur"
const ENTRY_SESSION = "bellek-oturum" // oturum kimliği: kartın ARDINDAN, kart öneki oturumlar arasında aynı kalır
const ENTRY_DEV = "bellek-gelistirme" // S-96: ilk kod düzenlemesinde yazılır, oturum boyunca kalır

function entries(ctx) {
  const api = ctx?.session?.instructions?.entry
  const ok = typeof api?.put === "function"
  const sent = new Map() // sessionID -> { [key]: değer | null }
  const fallback = new Set()
  async function set(id, key, value) {
    const s = sent.get(id) || {}
    sent.set(id, s)
    const v = value || null
    if ((s[key] ?? null) === v) return
    if (v === null && typeof api.remove === "function") await api.remove({ sessionID: id, key })
    else if (v !== null) await api.put({ sessionID: id, key, value: v })
    s[key] = v
  }
  return {
    usesSystem: (id) => !ok || fallback.has(id),
    async sync(id, s) {
      if (!ok || !s || fallback.has(id)) return
      try {
        await set(id, ENTRY_CARD, s.card)
        await set(id, ENTRY_SESSION, s.session)
        await set(id, ENTRY_TURN, s.turn)
        await set(id, ENTRY_DEV, s.dev)
        await set(id, "bellek-adim", s.step)
      } catch { fallback.add(id) }
    },
    forget(id) { sent.delete(id); fallback.delete(id) },
  }
}

async function setup(ctx) {
  if (silenced()) {
    // G-03: yalnız kapı kaydedilir; bağlam/kayıt kancaları susar.
    try { await ctx.tool.hook("execute.before", async (e) => { await preTool(e?.sessionID, e?.tool, e?.input ?? e?.args, ctx?.directory) }) } catch {}
    return async () => {}
  }
  let ent = null
  const t = tracker(async (id) => (await ctx?.session?.get?.({ sessionID: id }))?.parentID, ctx?.directory,
                    (id) => ent?.forget(id))
  ent = entries(ctx)
  const reg = async (f) => { try { await f() } catch {} }
  // Yalnız başarılı tur sonu devralabilir. İzin tek kullanımlık ve bellektedir;
  // yeniden başlatma, başka araç ya da yeni kullanıcı mesajı izni taşımamalı.
  const stepTool = "bellek_step"
  if (typeof ctx.session?.synthetic === "function" && !process.env.BELLEK_DEVIR_DERINLIK && process.env.BELLEK_STEP !== "0") {
    await reg(() => ctx.tool.transform(editor => editor.add({
      name: stepTool,
      description: "Finish in this turn. Only if forced to end with actionable work left, handoff as last tool (goal, verified, next). Never resume if stopped, blocked or awaiting input. Save only at risk of lost context; clear saved work when done. No secrets.",
      input: { type: "object", additionalProperties: false, required: ["mode"], properties: {
        mode: { type: "string", enum: ["save", "handoff", "clear"] },
        ...Object.fromEntries(["goal", "verified", "next"].map(k => [k, { type: "string", maxLength: 300 }])),
      } },
      execute: async ({ mode, goal, verified, next }, { sessionID: id, signal }) => {
        // Canlı eklenti yenilemesi prompt kancasından sonra olabilir. Boş metin
        // kullanıcı mesajı olarak işlenmez; Python'daki devam bütçesi korunur.
        if (id && !t.sessions.has(id) && !signal?.aborted) {
          const info = await ctx.session.get({ sessionID: id })
          if (info && !info.parentID && !t.sessions.has(id)) await t.prompt(id, "")
        }
        const s = t.get(id), run = s?.run
        if (!run || signal?.aborted) return { content: "Checkpoint unavailable." }
        run.ready = false
        const ticket = run.ticket = {}
        const result = await hook({ hook_event_name: "WorkStep", session_id: id, cwd: ctx.directory, mode, goal, verified, next })
        if (result === "limit") return { content: "Saved without automatic continuation. Report the limit or lack of progress." }
        if (result !== "saved" || s.run !== run || ticket !== run.ticket || signal?.aborted)
          return { content: "No handoff. Check session settings and fields (required except for clear)." }
        s.step = ""
        await ent.sync(id, s)
        if (mode !== "handoff") return { content: mode === "clear" ? "Cleared." : "Saved. Continue working." }
        if (signal?.aborted || ticket !== run.ticket || run !== s.run) return { content: "Handoff cancelled." }
        run.ready = true
        s.awaitingStop = true
        return { content: "Saved. End this turn with a brief progress update; continuation follows successful completion." }
      },
    })))
  }
  await reg(() => ctx.session.hook("prompt", async (e) => {
    const s = await t.prompt(e?.sessionID, typeof e?.prompt?.text === "string" ? e.prompt.text : "")
    await ent.sync(e?.sessionID, s)
  }))
  await reg(() => ctx.session.hook("context", async (e) => {
    if (!Array.isArray(e?.system) || !ent.usesSystem(e?.sessionID)) return
    for (const text of t.context(e?.sessionID)) e.system.push({ type: "text", text })
  }))
  // Kapı: hata fırlatma yutulmaz (reg sarmalayıcısı yalnız kaydı korur); 2.x `execute.before` hatayı araç hatasına çevirir.
  await reg(() => ctx.tool.hook("execute.before", async (e) => {
    const run = t.get(e?.sessionID)?.run
    if (run) { run.ready = false; run.ticket = null }
    await preTool(e?.sessionID, e?.tool, e?.input ?? e?.args, ctx?.directory)
  }))
  // 2.x olayı argümanları `input` alanında taşır (`args` 1.x/eski taslak); yazma aracı yolu `path` ile verir.
  await reg(() => ctx.tool.hook("execute.after", async (e) => {
    if (e?.status === "error") return
    await t.tool(e?.sessionID, e?.tool, e?.input ?? e?.args)
    await ent.sync(e?.sessionID, t.get(e?.sessionID)) // geliştirme protokolü turun ortasında girer (S-96)
  }))
  await reg(() => ctx.session.hook("compaction", async (e) => {
    await t.compact(e?.sessionID)
    await ent.sync(e?.sessionID, t.get(e?.sessionID))
  }))
  const ac = new AbortController()
  ;(async () => {
    try {
      for await (const ev of ctx.event.subscribe({ signal: ac.signal })) {
        const id = ev?.data?.sessionID
        if (TURN_END.has(ev?.type)) {
          const step = await t.stop(id, ev.type === "session.execution.succeeded")
          if (step && !ac.signal.aborted) {
            const s = t.get(id)
            if (!s) continue
            s.awaitingStop = true
            const run = s.run
            try { await ctx.session.synthetic({ sessionID: id, text: step, resume: true, description: "bellek: devam" }) }
            catch { if (s.run === run) s.awaitingStop = false }
          }
        }
        else if (ev?.type === "session.deleted") { await t.end(id); ent.forget(id) }
      }
    } catch {}
  })()
  return async () => { ac.abort(); await Promise.all([...t.sessions.keys()].map((id) => t.end(id))) }
}

export default { id: "bellek", server: Bellek, setup }
