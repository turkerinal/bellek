// bellek eklentisi — Pi (`.pi/extensions/bellek.ts`) ve OMP (`.omp/hooks/pre/bellek.ts`).
// `bellek setup` yazar. Vault, dosyanın kendi konumundan türetilir (taşınabilir);
// BELLEK_VAULT / BELLEK_PYTHON ile ezilebilir. Fail-open: taşıma hatası = bağlam yok,
// asla bozuk tur değil; hata Python tarafında sayılır (failopen_total).
import { execFile } from "node:child_process"
import { realpathSync } from "node:fs"
import { dirname, join, resolve } from "node:path"
import { fileURLToPath } from "node:url"

const HOST: string = "__HOST__"  // string: omp kopyasında `HOST === "pi"` tip hatası vermesin
const HERE = dirname(fileURLToPath(import.meta.url))
const VAULT = process.env.BELLEK_VAULT || resolve(HERE, "__UP__")
const PYTHON = process.env.BELLEK_PYTHON || "__PYTHON__"
const LAUNCHER = join(VAULT, ".bellek", "motor", "bin", "bellek")
const WRITE_TOOLS = new Set(["edit", "write", "ast_edit", "multiedit", "apply_patch"])

function canonical(p: unknown): string {
  const text = String(p ?? "")
  if (!text) return ""
  let real = text
  try { real = (realpathSync.native || realpathSync)(text) } catch { real = resolve(text) }
  return real.replace(/[\\/]+/g, "/").replace(/\/$/, "").toLowerCase()
}
const VAULT_KEY = canonical(VAULT)
const silenced = () => process.env.BELLEK_KANCA === "0"

function send(event: string, payload: Record<string, unknown>): Promise<string> {
  if (silenced()) return Promise.resolve("")
  return new Promise((done) => {
    try {
      const child = execFile(PYTHON, [LAUNCHER, "hook", "--host", HOST, "--vault", VAULT],
        { timeout: 6000, maxBuffer: 4 * 1024 * 1024, windowsHide: true,
          env: { ...process.env, PYTHONIOENCODING: "utf-8", PYTHONDONTWRITEBYTECODE: "1" } },
        (error, stdout) => {
          try {
            const t = error ? "" : JSON.parse(String(stdout || "{}"))?.hookSpecificOutput?.additionalContext
            done(typeof t === "string" ? t : "")
          } catch { done("") }
        })
      child.on("error", () => done(""))
      child.stdin?.on("error", () => {})
      child.stdin?.end(JSON.stringify({ hook_event_name: event, cwd: VAULT, ...payload }))
    } catch { done("") }
  })
}

function sessionOf(ctx: any): string {
  try { return String(ctx?.sessionManager?.getSessionId?.() ?? ctx?.sessionId ?? "unknown") } catch { return "unknown" }
}
function isSubagent(ctx: any): boolean {
  try {
    const e = ctx?.sessionManager?.getEntries?.()
    return Array.isArray(e) && e.some((x: any) => x?.type === "session_init")
  } catch { return false }
}

export default function (pi: any) {
  if (silenced()) return
  const pinned = new Map<string, string>()
  const sub = new Map<string, boolean>()
  const pending = new Map<string, string>() // Stop uyarısı: sonraki turun bağlamına BİR KEZ eklenir (engelleme yüzeyi yok)
  const stopped = new Set<string>() // agent_end + session_stop aynı turda ikisi de gelirse tek Stop süreci
  const mine = (ctx: any): string | null => {
    // Proje kancası yalnız vault içinde çalışır; başka projeye bağlam enjekte etmez.
    if (!VAULT_KEY || canonical(ctx?.cwd ?? process.cwd()) !== VAULT_KEY) return null
    const s = sessionOf(ctx)
    if (!sub.has(s)) sub.set(s, isSubagent(ctx))
    return sub.get(s) ? null : s
  }
  pi.on("session_start", async (_e: any, ctx: any) => {
    const s = mine(ctx)
    if (s) pinned.set(s, await send("SessionStart", { session_id: s, source: "startup" }))
  })
  pi.on("before_agent_start", async (event: any, ctx: any) => {
    const s = mine(ctx)
    if (!s) return
    const prompt = typeof event?.prompt === "string" ? event.prompt : ""
    stopped.delete(s)
    const prior = pending.get(s) || ""
    pending.delete(s)
    const turn = [prior && `bellek — note from the end of the previous turn: ${prior}`, await send("UserPromptSubmit", { session_id: s, prompt })].filter(Boolean).join("\n\n")
    const card = pinned.get(s) || ""
    if (HOST === "pi" && typeof event?.systemPrompt === "string") {
      // Pi: sistem istemi her tur zincirlenir → kart her turda sistem tarafında durur (D5),
      // oturum mesajlarına birikmez, sıkıştırmadan etkilenmez.
      const extra = [card, turn].filter(Boolean).join("\n\n")
      return extra ? { systemPrompt: event.systemPrompt + "\n\n" + extra } : undefined
    }
    // OMP ve sistem istemi vermeyen sürümler: kart ilk istemde mesaj olarak bir kez girer.
    let text = turn
    if (card) {
      text = card + (text ? "\n\n" + text : "")
      pinned.set(s, "")
    }
    if (!text) return
    return { message: { customType: "bellek-context", content: text, display: false, attribution: "agent" } }
  })
  pi.on("tool_result", async (event: any, ctx: any) => {
    const s = mine(ctx)
    if (!s || !WRITE_TOOLS.has(String(event?.toolName ?? ""))) return
    const input = event?.input ?? event?.args ?? {}
    await send("PostToolUse", { session_id: s, tool_name: event.toolName, tool_input: { file_path: input.path ?? input.file_path ?? "" } })
  })
  pi.on("session_before_compact", async (_e: any, ctx: any) => {
    const s = mine(ctx)
    if (s) {
      await send("PreCompact", { session_id: s })
      pinned.set(s, await send("SessionStart", { session_id: s, source: "compact" }))
    }
  })
  for (const stopEvent of ["session_stop", "agent_end"]) {
    pi.on(stopEvent, async (_e: any, ctx: any) => {
      const s = mine(ctx)
      if (!s || stopped.has(s)) return
      stopped.add(s)
      const note = await send("Stop", { session_id: s })
      if (note) pending.set(s, note)
    })
  }
  pi.on("session_shutdown", async (_e: any, ctx: any) => {
    const s = mine(ctx)
    sub.delete(sessionOf(ctx))
    if (s) { pending.delete(s); stopped.delete(s) }
    if (s) await send("SessionEnd", { session_id: s })
  })
}
