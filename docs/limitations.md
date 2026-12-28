# Known limitations

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

- **Any language, any script:** records are written and searched in whatever language the user uses (tested end to end
  in English, German, Russian, Arabic, Hindi, Bengali, Tamil, Thai, Khmer, Burmese, Chinese, Japanese, Korean, and
  Vietnamese). Light suffix stemming exists only for Turkish; elsewhere another
  form of a word is matched by a long shared beginning; scripts without spaces use character pairs. CLI status
  messages themselves are Turkish for now.
- **Lexical vs. vector search:** pure lexical search (`--no-vektor` or offline) is weak on synonyms and cross-language
  queries (holdout `paraphrase` 0.44). Local CPU vector search largely closes this gap, but returns results more often
  on queries that should return nothing (blind v3: 4 of 10 cases).
- **Write gate boundary:** `PreToolUse` blocks file tools on vault paths, but cannot prevent arbitrary `bash` writes
  (`doctor` flags them as orphan/invalid notes); the real boundary is OS permissions.
- **User quote verification:** `authored_by=user` relies on hook-captured messages; without a hook only an interactive
  terminal passes.
- **Host verification:** Claude Code, OpenCode, Codex, and `agy` (1.5.14) were verified live with a real host and model;
  Hermes is verified against the host API contract only. Development mode was verified live on Claude Code 2.1.330 and
  OpenCode 2.3.2, and with contract tests on Codex and `agy`.
- **Operating systems:** Linux and Windows 11 pass the full test suite and end-to-end nightly scheduling (Windows needs
  Git Bash for Claude Code hooks, Visual C++ runtime via `--vcredist` for vector search, has no `yetki`/NTFS permission
  checks, and runs nightly tasks only while logged on). macOS (`launchd`) is unit-tested only.
- **Web tasks:** Linux only. A page can still mislead the model, so an answer can be wrong. The search words and links the
  model picks are visible to the allowed site. Buttons are classified by rules, so check what `form` sites can do before
  you allow it. The claude CLI adds your account e-mail to the model's context by itself; bellek blocks writing it in plain
  form, but an encoded form could pass. Tested with local fake sites, not with real accounts.
  Protected copies and approval records stop ordinary edits, not a program that already runs as your user.
- **Provisional thresholds:** many numeric thresholds are `PROVISIONAL` and meant to be refined against real-use cases.
