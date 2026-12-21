# bellek

**Markdown-canonical, deterministic, local agent memory.** `bellek` reminds Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`), and Hermes sessions of user preferences, decisions, open tasks, and lessons — with verified
sources. The write path makes no network or model calls; human-readable Markdown files are the source of truth, and the
SQLite index is a disposable derivative. Zero external dependencies: Python ≥ 3.10.12 stdlib.

> Türkçe: [README.tr.md](README.tr.md)

[Quick example](#quick-example) · [Quick start](#quick-start) · [Why bellek](#why-bellek) ·
[Automation & approvals](#automation-safety-and-approvals) · [Usage statistics](#usage-statistics) ·
[Extra packages & Telegram](#extra-packages-and-telegram-bellek-extra) · [Documentation](#documentation)

## Quick example

Open an agent CLI inside your vault (`~/bellek-vault`) and work normally — or use the CLI directly.

```bash
# 1. Record a user preference with its source, and add an open task
bellek write --kind preference --text "Address the user as buddy." \
  --source-type user --ref conv:2026-11-12 --quote "call me buddy" --authored-by user \
  --entity user --attribute address --tag address --tag nickname
bellek task add "Build holdout v2" --due 2026-11-20

# 2. In a later session, the session card and relevant records are injected automatically.
#    You can also inspect them directly:
bellek card
bellek recall "address" --explain        # why it matched: terms, r_idf, gate, boost
```

Every record is stored as an immutable Markdown file under `notes/` and committed locally to git (never pushed on its
own). When information changes, old files are not overwritten; new records supersede or dispute them deterministically.

## Quick start

### Easy install (with an agent, recommended)

Open any agent CLI (Claude Code, OpenCode, Codex, `agy`, …) in any folder and send:

```text
Install bellek by following https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md
```

Nothing needs to be cloned first: the agent reads [INSTALL.md](INSTALL.md), tells you what will be created, downloaded,
and enabled, installs with a single command (`bin/bellek setup ...`), verifies it (`./bellek doctor`), and asks about
optional features (alternative LLM endpoint if needed, GitHub backup, new-version notice). GitHub view:
https://github.com/turkerinal/bellek/blob/main/INSTALL.md

### Manual install

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek                  # source; not into the vault
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                                  # or: opencode / agy
```

### What `setup` configures

- **Wizard & flags:** bare `bellek setup` (or `--sihirbaz`) in a terminal asks your language, detects the OS and
  installed agent CLIs, and installs with defaults on **Enter** (`c` to customize). Non-interactive runs (agents/scripts)
  pass `--dil tr|en|<language name>` and `--sorusuz`.
- **Vault & projects layout:** creates `~/bellek-vault/` (memory + embedded engine in `.bellek/motor/`) and
  `~/bellek-projects/` (code/project work outside the vault, `bellek projects dir`), writing both to
  `~/.config/bellek/config.json`. Existing vaults (including older `~/bellek` installs) are reused in place. Custom
  locations: `bellek setup <folder> [--projects <folder>]` (or `--no-projects`). Obsidian notes placed in the vault are
  searched; files under `pinned/` enter every session card.
- **Vault-scoped hooks only:** hooks and built-in skills (`bellek`, `bellek-doktor`) are written inside the vault
  (`.claude/`, `.agents/`, `.opencode/`, `.codex/`); nothing is added to user-wide CLI settings (since 0.107.0).
  `bin/bellek` runs without installation; optional `pip install .` (or `-e .`) adds `bellek` to `PATH`.
- **Three fail-open defaults (no extra flags needed):**
  1. **Local CPU vector search** (~451 MB / 0.44 GB on disk; opt-out `--no-vektor`; details in
     [docs/vector-search.md](docs/vector-search.md)).
  2. **Keyless nightly LLM review** using your existing OpenCode or Claude Code login (capped at 20 CLI calls/night;
     opt-out `--no-gece`; details below).
  3. **Recommended OpenChamber/OpenCode settings** when either is installed (conflicting built-in memory/knowledge tools
     off, keep-warm, compaction per [docs/cache.md](docs/cache.md); backups taken; re-checked on update/session start;
     your later edits kept; inspect/undo with `./bellek openchamber`, apply all with `./bellek openchamber --uygula`,
     opt-out `--no-openchamber` or `BELLEK_OPENCHAMBER=0`).
