# What `setup` configures

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

The agent-led install is described step by step in [INSTALL.md](../INSTALL.md).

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
     [docs/vector-search.md](vector-search.md)).
  2. **Keyless nightly LLM review** using your existing OpenCode or Claude Code login (at most 100 CLI calls per run,
     200 when stale records pile up; up to two runs a day; opt-out `--no-gece`; details in [docs/automation.md](automation.md)).
  3. **Recommended OpenChamber/OpenCode settings** when either is installed (conflicting built-in memory/knowledge tools
     off, keep-warm, compaction per [docs/cache.md](cache.md); backups taken; re-checked on update/session start;
     your later edits kept; inspect/undo with `./bellek openchamber`, apply all with `./bellek openchamber --uygula`,
     opt-out `--no-openchamber` or `BELLEK_OPENCHAMBER=0`).
- **Supported hosts:** Claude Code, OpenCode (`--host opencode`, 1.x & 2.x), Antigravity CLI (`agy`, `.agents/hooks.json`
  written by `setup`), Codex (`--host codex`, one-time trust via `/hooks`), and Hermes (`--host hermes`). Legacy
  `--vektor` and `--gece` flags remain accepted as no-ops. Host details: [docs/hosts.md](hosts.md).
