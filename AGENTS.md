# bellek — source repository

This repository is the source of the **bellek** memory engine (not a vault). A vault is private to its user and is
NOT in this repository.

- If a user gave you this repository (or a link to [INSTALL.md](INSTALL.md)) and asked you to **install bellek**:
  read [INSTALL.md](INSTALL.md) and follow its steps (one command: `bin/bellek setup ... --global`; CPU vector search,
  keyless nightly LLM review via OpenCode/Claude Code, and the recommended OpenChamber/OpenCode settings when installed are ON
  by default with `--no-vektor`, `--no-gece`, `--no-openchamber` opt-outs). Disclose defaults and offer optional network
  features (alternative nightly LLM endpoint, GitHub backup) at install exactly as [INSTALL.md](INSTALL.md) says; never
  enable optional features silently outside that flow, and do not propose GPU vector search at install.
- If you change code: `python3 -m unittest discover -t . -s tests -q` (stdlib only, no dependencies); design decisions
  are in `docs/DECISIONS.md`.
- Personal data (account names, e-mail addresses, absolute paths, keys) never goes into a commit, a document or test
  data.
