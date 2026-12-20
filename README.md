# bellek

**Markdown-canonical, deterministic, local agent memory.** It reminds Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`) and Hermes sessions of the user, decisions, open tasks and lessons, with sources.
The write path makes no network or model calls; the source of truth is human-readable Markdown files, and the SQLite
index is a derivative that can be deleted and rebuilt. Zero dependencies: Python ≥ 3.10.12 stdlib.

> Türkçe: [README.tr.md](README.tr.md)

## Installation

### Easy install (with an agent, recommended)

Open any agent CLI (Claude Code, OpenCode, Codex, agy…) in any folder and send it this message:

```text
Install bellek by following https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md
```

Nothing needs to be cloned first: the agent reads [INSTALL.md](INSTALL.md), tells you what will be created, downloaded and enabled, installs with a single command (`bin/bellek setup ...`), verifies it and asks about optional features (alternative LLM endpoint if needed, GitHub backup, new-version notice). The same file on GitHub: https://github.com/turkerinal/bellek/blob/main/INSTALL.md

### Manual install

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek                  # source; not into the vault
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                                        # or: opencode — works in any project too
```

Bare `bellek setup` in a terminal (or `--sihirbaz`) opens the setup wizard: it first asks your language (Türkçe,
English, or any other language by name; agents then talk to you in it), then identifies the operating system (Linux,
Windows, macOS; git, Python, installed agent CLIs and notes for that system), and finally installs with the defaults on
**Enter** or lets you customize each item with `c`. Agents and scripts never see the wizard (no terminal, or flags
given); they pass the language with `--dil tr|en|<language name>`, and `--sorusuz` turns the wizard off entirely.

`setup` turns three things ON by default (no flags needed; all fail open): local CPU vector search (~451 MB / 0.44 GB on disk; opt-out `--no-vektor`), keyless nightly LLM review using your existing OpenCode or Claude Code login (capped at 20 CLI calls/night; turn off with `bellek gece kaldir`, opt-out `--no-gece`), and the recommended OpenChamber/OpenCode settings when they are installed (the three conflicting tools off, keep-warm and compaction per [docs/cache.md](docs/cache.md); backups taken; also re-checked after updates and at session start, so a later install is picked up; your own later changes are kept; inspect/undo via `./bellek openchamber`, opt-out `--no-openchamber` or `BELLEK_OPENCHAMBER=0`). bellek works only when an agent CLI is opened in the vault folder; nothing is added to user-wide CLI settings (since 0.107.0). Legacy `--vektor` and `--gece` flags remain accepted as no-ops.

