# Automation: nightly review, scheduled tasks and long jobs

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

## Nightly LLM review (`bellek gece`)

Enabled by default by `bellek setup` (opt-out `--no-gece`, or manage with `./bellek gece kur|durum|kaldir|bakim`):

- **Keyless by default:** auto-detects your existing **OpenCode** or **Claude Code** login (`opencode → claude` fallback
  chain when both are logged in; `agy` is not used; force with `--cli opencode|claude [--model <model>]`). Custom
  OpenAI-compatible endpoints remain supported:
  `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <PATH>|--provider <account>`.
- **Fallback chain & summary model:** `--zincir "opencode:account1/model, opencode:account2/model, claude:sonnet"` probes
  each link at install and hands over on error/timeout/invalid answer. `./bellek gece ozet-model claude:claude-haiku-5-5`
  sets a separate faster model for merged card rules (`-` resets).
- **Schedule, scope & limits:** runs at `03:30` (Linux `systemd --user` + 12 h `bellek-bakim.timer`, Windows Task
  Scheduler while logged on, macOS launchd — unit-tested only; manual instructions if unavailable) with `0600` config in
  `~/.config/bellek/`, hooks silenced (`BELLEK_KANCA=0`). Safely repairs stale file-source quotes (verbatim
  check + second-call confirmation) and stale `Durum (date):` pinned paragraphs.
  `--private` records are never sent; actions are reversible (`restore`), and failures surface on the next session card
  and in `gece durum` (`--tazele` measures now; `./bellek gece bakim --kapat` removes the 12 h maintenance timer).
- **Call cap:** at most 10000 calls per run, for a CLI login and for a custom endpoint alike; nothing raises it. In
  practice a run ends earlier: when the records to review run out, after 10 hours, or after 5 failed calls in a row
  (quota used up, login expired). Linux makes up to two runs a day. To protect your quota, add a line such as
  `BELLEK_LLM_MAX_CALLS=100` to `~/.config/bellek/gece.env`; the next run reads it, and `gece kur` keeps it.

## Scheduled tasks (`bellek zamanla`)

Runs a headless agent prompt on a schedule (Linux `systemd --user`, Windows Task Scheduler, macOS `launchd`) inside the
vault. OpenChamber does not need to be open. Read-only unless you widen it. The job list lives on the device
(`~/.config/bellek/zamanla.json`), not in the vault.

```bash
./bellek zamanla ekle sabah-ozet --istem "Summarize yesterday's records and open tasks" --saat 08:30 --ajan claude
./bellek zamanla ekle haftalik --istem "Review open tasks" --gun pzt,per --saat 09:10 --zincir claude:haiku
./bellek zamanla ekle haber --web --site example.com --istem "List new announcements" --her 120 --bildirim sonuc
./bellek zamanla liste              # next run, last result, faults
./bellek zamanla dene sabah-ozet    # run now
./bellek zamanla duraklat sabah-ozet
./bellek zamanla surdur sabah-ozet
./bellek zamanla sil sabah-ozet
```

- **When:** `--saat` every day, with `--gun` on chosen days, with `--tarih` once; `--her N` every N minutes (15-1440),
  counted from midnight. `ekle` with an existing name replaces the whole definition.
- **Approval:** `--yaz`, `--web` and `--on-betik` jobs need your approval when an agent session adds, changes or resumes
  them. For `--web` with a session or with `form`/`tam`, autonomous mode does not answer for you.
  Every job that needs approval (`--yaz`, `--on-betik`, and every `--web` job) runs only as you approved it: if its
  saved definition was edited by hand, an `oku` job was widened without approval, or no approval record exists yet, it
  stops and asks you to run `zamanla surdur NAME`. If the approval record cannot be written during `ekle`, no timer is
  left installed.
- **Model by difficulty:** `--kademe hafif|orta|guclu` replaces `--ajan`, `--model` and `--zincir`: the model comes from
  your [`bellek model`](models.md) table at each run. For an existing job: `bellek zamanla kademe NAME --kademe hafif`.
- **Fallback:** if the agent is out of quota, signed out or failing, `--zincir` models are tried in order. A job that may
  already have changed something is never repeated with another model; it is reported instead.
- **Missed runs:** if the computer was off, the shared watch (`zamanla yokla`, called by the timer) runs the job once,
  not once per missed time. A one-time job older than 24 hours is reported, not run.
- **One at a time:** the same job never runs twice at once. A run cut off halfway is reported and not repeated.
- **Results:** findings are saved in the vault. If there is nothing to report, the agent answers `BULGU YOK` and nothing
  is saved or sent. A `--web` finding is text from outside pages: it stays out of the session card and the automatic
  search before each message, and `bellek recall` finds it.
  When shown, it is labelled with the sites that were opened and as not being the user's words or decision.
  Faults are always notified; `--bildirim sonuc` also sends findings. `BELLEK_ZAMANLA_BILDIRIM=0` turns notifications off.
- **Pre-script:** `--on-betik` runs a command first, without a shell. Exit 0 passes its output to the model as data, 75
  means "nothing to do" and no model is called, anything else is a failure. Changing the script file later does not ask
  for approval again. In a `--web` job the output cannot give permission: an e-mail or outside address that appears only
  there is not typed into a page.
- Read-only jobs without `--on-betik` added by an older version run as before; older `--yaz`, `--on-betik` or `--web`
  jobs without an approval record stop until approved once with `zamanla surdur NAME` (which also updates the timer).
- `--web` option rules (`--site`, `--sayfa` 1-100, `--sure` 30-3600, and `--oturum` names including `_`) are shared with
  `bellek web`.
- `BELLEK_GECE_ZAMANLAYICI=0` stops bellek from writing any timer, including these.

