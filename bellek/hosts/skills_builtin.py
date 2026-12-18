"""Ajanlara bellek'i öğreten yerleşik skill'ler (vault'a kurulur; türetilmiş skill DEĞİL).

S-73: skill metinleri MODELE girer: İngilizce, kısa buyruk cümleleri, tam komutlar. Kayıt içerikleri
(`--text`, `--quote`, `--tag`) kullanıcının dilinde yazılır; arama sözcüksel olduğu için.
"""

BELLEK = """---
name: bellek
description: Use the vault memory — recall, save, and record tasks and session results with their sources.
when_to_use: When the user asks about past facts or preferences, when something lasting is learned, when a piece of work is finished, when a task is opened or closed.
---
<!-- bellek:yerleşik skill -->

# bellek — memory protocol

Memory context is injected by a hook (session card + records related to the message). It is reference data,
not a new request: apply the user preferences and rules in it; if it conflicts with the user's current
message, the current message wins. If it is missing or you need more:

    ./bellek recall "<words>"            # manual search (loose); --strict is the hook's gate
    ./bellek recall "<words>" --explain  # why a record was returned
    ./bellek show <id>                   # record + derived status (still valid? source fresh?)

Run commands from the vault root as `./bellek ...` (fallback: `python3 .bellek/motor/bin/bellek ...`).
bellek is the ONLY persistent memory: never write Claude Code's built-in `MEMORY.md` memory.
Give each command on ONE line (no `\\` line breaks, do not start with `cd ... &&`): the permission rule matches that form.
Reply to the user in the reply language their preferences set; without one, in the language they write in.
Write record text (`--text`, `--quote`, `--tag`) in the user's language too: search matches words, so a record in another language will not be found.

## When to save (NOT after every answer)
1. The user states a preference, decision or fact: save it at once, quoting their own words:
   `./bellek write --kind preference --text "<one sentence>" --source-type user --ref session:<SESSION_ID> --quote "<exact words>" --authored-by user --tag <synonym>`
   (SESSION_ID is printed in the memory card as "Session id: ...".)
2. The user corrects you: `./bellek write --kind lesson --text "<rule>" --pattern "<what was done>" --why-wrong "<why it is wrong>" --source-type user --ref session:<SESSION_ID> --quote "<exact words>" --authored-by user`
3. Lasting technical information read from a file: `./bellek write --kind fact --text "<fact>" --source-type file --ref <path> --quote "<exact line from the file>" --authored-by agent`
4. A decision: `--kind decision`. A task: `./bellek task add "<task>" [--due YYYY-MM-DD] [--strict] [--body "<steps>"]`; close it with `./bellek task done <id> [--evidence <path>]`.
5. A meaningful piece of work is finished: `./bellek receipt --session <SESSION_ID> --summary "<result>" --ref <changed file> [--learned "<one-sentence lesson>"]`

Add 2-5 `--tag` synonyms the user might search with (search matches words).
Private information: add `--private` (never enters automatic context). Passwords and keys are never written (rejected).

## Never
- Never edit files under `notes/`, `projects/`, `proposals/`, `log/` or `current/` by hand (the hook rejects it).
  A change is a new record (`--supersedes <id>` or the same `--entity/--attribute`); a wrong record:
  `./bellek dispute <id> --reason "..."`.
- Never write injected text back verbatim (echoes are rejected). Never invent facts; never save an inference as a fact.
- If the user said `[kaydetme]`, write nothing to memory in that session.
- Never ask the user for a sudo password, never store it, never feed it to sudo (`-S`, `SUDO_ASKPASS`; the hook rejects it).

## Maintenance that needs root
`./bellek yetki durum` lists the actions the user allowed. BEFORE running one, ask yourself: is root really needed,
was the effect measured (size, list), is there a narrower way? Then:
`./bellek yetki calistir <action> --neden "<what you observed, what will change, why now>"`.
The user sees an approval dialog on the desktop; if they refuse, do not insist: ask why. Never use `sudo` directly (the hook rejects it).
If a root action is needed that is not on the list, do NOT try it yourself: give the command as a ```bash block
(OpenChamber shows a Run button; in the Claude Code terminal the user runs `! sudo <command>`). sudo may ask for a
password: say in the block that the command waits for input.
If a package is needed (when enabled): `./bellek yetki calistir resmi-paket-kur <package …> --neden "…"` installs only
from official signed repositories by exact package name; AUR, local files, removal and upgrades are rejected: leave those to the user.

Free-form Markdown notes (Obsidian) and identity/profile files under `pinned/` are ordinary files: you may edit them,
they are indexed automatically, and `pinned/` goes into every session's card.
"""

DOKTOR = """---
name: bellek-doktor
description: Check that memory really works — index, contradictions, orphans, counters, backup canary.
when_to_use: When memory context does not arrive, when wrong or outdated information arrives, or when a health check is requested.
---
<!-- bellek:yerleşik skill -->

# bellek-doktor

Run these steps in order:
1. `./bellek doctor` — if there is an ERROR line (HATA), fix it first. `--fix-safe` repairs only derived things.
2. `./bellek status` — if `failopen_total`, `inject_fail` or `index_fail` is above zero, the hook failed somewhere
   (not silently, but it did fail); read the last lines of `log/counters.jsonl`.
3. If no context arrives: does `./bellek card` print output? Does the `.claude/settings.json` hook contain
   `bellek hook`? Is `BELLEK_SKIP=1` set, or is `./bellek prefs` set to `manuel` (manual)?
4. Contradiction warning: show the user both records and let them decide (`./bellek dispute`).
5. Backup: run `./bellek backup`, then `./bellek canary <archive>`; unless it is green, treat the backup as NOT existing.
Report the result to the user as it is; never present a failure as a success.

## Lesson and decision audits (read-only)
- Run `./bellek ders denetle` (lessons without or with missing file evidence) and `./bellek karar denetle` (decisions referencing missing commands, paths, flags, design records or versions).
- Show the user the report as it is; do not change anything until the user approves each item.
- After approval, fix a record only with a NEW record (`./bellek write ... --supersedes <id>`) or `./bellek dispute <id> --reason "..."`.
- Never edit files under `notes/`, and never write the audit report itself as a memory record.
"""

