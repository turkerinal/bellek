# bellek

**Markdown-canonical, deterministic, local agent memory.** It reminds Claude Code, OpenCode, Codex, Kiro,
Antigravity CLI (`agy`), Pi, OMP and Hermes sessions of the user, decisions, open tasks and lessons, with sources.
The write path makes no network or model calls; the source of truth is human-readable Markdown files, and the SQLite
index is a derivative that can be deleted and rebuilt. Zero dependencies: Python ≥ 3.10.12 stdlib.

> Türkçe: [README.tr.md](README.tr.md)

## Installation

### Easy install (with an agent, recommended)

Open any agent CLI (Claude Code, OpenCode, Codex, agy…) in any folder and send it this message:

```text
Install bellek by following https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md
```

Nothing needs to be cloned first: the agent reads [INSTALL.md](INSTALL.md), tells you what will be created, downloaded and enabled, installs with a single command (`bin/bellek setup ... --global`), verifies it and asks about optional features (alternative LLM endpoint if needed, GitHub backup, new-version notice). The same file on GitHub: https://github.com/turkerinal/bellek/blob/main/INSTALL.md

### Manual install

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek                  # source; not into the vault
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek" --projects "$HOME/bellek-projects" --global
cd ~/bellek && claude                                                                        # or: opencode — works in any project too
```

Bare `bellek setup` in a terminal (or `--sihirbaz`) opens the setup wizard: it first asks your language (Türkçe,
English, or any other language by name; agents then talk to you in it), then identifies the operating system (Linux,
Windows, macOS; git, Python, installed agent CLIs and notes for that system), and finally installs with the defaults on
**Enter** or lets you customize each item with `c`. Agents and scripts never see the wizard (no terminal, or flags
given); they pass the language with `--dil tr|en|<language name>`, and `--sorusuz` turns the wizard off entirely.

`setup` turns three things ON by default (no flags needed; all fail open): local CPU vector search (~451 MB / 0.44 GB on disk; opt-out `--no-vektor`), keyless nightly LLM review using your existing OpenCode or Claude Code login (capped at 20 CLI calls/night; turn off with `bellek gece kaldir`, opt-out `--no-gece`), and the recommended OpenChamber/OpenCode settings when they are installed (the three conflicting tools off, keep-warm and compaction per [docs/cache.md](docs/cache.md); backups taken; also re-checked after updates and at session start, so a later install is picked up; your own later changes are kept; inspect/undo via `./bellek openchamber`, opt-out `--no-openchamber` or `BELLEK_OPENCHAMBER=0`). The global bridge is also ON by default (opt-out `--no-global`): it bridges only the agent CLIs found on this machine (with `.bak` backups; undo with `bellek install --host <host> --global --uninstall`). Legacy `--vektor` and `--gece` flags remain accepted as no-ops.

If no target is given, `setup` installs the vault at `~/bellek` (if a vault already exists there, it uses it), sets up the project
working folder next to it as `~/bellek-projects/`, and writes both to `~/.config/bellek/config.json`.
If `~/bellek` is non-empty and not a vault, it stops. Another location: `bellek setup <folder> [--projects <folder>]`;
if you don't want a project folder, `--no-projects`. Agents do code/project work that has no given target in the
`bellek projects dir` folder; code is not put inside the vault (indexing, git, backups and secret
scanning cover the vault).

`setup` copies the engine into `<vault>/.bellek/motor/`. The Claude Code hook finds the vault via `$CLAUDE_PROJECT_DIR`,
and the OpenCode plugin from its own location: it keeps working even if the folder is moved/cloned.
The built-in `bellek` and `bellek-doktor` skills are written to the `.claude/`, `.agents/`, `.opencode/`, `.kiro/`
skill folders. You can put your Obsidian notes in the vault (they are searched); files under `pinned/`
go into every session's card.

`bin/bellek` runs without installation; if you like, `pip install .` (or `-e .`) gives you a `bellek` command.
Other hosts: `--host codex` (`.codex/hooks.json`; trust approval via `/hooks` in Codex),
`--host opencode` (`.opencode/plugins/bellek.js`, 1.x and 2.x API), `--host kiro`.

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

## Comparison with avenoxbeyin (measured)

Measured on 13 November 2026 with bellek 0.4.1; line and test counts belong to that version (current: ~1240 tests).

| | avenoxbeyin 3.13.0 | bellek 0.4.1 (at time of measurement) |
|---|---|---|
| Independent holdout recall@5 (hook / manual) | 0.823 / 0.915 | **0.892 / 0.954** |
| avenoxbeyin's own benchmark recall@5 / MRR | 0.938–1.0 / 0.938–0.969 | **1.0 / 0.969** (after title weighting; not blind) |
| Hook latency p50, including process (session start / per message, 7 runs) | 380 / 379 ms | **117 / 104 ms** |
| Code / test lines (Python + JS/TS) | 43,382 / 78,478 | 5,360 / 1,486 (114 tests) |
| Hosts | 8 | 8 (Claude Code, OpenCode, Codex, Pi, OMP, agy live with a real model; Kiro, Hermes contract-tested) |

For the full report, feature mapping and the areas where avenoxbeyin is ahead, see `KIYAS.md` in a separate comparison folder.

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

`bellek setup` writes `.agents/hooks.json` into the vault, so `cd ~/bellek && agy` needs no extra step. For projects outside
the vault: `~/bellek/bellek install --host agy --global --vault ~/bellek` (`--uninstall` removes it). Hook details: [docs/hosts.md](docs/hosts.md).

### Using with OpenChamber

Open the vault folder as a project; the `.opencode/plugins/bellek.js` plugin loads by itself. When OpenChamber or OpenCode is noticed, bellek sets the recommended settings up by itself (conflicting tools off, keep-warm, compaction; with backups) at setup, after updates and at session start; `--no-openchamber` / `BELLEK_OPENCHAMBER=0` skips. `./bellek openchamber` shows the status, backup and recommendations, and `./bellek openchamber --uygula` applies everything (also over your own changes) plus skill-deny rules. Details: [docs/hosts.md](docs/hosts.md).

- **Cache, keep-warm and compaction (including hosted providers):** recommended settings and measurements in [docs/cache.md](docs/cache.md).
- **Read aloud (Turkish, optional):** `./bellek ses kur` installs a local EMA Lightning voice; see [docs/voice.md](docs/voice.md).
- **Extra packages (optional):** `./bellek extra liste` shows packages from a separate catalog repository; `goster`/`kur` show and copy one. A matching trigger phrase in your message adds a one-line hint (never into the session card, never with network access). See [docs/extra.md](docs/extra.md).

## Narrow sudo permission (`bellek yetki`)

Optional: lets the agent run a fixed list of maintenance commands without a password, with your approval each time. See [docs/sudo.md](docs/sudo.md).

## Default layout

```
~/bellek/                      vault — second brain (Claude Code / OpenCode open here)
├── notes/ pinned/ current/ …  memory
└── .bellek/motor/             running engine (protected; the hooks call it)
~/bellek-projects/             default project working folder (outside the vault)
└── bellek/                    the engine's development repository (git) — editable
```

Developing the engine: edit in `~/bellek-projects/bellek/` → `python3 -m unittest discover -s tests -t .`
→ `./bellek update` in the vault root (the source is read from `.bellek/motor/SOURCE`; rolls back if the smoke test fails).

## Development mode

Turns on by itself when the agent first edits a code file in a git repository: a short test-first protocol and an end-of-turn test reminder. Turn it off with `BELLEK_GELISTIRME=0`. See [docs/development-mode.md](docs/development-mode.md).

## Decision gate

Before an important recommendation (changes a setting, costs money, hard to undo) the agent follows the `bellek-karar` skill: goal, measured vs assumed, pre-mortem, rollback; risky ones go to `./bellek karar sina`, a fresh-context read-only refutation. Editing a config file under `~/.config` or `/etc` adds a one-time note. See [docs/decision-gate.md](docs/decision-gate.md).

## Updates and errors

- **New version:** at session start, before doing what you asked, the agent recommends updating and insists; once you agree it runs `./bellek guncelleme uygula` (`git pull --ff-only` in the clone, `./bellek update` in the vault, then `./bellek doctor`) and returns to your request. Nothing installs without your approval. Turn it off with `bellek guncelleme kapat`.
- **Errors:** an internal error is recorded locally; the agent tries to fix it first, and `bellek hata bildir <id>` prints an issue draft without personal information for you to submit.

Details: [docs/updates-and-errors.md](docs/updates-and-errors.md).

## Vector search (`bellek vektor`)

Installed by default by `bellek setup` (opt-out `--no-vektor`, or separately `./bellek vektor kur`): adds a small local CPU embedding model (~232 MB venv + ~219 MB model ≈ 451 MB / 0.44 GB on disk), so questions asked with different words are found too (blind test: hook recall@5 0.58 → 0.75). Fails open to lexical search if unavailable. CPU is always the default and GPU is not proposed at install; optional manual GPU (`./bellek vektor kur --gpu`) and measured trade-offs: [docs/vector-search.md](docs/vector-search.md).

## Nightly LLM review (`bellek gece`)

Enabled by default by `bellek setup` (opt-out `--no-gece`, or anytime via `./bellek gece kur`): auto-detects your existing **OpenCode** or **Claude Code** login (no API key needed; with both logged in it installs the fallback chain `opencode → claude` automatically; `agy` is not used; force with `--cli opencode|claude [--model <model>]`), runs once per night (`03:30`: `systemd --user` timer on Linux, a Task Scheduler task on Windows, a launchd LaunchAgent on macOS; manual instructions if none can be installed) with `0600` settings under `~/.config/bellek/`, hooks silenced (`BELLEK_KANCA=0`), and a default cap of 20 CLI calls/night. Record texts go to that same provider; failures surface on the next session card (`./bellek gece durum`, turn off with `./bellek gece kaldir`). An ordered fallback list keeps it running when an account or model fails: `./bellek gece kur --zincir "opencode:account1/model, opencode:account2/model, claude:sonnet"` probes each link once at install, and each night a failing link (error, timeout, empty or unparseable answer) hands over to the next one; the working link is kept for the rest of the night and `gece durum` shows which link ran and which failed. The same night run also repairs `doctor` warnings it can fix safely: a record whose file source changed gets a new quote copied verbatim from the current file (checked against the file, then confirmed by a second call), or is archived when a newer record fully covers it; a stale `Durum (date):` paragraph in a pinned file is rewritten from recent records (no version or test counts, size cap, confirmed by a second call). Warnings it cannot fix are listed in `gece durum`. Custom OpenAI-compatible endpoints remain supported as an alternative: `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <PATH>|--provider <account>`.

## Daily use

```bash
bellek write --kind preference --text "Address the user as buddy." \
  --source-type user --ref conv:2026-11-12 --quote "call me buddy" --authored-by user \
  --entity user --attribute address --tag address --tag nickname