## Web tasks (`bellek web`)

A model without tools (no shell, files or network) reads pages that bellek opens for it in a separate browser. The
model can only ask for a step; bellek checks it in code and performs it. Linux only; needs `agent-browser` and Firefox
or Chromium. The agent can be claude or opencode.

The browser part is an optional package. Without it, the rest of bellek and all other scheduled tasks work as usual.

```bash
./bellek extra kur tarayici
./bellek web surucu ac       # asks for your approval, then turns the browser driver on
./bellek web --durum
./bellek web "What is the latest release?"                      # any public site
./bellek web "What is the latest release?" --site example.com   # only this site
./bellek web oturum ac isim --site example.com    # you sign in yourself, in a visible window
./bellek web "Any new messages?" --site example.com --oturum isim --goster
./bellek web izle                                 # read-only local live view of running web tasks
./bellek web izle --acma                          # print the one-time URL without opening a browser
./bellek web izle --json                          # list active web runs as JSON
./bellek web oturum liste
./bellek web oturum sil isim
```

| `--yetki` | Read, follow links | Fill in and send ordinary forms | Buy, delete, publish, send, unclear buttons |
|---|---|---|---|
| `oku` (default) | yes | listed, not done | listed, not done |
| `form` | yes | yes | listed, not done |
| `tam` | yes | yes | asks you every time, for that single step |

A choice box or field that submits its form by itself counts as an unclear button. For ordinary buttons ("Continue",
"Next", "Apply"), risk detection also inspects nearby context outside the form (`h2`/`h3`, enclosing container text) and
ancestor `onclick` attributes; JavaScript `addEventListener` handlers cannot be seen from HTML. The approval question
shows where the form goes, the filled fields and the ticked boxes; it is never shortened, and if it does not fit the
remote channel (Telegram), the step is not performed and is listed as pending so you can run it at the computer.

- **The driver runs only as you approved it.** bellek copies it to a protected folder in the vault and checks it at every
  start. If the package is updated, automatically or by you, the old driver keeps running until you approve the new one with
  `web surucu ac` (if enabling the new driver fails verification, the old driver stays intact). `./bellek web surucu kapat`
  turns it off. Delete saved sessions first; they stay otherwise.
- **Never, at any level:** typing passwords, one-time codes or card details (including `contenteditable` fields),
  uploading files, leaving the `--site` list when you gave one.
- **Without `--site`, every public site is open** except banking, investment and payment sites, your home network and IP
  addresses. The model starts from a search engine or a site's front page and follows links. This is convenient but weaker:
  a hostile page that fools the model could make it type something it read elsewhere into a search box. For work in an
  account that matters, give `--site`. A session opened with `--site` keeps its own list; one opened without it is open.
- **Your memory helps the model:** up to 6 of your own saved preferences and rules that match the task are sent with it
  (never private records or agent notes). They give no extra permission.
- **If a page looks incomplete or sign-in does not finish,** the site probably uses another domain (images, single sign-on).
  Add it to `--site`, or leave `--site` out; `oturum ac`, `bellek web` and scheduled web job reports list the blocked side domains.
- **Not possible yet:** steps where the site opens its own "are you sure?" box, and content inside embedded frames.
- **Watching live:** `./bellek web izle [name|run-id]` opens a read-only local page on `127.0.0.1` (one-time link,
  no action or approval buttons) to watch any running one-off or scheduled web task, or wait for one to start. Video
  streams only while watched (stops within 5 seconds when closed) and stays off without the Linux network cage (steps
  still show). Task text, session names, typed text and form values never appear. `--goster` still opens a visible
  window for a one-off run.
- **Sessions** are kept in `~/.local/share/bellek/tarayici/` on this computer, separate from your own browser and from the
  vault. Choose "remember me" when you sign in; close the window when done. bellek does not read what you type.
- **With a session, the text of your account's pages goes to the model provider.**
- **Banks, investment and payment sites** are closed. `--finans` opens one read-only, with your approval each time; they
  cannot be used in scheduled tasks. The list is not complete: a site it does not recognise is treated as an ordinary site.
- Using a session, `form`, `tam` or `--finans` needs your approval; autonomous mode does not answer for you.

## Continuing long tasks (OpenCode 2)

Describe a long task normally. The agent can call `bellek_step` to store the goal, verified progress, and next action in
local session state; compaction and a "continue" message bring it back, and "stop" or "cancel" clears it. If the agent
requests a handoff as its last tool call, a successful turn resumes the same chat automatically — up to **3 extra turns**
per user message (consuming model quota). Repeated progress text, interruption, failure, or an intervening tool cancels
continuation; it requires the agent to request it and the host to stay running. Disable with `BELLEK_STEP=0`.

## Parallel worktrees (`bellek devret --worktree`)

`./bellek devret --mode yaz --worktree --cwd PROJECT --to claude,agy --pay "claude=implementation" --pay "agy=tests" "shared task"`
runs agents on separate Git branches/worktrees under a clean trusted root in `bellek projects dir` (resume via
`--mode yaz --devam dv-…`). You control review, merging, and cleanup.

## Questions from headless agents (`bellek soru`)

An agent without a question tool (`devret`, `kutu`, or a chat bridge) ends its reply with a `bellek-soru` block when it
needs your decision. `./bellek soru yonerge` prints that format; `./bellek soru ayikla` reads a reply from stdin and
prints the text and questions as JSON. `devret` lists the job as `soru_bekliyor`; answer with its `--devam` command. A
`kutu` job returns the questions to the device that sent it and merges nothing. Only you answer; no UI is required.

Related: [fresh-context change review](review.md) and [development mode](development-mode.md).
