# Usage statistics (`bellek istatistik`)

Shows which models you actually used, at which reasoning effort, how many tokens, how much of each quota pool the
host reported, and why the model changed. Local, anonymous, no extra model calls.

```bash
./bellek istatistik                    # last 30 days, weekly breakdown
./bellek istatistik --gun 7 --donem gun
./bellek istatistik --hepsi --json     # everything, machine-readable
```

## How it is collected

At the end of each turn the hook reads only the steps added **since the previous turn** from the host's own local
record (a cursor in the session state; history is never rescanned) and appends grouped rows to
`log/istatistik.jsonl`. The command only summarizes that file.

| Host | Source | Effort | Quota |
|---|---|---|---|
| Claude Code | `transcript_path` | explicit `effort` field only | rate-limit rejections (window, reset) |
| Codex | `transcript_path` | `turn_context` effort | `rate_limits` primary/secondary used % |
| OpenCode 2 | local `opencode.db`, sub-agent sessions linked to the root | model `variant` | Claude `rateLimit` windows; limit errors |
| agy | not collected (the hook carries no model data) | | daily scan ([`bellek model`](models.md)) |
| Hermes | not collected | | |

## Rules

- **No double counting:** streamed chunks of one answer count once; calls that OpenCode's `claude-agent` makes through
  the Claude Agent SDK also appear in Claude Code's transcript and are counted only on the OpenCode side; an
  unfinished background sub-agent step is counted when it finishes, once.
- **Unknown stays unknown:** a step without an effort field is `?` (Claude's default variant is not guessed as
  `medium`). Hosts that report no quota show only rejections.
- **Model change reasons need evidence:** `kota` = a limit error on the previous step, `kota-olasi` = the previous
  pool was at ≥95% in an open window, `hata` = another error, `elle` = an explicit model selection event (OpenCode),
  `efor` = same model, different effort, otherwise `bilinmiyor`.
- **Pools and periods stay separate:** rows are grouped by pool (`claude`, `openai`, `opencode-go`, …), model and
  effort; quota is shown per pool and window with its reset time, and a closed window is marked.

## Privacy

No conversation text, error message, account name, e-mail or path is written. Rows carry the host, a hashed session
key, pool, model ID, effort and counters. Well-known providers keep their name; user-defined providers appear as
`ozel-xxxxxx` (HMAC with the vault's first commit). The file is part of the private vault and syncs like other logs.

## Limits

- Claude Code sub-agents whose transcripts live in separate files are not counted as sub-agent steps.
- A turn whose new transcript part exceeds 8 MiB is skipped (an `atla` row records it).
- Turns before the feature was installed are not backfilled, except the current session's history on its first turn.
- Turn it off with `BELLEK_ISTATISTIK=0`; sessions that opted out of bellek are not recorded.
