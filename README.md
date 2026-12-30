# bellek

**Local memory for AI coding agents, kept in plain Markdown.** `bellek` reminds Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`), and Hermes of your preferences, decisions, open tasks, and lessons, each with its source.
Records are readable files on your computer; the search index can be deleted and rebuilt from them. Saving a record
makes no network or model call. It needs only Python ≥ 3.10.12 and git, with no other dependencies.

> Türkçe: [README.tr.md](README.tr.md)

[Quick example](#quick-example) · [Install](#install) · [Daily commands](#daily-commands) · [Features](#features) ·
[Measurement](#measurement) · [Known limits](#known-limits) · [Documentation](#documentation) · [License](#license)

## Quick example

After [installing](#install), save your first record and find it again from the vault folder:

```bash
cd ~/bellek-vault
./bellek write --kind preference --text "Keep replies short and in plain English."
./bellek recall "short replies"
```

`recall` prints the saved record (your short id may differ):

```text
- [@uk2f] (preference, agent-written, confidence 0.80) Keep replies short and in plain English.
```

You don't need to search by hand during agent work: when you open an agent CLI in the vault folder, relevant records and
open tasks are added to the session automatically.

## Install

**With an agent (recommended).** Open any agent CLI in any folder and send:

```text
Install bellek by following https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md
```

The agent tells you what will be created and downloaded, installs, checks the result, and asks about optional features.

**By hand:**

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek    # source; not into the vault
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                    # or: opencode / agy
```

This creates `~/bellek-vault` (your memory) and `~/bellek-projects` (your work). Hooks are written only inside the vault.
`setup` also turns these on; each can be skipped:

| On by default | What to know | Skip with |
|---|---|---|
| Local vector search | downloads a model; ~451 MB on disk, runs on the CPU | `--no-vektor` |
| Nightly LLM review | sends record texts to your own OpenCode or Claude Code provider; at most 10000 calls per run, up to two runs a day, [adjustable](docs/automation.md); `--private` records are never sent | `--no-gece` |
| Recommended OpenChamber/OpenCode settings | only if one is installed; files are backed up first | `--no-openchamber` |
| Autonomous mode | reversible but far-reaching jobs run without asking; destructive ones always ask | `--otonom kapali` |

Details: [what `setup` configures](docs/setup.md) · [approval levels](docs/uzak-onay.md).

## Daily commands

Run these in the vault folder:

```bash
./bellek write --kind decision --text "We chose PostgreSQL."   # save a record
./bellek recall "database"                                     # search
./bellek show <id>                                             # one record with its source
./bellek task add "Renew the domain name"                      # add a task
./bellek task done <id>                                        # close it
./bellek card                                                  # what the agent sees at session start
./bellek doctor && ./bellek status                             # health check
./bellek update --check && ./bellek update                     # refresh the engine
```

`./bellek --help` lists the daily commands and `./bellek <command> --help` shows options and examples. More:
[commands, record kinds and health](docs/commands.md).

## Features

- **Sources are checked:** every record carries its source, and a file quote is verified word for word when it is saved.
- **History is kept:** records are never edited; a new one replaces or disputes the old one, and each write is a local
  git commit, never pushed on its own ([architecture and safeguards](docs/architecture.md)).
- **Projects stay separate:** a record that belongs to one project is not returned in another.
- **Secrets are refused:** text that looks like an API key or token is rejected at write time.
- **Three approval levels:** agent commands run freely, need one tap, or always ask you
  ([approvals and Telegram](docs/uzak-onay.md)).
- **Nightly review, scheduled tasks and web tasks:** duplicates are reviewed at night, and you can schedule agent
  prompts or run read-only watched web tasks (`bellek web izle`) ([automation](docs/automation.md)).
