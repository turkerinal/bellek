# Host details: Antigravity CLI and OpenChamber

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

## Antigravity CLI (`agy`)

`bellek setup` writes `.agents/hooks.json` into the vault: `cd ~/bellek && agy` needs no extra step. If you also want
bellek in projects outside the vault, use the personal bridge (agy's personal hook file `~/.gemini/config/hooks.json`; only the `bellek` entry is added,
other hooks are not touched): `~/bellek/bellek install --host agy --global --vault ~/bellek`; to remove: the same command with `--uninstall`.
Hook events (verified live on agy 1.5.14, S-90): `SessionStart` card (persistent `systemMessage`), `PreInvocation`
(once per turn) relevant records + user message quote capture (`lastUserInput`), `PreToolUse` write gate
(`write_file`/`edit_file`/`write_to_file`/`replace_file_content`/… + `run_command` shell gate + MCP), `PostToolUse` edit trace,
`Stop` view refresh + end-of-turn commit + a one-time "no record" reminder (`decision: continue`). agy has no `SessionEnd`:
if no record is written despite the reminder, a deterministic `episode` is written in the `Stop` that follows the reminder.
For limits, see `docs/DECISIONS.md` S-90.

## Using with OpenChamber

OpenChamber is the interface for the OpenCode server: opening the vault folder as a project is enough, `.opencode/plugins/bellek.js`
is loaded automatically. Both OpenCode models and the Claude Agent provider (Claude subscription) go through the same plugin.
Live test on 2026-11-14 (opencode 2.2.7, `claude-agent/haiku`): the session card and turn context reach the model, the cache
is preserved between turns, the guard gate blocks shell and write tools, the "file changed, no record" warning carries over to the next
turn, and a 30-minute idle summary is written. The keep-warm ping does not trigger hooks, does not reset the idle counter, and
reads the session's cache prefix (in 5 of 6 sessions; in one, the ping missed the prefix, cause not found).

When OpenChamber is already installed (`~/.config/openchamber/settings.json` exists), `bellek setup` turns off the three
conflicting OpenChamber tools by default (via OpenChamber's local settings endpoint if running, otherwise directly in
`settings.json` with a `settings.json.bellek-yedek-*` backup; fail-open on error; skip with `--no-openchamber`).
In the vault root, `./bellek openchamber` shows the state of the settings, keep-warm and the global skill list
along with recommendations; `./bellek openchamber --uygula` applies the three tool keys (if not already off) and
denies, via `skill.use deny` in `opencode.json`, skills synced by Claude desktop whose tools are not available on this host
(skill files are not touched; since the definitions are written into every OpenCode turn, they cost context):

| OpenChamber tools | Recommendation | Why |
|---|---|---|
| Agent memory tool (and background summarization) | off | opens a second memory alongside bellek |
| Project knowledge tool | off | notes and to-dos go to OpenChamber's own store; task and note records live in bellek |
| Agent control, scheduling, Web, notification tools | optional | don't conflict with bellek; each enabled tool adds a few hundred tokens per prompt |
