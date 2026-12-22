# Automation: nightly review, scheduled tasks and long jobs

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

## Nightly LLM review (`bellek gece`)

Enabled by default by `bellek setup` (opt-out `--no-gece`, or manage with `./bellek gece kur|durum|kaldir|bakim`):

- **Keyless by default:** auto-detects your existing **OpenCode** or **Claude Code** login (`opencode → claude` fallback
  chain when both are logged in; `agy` is not used; force with `--cli opencode|claude [--model <model>]`). Custom
  OpenAI-compatible endpoints remain supported:
  `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <PATH>|--provider <account>`.
- **Fallback chain & summary model:** `--zincir "opencode:account1/model, opencode:account2/model, claude:sonnet"` probes
  each link at install and hands over on error/timeout/invalid answer. `./bellek gece ozet-model claude:claude-haiku-5-5`
  sets a separate faster model for merged card rules (`-` resets).
- **Schedule, scope & limits:** runs at `03:30` (Linux `systemd --user` + 12 h `bellek-bakim.timer`, Windows Task
  Scheduler while logged on, macOS launchd — unit-tested only; manual instructions if unavailable) with `0600` config in
  `~/.config/bellek/`, hooks silenced (`BELLEK_KANCA=0`), and a default cap of 20 CLI calls/night. Safely repairs
  stale file-source quotes (verbatim check + second-call confirmation) and stale `Durum (date):` pinned paragraphs.
  `--private` records are never sent; actions are reversible (`restore`), and failures surface on the next session card
  and in `gece durum` (`--tazele` measures now; `./bellek gece bakim --kapat` removes the 12 h maintenance timer).

## Scheduled tasks (`bellek zamanla`)

Runs a headless agent prompt on a schedule (Linux `systemd --user`, Windows Task Scheduler, macOS `launchd`) inside the
vault and saves the result as an episode. Read-only unless `--yaz` is given; adding a `--yaz` job from an agent session
requires your approval. The job list lives on the device (`~/.config/bellek/zamanla.json`), not in the vault.

```bash
./bellek zamanla ekle sabah-ozet --istem "Summarize yesterday's records and open tasks" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

## Continuing long tasks (OpenCode 2)

Describe a long task normally. The agent can call `bellek_step` to store the goal, verified progress, and next action in
local session state; compaction and a "continue" message bring it back, and "stop" or "cancel" clears it. If the agent
requests a handoff as its last tool call, a successful turn resumes the same chat automatically — up to **3 extra turns**
per user message (consuming model quota). Repeated progress text, interruption, failure, or an intervening tool cancels
continuation; it requires the agent to request it and the host to stay running. Disable with `BELLEK_STEP=0`.

## Parallel worktrees (`bellek devret --worktree`)

`./bellek devret --mode yaz --worktree --cwd PROJECT --to claude,agy --pay "claude=implementation" --pay "agy=tests" "shared task"`
runs agents on separate Git branches/worktrees under a clean trusted root in `bellek projects dir` (resume via
`--mode yaz --devam dv-…`). You control review, merging, and cleanup.

Related: [fresh-context change review](review.md) and [development mode](development-mode.md).