bellek recall "address" --explain        # why it was returned: terms, r_idf, gate, boost
bellek recall "server port" --as-of 2026-03-01T00:00:00Z    # what was valid at that date
bellek task add "Build holdout v2" --due 2026-11-20
bellek task done <id>
bellek show <id> [@short ...]                        # at most 10 IDs per call; in the given order, duplicates once (S-89)
bellek dispute <id> --reason "wrong measurement"     # the file doesn't change, a decision record is written
bellek card                                           # see the session card
bellek card --breakdown [--short-ids off]             # character breakdown of the card: prefix/ID/text share (S-88/S-107)
bellek receipt --summary "Result" --ref src/x.py --learned "One-sentence lesson"
bellek recap --days 7 && bellek views                 # recent events, current/ views
bellek prefs ekonomik                                 # normal | ekonomik | manuel
bellek prefs --short-ids off                          # short IDs [@xxxx] on card & hook context (on by default; show/dispute/archive/restore/unut/task resolve them)
bellek prefs --dikkat off                             # turn off the session-card pending-attention line (on by default; or `"dikkat": false` in prefs.json)
bellek gece kur|durum|kaldir                          # nightly LLM review (OpenCode/Claude Code login or --base endpoint; ~/.config/bellek/ 0600; systemd / Task Scheduler / launchd)
bellek update --check && bellek update                # refresh the embedded engine (rolls back on failure)
bellek rollback
bellek doctor && bellek status
bellek kullanim --days 14                             # per-record card/prompt/recall appearances, rules never shown (read-only)
bellek ders denetle [--baseline-yaz]                  # audit active lessons for test/rule evidence (optional map: .bellek/ders-esleme.json; baseline: .index/ders-baseline.json)
bellek karar denetle                                  # audit active decisions for missing commands, flags, file paths, S-NN design records or versions (read-only)
bellek backup && bellek canary <archive>
```

Record kinds: `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`,
`lesson` (`--pattern`, `--why-wrong`: anti-memory), `task` (`open|done`, `--due`).

Migration from an existing avenoxbeyin (V3) vault — the source stays read-only, provenance is preserved:

```bash
bellek import-avenox /yol/eski-vault --dry-run
bellek import-avenox /yol/eski-vault
```

## GitHub backup / multiple devices

`./bellek github kur` backs the vault up to a **private** GitHub repository and syncs devices automatically; `./bellek gizlilik` checks for secrets before every push. See [docs/github-backup.md](docs/github-backup.md).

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
- The Kiro and Hermes adapters were tested against the host API contract; no live canary
  was run. Claude Code, OpenCode, Codex, Pi, OMP and agy (Antigravity CLI 1.5.14) were verified live with a real host + real model
  (Codex/Pi/OMP additionally at the request-body level with a local fake model).
- Development mode (S-96) was verified live on Claude Code 2.1.330 and OpenCode 2.3.2; on Codex and agy only with
  contract tests.
- Windows 11: the full test suite passes and the nightly Task Scheduler task was verified end to end. Claude Code
  hooks need Git Bash; vector search works (local `127.0.0.1` transport, needs the Visual C++ runtime, which
  `setup --vcredist` / `vektor kur --vcredist` installs); `yetki` and NTFS permission checks are not available. The nightly task runs
  only while the user is logged on. macOS (launchd) is unit-tested only; it has not been run on a real Mac.
- Most numbers are `PROVISIONAL`; during the first months of real use, a "real case" log should be kept and
  added to the fixtures.

## Acknowledgements

The session card, system-side injection, fail-open hook contract and multi-host hook format
patterns were learned from the MIT-licensed [avenoxbeyin](https://github.com/avenoxai/avenoxbeyin) project;
the code was written from scratch. This project does not aim to replace it, but to answer the same problem with a different
core (immutable records, machine gates, measurement first).

## Türkçe

A Turkish version of this README is available at [README.tr.md](README.tr.md).
