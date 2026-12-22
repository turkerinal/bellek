# Extra packages (`bellek extra`)

Some optional features live outside the engine, in a separate catalog repository
(default `https://github.com/turkerinal/bellek-extra.git`). bellek does not contain any package names or
catalog content: it only knows the catalog format. The catalog is fetched into **your** vault and stays there.

## What an extra package is

An extra is a small folder with instructions and files an agent can set up for you (for example a UI
extension for OpenChamber). It is **not** installed automatically. `bellek extra kur` copies the package
folder into your projects directory; it never runs anything from it.

The catalog (`katalog.json` at the repository root) lists packages with a name, version, path, a short
summary and a longer description in Turkish and English, trigger words, requirements, and the setup file
(usually `AGENTS.md`).

## Commands

All commands accept `--vault <dir>` and `--json`.

| Command | What it does |
| --- | --- |
| `bellek extra guncelle` | Clones or updates the catalog repository, validates the catalog and writes `<vault>/.bellek/extra/katalog.json`. This is the only group of commands that uses the network. |
| `bellek extra liste` | Lists packages as `name (version) — summary`. The summary is Turkish when `LANG` starts with `tr`, English otherwise (falls back to whichever exists). `liste`, `ara` and `goster` refresh the catalog by themselves when the note is missing or older than 1 hour (0.95.0), so a stale cache never shows an old version; with no network they use the cache and say so on stderr. Setup and `bellek update`/`guncelleme uygula` also pull the catalog. `BELLEK_EXTRA=0` turns all of this off. |
| `bellek extra otomatik` | Updates installed packages by itself (0.96.0, on by default): a package installed with `kur` is updated when the catalog has a higher stable `X.Y.Z`; files are backed up, verified and rolled back on any failure; a user service running from the package is restarted and checked. Development copies (`.git`) are never touched. Run by the bellek-servis timer; off with `"extra_otomatik": false` in `~/.config/bellek/guncelleme.json` or `BELLEK_EXTRA=0`. OpenChamber plug-ins need an OpenChamber restart, which is left to you. |
| `bellek extra ara <words...>` | Searches names, trigger words, summaries and descriptions (Turkish-folded, case-insensitive). Prints matches like `liste`; no match is not an error. |
| `bellek extra goster <name>` | Shows the full details: summary, description, requirements, setup file and source repository. |
| `bellek extra kur <name> [--hedef DIR]` | Updates the catalog, then copies the package to `DIR` (default: the projects folder plus the package name). Refuses an existing target unless `--guncelle` is given; with it, only files that come from the package are overwritten and your own files stay. `.git` is never copied. Prints where it was copied and the next step for the agent. |

After `kur`, the agent is told (in Turkish) to read `<target>/<setup file>` and apply its steps **with your
approval**, and never to run a setup step you did not ask for. The package itself is never executed.

Source override: `BELLEK_EXTRA_KAYNAK` accepts a git URL or a local directory. It is useful for testing and
for a private catalog:

```bash
BELLEK_EXTRA_KAYNAK=/path/to/bellek-extra ./bellek extra liste
```

## Discovery hint (turn context)

During a normal turn, bellek may add one short English block to the prompt context — only when the words
you wrote match a package's trigger words:

```
bellek extra: an optional package in the bellek extras repo may fit this request (not installed; offer it only if relevant and install only if the user wants):
- demo-paket: <English summary> — details: `./bellek extra goster demo-paket`, install: `./bellek extra kur demo-paket`
```

Rules:

- It never enters the session card or the recall index; it lives only under `.bellek/extra/`.
- An installed package is not suggested: one copied with `bellek extra kur` (recorded in `.bellek/extra/kurulu.json` while its folder exists) or a folder with the same name in the default projects folder.
- A package is shown at most once per session (`<vault>/.bellek/extra/gosterilen.json`, only the latest 200
  sessions are kept).
- If your message has no record hits, the hint is still returned as a standalone block (without the normal
  related-records header).
- Acknowledgment-only messages ("tamam", "ok, go on") get no hint.
- Any error while reading the catalog is ignored (fail-open); the turn is never slowed or blocked.

The catalog note is refreshed **at most once a day** by the existing background update check
(`bellek guncelleme kontrol`, a detached process). It uses the same opt-outs: turning update checks off
(`bellek guncelleme kapat` or `BELLEK_GUNCELLEME=0`) or setting `BELLEK_EXTRA=0`. So on a fresh install the
note appears by itself within a day, without opening a terminal — and hooks still never use the network.

## Privacy

- Discovery **never touches the network**. It reads only the local catalog note that an explicit
  `bellek extra` command wrote earlier.
- The catalog repository is fetched only by the explicit `extra` commands (and by `liste` when no note
  exists yet), with a 60-second timeout and no interactive credential prompt.
- The clone and all notes live in `<vault>/.bellek/extra/`, which is not tracked by the vault's git.
- Treat a third-party catalog as untrusted text: `kur` only copies files. Read the setup file before
  approving its steps.

## Packages in the default catalog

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

### Other packages

- **OpenChamber quota extensions:** show LLM provider or `agy` (Gemini and Claude/GPT,
  5-hour and weekly) quota usage percentages on OpenChamber's Usage page.
- **Local Turkish read-aloud (`ses`):** local EMA Lightning TTS server listening only on `127.0.0.1`
  (`./bellek extra goster ses`).
- **Security audit toolkit (`guvenlik`):** scoped code, web, home-network, and local machine checks plus a source-first
  audit workflow.