If no target is given, `setup` installs the vault at `~/bellek-vault` (it reuses the vault you are in, the one in
`~/.config/bellek/config.json`, or an older install's `~/bellek`), sets up the project
working folder next to it as `~/bellek-projects/`, and writes both to `~/.config/bellek/config.json`.
If `~/bellek-vault` is non-empty and not a vault, it stops. Another location: `bellek setup <folder> [--projects <folder>]`;
if you don't want a project folder, `--no-projects`. Agents do code/project work that has no given target in the
`bellek projects dir` folder; code is not put inside the vault (indexing, git, backups and secret
scanning cover the vault).

`setup` copies the engine into `<vault>/.bellek/motor/`. The Claude Code hook finds the vault via `$CLAUDE_PROJECT_DIR`,
and the OpenCode plugin from its own location: it keeps working even if the folder is moved/cloned.
The built-in `bellek` and `bellek-doktor` skills are written to the `.claude/`, `.agents/`, `.opencode/`
skill folders. You can put your Obsidian notes in the vault (they are searched); files under `pinned/`
go into every session's card.

`bin/bellek` runs without installation; if you like, `pip install .` (or `-e .`) gives you a `bellek` command.
Other hosts: `--host codex` (`.codex/hooks.json`; trust approval via `/hooks` in Codex),
`--host opencode` (`.opencode/plugins/bellek.js`, 1.x and 2.x API), `--host hermes`.

Antigravity CLI, OpenChamber and other host details: [Host-specific setup](#host-specific-setup).

## Why

Agent memory breaks in two ways: the model forgets what to write (memory stays empty) or it writes
everything (memory fills up with its own echo). `bellek` ties both to a **machine gate** instead of leaving
them to the model:

| Problem | `bellek`'s answer | Test |
|---|---|---|
| Memory is silently lost | Single writer (`flock`), atomic single file, no in-place edits | 8 parallel writes: 0 lost, 0 partial files |
| The model writes its own injection back | Text injected in the last 24 hours is rejected on the automatic path | `injection_echo` band |
| It says "there is a source" but there isn't | Every record carries a source; a file quote is verified **verbatim** at write time | rejection of fixed literal / missing quote |
| The source is deleted, the claim remains | The record is not deleted; it becomes `missing`, and its confidence and rank drop | `stale` band |
| Outdated information comes back | `supersedes` chain; the old file is not touched, validity is computed | `superseded` band |
| Project information leaks | `scope` = project identity; out-of-scope records are never returned | `scope` band |
| The agent edits files by hand | The `PreToolUse` gate **rejects** authored paths in the vault | hook test |
| The agent says "it works" but never ran the tests | Development mode: if code changed after the last test, it reminds once at turn end | `test_gelistirme` |
| The agent finishes work and doesn't record it | `Stop` blocks once; if still nothing is written, `SessionEnd` writes a deterministic episode | hook test |
| The model counts itself as "the user" | `authored_by=user` only if the quote is found in a real user message captured by the hook | `user_unverified` |
| Secrets get into memory | API key / token patterns are rejected; `<private>…</private>` is stripped | `secret_detected` |
| Silent failure | Every fail-open is a counter; `bellek status` turns red | static `except` audit |
| "There is a backup" but it doesn't work | `bellek canary`: unpack into an empty directory, verify hashes, rebuild, spot check; produces its own red | `--self-test` |

## Measurement (honest)

| Set | Written by | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (16 bands, frozen + SHA-256) | engine author | 49 | 1.000 | 1.000 |
| `tests/holdout` v1 (9 bands) | a separate agent that never saw the engine | 65 | 0.892 | 0.892 |

A 1.0 on its own set is not proof by itself; that is why every threshold has a **killer test**
(breaking the threshold must turn the corresponding band red) and a blind holdout was run. In the holdout, the
synonym (`paraphrase`) band is **0.33**: a structural limit of a lexical engine. The countermeasure is
`--tag` synonyms at write time. Details: [`tests/holdout/README.md`](tests/holdout/README.md).

Live host canary (Claude Code, tools disabled, single turn): a word written to the vault that could not
be in the training data appeared in the model's answer — the injection really reaches the system side.

## Host-specific setup

### Antigravity CLI (`agy`)

`bellek setup` writes `.agents/hooks.json` into the vault, so `cd ~/bellek-vault && agy` needs no extra step. Hook details: [docs/hosts.md](docs/hosts.md).

### Using with OpenChamber

**Continuing long tasks (OpenCode 2).** Describe the task normally. The agent can use `bellek_step`
to save the goal, verified progress and next action in the local session state. Compaction and a
“continue” message in the same chat bring the checkpoint back. “Stop” or “cancel” clears it.
The checkpoint expires with the session data.

If the agent requests a handoff as its last tool call, a successful turn resumes the same chat.
Each user message allows up to three extra turns, which consume model quota. Repeated progress text,
interruption, failure or an intervening tool prevents continuation. Automatic continuation requires
the agent to request it and the host to stay running. Set `BELLEK_STEP=0` in the OpenCode environment
to disable the tool.

Open the vault folder as a project; the `.opencode/plugins/bellek.js` plugin loads by itself. When OpenChamber or OpenCode is noticed, bellek sets the recommended settings up by itself (conflicting tools off, keep-warm, compaction; with backups) at setup, after updates and at session start; `--no-openchamber` / `BELLEK_OPENCHAMBER=0` skips. `./bellek openchamber` shows the status, backup and recommendations, and `./bellek openchamber --uygula` applies everything (also over your own changes) plus skill-deny rules. Details: [docs/hosts.md](docs/hosts.md).

- **Cache, keep-warm and compaction (including hosted providers):** recommended settings and measurements in [docs/cache.md](docs/cache.md).
- **Read aloud (Turkish, optional):** the `ses` package in [bellek-extra](docs/extra.md) installs a local EMA Lightning voice (`./bellek extra goster ses`).

## Extra packages (optional)

Optional add-ons live in a separate public repository, [bellek-extra](https://github.com/turkerinal/bellek-extra); nothing there is installed automatically. Currently it holds:

- **Quota extensions for OpenChamber:** show the quota of an LLM provider account or of the Antigravity CLI (`agy`; Gemini and Claude/GPT pools, 5-hour and weekly) as used percentages on the Usage page.

`./bellek extra liste` lists the packages, `goster <name>` shows one, `kur <name>` copies it into your projects folder; the agent then follows the package's `AGENTS.md` only with your consent. The catalog is kept as a note in the vault (`.bellek/extra/`), never in the session card. When your message matches a package's trigger words, bellek adds a one-line hint once per session (no network; installed packages are not suggested). Details: [docs/extra.md](docs/extra.md).

## Narrow sudo permission (`bellek yetki`)

Optional: lets the agent run a fixed list of maintenance commands without a password, with your approval each time. See [docs/sudo.md](docs/sudo.md).

## Three approval levels, also from Telegram (`bellek iste`)

Most agent work needs no approval, reversible but far-reaching jobs take one tap (and run without asking in autonomous mode, the default for new vaults), and only destructive jobs that cannot be undone are asked: one approval on screen, or a random 4-digit code on Telegram. The levels are the same in OpenCode, Claude Code, agy and on Telegram:

| Level | What it covers |
|---|---|
| No approval | reading, editing inside a project, tests, local commits and branches, writing memory, vault sync, a plain `git push` to a repository of your own GitHub account, deleting temporary, test, regenerable or git-restorable files, files inside the project folder the command runs in, and anything under the projects folder's `tmp/` |
| One tap | reversible but far-reaching: a push to someone else's repository, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, a private `gh repo create`, git operations in the vault, `commit --onayla`, proposal decisions, device and auto-sync settings, a package from the official repository. **New vaults run these without asking**: the command passes the gate directly (autonomous mode; `setup --otonom kapali` or `./bellek otonom kapat` to be asked) |
| Destructive (PIN level) | root commands (never run by the agent: only the `bellek yetki` catalog runs as root), irreversible deletes (single files outside the project, unknown targets, deletes over SSH, `DROP TABLE` and the like), publishing a package (`npm publish`, `twine upload`), a push that rewrites or deletes remote history, deleting a repository or changing its visibility, sending a secret or vault content out, payments, loosening the approval system itself (`policy.json`, agent hooks, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

The agent asks with `./bellek iste --neden "<why>" -- <command>`; you answer on screen or on Telegram, and bellek runs exactly what it showed, once. On screen a destructive job is one approval with a warning; on Telegram it asks for a random 4-digit code that bellek sends to your chat. No PIN is set anywhere (the fixed PIN was removed in 0.105.0). Telegram approval is optional and off by default: `./bellek uzak-onay kur` turns it on, with telegram-yonlendirici 0.8.0 or later (0.10.0 for PIN-level jobs) from [bellek-extra](https://github.com/turkerinal/bellek-extra). See [docs/uzak-onay.md](docs/uzak-onay.md). If nobody can press Approve (a server over SSH, the agent's remote mode, your own agent), `./bellek otonom ac` (or `--pin`) runs those jobs without asking.

## Default layout

```
~/bellek-vault/                vault — second brain (Claude Code / OpenCode open here)
├── notes/ pinned/ current/ …  memory
└── .bellek/motor/             running engine (protected; the hooks call it)
~/bellek-projects/             default project working folder (outside the vault)
└── bellek/                    the engine's development repository (git) — editable
```

Developing the engine: edit in `~/bellek-projects/bellek/` → `python3 -m unittest discover -s tests -t .`
→ `./bellek update` in the vault root (the source is read from `.bellek/motor/SOURCE`; rolls back if the smoke test fails).

## Vault folder name

New installs put the vault in `~/bellek-vault`. A vault that still lives in the older default `~/bellek` keeps working
there and is updated in place; `setup` never opens a second one. The automatic move of 0.80.0-0.103.0 was removed in
0.104.0.

## Development mode

Turns on by itself when the agent first edits a code file in a git repository: a short test-first protocol and an end-of-turn test reminder. Turn it off with `BELLEK_GELISTIRME=0`. See [docs/development-mode.md](docs/development-mode.md).

## Usage statistics

`./bellek istatistik` summarizes which models and reasoning efforts you actually used, tokens, the quota each pool reported and the evidence-based reason for every model change. Collected at turn end from the host's own local record (Claude Code, Codex, OpenCode 2); no extra model calls, no conversation text. See [docs/usage-stats.md](docs/usage-stats.md).

## Change review

To review a change in a fresh context, `./bellek devret --review` hands only the spec, the diff and the test results (no conversation history, no memory card) to a read-only agent, which answers BLOCKING / NON-BLOCKING / TESTS MISSING / `VERDICT: PASS|FAIL`. See [docs/review.md](docs/review.md).

For parallel edits, use `./bellek devret --mode yaz --worktree --cwd PROJECT --to claude,agy --pay "claude=implementation" --pay "agy=tests" "shared task"`. Choose a trusted, clean Git root under `bellek projects dir`. Agents get separate branches and folders and share Git metadata. Resume by job ID (`--mode yaz --devam dv-…`). Review each branch and any uncommitted files before merging. You control integration and cleanup.

## Scheduled tasks

`bellek zamanla` runs an agent prompt on a schedule without any GUI: systemd user timers on Linux, Task Scheduler on Windows, launchd on macOS. The run happens headless in the vault (read-only unless `--yaz`) and its result is saved as an episode.

```bash
./bellek zamanla ekle sabah-ozet --istem "Summarize yesterday's records and open tasks" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

The job list lives on the device (`~/.config/bellek/zamanla.json`), not in the vault. Adding a `--yaz` job from an agent session needs your approval.

## Updates and errors

- **New version:** at session start, before doing what you asked, the agent recommends updating and insists; once you agree it runs `./bellek guncelleme uygula` (in the clone: fetch tags and fast-forward to the highest `vX.Y.Z` tag, verifying a signed tag and showing a diff summary, `./bellek update` in the vault, then `./bellek doctor`) and returns to your request. Nothing installs without your approval. Turn it off with `bellek guncelleme kapat`.
- **Errors:** an internal error is recorded locally; the agent tries to fix it first, and `bellek hata bildir <id>` prints an issue draft without personal information for you to submit.

Details: [docs/updates-and-errors.md](docs/updates-and-errors.md).

## Vector search (`bellek vektor`)

Installed by default by `bellek setup` (opt-out `--no-vektor`, or separately `./bellek vektor kur`): adds a small local CPU embedding model (~232 MB venv + ~219 MB model ≈ 451 MB / 0.44 GB on disk), so questions asked with different words are found too (blind test: hook recall@5 0.58 → 0.75). Fails open to lexical search if unavailable. CPU is always the default and GPU is not proposed at install; optional manual GPU (`./bellek vektor kur --gpu`) and measured trade-offs: [docs/vector-search.md](docs/vector-search.md).

## Nightly LLM review (`bellek gece`)

Enabled by default by `bellek setup` (opt-out `--no-gece`, or anytime via `./bellek gece kur`): auto-detects your existing **OpenCode** or **Claude Code** login (no API key needed; with both logged in it installs the fallback chain `opencode → claude` automatically; `agy` is not used; force with `--cli opencode|claude [--model <model>]`), runs once per night (`03:30`: `systemd --user` timer on Linux, a Task Scheduler task on Windows, a launchd LaunchAgent on macOS; manual instructions if none can be installed) with `0600` settings under `~/.config/bellek/`, hooks silenced (`BELLEK_KANCA=0`), and a default cap of 20 CLI calls/night. Record texts go to that same provider; failures surface on the next session card (`./bellek gece durum`, turn off with `./bellek gece kaldir`). An ordered fallback list keeps it running when an account or model fails: `./bellek gece kur --zincir "opencode:account1/model, opencode:account2/model, claude:sonnet"` probes each link once at install, and each night a failing link (error, timeout, empty or unparseable answer) hands over to the next one; the working link is kept for the rest of the night and `gece durum` shows which link ran and which failed. The same night run also repairs `doctor` warnings it can fix safely: a record whose file source changed gets a new quote copied verbatim from the current file (checked against the file, then confirmed by a second call), or is archived when a newer record fully covers it; a stale `Durum (date):` paragraph in a pinned file is rewritten from recent records (no version or test counts, size cap, confirmed by a second call). On Linux a second maintenance run (`bellek-bakim.timer`, 12 h later) repeats only the card and doctor repairs; `./bellek gece bakim --kapat` removes it. Warnings it cannot fix are listed in `gece durum` with the time they were measured (`--tazele` measures now). Custom OpenAI-compatible endpoints remain supported as an alternative: `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <PATH>|--provider <account>`.

## Daily use

`bellek --help` lists commands by group (daily ones with a short description); `bellek --help-all` describes
every command and `bellek <command> --help` shows its options. Earlier invocations are unchanged.

```bash
bellek write --kind preference --text "Address the user as buddy." \
  --source-type user --ref conv:2026-11-12 --quote "call me buddy" --authored-by user \
  --entity user --attribute address --tag address --tag nickname
bellek recall "address" --explain        # why it was returned: terms, r_idf, gate, boost
bellek recall "server port" --as-of 2026-03-01T00:00:00Z    # what was valid at that date
bellek task add "Build holdout v2" --due 2026-11-20
bellek task done <id>
bellek show <id> [@short ...]                        # at most 10 IDs per call; in the given order, duplicates once (S-89)
bellek show @short --detay                           # full metadata, source digest, quote and history; --json unchanged
bellek proposals show <id> --detay                   # include evidence digests
bellek write --kind preference --text "<preference>" --session <session> --user-quote "<user's exact words>"
bellek dispute <id> --reason "wrong measurement"     # the file doesn't change, a decision record is written
bellek card                                           # see the session card
bellek card --breakdown [--short-ids off]             # character breakdown of the card: prefix/ID/text share (S-88/S-107)
bellek recap --days 7                                 # recent events
bellek prefs ekonomik                                 # normal | ekonomik | manuel
bellek prefs --short-ids off                          # short IDs [@xxxx] on card & hook context (on by default; show/dispute/archive/restore/unut/task resolve them)
bellek prefs --dikkat off                             # turn off the session-card pending-attention line (on by default; or `"dikkat": false` in prefs.json)
bellek prefs --reply-language Turkish                 # reply language as the card's first line, kept even when the message is in another language (`off` clears; without it a preference/lesson tagged `reply-language` is used)
bellek gece kur|durum|kaldir|bakim                    # nightly LLM review (OpenCode/Claude Code login or --base endpoint; ~/.config/bellek/ 0600; systemd / Task Scheduler / launchd)
bellek gece ozet-model claude:claude-haiku-5-5        # separate, faster model for merged card rules only (opencode, claude, or agy at your own risk; `-` resets)
bellek update --check && bellek update                # refresh the embedded engine (rolls back on failure)
bellek rollback
bellek doctor && bellek status
bellek istatistik --gun 7 --donem gun               # models, real effort, tokens, quota and why the model changed (local, anonymous)
bellek ders denetle [--baseline-yaz]                  # audit active lessons for test/rule evidence (optional map: .bellek/ders-esleme.json; baseline: .index/ders-baseline.json)
bellek karar denetle                                  # audit active decisions for missing commands, flags, file paths, S-NN design records or versions (read-only)
bellek backup && bellek canary <archive>
```

`bellek status` separates open and resolved events from the last seven days from older events. Open local errors count regardless of age.
Open failures or critical sync issues turn the panel red. Sync warnings or a stale ratio above the doctor threshold turn it yellow. Otherwise it stays green.
Use `--detay` for historical statistics. `stale_oran` and `proposals_open` show the last valid readings in log order.
For notifications, use only the `pano` object from `bellek status --json`. Missing readings appear as null in `bayat_oran` and `oneriler`.
The top-level `senkron` field can contain destinations and error messages.

Record kinds: `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`,
`lesson` (`--pattern`, `--why-wrong`: anti-memory), `task` (`open|done`, `--due`).

`--private` records stay off the card and are never sent to the nightly LLM runs; national ID, IBAN and card numbers are rejected by the scanner.

## GitHub backup / multiple devices

`./bellek github kur` backs the vault up to a **private** GitHub repository and syncs devices automatically; `./bellek gizlilik` checks for secrets before every push (`bellek gizlilik --path <dir>` scans any git repository without a vault). See [docs/github-backup.md](docs/github-backup.md).

What lives only on a device (device identity, `~/.config/bellek`, Telegram token and pairing, MCP sign-ins and
entries, hand-added skills, unpushed work of projects tied to the vault) can travel inside the vault, as plain
files in `cihaz-yedek/` (S-134: one private remote, no password, no separate backup, no extra command): `bellek
sync` collects them, and on a new device `./bellek setup` after cloning the vault puts them back. Other projects
are only listed, not copied. See
[docs/github-backup.md](docs/github-backup.md#device-backup).

Several devices can share one vault with a single lead device (S-128): `bellek cihaz tanit --ad <name>` names
each device, `bellek cihaz yonetici-ol` (your approval in your own terminal) makes the always-on one the lead, and
from then on the nightly LLM review, upkeep and engine updates run only there. `bellek cihaz mod dalli` moves
the other devices to their own `cihaz/<id>` branches, which the lead merges. Until you choose a lead, nothing
changes. On the lead, `bellek sync --zamanlayici kur [--aralik 5]` installs the merge timer (every 10 minutes by
default); see [docs/github-backup.md](docs/github-backup.md#several-devices-one-lead). `bellek task add --cihaz
<name>` leaves a task for one device.
`bellek is ver <device> --baslik "…" -- <command>` hands another device a job through the vault and the result
comes back the same way (S-135); a device runs command jobs only as far as you allow with `bellek is izin`
(default: off).

## Architecture

Notes are immutable Markdown files; the SQLite index is disposable and rebuilt from them. Layout, modules and ranking: [docs/architecture.md](docs/architecture.md). Decisions: [docs/DECISIONS.md](docs/DECISIONS.md).

## Tests

```bash
python3 -m unittest discover -s tests -t .        # ~1240 tests, ~2 min
python3 scripts/fixture_run.py                     # frozen fixtures, per-band breakdown
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/kurulum_sinama.py                  # fresh-machine clean-HOME install check (no network, PASS/FAIL per step)
```

## Known limitations

- **Any language, any script.** Records are written and searched in whatever language the user uses; nothing is
  limited to Turkish. Checked end to end in English, German, Russian, Arabic, Hindi, Bengali, Tamil, Thai, Khmer,
  Burmese, Chinese, Japanese, Korean and Vietnamese (`tests/test_cok_dilli.py`, `tests/test_coverage.py`). Light suffix
  stemming exists only for Turkish: in other languages an inflected form (plural, case ending) may not match the stored
  form. Scripts without spaces (Chinese, Japanese, Korean, Thai, Lao, Khmer, Burmese) are split into character pairs, so
  any word of the text is found. The CLI's own messages are Turkish for now.
- Pure lexical search (when offline or installed with `--no-vektor`) is weak on synonym and cross-language queries
  (holdout `paraphrase` 0.33). Local CPU vector search (ON by default in `setup`, or `./bellek vektor kur`) largely
  closes this gap; in `bellek recall`, for queries that should return nothing, it returns results more often (blind v3:
  4 of 10 cases).
- The `PreToolUse` gate stops file tools; if the agent writes to a vault file via `bash`, it can't
  prevent that (`doctor` sees it as an orphan/invalid note). The real boundary is operating system permissions.
- `authored_by=user` verification relies on the messages captured by the hook; without a hook only an
  interactive terminal passes.
- The Hermes adapter was tested against the host API contract; no live canary
  was run. Claude Code, OpenCode, Codex and agy (Antigravity CLI 1.5.14) were verified live with a real host + real model
  (Codex additionally at the request-body level with a local fake model).
- Development mode (S-96) was verified live on Claude Code 2.1.330 and OpenCode 2.3.2; on Codex and agy only with
  contract tests.
- Windows 11: the full test suite passes and the nightly Task Scheduler task was verified end to end. Claude Code
  hooks need Git Bash; vector search works (local `127.0.0.1` transport, needs the Visual C++ runtime, which
  `setup --vcredist` / `vektor kur --vcredist` installs); `yetki` and NTFS permission checks are not available. The nightly task runs
  only while the user is logged on. macOS (launchd) is unit-tested only; it has not been run on a real Mac.
- Most numbers are `PROVISIONAL`; during the first months of real use, a "real case" log should be kept and
  added to the fixtures.

## License

bellek is free software under the **GNU Affero General Public License v3.0 or later** ([LICENSE](LICENSE)),
with the additional attribution terms in [NOTICE](NOTICE). In short:

- **Using it as it is** — personally, inside a company, or as a hosted service — is free and needs nothing from you.
- **If you share a modified version**, by distributing it or by offering it to users over a network, you must
  publish its source code under the same license, mark it as modified, and keep the attribution
  `Based on bellek — https://github.com/turkerinal/bellek`.
- **There is no fee.** Contributions back to this repository are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).

## Türkçe

A Turkish version of this README is available at [README.tr.md](README.tr.md).

## Shared MCP servers and skills

Run "bellek ortak" in the vault to preview missing definitions and "bellek ortak --uygula" to
add them across OpenCode, Claude Code, agy, Codex and configured Hermes profiles. Disabled
servers are imported disabled, scoped to the vault in Claude Code. Existing settings stay
intact. OAuth endpoints are imported disabled without credentials. Sign in separately.
Portable skills are linked without changing local permissions. A local deny stays local.
Exclude names across hosts with haric_mcp and haric_skill in ~/.config/bellek/ortak.json.
Codex TOML requires Python 3.11+ or tomli. Existing Hermes YAML needs PyYAML. Unreadable
configurations are skipped and reported.