- **Supported hosts:** Claude Code, OpenCode (`--host opencode`, 1.x & 2.x), Antigravity CLI (`agy`, `.agents/hooks.json`
  written by `setup`), Codex (`--host codex`, one-time trust via `/hooks`), and Hermes (`--host hermes`). Legacy
  `--vektor` and `--gece` flags remain accepted as no-ops. Host details: [docs/hosts.md](docs/hosts.md).

## Why bellek

Agent memory breaks in two ways: the model forgets what to write (memory stays empty) or writes everything (memory fills
with its own echo). `bellek` ties both to a **machine gate** instead of leaving them to the model:

| Problem | `bellek`'s answer | Test |
|---|---|---|
| Memory is silently lost | Single writer (`flock`), atomic single file, no in-place edits | 8 parallel writes: 0 lost, 0 partial files |
| The model writes its own injection back | Text injected in the last 24 hours is rejected on the automatic path | `injection_echo` band |
| It says "there is a source" but there isn't | Every record carries a source; a file quote is verified **verbatim** at write time | rejection of fixed literal / missing quote |
| The source is deleted, the claim remains | The record is not deleted; it becomes `missing`, and its confidence and rank drop | `stale` band |
| Outdated information comes back | `supersedes` chain; the old file is not touched, validity is computed | `superseded` band |
| Project information leaks | `scope` = project identity; out-of-scope records are never returned | `scope` band |
| The agent edits files by hand | The `PreToolUse` gate **rejects** authored paths in the vault | hook test |
| The agent says "it works" but never ran tests | Development mode: if code changed after the last test, it reminds once at turn end | `test_gelistirme` |
| The agent finishes work and doesn't record it | `Stop` blocks once; if still nothing is written, `SessionEnd` writes a deterministic episode | hook test |
| The model counts itself as "the user" | `authored_by=user` only if the quote is found in a real user message captured by the hook | `user_unverified` |
| Secrets get into memory | API key / token patterns are rejected; `<private>…</private>` is stripped | `secret_detected` |
| Silent failure | Every fail-open is a counter; `bellek status` turns red | static `except` audit |
| "There is a backup" but it doesn't work | `bellek canary`: unpack into an empty directory, verify hashes, rebuild, spot check; produces its own red | `--self-test` |

## Measurement (honest)

| Set | Written by | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (19 bands, frozen + SHA-256) | engine author | 57 | 1.000 | 1.000 |
| `tests/holdout` v1 (9 bands) | a separate agent that never saw the engine | 65 | 0.923 | 0.923 |

Holdout v1 is no longer blind. Its failed queries were examined during development, and the rises from 0.892
(v0.128.0) to 0.908 (v0.129.0) and 0.923 (v0.130.0) came from two synonym groups that match two of its previously
failing queries ("bütçe, budget" and "yazı tipi, font, typeface"). Read 0.923 as a development score that shows
regressions on known cases, not as an estimate for new queries. Blind sets written after a version is frozen are the
measure of generalisation.

A 1.0 on its own set is not proof by itself; every threshold has a **killer test** (breaking the threshold must turn the
corresponding band red) and a blind holdout was run. In pure lexical mode, the synonym (`paraphrase`) band is **0.44** —
a structural limit of lexical search. `--tag` synonyms at write time and default local CPU vector search (`bellek vektor`,
blind test hook recall@5 0.58 → 0.75) address this; CPU is always the default (optional manual GPU:
`./bellek vektor kur --gpu`). Details: [`tests/holdout/README.md`](tests/holdout/README.md) and
[docs/vector-search.md](docs/vector-search.md).

[Holdout6](tests/holdout6/README.md) adds 500 synthetic queries over 1,000 records. With vectors off,
v0.130.0 reached **96.57% Recall@5** and **0.9657 MRR@5** on 350 queries with known answers. All 150
negative queries returned no records. Across 450 prompts, the added context used 45.53% fewer tokens
than in v0.129.0 with cl100k_base encoding. The examples were used during development. The report also
covers the v0.128.0 scale benchmark up to 100,000 records.