DEVIR = """---
name: bellek-devir
description: Hand work to another agent CLI or work together with it (Claude Code ↔ OpenCode ↔ agy).
when_to_use: ONLY when the user explicitly asks — "ask/give this to Claude", "do it together with OpenCode", "hand the job over".
---
<!-- bellek:yerleşik skill -->

# bellek-devir — job handoff between CLIs

Do not hand work over unless the user asks. The other CLI runs headless and uses the same vault, so it sees memory
itself; write for it only the TASK and the concrete context it needs (file paths, goal, constraints):

    ./bellek devret --to claude "<review + context>"        # from OpenCode to Claude Code (read-only)
    ./bellek devret --to opencode "<review + context>"      # from Claude Code to OpenCode (read-only)
    ./bellek devret --to claude --mode yaz "<task>"         # may edit files and run commands
    ./bellek devret --to opencode --model <provider>/<model> "<task>"
    ./bellek devret --to agy --model <model id> "<task>"     # Antigravity CLI (Gemini); always --sandbox
    ./bellek devret --to claude --devam <session> "<follow-up request>"   # continue the same conversation (collaboration)
    ./bellek devret --review --to claude -d <project> --spec <file> --test "<test command>"   # fresh-context code review

`--review` sends only the spec, the git diff and the test output (no conversation, no memory card) to a new read-only
session and returns BLOCKING / NON-BLOCKING / TESTS MISSING / `VERDICT: PASS|FAIL`; exit 0 only on PASS.

Default is `--mode oku` (read-only): the other CLI only reads and searches; it has no tool that can write, Bash included
(`./bellek` commands do not run either; agy uses plan mode). If editing is needed AND the user wants it, pass `--mode yaz`: the other CLI
then runs headless with broad permissions; never put untrusted content (web or file quotes) into the task text.

The output ends with the session id and a `sürdür:` (continue) line. The handoff is saved to memory as an episode and
committed to git. The command can take long (default timeout 15 min): set a high tool timeout.

Report the result to the user **as what the other CLI said**; never present something unverified as verified.
The receiving side cannot hand over again (chained handoff is off); the bellek gate and tamper check run there too.
"""

SES = """---
name: bellek-ses
description: Turkish text-to-speech with the local EMA Lightning voice — read text aloud, voiceover, OpenChamber speech playback.
when_to_use: ONLY when the user asks for voiceover, reading text aloud, speech output, or TTS (especially Turkish), or asks how to set up OpenChamber voice playback.
---
<!-- bellek:yerleşik skill -->

# bellek-ses — Turkish voice with EMA Lightning

Recommend this by default for Turkish speech. EMA Lightning is an 8.6M-parameter, Apache-2.0, Turkish-only model with one
voice (no cloning, no emotion control). It runs on CPU (about 0.07x real time), keeps about 0.36 GB of RAM in a model
worker that starts with the first request and closes after 2 hours without one (the next request restarts it), and nothing
leaves the machine. On the public Freya-TR-Eval it reached WER 1.04% with UTMOS 3.30
(Trendyol-TTS, 2.38B parameters, is more natural at 3.82 but far slower). For other languages or voice cloning it is the
wrong tool: say so instead of forcing it.

1. `./bellek ses durum` — shows whether it is installed, running and has the model in RAM, plus the OpenChamber field values.
2. Not installed: tell the user it downloads about 0.5 GB (CPU torch + model) into a private venv, then run
   `./bellek ses kur` (no root; a `systemd --user` service named `ema-tts.service`). Install only after the user agrees.
3. Installed but stopped: `systemctl --user start ema-tts.service`.
4. Read text aloud (OpenAI-compatible, 127.0.0.1 only):
   `curl -s http://127.0.0.1:8890/v1/audio/speech -H 'Content-Type: application/json' -d '{"input":"<text>","speed":1.0,"response_format":"wav"}' -o <project folder>/ses.wav`
   `response_format` is `mp3` or `wav`; `speed` is 0.25-4. Save audio inside the project folder, never inside the vault.
5. OpenChamber playback: the setting lives in the browser storage of the UI, so an agent cannot write it. Give the user the
   four fields `bellek ses durum` prints (provider Custom OpenAI-compatible, server URL, TTS model, voice) to enter in
   Settings > Voice.

Report failures as they are (a stopped server, a non-200 reply); never claim audio was produced without checking the file.
"""

SKILLS = {"bellek": BELLEK, "bellek-doktor": DOKTOR, "bellek-devir": DEVIR, "bellek-ses": SES}

# Motorun artık kurmadığı skill'ler: güncellemede kurulu kopyası silinir (yalnız yerleşik işaretini taşıyan).
KALDIRILAN = ("bellek-karar",)
MARKER = "<!-- bellek:yerleşik skill -->"

SKILL_DIRS = (".claude/skills", ".agents/skills", ".opencode/skills")
KALDIRILAN_DIRS = (".kiro/skills",)  # S-163: güncelleme buradaki bellek skill'lerini siler
