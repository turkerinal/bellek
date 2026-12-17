# bellek — installation guide for AI agents

> **For AI agents (Claude Code, OpenCode, Codex, Kiro, Antigravity `agy`, Pi, OMP, Hermes, …):** a user gave you a link
> to this file and asked you to install bellek. This file is the complete procedure. You do **not** need to clone the
> repository first or read anything else: follow the steps below in order. Every step is idempotent and needs no
> interactive input. Talk to the user in **their** language (this file is in English only so every agent can read it).
>
> This file, raw: `https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md`
> (also on GitHub: `https://github.com/turkerinal/bellek/blob/main/INSTALL.md`).

**For humans:** open any agent CLI and say:

> *Install bellek by following https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md*

## Summary (the whole job)

1. Tell the user briefly what will be created, downloaded and enabled by default, and that they can opt out of vector
   search (`--no-vektor`), nightly LLM review (`--no-gece`), OpenChamber/OpenCode settings (`--no-openchamber`), or the
   global bridge (`--no-global`) (step 0).
2. Check `python3` ≥ 3.10.12 and `git` (step 1). Missing → stop and tell the user.
3. Run the single command block of step 2 (clone or update, then `bin/bellek setup ... --global`; add `--no-vektor`,
   `--no-gece`, `--no-openchamber` or `--no-global` **only** if the user said no in step 0).
4. Run the checks of step 3; `doctor` must print `TAMAM`.
5. Tell the user how to use it (step 4) and ask the optional questions in step 5 (alternative nightly LLM endpoint if
   needed, GitHub backup, new-version notice).

Needs no API key, no account and no root.

## 0. Tell the user first (short, before installing)

Tell the user plainly what will happen by default before running anything:

- bellek is a **local** memory engine: records live on the user's computer as plain Markdown files.
- **Folders:** creates the **vault** (`~/bellek-vault`, the memory) and the **projects folder** (`~/bellek-projects`), clones
  the source into `~/bellek-projects/bellek`, and writes the two folder paths to `~/.config/bellek/config.json`.
- **Local vector search — CPU (default ON; opt-out `--no-vektor`):** installs CPU-only vector search in a private venv
  (`fastembed` + `onnxruntime`, ~232 MB on disk) and downloads the local `embeddinggemma-300m` q4 ONNX model (~219 MB on
  disk; **~451 MB / 0.44 GB total**; ~66 MB Python wheels + ~183 MB model transfer). If offline or the download fails,
  setup still succeeds and recall stays on lexical search. **Do not propose GPU at install:** measured gain on a laptop
  GPU is small (query latency 16→13 ms, CPU time per query 72→11 ms, full re-embed 19→4.7 s, retrieval quality the same
  ±1 case) relative to the resource cost (RAM 0.6→1.06 GB, +350 MB VRAM, disk 0.44→2.8 GB), so CPU is always the default;
  GPU remains an optional manual choice later (`./bellek vektor kur --gpu`).
- **Nightly LLM review (default ON; opt-out `--no-gece`):** uses the user's own existing **OpenCode** or **Claude Code**
  login (no API key needed; `agy` is not used) to review duplicate records and card overflow once per night (`03:30`,
  `systemd --user` timer on Linux, Task Scheduler on Windows, launchd on macOS; otherwise manual instructions), protected by a per-night call cap (default 20 CLI
  calls/night). Record texts are sent to that same model provider during the nightly run; actions are reversible
  (`restore`) and can be turned off anytime with `./bellek gece kaldir`. If neither OpenCode nor Claude Code is logged
  in, setup succeeds and prints one line on how to enable later.
- **OpenChamber/OpenCode recommended settings (default ON when either is installed; opt-out `--no-openchamber` or
  `BELLEK_OPENCHAMBER=0`):** if OpenChamber's (`~/.config/openchamber/settings.json`) or OpenCode's
  (`~/.config/opencode/opencode.json`) settings file exists, writes the recommended settings: the three OpenChamber tools
  that conflict with bellek off (`agentMemoryToolEnabled`, `agentMemoryDreamingEnabled`, `agentKnowledgeToolEnabled`),
  keep-warm "Selected sessions" for 1 hour, and compaction per `docs/cache.md` (via OpenChamber's local API if running,
  otherwise in the files with a `*.bellek-yedek-*` backup first). It is re-checked after updates and at session start,
  so a later install is picked up; a value the user changes afterwards is kept. When OpenChamber runs behind a UI
  password, the app-held settings wait until it is closed. When neither is installed, does nothing and prints nothing;
  on failure it is fail-open (exit 0); inspect or undo via `./bellek openchamber`.
