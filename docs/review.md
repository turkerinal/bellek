# Fresh-context code review: `bellek devret --review`

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

An agent that reviews its own change inherits its own reasoning and tends to approve it. `bellek devret --review`
hands a change to another agent (or a new session of the same CLI) that sees **only** what is being tested:

- the **spec**: `--spec <file>` or the task text (both are joined if given);
- the **diff**: `--diff <git range>` (for example `HEAD~1`, `main...HEAD`); default: the working tree against `HEAD`
  of the project folder, untracked new files included; if the tree is clean and you are on a branch, `main...HEAD`
  (or `master...HEAD`);
- the **test results**: `--test "<command>"` runs first in the project folder and the tail of its output (last 120
  lines, at most 6000 characters) goes into the prompt with the exit code, or `--test-output <file>` uses a saved
  output. Without either, the reviewer is told the change is untested.

No conversation history, no author reasoning and no memory card go along: the prompt is built only from these three
blocks, the reviewer starts a new session (`--devam` is refused) and the subprocess gets `BELLEK_SKIP=1`, which turns
off bellek's memory injection (the bellek gate and the end-of-turn tamper check stay on). The host CLI's own global
instructions (for example `~/.claude/CLAUDE.md`) and the project's own instruction files still load.

```
./bellek devret --review --to claude --model haiku -d ~/projects/app --spec SPEC.md --test "python3 -m unittest -q"
./bellek devret --review --to opencode -d . --diff main...HEAD "Add pagination to /users; page size 50"
```

The review is always read-only (`--mode oku` settings: Claude gets only Read/Grep/Glob, OpenCode the `bellek-oku`
agent, agy plan mode); `--mode yaz` is refused. The reviewer may read the project files to check the change in
context. It answers in this structure, in the spec's language:

```
BLOCKING:
- ...
NON-BLOCKING:
- ...
TESTS MISSING:
- ...
VERDICT: PASS | FAIL
```

**Size cap.** The prompt is capped at `inceleme_istem_chars` (60000 characters; 28000 on Windows, where the command
line is limited). The spec and the test output have their own caps; the diff gets the rest. A truncated diff is cut
with a note in the prompt that lists the changed files and tells the reviewer to read them directly.

**Memory.** The review is saved like any handoff: an `episode` (tags `devir`, `inceleme`) with the verdict, the
diff range and changed files, the test source and exit code, and the reviewer's output (capped at
`devir_output_chars`). `--no-record` skips it.

**Exit code.** 0 only for `VERDICT: PASS`; 1 for `FAIL`, a reviewer that failed, or an answer without a verdict line;
2 for a usage error (nothing to review, `--mode yaz`, `--devam`, both `--test` and `--test-output`, not a git repo).

Report the result as what the reviewer said; check its findings before acting on them. The chained-handoff guard
applies as in every `devret`: a delegated session cannot start a review.