- **Work across agents:** hand a job to another agent, get a [fresh-context review](docs/review.md), or run
  [parallel worktrees](docs/automation.md#parallel-worktrees-bellek-devret---worktree).
- **Models by difficulty:** light jobs go to a cheap model and hard ones to a strong one, from the tools and quotas on
  your device; changes are suggested, never applied without your yes ([details](docs/models.md)).
- **Development mode:** reminds the agent to run tests after code changes ([details](docs/development-mode.md)).
- **Private GitHub backup and several devices:** optional sync through your own private repository
  ([backup and devices](docs/github-backup.md)).
- **Usage statistics:** a local, anonymous summary of models, tokens, and quotas ([details](docs/usage-stats.md)).
- **Extra packages:** a Telegram assistant, Turkish read-aloud, and more from
  [bellek-extra](https://github.com/turkerinal/bellek-extra), installed only if you ask. The one exception is the
  `bellek-servis` health and backup service, installed automatically on Linux ([extras](docs/extra.md)).

## Measurement

| Set | Queries | Recall@5 | Read it as |
|---|---|---|---|
| Own fixtures | 57 | 1.000 | written by the engine author; not proof by itself |
| Holdout v1 | 65 | 0.923 | no longer blind: its failures were examined during development |
| Holdout6, vectors off | 350 with known answers | 96.57% | synthetic; used during development |

- These are development scores that show regressions on known cases, not estimates for new queries.
- In Holdout6, all 150 queries that should return nothing did so with vectors off.
- Without vectors, synonym queries reach only **0.44**. In a blind test, vector search raised Recall@5 for automatic
  context from 0.58 to 0.75.

Methods, versions, and all results: [measurement](docs/measurement.md).

## Known limits

- **Synonyms:** search without vectors is weak on synonyms and across languages. Vector search helps, but returns
  something more often when nothing should match (4 of 10 cases in a blind test).
- **Not a security boundary:** the write gate stops file tools, but cannot stop every shell command from writing to the
  vault; the real boundary is your operating system's permissions.
- **Platforms:** Linux and Windows 11 pass the full test suite; Windows needs a few extras. macOS is unit-tested only.
- **Agents:** Claude Code, OpenCode, Codex, and `agy` were verified live; Hermes only against its API contract.
- **Language:** records work in any language, but the command line's own messages are in Turkish for now.
- **Thresholds:** many numeric thresholds are provisional.

Full list: [known limitations](docs/limitations.md).

## Documentation

| Topic | Guide |
|---|---|
| Installation, step by step | [INSTALL.md](INSTALL.md) |
| What `setup` configures | [docs/setup.md](docs/setup.md) |
| Commands, record kinds and health | [docs/commands.md](docs/commands.md) |
| Nightly review, scheduled tasks and long jobs | [docs/automation.md](docs/automation.md) |
| Giving work to an agent on another device | [docs/kutu.md](docs/kutu.md) |
| Approval levels, autonomous mode and Telegram | [docs/uzak-onay.md](docs/uzak-onay.md) |
| Narrow sudo permission | [docs/sudo.md](docs/sudo.md) |
| Passwords of your other devices | [docs/device-passwords.md](docs/device-passwords.md) |
| GitHub backup and several devices | [docs/github-backup.md](docs/github-backup.md) |
| Agent details, shared MCP servers and skills | [docs/hosts.md](docs/hosts.md) |
| Vector search | [docs/vector-search.md](docs/vector-search.md) |
| Cache, keep-warm and compaction | [docs/cache.md](docs/cache.md) |
| Fresh-context change review | [docs/review.md](docs/review.md) |
| Development mode | [docs/development-mode.md](docs/development-mode.md) |
| Usage statistics | [docs/usage-stats.md](docs/usage-stats.md) |
| Extra packages | [docs/extra.md](docs/extra.md) |
| Updates and error reporting | [docs/updates-and-errors.md](docs/updates-and-errors.md) |
| Measurement | [docs/measurement.md](docs/measurement.md) |
| Known limitations | [docs/limitations.md](docs/limitations.md) |
| Architecture, safeguards and engine development | [docs/architecture.md](docs/architecture.md) |
| Design decisions and residual risks | [docs/DECISIONS.md](docs/DECISIONS.md) · [docs/RESIDUAL-RISK.md](docs/RESIDUAL-RISK.md) |

## License

bellek is free software under the **GNU Affero General Public License v3.0 or later** ([LICENSE](LICENSE)),
with the additional attribution terms in [NOTICE](NOTICE). In short:

- **Using it as it is** — personally, inside a company, or as a hosted service — is free and needs nothing from you.
- **If you share a modified version**, by distributing it or by offering it to users over a network, you must publish
  its source code under the same license, mark it as modified, and keep the attribution
  `Based on bellek — https://github.com/turkerinal/bellek`.
- **There is no fee.** Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md).
