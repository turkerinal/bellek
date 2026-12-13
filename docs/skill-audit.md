# Skill drift audit (`bellek skill denetle`)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

A skill's body is an instruction to the agent, and the scripts next to it are code the agent runs. If a skill
changes without you noticing (a sync tool, an update, another agent, a tampered download), the agent follows the
new text. `bellek skill denetle` records what your installed skills look like once you have checked them, and later
tells you what changed.

```
bellek skill denetle --baseline   # terminal only: accept today's skill tree as the baseline
bellek skill denetle              # read-only: compare with the baseline; exit 1 on drift
bellek skill denetle --json       # full lists (new / changed / removed skills and files)
```

## What is checked

Every file under each skill (not only `SKILL.md`: scripts, hidden files and `__pycache__/*.pyc` too) in the skill
folders bellek knows:

- in the vault: `skills/`, `.claude/skills/`, `.agents/skills/`, `.opencode/skills/`, `.kiro/skills/`;
- OpenCode's global sources: `~/.claude/skills/`, `~/.agents/skills/`, `~/.config/opencode/skills/` and absolute
  paths in the `skills` list of `~/.config/opencode/opencode.json`;
- Gemini/agy user skills: `~/.gemini/skills/`, `~/.gemini/antigravity-cli/skills/`.

A skill is a folder holding `SKILL.md` (up to six levels deep, hidden folders and `node_modules` skipped, the same
rule OpenCode uses) or a plain `*.md` file at the top of a source. agy's bundled `builtin/skills` is not checked:
every agy update would show up as drift.

For each file the baseline stores the sha256, size, mtime, source (`claude`, `opencode`, `vault`, …) and the skill it
belongs to; a symbolic link also stores its target. Only content (and link target) counts: a changed mtime alone is
not drift. Large trees are capped at 20 000 files; past the cap the report says `KISMİ` (partial).

## The report

`bellek skill denetle` lists new, changed and removed **skills** (a skill folder that appeared, changed or vanished)
and **files**. Exit code: `0` no drift or no baseline yet, `1` drift or an unreadable baseline. With no baseline it
prints how to create one. It never writes anything, so agents may run it.

`bellek doctor` runs the same comparison when a baseline exists and adds a warning on drift or an unreadable baseline
(`info.skill_denetle` holds the counts). With no baseline it stays silent.

## The baseline and why it is protected

`--baseline` writes `.bellek/skill-baseline.json`. It works only in an interactive terminal: in an agent session
(agent environment variables, no TTY, or an agent CLI among the parent processes) it is refused and counted as
`gate_blocked` (`skill_baseline_agent`). Otherwise an agent could install or change a skill and then "accept" its own
change.

The file is also protected in two other ways:

- **Gate:** `.bellek/skill-baseline.json` is in the default protected list (`policy.json` can add protection, not
  remove it). Agent edits and shell commands that write or delete it are blocked.
- **Git:** it is guarded configuration (`skill_baseline` class). Written by `bellek skill denetle --baseline`, it is
  committed by the engine; changed any other way, it stays out of the turn-end commit and `bellek doctor` reports an
  error (`bellek commit --geri-al .bellek/skill-baseline.json` restores it).

The baseline is per machine: the vault syncs, but global skills differ between machines. Each machine writes its own
entry under `makineler.<hostname>`; another machine's entry is never used.

## Limits

- It detects change, not intent. Whether a change is harmless is for you to judge; accept it with `--baseline`.
- A skill that was already malicious when you took the baseline is accepted with it. Read new skills before
  accepting them.
- Skill folders outside the list above (project folders other than the vault, other tools' private folders) are not
  checked.
- An attacker who can run commands as you outside an agent session can rewrite the baseline; the git history still
  shows the change.