Live host canary (Claude Code, tools disabled, single turn): a word written to the vault that could not be in the
training data appeared in the model's answer — confirming injection reaches the system side.

## Automation, safety, and approvals

### Nightly LLM review (`bellek gece`)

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

### Scheduled tasks (`bellek zamanla`)

Runs a headless agent prompt on a schedule (Linux `systemd --user`, Windows Task Scheduler, macOS `launchd`) inside the
vault and saves the result as an episode. Read-only unless `--yaz` is given; adding a `--yaz` job from an agent session
requires your approval. The job list lives on the device (`~/.config/bellek/zamanla.json`), not in the vault.

```bash
./bellek zamanla ekle sabah-ozet --istem "Summarize yesterday's records and open tasks" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

### Three approval levels and autonomous mode (`bellek iste`, `bellek otonom`)

Every agent command falls into one of three levels, consistent across OpenCode, Claude Code, `agy`, and Telegram:

| Level | What it covers |
|---|---|
| No approval | reading, editing inside a project, tests, local commits/branches, writing memory, vault sync, plain `git push` to your own GitHub account's repo, deleting temporary/test/regenerable/git-restorable files, files inside the active project folder, and anything under the projects folder's `tmp/` |
| One tap | reversible but far-reaching: push to someone else's repo, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, private `gh repo create`, vault git operations, `commit --onayla`, proposal decisions, device/auto-sync settings, official-repo packages. **New vaults run these without asking** (autonomous mode; use `setup --otonom kapali` or `./bellek otonom kapat` to be asked) |
| Destructive (PIN level) | root commands (never run by `bellek iste`: only the optional `bellek yetki` catalog runs as root), irreversible deletes (files outside the project, unknown targets, SSH deletes, `DROP TABLE`), package publishing (`npm publish`, `twine upload`), history-rewriting pushes, repo delete/visibility change, exfiltrating secrets or vault content, payments, loosening approval rules (`policy.json`, hooks, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Agents ask via `./bellek iste --neden "<why>" -- <command>`; bellek runs the exact shown command once. Destructive jobs
are always asked (one approval with a warning on screen/chat, or a random 4-digit code on Telegram; the fixed PIN was
removed in 0.105.0). Use `./bellek otonom ac` (or `--pin` where supported) when no one can press Approve. Optional
narrow passwordless maintenance commands with per-run approval: [docs/sudo.md](docs/sudo.md) (`bellek yetki`). Full
threat model and Telegram approval details: [docs/uzak-onay.md](docs/uzak-onay.md).

### Continuing long tasks (OpenCode 2)

Describe a long task normally. The agent can call `bellek_step` to store the goal, verified progress, and next action in
local session state; compaction and a "continue" message bring it back, and "stop" or "cancel" clears it. If the agent
requests a handoff as its last tool call, a successful turn resumes the same chat automatically — up to **3 extra turns**
per user message (consuming model quota). Repeated progress text, interruption, failure, or an intervening tool cancels
continuation; it requires the agent to request it and the host to stay running. Disable with `BELLEK_STEP=0`.

### Fresh-context review, parallel worktrees & development mode

- **Change review:** `./bellek devret --review` passes only the spec, diff, and test results (no chat history or memory
  card) to a read-only agent returning `BLOCKING` / `NON-BLOCKING` / `TESTS MISSING` / `VERDICT: PASS|FAIL`. See
  [docs/review.md](docs/review.md).
- **Parallel edits:** `./bellek devret --mode yaz --worktree --cwd PROJECT --to claude,agy --pay "claude=implementation" --pay "agy=tests" "shared task"`
  runs agents on separate Git branches/worktrees under a clean trusted root in `bellek projects dir` (resume via
  `--mode yaz --devam dv-…`). You control review, merging, and cleanup.
- **Development mode:** turns on automatically on the first code edit in a git repo (short test-first protocol +
  end-of-turn test reminder; disable with `BELLEK_GELISTIRME=0`). See [docs/development-mode.md](docs/development-mode.md).

## Usage statistics

`./bellek istatistik` summarizes actual models, reasoning effort, tokens, host-reported quota pools, and evidence-based
reasons for model changes (`kota`, `kota-olasi`, `hata`, `elle`, `efor`, `bilinmiyor`). Collected locally and
anonymously at turn end from the host's own record — no extra model calls, no conversation text, no account names or
paths.

- **Verified scope:** Claude Code (`transcript_path`), Codex (`transcript_path`), and OpenCode 2 (`opencode.db`,
  including linked sub-agents).
- **Limits:** `agy` and Hermes are not collected (their hooks carry no model data); missing effort fields stay `?`;
  Claude Code sub-agents in separate transcript files are not counted; turns with >8 MiB of new transcript data are
  skipped; no backfill before install. Disable with `BELLEK_ISTATISTIK=0`.

Details: [docs/usage-stats.md](docs/usage-stats.md).

## Extra packages and Telegram (`bellek-extra`)

Optional add-ons live in the separate public [bellek-extra](https://github.com/turkerinal/bellek-extra) repository;
nothing is installed automatically. `./bellek extra liste` lists packages, `goster <name>` inspects one, and
`kur <name>` copies it into your projects folder (the agent follows its `AGENTS.md` only with your consent). The catalog
stays in `.bellek/extra/` (never in the session card), and matching trigger words add at most one offline hint per
session.

### Telegram assistant & remote approval (`telegram-yonlendirici`)

- **Scope:** a Python stdlib Telegram bot pairing **one Telegram chat** to a persistent personal assistant session on
  OpenCode, Claude Code, or `agy` (one installed CLI is enough; making `agy` the assistant requires explicit consent).
  The assistant delegates work to tracked sessions, forwards permission buttons, reports short summaries, and supports
  `/dur`, `/bekleyen`, `/kota`, optional local voice messages (STT/TTS), and optional remote approval for `bellek iste`.
- **Limits:** listens only to the single paired Telegram account. Remote approval is **off by default** (enable in your
  own terminal via `./bellek uzak-onay kur`; requires `telegram-yonlendirici` ≥ 0.8.0 for one-tap, ≥ 0.10.0 for
  PIN-level jobs). For PIN-level jobs, bellek sends a single-use random 4-digit code to the paired chat — this proves
  access to that chat, not a separate memorized secret, so anyone holding the unlocked chat can approve. Approval texts
  over 14,000 characters are not asked remotely.

### Other packages in `bellek-extra`

- **OpenChamber quota extensions:** show LLM provider or `agy` (Gemini and Claude/GPT,
  5-hour and weekly) quota usage percentages on OpenChamber's Usage page.
- **Local Turkish read-aloud (`ses`):** local EMA Lightning TTS server listening only on `127.0.0.1`
  (`./bellek extra goster ses`).
- **Security audit toolkit (`guvenlik`):** scoped code, web, home-network, and local machine checks plus a source-first
  audit workflow.

Details: [docs/extra.md](docs/extra.md).

## GitHub backup, sync, and multiple devices

- **Private backup & secret scan:** `./bellek github kur` backs up the vault to a **private** GitHub repository and
  syncs devices automatically; `./bellek gizlilik` scans before every push (`bellek gizlilik --path <dir>` scans any
  git repository without a vault).
- **Device backup (`cihaz-yedek/`):** device-local state (device identity, `~/.config/bellek`, Telegram token/pairing,
  MCP sign-ins, hand-added skills, unpushed work of vault-linked projects) travels inside the private vault via
  `bellek sync` and is restored by `./bellek setup` on a new device; other projects are only listed, not copied.
- **Several devices, one lead:** name devices with `bellek cihaz tanit --ad <name>`, promote the always-on one in your
  terminal with `bellek cihaz yonetici-ol` (nightly review, upkeep, and engine updates then run only there), and put
  other devices on `cihaz/<id>` branches with `bellek cihaz mod dalli` (`bellek sync --zamanlayici kur [--aralik 5]`
  sets the merge timer on the lead). Leave device tasks with `bellek task add --cihaz <name>`, or delegate commands
  with `bellek is ver <device> --baslik "…" -- <command>` (allowed only as far as `bellek is izin` permits; default
  off).

Details: [docs/github-backup.md](docs/github-backup.md) ([device backup](docs/github-backup.md#device-backup),
[several devices](docs/github-backup.md#several-devices-one-lead)).

## Shared MCP servers and skills

Run `bellek ortak` in the vault to preview missing definitions and `bellek ortak --uygula` to add them across OpenCode,
Claude Code, `agy`, Codex, and configured Hermes profiles. Disabled servers stay disabled (scoped to the vault in Claude
Code), existing settings stay intact, and OAuth endpoints are imported disabled without credentials (sign in separately).
Portable skills are linked without changing local deny rules. Exclude names across hosts with `haric_mcp` and
`haric_skill` in `~/.config/bellek/ortak.json`. Codex TOML requires Python 3.11+ or `tomli`; existing Hermes YAML
needs `PyYAML`. Unreadable configurations are skipped and reported.

## Daily commands and health

`bellek --help` lists daily commands; `bellek --help-all` lists every command; `bellek <command> --help` shows options.

```bash
bellek write --kind preference --text "<preference>" --session <session> --user-quote "<user's exact words>"
bellek recall "server port" --as-of 2026-03-01T00:00:00Z    # what was valid at that date
bellek task done <id>
bellek show <id> [@short ...]                                # up to 10 IDs in order, duplicates once
bellek show @short --detay                                   # full metadata, source digest, quote, history
bellek proposals show <id> --detay                           # include evidence digests
bellek dispute <id> --reason "wrong measurement"             # writes a decision record; original file untouched
bellek card --breakdown [--short-ids off]                    # character share of prefix/ID/text
bellek recap --days 7                                        # recent events
bellek prefs ekonomik                                        # normal | ekonomik | manuel
bellek prefs --short-ids off                                 # toggle [@xxxx] short IDs (on by default)
bellek prefs --dikkat off                                    # toggle pending-attention line on card (on by default)
bellek prefs --reply-language Turkish                        # set reply language on card's first line (`off` clears)
bellek update --check && bellek update                       # refresh embedded engine (rolls back on failure)
bellek rollback
bellek doctor && bellek status
bellek istatistik --gun 7 --donem gun                        # local anonymous model/effort/token/quota summary
bellek ders denetle [--baseline-yaz]                         # audit active lessons for test/rule evidence
bellek karar denetle                                         # audit active decisions for missing refs (read-only)
bellek backup && bellek canary <archive>                     # backup + unpack/verify/rebuild check
```

- **Record kinds:** `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`, `lesson` (`--pattern`,
  `--why-wrong`), `task` (`open|done`, `--due`). `--private` records stay off the card and never go to nightly LLM runs;
  national ID, IBAN, and card numbers are rejected by the scanner.
- **Health panel (`bellek status`):** separates events from the last 7 days from older ones (`--detay` shows history);
  open local errors count regardless of age. Open failures or critical sync issues turn the panel red, sync warnings or
  stale ratio above threshold turn it yellow, otherwise green. For notifications, read only `pano` from
  `bellek status --json` (missing readings are `null` in `bayat_oran` and `oneriler`; top-level `senkron` may contain
  destinations and error text).
- **Updates and errors:** at session start, the agent recommends updating when a newer signed `vX.Y.Z` tag exists and
  runs `./bellek guncelleme uygula` only with your approval (turn off with `bellek guncelleme kapat`). Internal errors
  are logged locally; `bellek hata bildir <id>` prints a personal-data-free issue draft. Details:
  [docs/updates-and-errors.md](docs/updates-and-errors.md).

## Documentation

| Topic | Guide |
|---|---|
| Agent & manual installation | [INSTALL.md](INSTALL.md) |
| Architecture, layout & ranking | [docs/architecture.md](docs/architecture.md) |
| Host details (`agy`, OpenChamber, OpenCode) | [docs/hosts.md](docs/hosts.md) |
| Cache, keep-warm & compaction | [docs/cache.md](docs/cache.md) |
| Local vector search (CPU & optional GPU) | [docs/vector-search.md](docs/vector-search.md) |
| Usage statistics (`bellek istatistik`) | [docs/usage-stats.md](docs/usage-stats.md) |
| Approval levels, autonomous mode & Telegram | [docs/uzak-onay.md](docs/uzak-onay.md) |
| Narrow sudo permission (`bellek yetki`) | [docs/sudo.md](docs/sudo.md) |
| Extra packages (`bellek-extra`) | [docs/extra.md](docs/extra.md) |
| GitHub backup, device backup & multi-device | [docs/github-backup.md](docs/github-backup.md) |
| Fresh-context change review | [docs/review.md](docs/review.md) |
| Development mode | [docs/development-mode.md](docs/development-mode.md) |
| Updates and error reporting | [docs/updates-and-errors.md](docs/updates-and-errors.md) |
| Design decisions & residual risks | [docs/DECISIONS.md](docs/DECISIONS.md) · [docs/RESIDUAL-RISK.md](docs/RESIDUAL-RISK.md) |

## Tests and engine development

```text
~/bellek-vault/                vault — second brain (agent CLIs open here)
├── notes/ pinned/ current/ …  memory
└── .bellek/motor/             running engine (protected; called by hooks)
~/bellek-projects/             default project working folder (outside the vault)
└── bellek/                    engine source repository (git) — editable
```

Develop in `~/bellek-projects/bellek/`, run the suite, then `./bellek update` in the vault (reads `.bellek/motor/SOURCE`
and rolls back if the smoke test fails):

```bash
python3 -m unittest discover -s tests -t .         # full stdlib test suite
python3 scripts/fixture_run.py                     # frozen fixtures, per-band breakdown
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/holdout6.py
python3 scripts/perf_olcek.py --sizes 100 1000 --samples 8
python3 scripts/kurulum_sinama.py                  # clean-HOME install check (no network, PASS/FAIL per step)
```

## Known limitations

- **Any language, any script:** records are written and searched in whatever language the user uses (tested end to end
  in English, German, Russian, Arabic, Hindi, Bengali, Tamil, Thai, Khmer, Burmese, Chinese, Japanese, Korean, and
  Vietnamese). Light suffix stemming exists only for Turkish; scripts without spaces use character pairs. CLI status
  messages themselves are Turkish for now.
- **Lexical vs. vector search:** pure lexical search (`--no-vektor` or offline) is weak on synonyms and cross-language
  queries (holdout `paraphrase` 0.44). Local CPU vector search largely closes this gap, but returns results more often
  on queries that should return nothing (blind v3: 4 of 10 cases).
- **Write gate boundary:** `PreToolUse` blocks file tools on vault paths, but cannot prevent arbitrary `bash` writes
  (`doctor` flags them as orphan/invalid notes); the real boundary is OS permissions.
- **User quote verification:** `authored_by=user` relies on hook-captured messages; without a hook only an interactive
  terminal passes.
- **Host verification:** Claude Code, OpenCode, Codex, and `agy` (1.5.14) were verified live with a real host and model;
  Hermes is verified against the host API contract only. Development mode was verified live on Claude Code 2.1.330 and
  OpenCode 2.3.2, and with contract tests on Codex and `agy`.
- **Operating systems:** Linux and Windows 11 pass the full test suite and end-to-end nightly scheduling (Windows needs
  Git Bash for Claude Code hooks, Visual C++ runtime via `--vcredist` for vector search, has no `yetki`/NTFS permission
  checks, and runs nightly tasks only while logged on). macOS (`launchd`) is unit-tested only.
- **Provisional thresholds:** many numeric thresholds are `PROVISIONAL` and meant to be refined against real-use cases.

## License

bellek is free software under the **GNU Affero General Public License v3.0 or later** ([LICENSE](LICENSE)),
with the additional attribution terms in [NOTICE](NOTICE). In short:

- **Using it as it is** — personally, inside a company, or as a hosted service — is free and needs nothing from you.
- **If you share a modified version**, by distributing it or by offering it to users over a network, you must publish
  its source code under the same license, mark it as modified, and keep the attribution
  `Based on bellek — https://github.com/turkerinal/bellek`.
- **There is no fee.** Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
