# Decision gate (S-113)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

Agents tend to recommend what they can compute (cost, tokens, time) and miss the unmeasured risk to what the user
actually wants (task success, quality). The decision gate makes important recommendations pass four checks, and the
riskiest ones a fresh-context refutation. It has three parts:

- **A one-line trigger** in the vault's `AGENTS.md` block: before a recommendation or decision that changes a setting
  or default, costs money or quota, or is hard to undo, follow the `bellek-karar` skill.
- **The `bellek-karar` skill** (installed with the other built-in skills): goal → measured vs assumed → pre-mortem →
  detect and roll back → (risky only) refutation → answer that leads with the unmeasured risk. Small, easily undone
  steps skip it.
- **`./bellek karar sina`**: gives the goal, the proposal and the evidence (never the agent's own reasoning) to a
  read-only agent in a fresh context. It tries to refute the proposal against the goal and ends with
  `VERDICT: HOLDS | WEAK | BROKEN`. The result is saved to memory as an episode (tag `karar-kapisi`).

```
./bellek karar sina --amac "<goal>" --oneri "<proposal>" --kanit "<claim (measured: how)>" --kanit "<claim (assumed)>"
```

The reviewer is by default a new session of the calling CLI (same login, same model quality); `--to claude|opencode|agy`
and `--model` pick another, and `prefs.json` `"karar_hakem": {"to": "...", "model": "..."}` sets a default. It runs
with the same read-only settings as `bellek devret --mode oku` (no write tools, no shell); the chained-handoff guard
still applies. `--cwd <folder>` lets the reviewer read evidence files outside the vault (default: the vault). Exit code: 0 a verdict was returned, 1 the reviewer failed or gave no verdict line, 2 usage error.

**Configuration-file note (automatic).** When the agent edits a configuration file outside the vault — under a dot
folder in the home directory (`~/.config/…`, `~/.bashrc`) or under `/etc` — the hook adds a short note to that turn
once per file (at most five files per session): did the user ask for exactly this change, what could it worsen, what
was measured, how to roll it back. The trigger is the edit itself, not keywords, so it works in every language.
Project files in a repository (`pyproject.toml`, `.env`) and data folders (`~/.cache`, `~/.local`) do not trigger it.
Turn it off with `"karar_kapisi": false` in `prefs.json` or `BELLEK_KARAR=0`.

**Turning the whole gate off.** With `"karar_kapisi": false` in `prefs.json`, `./bellek install --refresh` also drops
the trigger line from the vault's `AGENTS.md` block and replaces the `bellek-karar` skill with a short "off" text, so
the agent no longer runs the steps or `./bellek karar sina` on its own. Removing the entry and running
`./bellek install --refresh` again restores both. `BELLEK_KARAR=0` only silences the note; it does not change files.

## Where the ideas come from

| Source | Taken | Not taken |
|---|---|---|
| addyosmani/agent-skills `doubt-driven-development` | fresh-context reviewer biased to disprove; reasoning withheld | up to three review rounds |
| obra/superpowers `verification-before-completion`, `brainstorming` | evidence before claims; goal first | mandatory skill loading on every task |
| mattpocock/skills `grilling` | one question at a time when the goal is unclear | long interview loops |
| devils-advocate (notmanas) | pre-mortem, inversion | defend-then-attack theatre |
| affaan-m/ECC `council` | — | three parallel voices (cost; multi-agent debate did not beat a single agent consistently, ICLR 2025 MAD review) |

SkillsBench (arXiv 2602.12670) found focused, curated skills help while self-written ones did not on average. This
skill was written by an agent, so its effect must be measured, not assumed.

## Known limits

- A recommendation given only in text has no tool event; there the gate relies on the agent following the
  `AGENTS.md` line and the skill. Sessions outside the vault (global bridge) see the skill but not the line.
- Edits made through shell commands (`sed -i`, redirection) are not seen as file edits.
- A refutation is one more model run: it costs quota and time (default timeout 600 s).
