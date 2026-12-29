# Models by difficulty (`bellek model`)

Delegated and scheduled jobs used to run on whatever model each agent CLI had as its default. `bellek model` keeps one
small table instead: which model does light, medium and strong work **on this device**. It reads what you have, suggests
changes, and your table changes only when you say yes.

```bash
./bellek model                         # table, quotas, suggestions
./bellek model durum --json            # the same, machine-readable
./bellek model onayla hepsi            # accept all suggestions (or one: onayla <id>)
./bellek model reddet <id>             # do not suggest this again
./bellek model sec hafif haiku         # your own choice; the previous models stay as fallback
./bellek model sec orta sonnet#high,codex:gpt-6.2-sol   # rewrite the whole order
./bellek model geri                    # undo the last change (repeat to go further back)
./bellek model liste [hafif|orta|guclu]   # models you can pick
./bellek model tara                    # read the tools again now
./bellek model coz hafif               # what would run right now, and what is skipped
```

You can also just tell your agent ("use Haiku for light work"), or use the Telegram bot's `/kademe` page
([bellek-extra](https://github.com/turkerinal/bellek-extra)).

## The three levels

| Level | Work | First suggestion |
|---|---|---|
| `hafif` (light) | summaries, scans, listings | cheapest current model, output price up to $3 per 1M tokens, medium effort |
| `orta` (medium) | code, bug fixes, research | best current model up to $15, medium effort |
| `guclu` (strong) | architecture, stubborn bugs, security | cheapest current model above $15, low effort |

Each level is an ordered list of up to four models; suggestions put one model per quota pool in it. The price is the public API list price and is used
only as a measure of weight; with a subscription it is not what you pay and not exactly how your quota is counted.

## Where the table is used

- `bellek devret --kademe hafif "TASK"` picks the CLI, model and effort. The calling CLI is skipped, and so are models
  whose quota is at 95% or more, or whose CLI is signed out.
- `bellek devret --to codex --kademe orta "TASK"` keeps your CLI and takes that level's model for it. `--model` and
  `--efor` always win.
- `bellek zamanla ekle NAME … --kademe hafif` or, for an existing job, `bellek zamanla kademe NAME --kademe hafif`. The
  model is looked up at each run, so a later change to the table reaches the job without editing it. A job that needed your
  approval (`--yaz`, `--web`, `--on-betik`) stays within the CLIs named in that approval. Scheduled jobs do not run on Codex.
- Agents are told to pass the level when they delegate and you did not name a model.

It does not change the model of the chat you are in, the nightly review's own chain (`BELLEK_LLM_ZINCIR`) or one-off
`bellek web` jobs.

## When a quota runs out during the day

This is automatic and needs no approval, because it is temporary: your table does not change.

- **Before a job:** the quota of the next model in line is read from its own CLI if the last reading is older than 10
  minutes (no model call). If it is full, the next model with free quota gets the job. When the quota opens again, the
  original order is back.
- **During a job:** if the model hits its limit, the job moves to the next one. A read-only job starts over. A
  `--mode yaz` job is continued: the new model is told what happened and to check the existing changes first.
- **Scheduled jobs** do the same, with one exception: a writing job that had already started is not handed over while
  nobody is watching; you are notified instead.
- **All models of a level are full:** the next higher level is used for that job. A job never drops to a weaker level by
  itself. If the higher levels are full too, `devret` does not start and says which model opens first and when; a
  scheduled job is retried up to 6 times, 30 minutes later at first, then at growing intervals.

`bellek model` shows full models with their opening time and which model is in use right now. For CLIs that report no
quota, a refusal in a `devret` job closes the model for an hour. `bellek model tara` is not needed for any of this.

## How it learns your tools

Once a day, when a session starts, a separate background process asks each installed CLI for its own model list, plan
quota and sign-in state. This makes **no model call**, and bellek reads no token or cookie file.

| CLI | Models | Quota |
|---|---|---|
| Claude Code | `claude -p` control request | same request |
| Codex | `codex app-server` | same |
| Antigravity (`agy`) | `agy models` | `agy -p "/usage"` |
| OpenCode 1.x, 2.x | `opencode models` (1.x) or its own background service (2.x, started if it is not running) | 2.x plan limits |

Prices and release dates come from the public list at `models.dev` once a week (OpenCode's own copy is used when there is
one); the request carries nothing about you. Without the list the scan still works, but models with an unknown price are
not suggested.

The result stays on the device, in `~/.local/state/bellek/model/`; your table is `~/.config/bellek/model.json`. Neither is
in the vault, because devices differ. Quota percentages are added to the anonymous
[usage statistics](usage-stats.md).

## When it suggests a change

- a newer model of the same family, at the same price or lower, replaces an old one;
- a model or CLI in your table is gone (a CLI that merely failed to answer changes nothing);
- the first model's quota passed 80% on at least 3 of the last 14 days and another pool is free: the order changes;
- a level has no fallback from another quota pool.

Levels use Claude.ai and ChatGPT sessions, agy models with a reported quota pool and OpenCode Go.
Past use never grants billing permission. Select metered models explicitly with `--model` for the specific job.
Scan again after switching accounts. A job with a level stops if no eligible model is available. Until you decide
on a level, `--kademe` uses the suggested order without saving it; dismiss the suggestion and it stops doing so. A
suggestion is mentioned in the chat at most three times, at least three days apart, and a dismissed one does not return
for the same models.

`bellek model` also shows a measurement from your own records: how many delegated jobs ran at which level in the last 30
days, and roughly what the short ones would have cost on the light model.

`BELLEK_MODEL_TARA=0` turns off the daily scan, the suggestions in the chat and the quota reading before a job; `bellek model tara` still works by hand.

## Limits

- The level is the caller's judgement; bellek does not guess how hard a task is.
- `claude` signed in with a long-lived token reports no quota; then only refusals ("limit reached") count.
- The quota output of Claude Code, OpenCode 2 and `agy` is not a documented interface and may change. If it cannot be
  read, the quota is unknown and the model stays usable.