- **Global bridge (default ON; opt-out: `--no-global` or `BELLEK_GLOBAL=0`):** connects bellek across all project folders
  **only** for the agent CLIs already present on this machine (`claude`, `codex`, `opencode`, `agy`), taking `.bak`
  backups of any existing setting file first and never touching CLIs that are not installed.
- **Network access during install:** downloads source code from **GitHub** (`git clone`), CPU vector packages from
  **PyPI**, and the embedding model from **Hugging Face**; **no user data is sent**. (If nightly auto-detection checks
  Claude Code login, it sends a single `"ping"` prompt with no user data; nightly reviews thereafter send record texts
  to the user's own OpenCode or Claude Code provider.)
- **Opt-out & custom paths:** tell the user they can say **no** to vector search, nightly LLM review, OpenChamber tool
  adjustment, or the global bridge (or ask for different folder paths, e.g. if `~/bellek-vault` already exists). Do not ask
  anything else yet; proceed once they agree.

## 1. Prerequisites

```bash
python3 --version   # must be >= 3.10.12
git --version
```

If either is missing, tell the user and STOP. Never install system packages without the user's approval. Tested on
Linux and Windows 11 (full test suite, nightly task end to end); macOS is written and unit-tested but has not been run on
a real Mac. On Windows use `py -3` instead of `python3` and run the commands from Git Bash (Claude Code hooks need it).
Vector search works on Windows too (local `127.0.0.1` transport) but needs the Microsoft Visual C++ 2015-2022 runtime,
which a fresh Windows 11 lacks: on Windows add `--vcredist` to the `setup` line below **if the user agreed to vector
search** — it installs only that official Microsoft package (winget, or Microsoft's download checked for a valid
Microsoft signature) and Windows shows the user one administrator prompt. Tell the user before running it. Inside WSL,
follow the Linux steps unchanged.

## 2. Get the source and install — one command block

Pick the repository URL:

- The user gave a link like `https://github.com/<OWNER>/<REPO>/blob/<BRANCH>/INSTALL.md` (or a
  `raw.githubusercontent.com/<OWNER>/<REPO>/<BRANCH>/INSTALL.md` link): use `https://github.com/<OWNER>/<REPO>.git`.
  This way forks install themselves.
- Anything else, or unsure: `https://github.com/turkerinal/bellek.git`.

Then run this block as is (only `BELLEK_REPO` and `BELLEK_DIL` change; add `--no-vektor`, `--no-gece` or
`--no-openchamber` or `--no-global` **only** if the user said no to it in step 0). Set `BELLEK_DIL` to the
language the user talks to you in: `tr`, `en`, or the language's own name (e.g. `Deutsch`). It is written to
`pinned/Core.md` and `~/.config/bellek/config.json`, so every agent talks to the user in that language. It clones on
the first run and fast-forwards an existing clone:

```bash
BELLEK_REPO="https://github.com/turkerinal/bellek.git"
BELLEK_DIL="en"
BELLEK_SRC="$HOME/bellek-projects/bellek"
BELLEK_KASA="$HOME/bellek-vault"
# Older installs keep their vault at ~/bellek: reuse it, never create a second vault next to it.
if [ -f "$HOME/bellek/.bellek-vault" ] && [ ! -f "$HOME/bellek/.bellek-tasindi.json" ]; then BELLEK_KASA="$HOME/bellek"; fi
if [ -d "$BELLEK_SRC/.git" ]; then git -C "$BELLEK_SRC" pull --ff-only; else git clone "$BELLEK_REPO" "$BELLEK_SRC"; fi
cd "$HOME" && "$BELLEK_SRC/bin/bellek" setup "$BELLEK_KASA" --projects "$HOME/bellek-projects" --global --dil "$BELLEK_DIL"
```

What to know about it:

- **Always pass the target (`~/bellek-vault`, or `~/bellek` when an older install already has its vault there)
  explicitly**, as above. Without a target, `setup` reuses the vault the current
  directory belongs to (or the one `~/.config/bellek/config.json` points to) and updates *its* engine and paths: you
  could modify an existing vault while thinking it is a fresh install. That is also why the block runs from `$HOME`.
- `setup` asks nothing here: it runs without a terminal and with flags, so its interactive first-run wizard (language →
  operating system → install with defaults on one key) only opens when a human runs bare `bellek setup` in a terminal.
  If an agent ever sees the wizard prompt, pass `--sorusuz`. The vault becomes `~/bellek-vault`, the projects folder `~/bellek-projects`; both paths go to
  `~/.config/bellek/config.json`. The vault becomes a git repository (every write is a local commit; **never a push**).
- **CPU vector search is ON by default** (opt-out `--no-vektor`; `--vektor` stays accepted as a no-op). GPU is **not**
  proposed at install because its measured speedup is small for its resource cost (query 16→13 ms, CPU time 72→11 ms,
  full re-embed 19→4.7 s, same retrieval quality ±1 case vs RAM 0.6→1.06 GB, +350 MB VRAM, disk 0.44→2.8 GB); users who
  still want GPU can run `./bellek vektor kur --gpu` manually later. If CPU vector install fails (offline, missing
  venv/pip, disk), `setup` still exits 0, cleans up any half-installed venv, prints the reason and the retry command
  (`./bellek vektor kur`), and recall works lexically.
- `--global` bridges only the CLIs found on this machine and prints which hosts were bridged plus the exact undo
  command (`bellek install --host <host> --global --uninstall`).
- **Nightly LLM review is ON by default** (opt-out `--no-gece`; `--gece` stays accepted as a no-op): auto-detects an
  authenticated OpenCode or Claude Code login (order: OpenCode first, then Claude Code; never `agy`) and runs `gece kur`
  with `0600` settings under `~/.config/bellek/` (never in the vault) and a daily `03:30` `systemd --user` timer when
  available. If no login is found, setup still succeeds and prints one line on how to enable later; turn off anytime
  with `./bellek gece kaldir`.
- **OpenChamber conflicting tool settings are adjusted by default when installed** (opt-out `--no-openchamber`): when
  `~/.config/openchamber/settings.json` exists, turns off `agentMemoryToolEnabled`, `agentMemoryDreamingEnabled` and
  `agentKnowledgeToolEnabled` (via local API if running, otherwise directly in `settings.json` with a backup), prints one
  line with changed keys, path/backup and `./bellek openchamber` inspect/undo hint, and fails open on error. When
  OpenChamber is not installed, does nothing and prints nothing.
- `~/bellek-vault` exists and is not a vault: `setup` stops. Do not overwrite anything; ask the user for another folder.
- `~/bellek-vault` (or an older install's `~/bellek`) IS already a vault (the user's existing memory): `setup` does not
  reinstall it; it updates the engine and leaves the data alone. Tell the user "already installed, updated" and what
  changed. An older `~/bellek` vault is moved to `~/bellek-vault` by `setup` itself, and its old folder is deleted once
  the move is verified; neither asks a question, so do not ask the user to confirm it. If the output says the move or
  the deletion was put off, show the user that line (see README → "Vault folder name").
- `git pull --ff-only` fails (the clone has local changes): do not reset or delete anything; show the user the error.
- Other locations: `"$BELLEK_SRC/bin/bellek" setup <vault-folder> --projects <projects-folder> --global`.

## 3. Verify

```bash
cd "$BELLEK_KASA"        # ~/bellek-vault (an older install: ~/bellek)
./bellek --version
./bellek doctor          # must start with "TAMAM" (= OK)
./bellek recall "deneme" # must not error (no results on an empty memory is normal)
```

If `doctor` is not `TAMAM`, show its output to the user and investigate. Never report a broken install as done.

## 4. Tell the user how to use it

- Memory works automatically in the vault (`~/bellek-vault`) and — for every agent CLI bridged by `--global` — in any project
  folder too (Codex also needs a one-time trust approval via `/hooks`).
- If `--global` was skipped or another agent CLI is installed later, bridge it anytime with
  `~/bellek-vault/bellek install --host <host> --global --vault ~/bellek-vault` (and undo with `--uninstall`). For `agy`,
  `--host agy --global` adds only a `bellek` entry to `~/.gemini/config/hooks.json`.
- Short IDs (`[@xxxx]`) are **ON by default** on the session card and hook recall context (`./bellek show @xxxx`
  resolves them; turn off with `./bellek prefs --short-ids off`).
- OpenChamber: opening the vault folder as a project is enough; if OpenChamber was installed, `setup` already turned off
  its three conflicting tool settings (with a backup; inspect or undo with `./bellek openchamber`). Details in README →
  "Using with OpenChamber".
- Hermes: the plugin is ready under `~/bellek-vault/.hermes/plugins/bellek`; to enable it, ask the user and link it into
  `~/.hermes/plugins/` (it touches a global setting, so never do it on your own).
- Code/project work happens under `~/bellek-projects/`, not inside the vault (`./bellek projects dir`).
- **Language:** the user can use bellek in any language. Agents reply in the user's language and write records in it;
  search works in every script. Only the CLI's own status messages are in Turkish for now. Never translate the user's
  records or tell them to write in Turkish or English.
- **One-time system check:** after setup, a one-time background check (`./bellek sistem`) may later prompt an agent once
  to evaluate whether optional NVIDIA GPU vector search is worthwhile and ask the user before switching (turn off with
  `./bellek prefs --sistem-kontrol off`).

## 5. Optional features — ask the user, never enable silently

Review nightly LLM status if needed, ask about GitHub backup (default if no answer or declined: **OFF**), and mention
the new-version notice:

1. **Nightly LLM review (ON by default with OpenCode/Claude Code; custom endpoint optional):**
   - If nightly review was already enabled in step 2 with OpenCode or Claude Code, tell the user which CLI is active
     (`./bellek gece durum`), remind them it runs once per night with a call cap (default 20 calls/night), sends record
     texts to that same provider, and can be switched (`./bellek gece kur --cli opencode|claude [--model <model>]`) or
     turned off anytime (`./bellek gece kaldir`).
   - If no OpenCode/Claude Code login was found (or the user wants a separate OpenAI-compatible endpoint instead), ask:
     *"Do you want to configure an OpenAI-compatible endpoint (and API key) for nightly duplicate and card review? Record
     texts will be sent to that model."*
     - If **yes**: **NEVER ask the user to paste an API key into the chat.** Tell them to put the key in an environment
       variable (e.g. `export MY_LLM_KEY=...`) or in a `0600` key file outside the vault, then run:
       `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV_VAR>` (or `--key-file <PATH>`, or
       `--provider <opencode-account>`). Settings and key are written only as `0600` files under `~/.config/bellek/`,
       never into the vault. On Linux with `systemctl --user`, a daily timer (default `03:30`, `Persistent=true`) is
       installed; elsewhere exact manual instructions are printed.
     - If **no** or no answer: leave OFF.
2. **GitHub backup / multiple devices (default OFF):** ask whether they want to back the vault up to a **private**
   GitHub repository.
   - If **yes**: run `./bellek github kur` (requires human approval; refuses a public repo).
   - If **no** or no answer: leave OFF.
3. **New-version notice (ON by default):** tell the user plainly that at most every 6 hours an agent session
   checks this repository's tag names on GitHub; when a newer release exists, the agent recommends updating before their
   request and, once they agree, runs `./bellek guncelleme uygula` (pull, update, health check) — no user data is sent and
   nothing installs without their approval. Ask whether they want it turned off (`./bellek guncelleme kapat`).
   Tell the user that autonomous mode is on in a new vault: one-tap jobs (releases, new repositories, device settings) run
   without asking; irreversible jobs still ask. To be asked for everything: `./bellek otonom kapat`.

## 6. Never do

- **Never put the vault in a public repository, never `git push` it.** The vault is the user's personal memory (notes,
  session ids, absolute paths). Backups go only to a private repository and only with the user's approval.
- **Never ask the user to paste an API key or secret into the chat**, and never store or write secrets (passwords, keys,
  tokens) into vault records or files.
- Never edit files under `notes/` by hand; records are written with `./bellek write`.
- No `sudo`, no system package installs, and no global setting changes outside what the user agreed to in step 0
  (`--global` bridges the detected CLIs with `.bak` backups; when OpenChamber is installed, `setup` turns off its three
  conflicting tool keys with a backup unless `--no-openchamber` was passed).

## 7. Later

- Update: `cd ~/bellek-projects/bellek && git pull && cd ~/bellek-vault && ./bellek update` (check first:
  `./bellek update --check`).
- Uninstall: `./bellek install --uninstall --host <host>` (and `--global` for bridged hosts) removes hooks;
  `./bellek vektor kaldir` removes vector search; `./bellek gece kaldir` removes nightly LLM review. The vault folder is
  the user's data, do not delete it.
- Full documentation: [README.md](README.md) (Turkish: [README.tr.md](README.tr.md)).
