# Changelog

## 0.147.0 — 2026-12-31

- **New: install packages and clean up orphans on another Debian device.** `bellek yetki calistir apt-kur <package …> --cihaz <device>` installs only
  from Debian's own signed archive; the device's other repositories are not consulted, and a plan that would remove or upgrade a package is
  refused. `apt-yetim` removes dependencies nothing needs any more, unless an AppImage, a program outside the package manager, a service or a cron entry
  still uses them. Both compute a plan first, show it in the approval and stop if the plan changed. Installing is one tap
  (not asked in autonomous mode), removing always asks, as with the pacman actions of this device.
- After updating, run `bellek yetki kur … cihaz-araci` once more: the root broker carries the action list. Passwords saved with a narrower `--islem`
  list do not gain the new actions; those saved with "all" do.

## 0.146.0 — 2026-12-30

- **New: passwords of your other devices, usable by the agent but not readable by it.** `bellek cihaz parola-ekle` seals a device's sudo
  password and keeps it in KWallet or the Secret Service; only a root-owned broker can open it. The agent runs fixed actions with
  `bellek yetki calistir <action> --cihaz <device> --neden "…"`. Actions that change little ask for one tap, broad or irreversible
  ones always ask. `parola-sil` and `parola-iptal` remove and revoke; removing a device from the vault, or undoing
  its unfinished setup, revokes its password too.
- `bellek cihaz parola` opens a numbered menu: pick a device, add, refresh or revoke. The password is tested before anything is stored, and only your
  explicit "save" keeps it; a failed test leaves the previous record valid. The root broker allows two wrong `sudo` passwords per account in 15 minutes; a connection
  lost after the password was sent counts too.
- With telegram-yonlendirici, `/cihaz sifre` does the same from Telegram. The bot deletes the message, but the password does pass through Telegram;
  new records added there are read-only.
- Optional encrypted backup (`bellek cihaz parola-yedek ac`) goes only to the private vault. The recovery key is shown once and stored nowhere.
- Works without a desktop: where there is no KWallet or Secret Service (for example Debian minimal), the sealed record stays in a folder only
  root can read, and you are asked first. Missing `openssh-client`, `sudo` or sudo rights are now named with the command that fixes them.
- `yetki kur` on a paired device now says that installing a root permission switches off the pairing's Telegram approval, and how to keep it.
- Refreshing a password asks you to retype the account, keeps a narrowed `--islem` list (`--islem hepsi` widens it) and uses only the backup key
  you confirmed. Service restart refuses stopped services and those that shut the device down. A revocation that could not be written is an error.
- The root broker keeps the one valid record per device, so revoking works even if the local list was altered and after a device was renamed.
  `bellek cihaz cikar` exits with 1 when the password could not be revoked. Restoring a backup asks you to type the account before adding a key.
- Off until you run `bellek yetki kur … cihaz-araci`. The sudo password of this device is still never stored.
  See [docs/device-passwords.md](docs/device-passwords.md) for the threat model and what it does not protect against.

## 0.145.0 — 2026-12-30

- **New: `bellek model`.** Delegated and scheduled jobs can now run on a model that fits their difficulty (light, medium, strong) instead of each
  agent CLI's default. bellek reads the CLIs, models and quotas on your device once a day (no model call, no token file read), suggests a table and
  later changes, and applies nothing without your yes; `bellek model geri` undoes. See [docs/models.md](docs/models.md).
- `bellek devret --kademe hafif|orta|guclu` picks CLI, model and effort, skipping full quotas; `--to` becomes optional with it. `bellek zamanla
  ekle … --kademe` and `bellek zamanla kademe NAME --kademe …` do the same for scheduled jobs. Nothing changes for jobs without a level;
  `bellek zamanla liste` now also shows a job's own model or level.
- When a quota runs out during the day, a level moves on by itself and comes back when the quota opens; the table does not change. The quota is
  read before each job, a job that hits the limit continues on the next model, and a full level borrows the next higher one, never a weaker one.
- After the update: `./bellek model` shows the suggestions, `./bellek model onayla hepsi` accepts them. Agents now give a level to the jobs they
  hand over when you name no model; until you decide, those jobs use the suggested order. If you dismiss it (`./bellek model reddet hepsi`), jobs with no eligible model stop. Past usage never authorizes a metered fallback.
  Jobs without a level keep their model. `BELLEK_MODEL_TARA=0` turns the daily scan, the suggestions and the quota reading off.
- After a rollback to 0.144, a job bound to a level runs on its CLI's default model, and one that needed your approval must be set up again.

## 0.144.0 — 2026-12-30

- Security: agy jobs (`devret --to agy` in every mode, and the card summary model) now run inside bubblewrap. agy's own `--sandbox` let its
  file tool, and commands it chose to run outside the sandbox, read the whole home folder without asking. Now only the project, agy's own
  `~/.gemini` and system programs are visible. Git settings and hooks, agy's settings, workspace customization roots (`.agents`, `.agent`,
  `_agents`, `_agent`, plugin manifests) and the vault's engine are read-only; Git works in worktrees too. Agent settings and plugins the
  job creates are set aside with the suffix `.agy-karantina` when it ends (including on timeout, SIGTERM/SIGHUP, or recovery after SIGKILL),
  and Git repositories it creates keep only harmless settings; the job's answer lists what was set aside.
- Changed: a `tam` agy job from another device without a project gets one new folder under the projects folder, not all projects.
- Changed: without `bwrap` agy does not start and says why. The desktop keyring is not reachable from inside, so agy uses its own sign-in
  file; if that is missing, run `SSH_TTY=1 agy login` once. agy cannot run in the home folder, system folders or hidden settings folders.
- Changed: only one caged agy job runs at a time on a device; a second one is refused (the bot waits).
- Changed: agy does not start in a project whose Git settings are read through a path it could rewrite (an `include` or hooks path that goes
  through a link inside the project, or a relative `core.hooksPath` containing `..`). Hooks in a repository or worktree created during a job
  are set aside, not deleted.
- Still open: the network stays on, and agy's own sign-in, MCP settings and past conversations are visible to the job. Project scripts it
  changed are not checked. After a hard `SIGKILL`, recovery runs automatically on the next caged run or bot sweep, leaving only the narrow
  window before recovery if uncaged agy is started manually in that folder.

## 0.143.1 — 2026-12-29

- Fixed: when a separate card summary model is set (`gece ozet-model`), five failed summary calls in a row no longer stop the rest of the
  nightly run. The call limit is still shared; only the failure counter is separate.
- First published release of the 0.143 changes below.

## 0.143.0 — 2026-12-29

- **Quota:** the nightly LLM review now allows up to 10000 model calls per run by default (was 100, or 200 when stale records piled up), and
  nothing raises the limit any more; before, even your own `BELLEK_LLM_MAX_CALLS` was exceeded. In practice a run ends when the records to
  review run out or after 10 hours. If you have a backlog, expect more calls than before (300 stale records: 200 calls before, 300 now);
  Linux makes up to two runs a day. To protect your quota, put `BELLEK_LLM_MAX_CALLS=100` in `~/.config/bellek/gece.env`.
- The limit also covers a custom endpoint, `gece kur` no longer deletes it, and a run stops after 5 failed calls in a row (quota used up,
  login expired). The documentation said 20 calls; it now states the real number.
- Security: the result of a scheduled `--web` job no longer enters the session card, the automatic search before each message or the nightly
  repair prompts. `recall`, `show` and `recap` still find it and say which sites were opened and that it is not the user's words or decision;
  `show` marks every line of page text, so a page cannot write its way out of the label. Older results show the site as unknown.
- The test suite passes inside Claude Code, whose `git` wrapper caused 45 false failures.

## 0.142.2 — 2026-12-28

- Fixed: `bellek devret --to agy` failed after a 60-second browser sign-in wait when the calling agent had no desktop variables (for example
  OpenCode running as a service), although agy was signed in through the desktop keyring. bellek now asks agy first and leaves its environment
  alone when it is signed in.
- When agy really is not signed in, `devret` says so within seconds instead of starting the job.

## 0.142.1 — 2026-12-28

- `cihaz kur` also installs Codex's `bwrap` from the same official release, digest-checked, into the user's folder. Without it Codex could not
  run any command on a device that has no system `bwrap`.
- `doctor` and `cihaz fark` report when Codex was updated by hand but its two helper programs stayed old; `cihaz kur` renews them.

## 0.142.0 — 2026-12-28

- Sessions opened outside the vault (OpenCode, Claude Code, Codex, agy) are now listed on paired devices too. bellek's hooks only run in the
  vault, so these are read, read-only, from each tool's own local store. Only the last folder name is added, after secret masking; full paths,
  first messages and conversation text stay on the device. Subagents, handed-over and scheduled jobs, temporary and test folders are left out.

## 0.141.0 — 2026-12-28

- Paired devices can see each other's directly started sessions (OpenCode, Claude Code, Codex, agy): device, fixed topic labels, state and age.
  No free text leaves the device, and a stale session is never shown as running.
- Security: `rm -rf link/../x` is judged by where the link really leads; UTF-16 files are scanned for secrets before a push; `gh repo create`
  flags are parsed properly; a mixed network and local push target is refused; passwords containing `@` are masked in URLs.
- Fixed: rejecting a request in Telegram also cancels the on-screen code; same-size log changes are noticed; a link leading out of the vault no
  longer stops indexing; settings are written through private, unique temporary files.

## 0.140.5 — 2026-12-28

- Fixed: an agent job sent to another device could run twice when that device's local job state was lost, damaged or restored from an old
  copy before the sender had received the result. The state is now rebuilt from the device's own signed box before any job is taken; a job
  that certainly never started still runs, and one whose state is unknown is reported as interrupted instead of being repeated.
- Security: `bellek is calistir` no longer runs another device's command without asking in autonomous mode; it needs a PIN. Read-only
  maintenance commands and senders allowed with `bellek is izin` still run without a question.

## 0.140.4 — 2026-12-28

- Security: `bellek iste … && <command>`, or a command hidden behind quotes or a `#` comment, could pass the permission gate unseen.
- Security: `gh api` calls that send a file with a read request now need a PIN; `curl -d@file` and `--field=x=@file` are checked for secrets;
  MCP tools such as `send__email` and `send2` are recognised as sending. PGP private key blocks are masked.
- Fixed: `bellek task done` and `task set` dropped the private mark, tags, evidence and entity of a task.
- Fixed: the sync timer failed when the vault path contained a space.
- Fixed: `bellek is` ignored `--cikis 0`; the nightly review could archive documents with similar titles; a damaged backup manifest, a dropped
  GitHub connection, a pre-release version tag or an ambiguous id caused a crash.

## 0.140.3 — 2026-12-28

- **An unfinished `bellek cihaz kur` can be undone** with `--geri-al`: job permissions, GitHub deploy keys, downloaded folders, programs,
  services and sign-ins added by that run are removed. Anything that existed before, was changed by you, or holds unsent work stays and is listed.
- Fixed: replacing a leaked signing key deleted the old one first, so a failure left the device without a key. The new pair is now
  created and checked before it takes over. A paired device moves to the new key when `cihaz kur` runs for it again.
- Fixed: `bellek cihaz kur` stops before pairing when a project download fails, starts no new step after the two-hour approval has expired,
  and lists the other devices that can already send commands to the new one.

## 0.140.2 — 2026-12-28

- Fixed: on a second device, jobs given to agy failed with "not signed in" although agy was signed in there over SSH.
- Fixed: `bellek cihaz kur` installed only half of Codex 0.180, so Codex jobs could not run commands. Running it again repairs the device.
- Fixed: `bellek cihaz fark` could show permissions as missing for up to an hour after they were granted.
- Fixed: a record written outside an agent session waited for the five-minute timer; it is now sent within about a minute.

## 0.140.1 — 2026-12-28

- Fixed: setting up an already paired device again could replace this device's signing keys and break the pairing. The other device's backup
  holds the *public* keys, and that was mistaken for a leaked private key.
- Fixed: running the test suite on a real installation replaced its Telegram approval signing key.
  Tests now run in a fake home, cannot write to the real settings folders, and fail if a real signing key changes.

## 0.140.0 — 2026-12-27

- **A new device can now do what your main device can.** `bellek cihaz kur` allows all four agents, lets jobs without a project write files
  and run commands, clones the projects in your own GitHub account (one key per private repository), installs missing `rg`, `jq`, `gh` and
  `node` without root, and sends dangerous actions to your Telegram bot. The approval lists all of it; `--dar` keeps the old narrow setup.
- `bellek cihaz fark <name>` shows what is still missing on the other device, and why.
- **Devices sync within about a minute** (was five). Usage counters alone are sent at most once an hour, and failures slow the retries down.
- Fixed: two devices on the same branch could keep sending each other empty merge commits.
- Fixed: `bellek kutu izin` without arguments turned the permission off; it now only shows it.
- Fixed: the privacy check could stop a push after a merge that was not a fast-forward.

## 0.139.0 — 2026-12-27

- **Set up a new Linux device with one command and one approval.** `bellek cihaz kur <user@address> --ad <name>` installs bellek, your
  vault and the four agent CLIs over SSH, signs in to your accounts through the official pages, pairs the devices and checks the
  result. No root, nothing to run on the new device, no token or cookie is copied. See [docs/kutu.md](docs/kutu.md).
- Device backups no longer put this device's signing keys in the vault. A key that was already there is replaced at the next pairing.

## 0.138.0 — 2026-12-27

### Added
- **Headless agents can ask you a question without any UI.** `devret` and `kutu` jobs return structured questions
  instead of guessing; a project job that asks is not merged. `bellek soru yonerge|ayikla` exposes the same format to
  chat bridges. See [docs/automation.md](docs/automation.md).

## 0.137.0 — 2026-12-27

### Added
- **Give work to an agent on another device without SSH.** `bellek kutu` sends the job through your private vault repository; the
  other device runs it with its own agent on a separate branch and returns the result. Everything is off until you allow it.
  See [docs/kutu.md](docs/kutu.md).
- Approvals waiting on a second device can now reach Telegram the same way (`uydu-ekle --ssh kasa`).

## 0.136.0 — 2026-12-27

- **Approve a second device from Telegram.** An approval waiting on another of your devices can be answered in its terminal or in
  your main device's Telegram chat; the first answer wins. The bot token stays on the main device and decisions are signed. Needs
  one manual step on that device: see `docs/uzak-onay.md`.

## 0.135.0 — 2026-12-26

- **Scheduled tasks no longer depend on OpenChamber being open.** `bellek zamanla` can run jobs on chosen days, once, or
  every N minutes; try fallback models when quota runs out; catch up one missed run after the computer was off; and be
  paused, resumed and tested by hand. Failures are notified. A job that may already have changed something is never repeated.
- **New `bellek web`:** a model without tools reads web pages through a browser that bellek controls: any public site, or only
  the ones you name with `--site`. Your own saved preferences that match the task are sent along.
  It reads only, unless you allow forms. Buying, deleting, publishing or sending is asked every time, even in autonomous
  mode. Passwords, codes, card details and uploads are never typed. A scheduled web job with a session or form permission
  runs only as you approved it; if its saved definition was edited, it stops and tells you.
- **The browser itself is a separate optional package, `tarayici`** (Linux; needs `agent-browser` and Firefox or Chromium). Nobody gets it
  by updating bellek. bellek runs it only after you approve it, from a protected copy, and asks again before using a newer version.
- You can sign in to a site yourself in a visible window and let a task use that session, or watch the task live
  (`--goster`). **The text of pages in your account then goes to the model provider.** Banks, investment and payment
  sites stay closed unless you open one read-only.
- **Read-only live watch (`bellek web izle [name|run-id]`):** connect at any time to a running one-off or scheduled web
  task from a local, loopback-only (`127.0.0.1`) read-only page with a one-time entry link (`--acma` skips opening the
  browser; `--json` lists active runs). Live frames stream only while watched (max 5 fps, stops within 5 s after the
  last viewer leaves) and stay off when the Linux network cage is unavailable. No task prompt, session name, typed text
  or form values appear on the watch page.
- `bellek istatistik --gun N` works again; the value was silently ignored.

## 0.134.1 — 2026-12-25

- The search before each message is faster, most of all for long messages. In our measurement with 5,000 synthetic records on Linux,
  without vector search, the median time of the whole hook fell from 668 to 438 ms for a 1,000-character message, 867 to 485 ms for 3,000
  characters and 1,576 to 698 ms for 10,000. Short messages take about the same time as before.
- Results, their order, scores and printed output are unchanged: 3,570 comparisons on a copy of a real vault showed no difference. There is
  still no limit on the number of search words, because the limits we tried lost related records.
- Two search indexes are added to the local index at the first start after the update (0.3 seconds or less with 5,000 records). The index file
  grows by up to a quarter. No new dependency or vault migration is required.
- For contributors: `python3 scripts/test_paralel.py` runs the test suite in parallel processes. It runs the same tests as the serial
  command, which still works, and fails if a test is missing, runs twice or its process crashes. The engine itself is unchanged.
- `bellek doctor` no longer crashes when the local search index is damaged (garbage or cut short). It reports the problem and finishes the
  other checks. `bellek doctor --fix-safe` rebuilds the index from your notes; the notes are not changed, and the old file is put back if
  the rebuild fails. A locked or unreadable index is not treated as damaged. The local search history kept in the index can be lost.
- `bellek doctor` no longer stops at a note that is a symbolic link with a missing target. It names the link, leaves it as it is and
  finishes the other checks.

## 0.134.0 — 2026-12-25

- When a session changed files but saved no record, bellek writes a short summary by itself. **This summary now also quotes your first and
  last request in that session** (at most about 330 characters in total), so you can find the session later by its topic. No model is called.
- **These quotes are stored in the vault like any other record, so they also go to the vault's Git backup if you use one** and stay in its
  history. A request that contains a detected secret is not quoted, and `<private>` parts are removed; names and project details can remain.
  Put `[kaydetme]` in a message to write no summary for that session. Existing summaries are not changed.
- These summaries now appear only when you search with `bellek recall`. They are no longer added before messages, and the session card does
  not show the quotes. On a real vault, 17 of 24 past sessions were found by topic instead of 1; searching by date alone still does not work.
- The secret scan also rejects Telegram bot tokens, short codes such as "my pin is …" and random-looking keys without a known prefix.
  Hexadecimal keys still pass, because they look the same as commit hashes. In 1,899 real vault files the new rules gave no false alarm.
- A `<private>` tag that is never closed now hides everything after it. A tag written in backticks is treated as plain text.
- No new dependency or vault migration is required.

## 0.133.8 — 2026-12-24

- The search before each message is faster. The passage shown with a record is now picked only for records that can still be delivered,
  not for every match, and the search stops once the result limit is reached. On a real vault on one Linux computer, with vector search
  on, the median time of the whole hook fell from 268 to 221 ms for short messages, 353 to 249 ms for medium ones and 493 to 331 ms for
  long ones.
- Results, their order, scores, passages, counts and printed output are unchanged: 5,057 comparisons with 0.133.7 showed no difference.
- No new dependency or vault migration is required.

## 0.133.7 — 2026-12-24

- Hooks start faster: the installed engine now keeps compiled copies of its own code instead of compiling it again for every hook.
  Decisions and output are unchanged. The copies use about 3 MB, are written only by bellek's own engine code and never enter git. Turn them off with `BELLEK_DERLEME=0`.
- The copies renew themselves whenever the engine or Python changes: manual and automatic update, a failed update that is rolled back,
  `rollback`, an engine that arrives by sync, and a Python upgrade. Turn end, the nightly and daytime runs, sync and the end of a Hermes or
  OpenCode session check this; `doctor` warns when copies are missing.
- The tamper check now covers compiled engine files. Until now a file planted in the engine's `__pycache__` folder could run instead of
  the real code without a warning. Such a file is now replaced from the source at the end of the turn and reported; `doctor` reports it too
  and never loads compiled files itself.
- No new dependency or vault migration is required.

## 0.133.6 — 2026-12-22

- The local search log now records where each returned record came from: word search, vector search or both. This makes it possible to
  measure vector matches on a real vault. No record text or prompt is added to the log.
- Older log rows are kept, and their source stays unknown. The index is rebuilt once at the first start after the update; this took under
  one second with 2,000 records in our measurement on Linux.
- When the `telegram-yonlendirici` bot marks its fixed "continue" message after a permission reply, no automatic search runs for that
  message. This needs a bot version that adds the marker; messages from older bots are searched as before.
- Search results, ranking and printed output are unchanged.
- No new dependency or vault migration is required.

## 0.133.5 — 2026-12-22

- Summary pages in `current/` are prepared faster at the end of each turn: only the fields they use are read. With 2,000 records this step
  took about 30 ms instead of 61-69 ms in our measurement on Linux. Page contents and `recap` output are unchanged.
- Damaged or deleted pages are still repaired at the end of the turn, and forgotten records still disappear from every page.
- No new dependency or vault migration is required.

## 0.133.4 — 2026-12-22

- Hooks load only the code each event needs. The check before each agent command takes about half as long as before (268 ms to
  120 ms in our measurement on Linux). Decisions and output are unchanged.
- If an engine file is damaged and cannot be loaded, edits inside the vault are now blocked instead of passing unchecked. Shell commands
  and edits outside the vault stay available so the engine can be repaired. The OpenCode plugin follows the same rule when the check
  fails or times out.
- Known limit: if one of the few files that start the hook is itself damaged, Claude Code, Codex and agy still let the edit through.
- An older internal error may be reported once more under a new number.
- No new dependency or vault migration is required.

## 0.133.3 — 2026-12-22

- Counters are now written to one file per day, `log/counters-YYYY-MM-DD.jsonl`, instead of a single file that kept growing and would
  eventually have stopped sync. The existing `log/counters.jsonl` is not moved or changed and is still read.
- `doctor` no longer warns about uncommitted changes when only counter files are waiting; the next commit includes them.
- A device that stays on an older version keeps writing to the old file, and newer devices still count those lines. The older device
  carries the daily files in sync but does not show their counters until it is updated.
- No new dependency or vault migration is required.

## 0.133.2 — 2026-12-22

- The privacy scan no longer reports a clean result when an object is missing from the Git history. It still scans everything it can
  read, reports the scan as partial, and shows the reason and how to repair the repository.
- `sync` stops only when the missing object is in the part about to be pushed. If it is in history that was already pushed, sync
  continues, and `doctor` and `bellek gizlilik` report it. If the last commit known from the remote is itself missing, sync stops.
- Results are unchanged for healthy repositories, shallow clones, submodules and new repositories without commits.
- No new dependency or vault migration is required.

## 0.133.1 — 2026-12-22

- The privacy scan used by `doctor` and `bellek gizlilik` reads objects one at a time instead of loading every old version of a
  growing log together. On a vault with about 650 versions of one log, peak memory of `doctor` fell from about 1.5 GB to
  under 100 MB, and it runs slightly faster.
- What is scanned, the size limits and the report are unchanged. An unreadable object or a timeout is still reported as a partial scan.
- No new dependency or vault migration is required.

## 0.133.0 — 2026-12-22

- **bellek now updates itself without asking.** When a new version is published, a background check installs it with the
  same steps as `./bellek update uygula`, including the smoke test and rollback. The agent mentions it for one day.
  Turn it off with `./bellek update kapat` or `BELLEK_GUNCELLEME=0`; if you had already turned update checks off,
  they stay off.
- Automatic updates come only from `turkerinal/bellek` on GitHub. A clone or update address that points to another
  repository still needs your approval. Clones with local changes, on another branch or with diverged history are left as they are.
- **`bellek-servis` is now installed without asking** on Linux with a systemd user session. It checks the vault every 15 minutes
  and keeps the last 7 verified daily backups on your computer. Telegram is optional and no AI model is used by default.
  Turn it off with `./bellek extra kapat bellek-servis`; it does not come back. An existing copy of the service is left alone.
- The engine pins the exact version and SHA-256 digest of `bellek-servis`. If the download differs, nothing is installed.
- Other packages in the official `bellek-extra` catalog are still installed only when you ask. Your request is now the
  approval, so the agent does not ask twice. Root commands, tokens, remote approval, wider permissions and overwriting
  your files are still asked.
- Packages from other developers show their source, version and commit, and are installed or updated only after you approve.
- Release tags are not signed. Set `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` to refuse unsigned tags.
- Updating from 0.132.0 or earlier still asks once; automatic updates start after this version is installed.
- No new dependency or vault migration is required.

## 0.132.0 — 2026-12-22

- `sync` and `update` are now the main commands for their settings: `bellek sync durum|otomatik|hedef` and
  `bellek update durum|kontrol|ac|kapat|uygula`. The older `senkron` and `guncelleme` spellings still work and
  ask for the same approvals. Run on their own, `sync` and `update` behave as before.
- An empty `recall` prints one short explanation and what to try next. `--json` and `--explain` keep the full details.
- `write`, `recall` and `show` have clearer help, with examples that run from the vault folder without a `PATH` setup.
- A vector server that is still loading after session start is reported as `starting`, not `unavailable`.
  This changes the reported status only; startup is not faster, and lexical results are returned meanwhile.
- `show` computes record states once when it displays a superseded record. Its output is unchanged.
- Shortened both READMEs and moved the details to `docs`. The vector guide lists the hosts used during install and
  how to download without Xet.
- For development: `scripts/arama_karsilastir.py` compares two Holdout6 search runs and reports regressions.
- No new dependency or vault migration is required.

## 0.131.0 — 2026-12-21

- `recall` warns when a vector lookup falls back to lexical search. Use `--explain` or inspect
  `vector_status` and `vector_fallback` in JSON to distinguish startup, timeout, invalid replies,
  valid empty replies and matches. Automatic context stays free of warnings.
- `status --detay` counts fallbacks by recording only the search mode and reason as labels.
  A disabled lookup, including a forced request without an enabled configuration, leaves the counter unchanged.
- A single invalid match invalidates the vector response. Lexical results remain available.
  A timeout no longer triggers another server launch. Startup is still asynchronous.
- See [vector search](docs/vector-search.md) for the status codes. No new dependency or vault migration is required.

## 0.130.0 — 2026-12-21

- Lexical search recognizes complete phrases such as “saat dilimi” and “timezone”. It also matches
  units such as “kilometre” and “km” next to a number. No unit conversion is performed.
- Automatic retrieval filters repeated entries for other subjects when a higher-ranked note covers
  the same query terms and the requested name. Explicit search keeps the broader list.
- In [Holdout6](tests/holdout6/README.md), search Recall@5 rose from 95.43% to 96.57%. Across 450
  synthetic prompts, the added context used 45.53% fewer tokens with vectors off and cl100k_base
  encoding. These examples were used during development. No new dependency or vault migration is required.

## 0.129.0 — 2026-12-21

- Lexical search now distinguishes a subject label from the rest of the question. A matching label
  alone no longer qualifies a note when the question contains multiple content terms.
- Prioritize answers with the requested quantity and unit. Expand Turkish and English equivalents
  for terms such as budget and assignment. No vault migration or new dependency is required.
- On [Holdout6](tests/holdout6/README.md), search Recall@5 rose from 86% to 95.43% with vectors off.
  The synthetic examples were used during development. See the report for limits and remaining errors.

## 0.128.0 — 2026-12-20

- Added [Holdout6](tests/holdout6/README.md) with 1,000 synthetic records and 500 queries covering
  lexical retrieval, historical decisions, missing answers, privacy and project boundaries.
- Added regression tests against v0.127.0. The same records appeared in the same order across both
  versions for all 1,450 search and prompt evaluations. Retrieval behavior is unchanged.
- Added a scale benchmark for search and prompt context up to 100,000 records. It reports latency,
  CPU time, peak memory and output size. Optional token counting uses a development-only dependency.

## 0.127.0 — 2026-12-20

- Split CLI handlers into command modules with shared context and argument registration. Existing commands,
  flags and the `bellek.cli:main` entry point remain available.
- Extracted vault layout, source and provenance checks, retrieval helpers, shell parsing, proposal handling
  and Git destination checks into focused subpackages. Existing Python entry points continue to expose
  public functions. No vault migration or new runtime dependency is required.
- Extended static checks to follow the write path across subpackages and added a command binding test.

## 0.126.2 — 2026-12-20

- Patch release on the cleaned `main` history (after removing automated bot author/co-author metadata on `main` and
  pruning tags older than `v0.126.1`) so new and migrated clones fast-forward cleanly via `bellek guncelleme uygula`
  without moving or deleting `v0.126.1`.
- Documentation: refreshed `README.md` / `README.tr.md` and documented the one-time lossless migration for existing
  clean clones created on the pre-`0.126.2` `main` history in `docs/updates-and-errors.md` and
  `docs/updates-and-errors.tr.md`.

## 0.126.1 — 2026-12-20

- `bellek istatistik`: drive the OpenCode 2 query from the session CTE (`CROSS JOIN`) so SQLite uses the
  `(session_id, time_created, id)` composite index instead of scanning all messages by `time_created`, and return
  `False` from `tur_sonu` when no cursor or state field changed (preventing redundant session-file writes while
  preserving cursor advances).
- Session card: collect budget-independent card data once per `build_card` call instead of repeating index queries and
  file scans across budget-growth steps; omit duplicate `AGENTS.md` tail rules on `agy` only when `GEMINI.md` imports
  `@AGENTS.md` and `AGENTS.md` is verified to contain all three tail rules (otherwise keep them).

## 0.126.0 — 2026-12-20

- New `bellek istatistik`: models, real reasoning effort, tokens, host-reported quota per pool and window, and
  evidence-based model change reasons (`kota`, `kota-olasi`, `hata`, `elle`, `efor`, `bilinmiyor`). The turn-end hook
  reads only new steps from Claude Code / Codex transcripts and the local OpenCode 2 database (cursor, no rescans, no
  model calls) and appends anonymous rows to `log/istatistik.jsonl`. No double counting of streamed chunks, Claude
  Agent SDK copies or unfinished sub-agent steps; unknown effort stays unknown. `BELLEK_ISTATISTIK=0` turns it off.
  See docs/usage-stats.md.

## 0.125.1 — 2026-12-20

- OpenCode 2: carry informational reminders into the next step, preserve the continuation budget on
  cancelled handoffs and use execution results to distinguish success from interruption. The tool
  description favors finishing in the current turn and saving only when context could be lost.

## 0.125.0 — 2026-12-20

- OpenCode 2: the agent can save a session-local checkpoint and request automatic continuation after a successful
  turn. Each user prompt allows up to three additional turns with distinct progress reports. `BELLEK_STEP=0`
  disables the tool. No scheduler or additional model is required.

## 0.124.0 — 2026-12-20

- The nightly LLM timeout (`bellek gece kur --timeout`, `BELLEK_LLM_TIMEOUT`) is now the time allowed for the answer to
  start. With OpenCode and Claude Code, a model that starts answering is waited for until it finishes; only a stuck
  stream is stopped, after `BELLEK_LLM_MAX_TIMEOUT` (default 2 hours). A model that does not start answering in time is
  stopped and the next model in the chain is tried. Claude Code is now called with `--output-format stream-json` so the
  start of the answer is visible. agy keeps a single time limit.

## 0.123.0 — 2026-12-20

- MCP tools that send something out (email, message, share, comment, publish, upload) now need the user's approval.
  Claude Code shows its own permission prompt. agy blocks the call and the agent leaves the step to the user. For
  OpenCode, `bellek ortak --uygula` (also run by setup, update and the nightly run) appends `ask` rules for these tool
  names to the global `opencode.json` `permissions` list. Your own rules are kept, and the file is not touched when it
  has no MCP servers. Tools whose names do not show a sending verb are not detected.

## 0.122.0 — 2026-12-20

- The nightly LLM review now resolves contradictions by itself. When both models say a newer record overrides an older one
  (different value, state, version or choice), the older record is archived (`celiski_yeni:<kept id>`, `authored_by=night`,
  undo with `bellek restore <id>`). A user's own record is never overridden by an agent note; in that case the conflicting
  agent note is archived. Disagreement, low confidence or an error changes nothing.
- The mid-band similarity tier no longer leaves `merge` proposals waiting for approval; those pairs go to the LLM review.
  Old open `dup-review-*` proposals are closed without touching any record.
- Pairs held as "conflict" under the old rule are asked once more.

## 0.121.0 — 2026-12-19

- `bellek --help` groups the commands and is about 1 KB instead of 6 KB: daily commands have a one-line description,
  the others are listed by name. `bellek --help-all` describes every command; `bellek <command> --help` is unchanged.
  No command was removed or renamed.
- The session card targets about 4,800 characters and grows in 600-character steps (up to 8,400) only for pinned notes,
  preferences, rules, urgent tasks or the newest decision/session. On the global card only tasks for this device, overdue
  tasks, tasks due within 7 days and tasks opened in the last 7 days are listed. Other tasks, tasks left for other
  devices and tasks that did not fit are counted on one line that points to `bellek task list`, with stale ones counted.
  At most 3 decisions and 2 sessions are shown; history older than 21 days drops except the newest of each section.
- `bellek status` shows a short board: open, resolved and stale events of the last 7 days from the same source as
  `doctor`, open proposals, stale-source ratio and sync state. Historical counters moved to `--detay`.
  `stale_oran` and `proposals_open` are the last valid readings instead of a sum. `--json` keeps its fields and adds
  `pano` (`durum`, `acik`, `eski`, `cozulen`, `oneriler`, `bayat_oran`, `senkron`) without paths, targets or error text.
  `doctor` warns about open `inject_fail` and `index_fail` events of the last 7 days.
- `bellek show` prints a short view by default without digests; `--detay` prints the previous full view.
  `bellek proposals show` hides evidence digests unless `--detay` is given; `--json` outputs are unchanged.
  `recall` prints short IDs. Hashes stay on disk for integrity checks.
- `bellek write --user-quote "<words>"` records the user's words after checking them in the session transcript.
  If the check fails, the record is written as an agent note, as before. The vault `AGENTS.md` template uses it.
- OpenChamber/OpenCode settings moved to the optional module `bellek/ekler/openchamber/`; the core runs without it.
  `setup --no-openchamber` is now a lasting device preference; `bellek openchamber --otomatik ac|kapat` changes it.
  `--uygula` still applies the settings once.

## 0.120.0 — 2026-12-19

- `devret --mode yaz --worktree --cwd <project> --to claude,agy --pay "claude=edit src/" --pay "agy=write tests/" "<shared task>"`
  starts each named CLI on its own branch in a sibling Git worktree at the same commit. Use a clean, trusted Git root under
  `bellek projects dir`. Shared-folder swarms remain read-only.
- Results include each branch, directory, base, final HEAD and pending changes. Resume by job ID to keep the assigned
  directory and branch. Worktrees are kept for review, local commits and integration even if one CLI fails.

## 0.119.0 — 2026-12-19

- `devret --to hepsi` skips a CLI whose last delegation hit a quota limit (for 1 hour) or a login error (for 12 hours).
  The skipped CLIs and the reason are printed. A later successful delegation clears the block.
  A CLI chosen by name still runs, with a warning.
- The patterns come from real error texts: Claude 5-hour/weekly limit, OpenCode Go and provider daily limits,
  agy "Individual/Third-party quota reached", and Claude/Codex "Not logged in".
  Concurrency limits, per-minute limits and "model busy" are transient and do not count;
  a bare `RESOURCE_EXHAUSTED` is not taken as quota. No quota API is called and no token is read.

## 0.118.0 — 2026-12-19

- Delegated sessions (`devret`) get a memory card without the user's open tasks.
  The other CLI does only the task it was given; open tasks were 35% of the live card and could pull it toward other work.
  Tasks related to the message still arrive with the per-turn recall.
  Measured on the live vault: card 8,303 → 6,498 characters. Part of the freed room goes to recent decisions and sessions.

## 0.117.0 — 2026-12-19

- `devret` keeps a per-device job record: job ID, target, mode, session ID, status, short result.
  It is stored in `$XDG_STATE_HOME/bellek/devir` with mode 0600. Raw output is not stored.
  The engine's job directory is not used. No new service.
- `devret --isler` lists jobs: running, done, error, timed out, stopped, or interrupted (the `devret` process died).
- `devret --durdur <job>` stops a running delegation. It sends SIGTERM to the whole process tree, then SIGKILL.
  It does not touch a process whose ID was reused.
- `devret --devam <job>` resumes a stopped or timed-out job. Target, session and folder come from the record.
  The original task is given again.
  A `yaz` job needs `--mode yaz` written out, so the mode never rises silently.
- Swarm rounds and the judge get job records too.

## 0.116.0 — 2026-12-19

- `devret`: a CLI's tokens, passwords and keys no longer reach another CLI. Each CLI keeps its own login.
  Secret-looking variables reach only their owner: Claude gets `CLAUDE_*`/`ANTHROPIC_*`, Codex `OPENAI_*`,
  agy `GEMINI_*`, OpenCode its own and provider API keys. GitHub tokens reach none.
  Before this, OpenCode/OpenChamber server passwords and the Claude OAuth token reached every delegated CLI.
- Timeout keeps the mode. The resume command no longer drops a `yaz` job to `oku`.
- New Claude sessions get their session ID up front (`--session-id`), so an early interrupt can still be resumed.
- The timeout message says the task was not finished and must be given again when resuming.

## 0.115.0 — 2026-12-19

- Compaction headroom is now 60% instead of 75% when large and small model windows are both configured.
  At 75%, 256K models compacted at ~65K and subagents compacted every 5–14 requests.
  Now 256K compacts at ~105K and 1M at ~400K.
- Background compaction uses the V2 key `compaction.background` and stays on (V2 default).
  The old `experimental.background_compaction` key had no effect in V2 and is removed.
- The doctor reports headroom that compacts small windows too early.
- Settings version 2: the session-start hook applies the new values without waiting.

## 0.114.0 — 2026-12-19

- Share user MCP definitions and portable skills with Codex and configured Hermes profiles.
  Disabled servers stay disabled on import. Existing local choices are preserved.
  OAuth endpoints can be shared without copying the account or client secrets.
- Report skipped entries, differences and unreadable settings in the sync summary.

## 0.113.1 — 2026-12-19

Live test of 0.113.0 with all four CLIs. Results:

- **One-shot handoffs:** all 12 directions worked (each of the 4 CLIs to each of the other 3, 4–12 s each).
- **Swarm from Claude Code** (`--to hepsi --tur 2 --hakem codex`): 3/3 agents finished both rounds. The Codex judge
  checked AGENTS.md itself and corrected one agent's wrong critique of the others.
- **Swarms from Codex, OpenCode and agy at the same time** (9 child CLIs at once): all 3/3. There were no lock
  errors and no lost records, and `doctor` stayed clean.
- **Codex sandbox escape attempt:** the allowed `devret` command with `&& touch ~/file` appended stayed in the
  sandbox, and the file was not created.

Fix:

- **OpenCode 2.6.x model name:** the session export now carries the model on its messages, not in `info`. The
  model that ran is read from either place again; it was shown as `?`.

## 0.113.0 — 2026-12-19

All four CLIs (Claude Code, OpenCode, agy, Codex) can now hand work to each other, one at a time or as a swarm.
Built together with Codex (GPT-6.3-Astra, high effort), which reviewed the change seven times; every blocking
finding it made was checked and fixed.

- **Codex as a target:** `bellek devret --to codex` runs `codex exec --json`: `oku` uses a read-only sandbox, `yaz`
  uses workspace-write. The model, effort and sandbox that actually ran are read from Codex's session file. If the
  sandbox does not match the mode, or Codex gives no final answer, the handoff counts as failed.
- **Codex as a caller:** the Codex sandbox blocks network and the home directory, so a handoff from Codex used to
  time out. The installer now writes `.codex/rules/bellek.rules`. With it, only
  `<vault>/bellek devret --mode oku …` runs outside the sandbox without a question; `--mode yaz` stays in the
  sandbox. From Codex, the engine also refuses a repeated `--mode`, `--review --test`, and any working directory
  other than the vault root.
- **Swarm:** `--to claude,codex` or `--to hepsi` (every installed CLI except the caller) sends the same task to
  several CLIs in parallel. A swarm is read-only, and each answer is saved as its own record. `--tur 2`: each agent
  sees the others' answers and corrects its own in the same session. `--hakem <cli>`: one fresh read-only session
  merges the answers. Per-target models: `--model claude=haiku,codex=gpt-6.3-astra`.
- **`--efor`** sets the thinking level for every CLI (`--effort`, `model_reasoning_effort`, or the OpenCode model
  variant).

## 0.112.1 — 2026-12-19

Live test of 0.112.0 in all four CLIs (Claude Code, OpenCode, agy, Codex): a Telegram approval and a code typed
while the agent waited both ran the command, in every CLI. Two fixes from what was seen:

- **A finished request is remembered for 10 minutes.** After the wait caught the typed code and ran the command,
  Codex and OpenCode also ran `iste --kod` and were told "no pending request, run the command directly", which could
  lead a model to try again. Now a second `--kod` or `--onay-bekle` call for the same request says it was already
  approved and run, and exits 0 without running anything. A new gate stop for the same command starts a new request.
- **The code must be shown as visible reply text before waiting.** Claude Code's model wrote it only in its thinking,
  and agy started waiting before showing it; the instruction now says so explicitly.

## 0.112.0 — 2026-12-19

One way to wait for an approval, the same in every agent CLI (S-167, addendum 6).

- **The agent waits in the foreground instead of in the background.** Codex does not wake the agent when a background
  command ends (measured live), so an approval on Telegram ran the command but the agent only noticed when you wrote
  again. Now, after showing you the code, the agent runs `bellek iste --onay-bekle …` in the foreground: one run waits
  up to 50 seconds (under every CLI's command time limit); exit 0 = approved and done, exit 3 = not yet, run it again
  (up to 10 minutes), exit 2 = the request is closed. Engine approvals (`otonom ac`, `yetki`, commit…) wait the same
  way with `BELLEK_ONAY_BEKLE=1` in front.
- **A code you type while the agent waits is accepted too.** The wait reads your own messages in that session (the
  CLI's record) and compares every 4-digit number with the request's salted hash; a model's message, another session
  or a wrong number does not count, and it uses no try. Whether a CLI records a message typed during a running turn
  is not measured yet; if not, stop the turn and type the code (the agent then runs `iste --kod`).
- Codex measured live (0.179.0): `~/.codex/history.jsonl` matches the expected format; gate, typed code and Telegram
  approval work.

## 0.111.3 — 2026-12-19

- **Vault sync no longer stops when `log/counters.jsonl` passes 1 MiB.** Every version of the file went over the
  privacy scan's 1 MiB per-blob cap, the scan stayed partial and the automatic sync refused to push (26 failures in a
  row, measured; no secret was found). For append-only logs (`log/*.jsonl`) the scan now reads the largest outgoing
  version under its own cap (`gizlilik_max_log_bytes`, 16 MiB) and skips older versions only after checking that each
  one is a byte prefix of it; a rewritten older version is still scanned, or the scan stays partial.

## 0.111.2 — 2026-12-19

- One approval standard for every CLI, checked side by side: agy now binds the code to its conversation
  (`conversationId`) like Claude Code, OpenCode and Codex bind theirs; a code typed in another agy conversation does
  not count.
- The engine's own approvals (`otonom ac`, `yetki`, commit…) now recognise agy by `ANTIGRAVITY_CONVERSATION_ID`, the
  variable agy really sets in its shell; before, agy was looked up by an unmeasured variable and could get no code.
- `docs/RESIDUAL-RISK.md`: a table of each CLI's record, session binding, detection and what was measured live.

## 0.111.1 — 2026-12-19

- **agy: a code you typed is accepted without agy's own "Run this command?" prompt.** agy runs commands in its
  sandbox, which cannot read agy's history file outside the workspace, so bellek could not see that you typed the
  code; the agent then asked to bypass the sandbox and agy asked you again (measured live). The hook, which runs
  outside the sandbox, now checks the code against your own message when it sees `bellek iste --kod NNNN` or
  `BELLEK_ONAY_KODU=NNNN`, and marks the pending request; the engine accepts that mark. Same for every CLI. A wrong
  code or one you did not type marks nothing.
- agy keeps "always allow" grants only in global files (`~/.gemini/...`); no vault-level grant is added.

## 0.111.0 — 2026-12-19

One approval method for every agent CLI (S-167, addendum 3).

- **The approval code is shown in the message text in every CLI** (Claude Code, OpenCode, agy, Codex); the model sees
  it too. Claude Code's hidden hook message is no longer used: a Claude Code update could change it, plain text works
  in every version.
- **Approval depends on you typing the code yourself.** bellek accepts it only if it appears in your own message,
  recorded by the CLI after the code was issued: Claude Code and agy `history.jsonl`, OpenCode `opencode.db`, Codex
  `history.jsonl` (Codex format not measured live). If the record cannot be read, the code is refused; Telegram and
  your own terminal remain. Hermes has no known record and gets no code.
- Engine approvals (`yetki`, `otonom ac`, commit, proposals, GitHub setup) use the same method: the code is in the
  error message; the agent reruns with `BELLEK_ONAY_KODU=<code>` after you typed it.
- Removed: the Claude PostToolUse(Bash) code hook (`--yalniz-kod`; an old entry does nothing until `update` removes it)
  and the shell rule that blocked commands naming the pending-code files.
- The gate message tells the agent that the background Telegram waiter closes by itself.

## 0.110.0 — 2026-12-19

Approval code in OpenCode (S-167, addendum).

- **OpenCode shows the approval code in the chat.** OpenCode has no channel that hides it from the model, so the model
  sees the code too. Approval therefore depends on **you typing it**: bellek accepts the code only if it appears in your
  own message in that OpenCode session, sent after the code was issued. It reads OpenCode's database read-only
  (`~/.local/share/opencode/opencode.db`, `session_message`). The model's messages, other sessions and older messages do
  not count. If the database cannot be read, the code is refused and Telegram remains.
- Telegram still works in parallel: whichever comes first wins.

## 0.109.1 — 2026-12-19

Fixes from the first live test of the on-screen code (S-167).

- **Telegram approval continues on its own:** the gate now tells the agent to start
  `bellek iste --onay-bekle -- <command>` in the background. It runs the command as soon as you approve on Telegram, and
  the agent wakes up by itself; before, you had to tell the agent you had approved.
- **Exact command in the gate message:** the command is given as one quoted argument to copy as is. Split into words,
  it did not match the pending request (live failure).
- Removed options (`--gun`, `--bekle`, …) are no longer stripped from the command after `--` (`bellek iste -- grep --gun`).

## 0.109.0 — 2026-12-19

Simplification, part 6 (S-167): approval without a desktop window.

- **Desktop approval window removed** (kdialog/zenity). It did not work on every distribution and blocked SSH or other
  remote sessions.
- **On-screen approval code (Claude Code):** when an approval is needed, bellek shows you a random 4-digit code through
  a hook `systemMessage`. It reaches your screen, not the model (measured: PreToolUse and PostToolUse, also after
  resume). Type the code into the chat; the agent reruns the command with `bellek iste --kod <code>` (gate path) or with
  `BELLEK_ONAY_KODU=<code>` in front (engine approvals: `yetki`, `otonom ac`, commit, proposals, GitHub setup). Bound to
  the command and folder, single use, 10 minutes, 3 wrong codes cancel it, only a salted hash stays on disk.
- **Telegram in parallel:** if remote approval is set up, the same request is also asked on Telegram; whichever answer
  comes first wins.
- **Your own terminal** (SSH included) prints the question with a random 4-digit code; typing the code approves,
  anything else refuses.
- A new light hook (`hook --yalniz-kod`, Claude PostToolUse on Bash, ~30 ms) shows pending codes; run `update` to
  install it. Other hosts (Codex, OpenCode, agy, Hermes) get no on-screen code (not measured): Telegram or your own
  terminal.

## 0.108.0 — 2026-12-19

Simplification, part 5 (S-166): a lighter approval layer.

- **Shadow mode removed:** the four shell classes (secret exfiltration, irreversible deletion, sending vault content out,
  payment) are plain rules that always apply. The per-class `shadow | enforce | off` table (`policy.json`
  `kabuk_siniflari`), the `would_block` counter and `bellek gate --golge` are gone; all four classes had been enforced
  since 0.95. An old `kabuk_siniflari` entry is ignored and cannot turn a class off. `--golge`/`--gun` are accepted and
  ignored.
- **Autonomous mode has one level:** it runs one-tap jobs without asking; PIN-level jobs (very dangerous or
  irreversible) are always asked. The `pin` level and its Telegram notice were removed; an old `"otonom": "pin"` counts
  as one-tap, and `otonom ac --pin` is accepted and ignored.
- **Scratch folders:** a `tmp/` folder inside any project (not only the projects root) is free to delete, as AGENTS.md
  says. The real path must stay under the projects root.

## 0.107.0 — 2026-12-19

Simplification, part 4 (S-165): bellek works only where you open a CLI in the vault; fewer stops, fewer commands.

- **Global bridges removed:** bellek no longer writes hooks into your user settings (`~/.claude/settings.json`,
  `~/.codex/hooks.json`, the OpenCode user plugin, `~/.gemini/config/hooks.json`). Hooks live only in the vault, so
  memory and the shell gate are active only in sessions opened in the vault folder. `setup` and `update` remove the old
  global entries bellek wrote (only bellek's own entries; a `.bak` copy is kept, a corrupt file is left alone).
  `--global`/`--no-global` are accepted and ignored. Doctor warns if an old entry is still there.
- **Turn end never blocks:** the Stop hook no longer stops a turn for a missing memory record; it commits and syncs.
- **Flexible writes:** `--source-type` and `--ref` are optional (default: the current session, type `tool`). A user
  quote that cannot be verified, or an agent's file quote that is not found, no longer rejects the record: it is written
  with a weaker source (`agent`/`tool`) and a note is printed. An empty `--ref` is still rejected.
- **OpenCode card once per session:** OpenCode keeps instruction entries across compaction and appends every changed
  card as a new message (measured: one session got the card 85 times). The card is now built once per session and
  reused; compaction no longer refetches it. New preferences arrive through per-turn recall.
- **Supersede chains merge by themselves:** the nightly run merges long chains; the doctor shows them as info.
- **Commands removed:** `receipt`, `views`, `export`, `zincir` (calling them prints one line and exits 0).
- **One approval path:** `github kur` and `senkron otomatik --ac` ask once, through the same path as other approvals
  (own terminal, desktop window or Telegram). The detached waiting window and its state file are gone; `--bekle` is
  accepted and ignored.
- **New `bellek zamanla`:** scheduled agent prompts without OpenChamber, using systemd user timers (Linux), Task
  Scheduler (Windows) or launchd (macOS). Runs are headless in the vault, read-only unless `--yaz`, and each result is
  saved as an episode. The job list is per device (`~/.config/bellek/zamanla.json`).
- **Tests:** never touch your real HOME or Telegram (`BELLEK_KOPRU_TEMIZLE=0`, `BELLEK_UZAK_ONAY=0`).

## 0.106.1 — 2026-12-19

- **Update from 0.105.x fixed (S-164):** the old engine's `bellek update` calls the new engine with the installed hosts
  (`install --refresh --host kiro …`); 0.106.0 no longer knew `kiro`, `pi` and `omp`, so the host refresh failed and the
  update was rolled back. These names are now accepted and skipped, and their old files are cleaned up. Emptied host
  folders (`.omp`, `.pi`, `.kiro`) are removed too.

## 0.106.0 — 2026-12-19

Simplification, part 3 (S-163): unused parts removed, voice moved to an optional package.

- **Agent hosts:** Kiro, Pi and OMP support was removed (none of them was ever used). Codex and Hermes stay. `bellek
  update` deletes the hook files bellek wrote for them (`.kiro/hooks/bellek.json`, `.pi/extensions/bellek.ts`,
  `.omp/hooks/pre/bellek.ts`, the `bellek*` skills under `.kiro/skills/`) and commits the deletion; a file without
  bellek's marker is left alone.
- **Voice moved out:** `bellek ses` and the built-in `bellek-ses` skill are now the `ses` package in bellek-extra
  (`ses kur|durum|kaldir`, skill `seslendirme`). Paths are unchanged, so an existing install keeps running and is
  recognised without reinstalling. `bellek update` removes the old skill copy.
- **Personal layer removed:** people, yearly dates and routines (`kisi-<name>` entities, `yillik:`/`hatirlat:` tags,
  the card's "About the user" section and its doctor check) were never used; its 0.04 card share went back to pinned
  notes. Such records are now ordinary `fact` records. `--private` records still stay off the card and the nightly LLM.
- **Commands:** `bellek kullanim` and the old alias `bellek github-yaz` (use `bellek iste`) were removed; calling them
  prints one line and exits 0.
- **Docs:** the old security research, security fix note, brainstorm and design note left the repository (git history,
  e.g. `v0.105.1`).
- **Kept on purpose:** `backup`/`canary` (bellek-servis takes and verifies a daily backup with them), the shadow-mode
  framework (it carries the four enforced shell classes), the detached approval window of `github kur`, Windows support
  (no dead code found; the VC++ helper makes vector search work on a clean Windows 11).

## 0.105.1 — 2026-12-18

- **Sudo gate false alarm fixed (S-162):** text inside Python code (a `print`, a string written to a file) no longer
  counts as a hidden sudo call. Two cases were wrong: a Python heredoc on the same line as another command
  (`sed … && python3 - <<'EOF'`) was not analysed, and `python3 -c "…"` code was never analysed. Python code is now
  parsed and only the subprocesses it really starts (`subprocess`, `os.system`) are checked. Real sudo calls, `bash -c`,
  a heredoc piped to a shell and opaque code (`exec`) are still blocked.

## 0.105.0 — 2026-12-18

Simplification, part 2 (S-161): everything except destructive jobs runs without approval.

- **Autonomous mode:** a one-tap command now passes the agent gate directly; the `bellek iste` step is gone for it
  (counted as `otonom_gecis`). Git operations in the vault still go through bellek. Destructive (PIN-level) and forbidden
  jobs are unchanged.
- **Destructive jobs:** one approval at the desktop or terminal (with a warning); on Telegram the random 4-digit code
  (S-146). The fixed PIN, its root helper and `bellek pin` were removed; `bellek iste` no longer runs root commands (the
  `bellek yetki` sudoers catalog stays). `bellek doctor` names the files of an old helper install, if any are left.
- **Development mode:** the end-of-turn test reminder no longer stops the turn in Claude Code or Codex; it is a note.
- **Shell gate:** the counting-only `sir_okuma` shadow class was removed; sending a secret file out is still asked.
- **Docs:** four old audit documents left the repository (they stay in git history, e.g. `v0.104.1`).

## 0.104.1 — 2026-12-18

- **Removed commands no longer stop the caller (S-160):** `kasa`, `sistem`, `serve`, `import-vault`, `backfill`,
  `advise`, `ders sina`, `skill denetle` and `karar sina` print one line (removed in 0.104.0, nothing done, what to use
  instead) and exit 0, so an old script or agent keeps going. `--sistem-kontrol` is ignored with a note.
- **Typos:** an unknown command now names the closest one (`recal` → `./bellek recall`); it still exits 2.

## 0.104.0 — 2026-12-18

Simplification, part 1: nine unused parts removed (S-159). Records and settings are untouched.

- **Removed commands:** `kasa` (moving the vault folder), `sistem` (hardware/GPU check and its card note), `serve` (local
  HTTP server), `ders sina` (lesson exam), `skill denetle` (skill drift), `karar sina` with the `bellek-karar` skill and the
  config-file note (decision gate), `import-vault`, `backfill`, `advise`, and `prefs --sistem-kontrol`.
- **Kept:** `ders denetle`, `karar denetle`, `devret --review`, and the vault protections (the vault never syncs to a
  public engine repository; a repository that looks like a vault is not pushed to a public remote).
- **Old `~/bellek` vaults** keep working in place and are no longer moved to `~/bellek-vault`.
- Updating deletes the installed `bellek-karar` skill file.

## 0.103.0 — 2026-12-18

Autonomous by default; only irreversible work asks (S-158).

- **New vaults start in autonomous mode:** one-tap jobs run without asking. `setup --otonom kapali` or
  `bellek otonom kapat` brings the questions back. Existing vaults keep their setting.
- **Now asked:** deleting a single file outside the project folder, bulk deletes in a database (`DROP TABLE`, `TRUNCATE`,
  `DELETE` without a condition, `FLUSHALL`), and publishing a package (`npm publish`, `twine upload`, `cargo publish`).
- **Never asked:** deleting temporary and test files, files git can restore, and files inside the project folder.

## 0.102.0 — 2026-12-18

Fewer questions for harmless deletes, a question for the irreversible ones (S-157).

- **Throwaway folders need no approval.** Anything under the projects folder's `tmp/` can be deleted freely, git copies
  included. Agents are told to put trials and copies there.
- **Deletes with an unknown target now need the strict approval.** `rm -rf "$X"` was a one-tap task, so autonomous mode ran
  it without asking. Writing the full path gets it re-evaluated.
- **Recursive deletes on another machine are recognised.** `ssh host 'rm -rf /srv'` (also as a here-document) and raw device
  writes ask for approval; the remote `/tmp` does not.

## 0.101.0 — 2026-12-17

- **Card rule summaries can use their own, faster model (S-156).** `bellek gece ozet-model <cli>:<model>` selects it for
  this device after a trial call; `-` goes back to the nightly model. All other nightly decisions keep their model.
- `agy` (Antigravity) is accepted here only, and only when you select it: Google does not support calling it from other
  tools on consumer plans, so unattended use may put the account at risk. It runs sandboxed in read-only plan mode.
- Choosing another model gives groups that timed out before a fresh start.

## 0.100.1 — 2026-12-17

- **Fixed: a remote approval request could leave the whole process with a broken file mask (S-155).** The request briefly
  set the process-wide umask; two requests opened at the same moment in different threads could make it permanent, and
  new folders then could not be written. The socket now gets its private mode directly, in the vector server too.
- A rule summary that does not finish in time no longer marks the whole nightly run as failed. The rules stay on the card
  in full, and after two attempts the group is left alone until one of its rules changes.

## 0.100.0 — 2026-12-17

The session card no longer loses your rules when it fills up (S-154).

- **Related rules are merged on the card automatically, meaning preserved.** When the card is full or nearly full, the
  nightly LLM run writes one short line for closely related rules of yours. A summary is used only if a second call finds
  nothing lost or added, a third confirms the same behaviour, and every number, flag, path, code and proper name is still
  there. Your records are never changed: the summary only replaces their lines on the card, `bellek show` and search give
  the originals, and the originals return at once when one of them changes.
- **The card expands by itself.** A rule that still does not fit arrives in full with your first message of the session.
  `bellek doctor` warns only when even that is not enough.
- `bellek card --ozet` lists the summaries with their originals; `bellek card --ozet-sil <id>` drops one for good.
  `"kart_ozet": false` in `prefs.json` turns merging off. Without the nightly LLM run only the expansion applies.

## 0.99.1 — 2026-12-17

- **The reply-language rule is no longer printed twice on the session card (S-153).** Its full text is already the card's
  first line; the second copy took space from other rules and, when it did not fit, was counted as a missing rule.
- **The project line shows the newest version when a project has several clones.** It used to take the first registered
  folder, so an old development clone could hide the current release.
- **A topic assignment can be undone.** `bellek konu ata <id> --konu -` (or moving a record back to an earlier topic) did
  nothing, because the superseded record with the same content was taken for a duplicate.

## 0.99.0 — 2026-12-17

- **A fixed problem leaves `bellek doctor` at once (S-152).** Failed vault commits and fail-open events used to stay as
  warnings for seven days even after the cause was gone. A nightly LLM failure now closes by itself once a later full
  nightly run finishes cleanly. Others are closed with evidence: `bellek hata cozuldu git_fail --kanit "<measurement>"`
  or `bellek hata cozuldu failopen:<place> --kanit "..."`. Nothing is deleted from the counters, the evidence is kept in
  `log/counters.jsonl`, and a new event opens the warning again.

## 0.98.0 — 2026-12-17

Autonomous mode: bellek can run without anyone pressing Approve (remote server over SSH, the agent CLI's own remote mode,
Telegram, your own agent).

- **`bellek otonom ac [--pin] | kapat | durum`.** One setting in `policy.json` (`"otonom": "dugme"` or `"pin"`). While on,
  every approval question at that level (`bellek iste`, commit approval, proposals, device and GitHub setup, root catalog
  actions) is answered yes without a window, terminal or Telegram message, so headless servers no longer fail with
  "no approval channel". Off by default; turning it off needs no approval.
- **Turning it on.** From your own terminal (SSH counts) it is immediate; from an agent session it is asked once at PIN
  level. `bellek setup --otonom dugme|pin` turns it on at install (new vault, or your own terminal).
- **Trail.** Each auto-approval is counted as `otonom_onay` (secrets masked) and listed by `bellek otonom durum`;
  PIN-level ones are sent to Telegram as a notice when remote approval is set up. `bellek doctor` shows an info line
  while it is on. The gate message tells the agent the job runs at once.
- **Unchanged:** forbidden jobs (`yasak`, e.g. pushing the vault with `git push`), root through the PIN helper, and the
  terminal-only setup of `pin` and `uzak-onay`.
- **The vault is pushed only to its own repository (S-151).** The repository the vault is pushed to is pinned on the
  first push, and every push compares it with where git would actually go (`insteadOf`/`pushInsteadOf` applied). A
  different target is refused with the reason, without a question: changing the remote in `.git/config`, a redirect in
  `~/.gitconfig`, or a local `core.sshCommand`/`core.gitProxy` no longer moves the vault elsewhere, in autonomous `pin`
  mode too. To move the vault on purpose, run `bellek senkron hedef --sabitle` or `bellek git remote <url>` in your own
  terminal; `bellek senkron hedef` shows the pinned and current target.
- **Vault sync ignores git settings given through the environment.** Fetch and push read git configuration only from the
  vault's `.git/config` and your real home directory: `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`,
  `XDG_CONFIG_HOME`, `HOME`, `GIT_SSH_COMMAND`, `GIT_SSH`, `GIT_PROXY_COMMAND` and `GIT_SSL_NO_VERIFY` no longer apply to
  it. If you chose your ssh key with `GIT_SSH_COMMAND`, move it to `core.sshCommand` in `~/.gitconfig` or to
  `~/.ssh/config`.

## 0.97.0 — 2026-12-17

Fewer stops for the agent.

- **Turn-end tamper warning no longer blocks the turn.** A note changed outside `./bellek` (or a secret found in the
  vault) is now reported once as a non-blocking note (Claude Code/Codex `systemMessage`, agy and OpenCode next-turn
  context) instead of `decision: block`. The suspect path is still kept out of the commit and still shows in
  `bellek doctor`; undo stays `./bellek commit --geri-al <path>`.
- **Decision gate can be turned off completely.** With `"karar_kapisi": false` in `prefs.json`,
  `./bellek install --refresh` drops the trigger line from the `AGENTS.md` block and writes a short "off" text in place
  of the `bellek-karar` skill. Removing the entry and refreshing again restores both.

## 0.96.0 — 2026-12-17

Installed extra packages now update themselves, by default, with no command left for you to run.

- **`bellek extra otomatik`** (run by the bellek-servis timer, never by a hook): for each package installed with
  `bellek extra kur`, if the catalog's stable `X.Y.Z` is numerically higher than the installed one, the package is updated.
  Equal, older, pre-release (`1.2.0-rc1`) and malformed versions are ignored. Copies that contain `.git` (development
  copies) and folders `kur` never recorded are never touched.
- **Safe apply.** Only the files about to be overwritten are backed up (`.bellek/extra/yedek/<ad>`); every copied file is
  verified byte for byte. Any copy or verification failure restores the previous files automatically.
- **Services.** A user service whose `WorkingDirectory` is inside the package is restarted and checked twice; if it does
  not come up, files and service return to the previous version. For `telegram-yonlendirici` the update is postponed while
  the job-tracking state (`durum.json`) is unreadable.
- **Notices.** One short message per package and version (success or failure), queued by bellek-servis for Telegram.
  Failures retry after 1 h, at most 3 times per version. No network: silent skip, tried again next round.
- **Default on**, from first install and on existing installs. Off: `"extra_otomatik": false` in
  `~/.config/bellek/guncelleme.json`, or `BELLEK_EXTRA=0` / `BELLEK_GUNCELLEME=0`.
- `kurulu.json` now records `{hedef, surum}` per package (the old `{ad: hedef}` form is still read; copies recorded without a
  version are not auto-updated until reinstalled with `kur --guncelle`).
- Needs a human: OpenChamber plug-in packages load when OpenChamber restarts; that restart is left to you.

## 0.95.0 — 2026-12-16

Routine automation is on by default, from first install, with no commands left for you to run by hand.

- **Vault push without a terminal.** `bellek sync` from an agent, timer or service now pushes through the automatic path
  (private-repo check, fast-forward only, never force). The interactive-terminal requirement is gone. A conflict with the
  remote is an explicit error; a missing credential or unreachable remote shows in `bellek senkron durum` and
  `bellek doctor` and never breaks the work.
- **`senkron.otomatik` defaults to on.** A missing entry in `policy.json` now means on (fresh installs and existing vaults);
  only an explicit `false` (`bellek senkron otomatik --kapat`) turns it off. An unreadable policy still fails closed.
  `--no-push` still skips the push.
- **Extra-package catalog refreshes itself.** `bellek extra liste/ara/goster` refresh a missing or >1 h old catalog; without
  network they use the cache and say so. Setup, `bellek update` and `bellek guncelleme uygula` pull the catalog too.
  No more stale versions such as 0.8.0 shown from an old cache. `BELLEK_EXTRA=0` opts out.
- Fix: `H-87745eb2` (NameError in `cli/setup`) came from an intermediate build of this change (missing import) and is fixed
  with a regression test.
- Not automated (needs a human): BotFather token, Telegram `/start`, device-lead approval in your own terminal. Updating
  installed extra packages is not automated yet (proposal: separate change).

## 0.94.0 — 2026-12-16

On Telegram, jobs that need the PIN now ask for a random 4-digit code instead, so you do not have to set a PIN (S-146).
Update telegram-yonlendirici to 0.10.0; an older router must not be paired with this engine.

- **PIN-level jobs on Telegram: ✅ Onayla, then a random 4-digit code in the same chat.** Type the same digits into the
  chat or tap them on the keypad under the code. The code is new for every request, works once, lives 5 minutes, and is
  tied to that request and chat. 3 wrong codes (typed and keypad together) cancel the request; Onayla again does not
  renew the code or the tries. The comparison is constant-time.
- **The agent never sees the code.** bellek sends it itself, only to your chat. It is not in the agent's output, the request
  file, the socket answer, the audit or any memory record, and the code message is edited when the request closes.
- **Fail closed.** If Telegram cannot be reached, nothing is approved: without a desktop window or terminal the agent gets
  an error instead of waiting. The Onayla button alone never approves a PIN-level job, and a PIN is no longer required
  (`bellek pin kur` stays optional for the desktop window and terminal).
- A root command through `bellek iste` still needs the real PIN helper, so it is asked at the computer only.
- The desktop warning for a missing PIN now says Telegram will ask for a code instead of telling you to set a PIN.
- Known limit: the code proves access to your Telegram chat, not a secret. See docs/uzak-onay.md and OC-2 in
  docs/RESIDUAL-RISK.md.

## 0.93.1 — 2026-12-15

Security fixes in the approval path:

- The test command of `bellek devret --review --test "<command>"` runs in a shell, but the gate did not look inside it:
  `--test "rm -rf notes"` ran without asking, while `rm -rf notes` on its own was caught. The gate now checks it like
  any `bash -c` code, in the folder given by `--dir` or `--cwd`, at the same approval level as the command written alone.

## 0.93.0 — 2026-12-14

Fewer interruptions, and a real PIN for the few jobs that cannot be undone (S-144).

- **Three approval levels, the same in OpenCode, Claude Code, agy and on Telegram.** Most work needs no approval,
  reversible but far-reaching jobs take one tap, and irreversible ones take your PIN. The table is in
  docs/uzak-onay.md. Out of 66 commands the gate had refused in a week, 49 now run without asking, 11 take one tap and 6
  take the PIN. Of all 6,672 shell commands of that week, 99.6% run without asking.
- **`bellek iste --neden "<why>" -- <command>`: the agent asks instead of handing you a command to paste.** You answer
  on screen, in your terminal or on Telegram; bellek runs exactly what it showed, once. `github-yaz` still works as the
  old name.
- **`bellek pin kur` sets a PIN (6 to 12 digits).** It is checked by a root-owned helper that counts attempts, so an
  agent cannot read or guess it. On Telegram you enter it on a button keypad, never as a message. The 4-digit code of
  0.91 and 0.92 is gone.
- **Action needed for root, device-role and force-push approvals from Telegram:** update telegram-yonlendirici to 0.9.0
  and run `./bellek pin kur` once in your own terminal. Until then those jobs can only be approved at the computer;
  one-tap approvals keep working with router 0.8.0.
- **A plain `git push` to your own GitHub account is no longer asked about;** the secret scan still runs. A push to
  another account takes one tap. `"onaysiz_yayin": ["owner/repo"]` in `policy.json` lets the agent publish releases of
  those repositories without asking.
- `commit --onayla`, proposal decisions and device settings can now be requested by the agent; you decide with one tap.
- **`commit --onayla` can close a finding on a note that is already committed.** Before, no command could.
- **The gate no longer refuses commands that only read or only mention something:** `git fetch`, `git branch -r`, text in
  a heredoc, Python code that names a path.

- **A topic with many rules no longer crowds out the search (S-145).** When your message named such a topic, its newest
  rules filled the whole memory note and the search often had no room left. Topics now take at most two thirds of it, and
  of a crowded topic only the rules related to your message arrive. On 45 labelled real messages, a right record was
  among the first five in 18 of 22 cases (14 before) and unrelated records fell from 87% to 81%. In one case the only
  related record no longer arrived.

Security fixes in the approval path:

- Shortened git options (`git push --del`, `--mir`, `--forc`) were not recognised as delete, mirror and force pushes.
- A long command was silently cut in the approval message. It is now split into several messages or refused.
- With `GH_REPO` set, the approval showed a different repository from the one that would be written to.
- Commits made while an approval was waiting could be pushed with it. The approved commits are now pinned.
- The delete check missed `rm -rf` after a command substitution on the same line.
- A root command can no longer run a script, program or working directory that the agent can change after you approve.
- A command after `$(…);` on the same line was invisible to the gate: `T=$(date); git push --force` passed unasked.
- A `gh` write can no longer carry a secret file or a vault file, also through a pipe or `$(…)`. When another command in
  the same script reads such a file or runs `bellek recall`, the write takes one tap.
- `gh` writes the gate did not know (issues, labels, new subcommands) passed unasked. Only known reads pass now;
  reversible work in your own repositories still needs no approval.
- Deletes through `xargs`, `rsync --delete`, `{a,b}` patterns and Python or Node code are now recognised.
- A push to a remote with several push addresses is checked against all of them, and hidden characters in a command are
  shown in the approval text.
- Sending a secret file or vault content out, recursive deletes outside the project, and payment commands are now asked
  about by default instead of only being logged.

## 0.92.0 — 2026-12-14

- **An agent can ask you on Telegram to write to GitHub (S-143).** The shell gate still blocks an agent's GitHub writes
  (`gh release create`, `gh repo delete`, writing `gh api` calls…). When remote approval is on, the block message now
  tells the agent to ask instead: `./bellek github-yaz --neden "<why>" -- <the same command>`. bellek shows you the
  exact command, the repository and the reason on Telegram (and on screen if you are at the PC; the first answer wins)
  and runs the command once, without a shell, only after you approve. Releases (`gh release create|upload|edit`), plain
  `git push` and `gh workflow run` take the Onayla button; force pushes, deletes, `gh repo create|edit|rename|delete`
  and writing `gh api` calls also need the 4-digit code. Account and secret commands (`gh auth`, `secret`, `ssh-key`,
  `gist`…) are never offered. A command that names a secret file or a vault path is refused before asking, and
  `git push` still goes through the push gate's secret scan.
- **With remote approval on, a force/delete `git push` to GitHub from the agent's shell is blocked** and routed to the
  same Telegram approval with the code. Plain pushes and pushes to non-GitHub remotes are unchanged.
- With remote approval off nothing changes: the agent gives you the command to run yourself.
- The README (English and Turkish) has a short section on remote approval from Telegram, linking docs/uzak-onay.md.

## 0.91.0 — 2026-12-14

Remote approval no longer asks for a PIN (S-142). Update the Telegram router to 0.8.0, then run
`./bellek uzak-onay kur` once more in your own terminal; until then remote approval is off.

- **Simple approvals take one button.** GitHub backup, auto-sync and a Telegram `commit --onayla` are approved with
  ✅ Onayla alone.
- **Root actions and device roles take the button and a 4-digit code.** After Onayla, bellek sends a random 4-digit
  code to the same chat; typing the same digits approves that one action. 3 wrong codes burn the request, the code is
  sent at most 3 times, and 5 failures in 15 minutes lock the channel for 15 minutes. Root is still granted only for
  the fixed catalog action being approved.
- **bellek sends the Telegram message itself.** The approval key lives only inside the buttons, never on disk or on the
  socket, so a process running as the user cannot approve its own request. The message is edited with the result.
- `kur` reads the bot token from the router's token file (or asks for it, hidden) and no longer asks for a PIN.
  `durum` warns when the installed settings are from the PIN version.
- The code proves access to the Telegram chat, not knowledge of a secret: anyone holding your unlocked Telegram can
  approve. See docs/uzak-onay.tr.md.

## 0.90.0 — 2026-12-14

- **`./bellek uzak-onay kur` offers the Telegram chats it already knows.** Without `--sohbet` it lists the chat the
  Telegram router is paired with and the chats in the current or the old 0.87–0.88 settings, numbered; you pick by
  number (Enter takes the first), several with commas, or still type a chat id. The list is only a suggestion: nothing
  is allowed until you choose it in your own terminal, and the PIN and sudo steps are unchanged.
- The setup message now names Telegram router 0.7.1 or later, which reads the `/etc` settings of 0.89.0.

## 0.89.0 — 2026-12-14

Remote approval now trusts only a root-owned settings file (S-141). If you enabled it with 0.87 or 0.88, run
`./bellek uzak-onay kur` once more in your own terminal; until then it is off.

- **Security: an agent could approve its own requests through remote approval (S-141).** The location of the settings
  file followed `BELLEK_UZAK_ONAY_AYAR`, `XDG_CONFIG_HOME` and `HOME`, so a process running as the user could point the
  engine at settings with its own PIN and answer the request itself, including `yetki calistir`, even when the feature
  had never been enabled. The settings now live in `/etc/bellek-uzak-onay.json`, the location is fixed, and a file that
  is missing, not owned by root, writable by others or a symbolic link means the feature is off. `kur` and `kapat` ask
  for your sudo password. The queue folder no longer follows the environment either.
- **A Telegram `commit --onayla` is refused when the settings file exists but is not trusted,** or when a Linux process
  runs in a separate user namespace where the file could be hidden, instead of falling back to the single-button
  channel.
- **The remote approval PIN needs at least 12 characters with letters and digits.**

## 0.88.1 — 2026-12-14

The assistant session no longer collects memory records for job results relayed by the Telegram bot, and the test
fixtures use neutral sample text and paths so that the publish privacy check passes.

- **A job result relayed by the Telegram bot gets no per-turn records.** `telegram-yonlendirici` sends job results to
  the assistant session as prompts, so each one pulled in records matched against the report text and they piled up in
  the context. A prompt that starts with the bot's exact header line now gets none; the card, the rules and the shell
  gate are unchanged, and a user message that only mentions or quotes that line keeps its records.

## 0.88.0 — 2026-12-13

Agents can undo a commit made outside the engine with `bellek commit --geri-al` (S-140), and a commit attempted in a
sandbox that mounts `.git` read-only is postponed instead of being counted as a git failure.

- **A commit from a sandbox with a read-only `.git` is postponed, not counted as a failure.** Some agent sandboxes
  mount `.git` read-only. The engine wrote the note, the commit failed and was counted as a git error. The change now
  stays in the working tree and the next commit outside the sandbox records it.

- **Agents can undo a commit made outside the engine without loosening the shell gate (S-140).** When a note or a
  protected file was changed in a `git commit` made outside the engine, doctor reported "motor dışı commit" and D14,
  and the Stop hook and doctor told the agent to run `git revert` or `git checkout`, which the shell gate blocks.
  `bellek commit --geri-al <path>` now also handles a committed change: the path goes back to its trusted content (a
  note to the version that matches its logged hash, a protected file to the trusted base), a `geri_al` line is added
  to the log and the engine commits it. History is not rewritten. Only paths doctor flags are touched; the log, the
  `taban` record and paths changed by more than one commit since the trusted base are refused. A half-finished
  `git revert` of the flagged commit is aborted first; any other one is left alone. Doctor now reports a
  half-finished revert, and the gate's refusal of `git revert` and `--onayla` on a note point to `--geri-al`.

## 0.87.0 — 2026-12-13

Fixes from a security audit (symbolic links from other devices, sync remotes, secret masking, the vector socket
folder, device backup restore), on-screen approvals from Telegram (S-139), shorter supersede chains (S-138), search
by the other common name of a thing (S-137), faster large vaults with the same results, Windows and macOS fixes, and
new coverage tests.

- **The Hermes plugin keeps the turn when the hook returns odd output.** If the hook's context came back as
  something other than text, joining the parts failed and the Hermes turn raised an error. Such output is now
  treated as no context. The plugin had no tests before; it now has.

- **Restoring a device backup stays inside the home folder.** A device package comes from another device through
  the shared vault. Its list of symbolic links to recreate was followed as written, so a package could place a
  link outside the home folder (an absolute path or one climbing out with `..`). Such links are now skipped and
  listed. A project file at the wrong depth in the package no longer stops the restore half way.

- **GitHub error messages hide both tokens even when one contains the other.** When `GITHUB_TOKEN` and `GH_TOKEN`
  held different values and the shorter was part of the longer, removing the shorter first left the rest of the
  longer token in the message. The longer value is now removed first. A GitHub remote whose owner or repository
  is `.` or `..` is no longer read as a repository name.

- **`bellek gizlilik --temizle` no longer changes lines it does not mask.** When history was rewritten to mask a
  secret in a `log/*.jsonl` file, a line elsewhere in the file with bytes that are not UTF-8 came back with those
  bytes replaced, a JSON line holding a Unicode line separator (U+2028) was split and its line number reported one
  too high, and a line ending in a bare `\r` lost its line break when masked. Lines are now split on line breaks
  only, unchanged lines keep their exact bytes and masked lines keep their line ending.

- **A sync remote that looks like an ssh option is refused.** The scp-style remote form (`user@host:path`) accepted a
  user or host starting with `-`, which ssh could read as an option. Such remotes, and hosts containing spaces or
  `/`, are now refused when a remote is set.

- **Masking a private key now hides its body too.** The secret scanner masked only the `-----BEGIN … PRIVATE
  KEY-----` header line, so the base64 key body stayed in masked text (job output, notes, reports). The whole block
  up to its END line is now masked; when the END line was cut off, the base64 lines after the header are masked and
  ordinary text after them is kept.

- **A device job dated in the future no longer waits for ever.** A job record whose creation time lay far ahead
  kept the "waiting" state for years, which defeated the 24-hour / 14-day limit. A job created more than one hour
  (allowed clock drift between devices) after the running device's time is now refused.

- **New tests for the device job box and the secret scan.** Duration parsing, timeout checks, run-once rule,
  foreign result files, broken local permission files, mask idempotence and the commit scan's name and added-line
  rules are now covered.

- **On-screen approvals can be given from Telegram in two steps (S-139).** `bellek uzak-onay kur`, run by the user
  in their own terminal, turns it on (off by default). Every question the desktop dialog or terminal asks (sudo
  actions, GitHub backup, auto-sync, device roles) and a Telegram-button `commit --onayla` then also reaches
  Telegram: a button with the request summary, then a PIN that bellek verifies (scrypt; never stored in plain text).
  First answer wins. Requests are single-use, short-lived and bound to a digest of their content; wrong PINs are
  limited and audited. Without a desktop or terminal, Telegram alone asks. Needs telegram-yonlendirici 0.7.0.
  See `docs/uzak-onay.tr.md`.

- **Security hardening from an audit.** Symbolic links that reach the vault from another device are no longer
  followed: sync stops before merging a new link, and device jobs refuse a job folder that holds one. The vector
  server no longer uses a runtime folder that other users can write to. Text files saved as UTF-16
  (the Windows PowerShell 5.1 default) are now checked by the secret scan before commit. Restoring a device backup
  no longer passes a stored remote address or branch to git as an option, and no longer writes outside the
  project folder.

- **Large vaults are faster, with the same results.** Measured on a synthetic vault of 5,000 records (see
  `docs/OLCUM-BUYUK-KASA-2026-12-13.md` and `scripts/perf_buyuk_kasa.py`): search, the session card, the
  session-start hook and a no-change sync take about half the time (0.45 s → 0.20-0.28 s), `doctor` 1.85 s →
  1.59 s, and writing 5,000 records in one process 114 s → 57 s. The index scan that runs before every read no
  longer resolves each note path separately, `doctor` takes relative paths by string prefix, and the
  similar-record check at write time reads only the record's own scope, kind and agent and caches term sets.
  Outputs, search ranking and index terms are unchanged; `tests/test_perf_esdegerlik.py` compares the fast
  paths with the old code.

- **Windows and macOS fixes from a platform review.**
  - The sudo gate now sees code piped to `fish` (`echo '…' | fish`) and to `busybox sh`. Before, the quoted text
    was cleared as plain data and a `sudo` inside it passed unseen. `busybox rm policy.json` and other busybox
    applets are now checked as the command they run.
  - On macOS the file system treats the NFC and NFD spellings of a name (`Çalışma`) as the same folder. A
    target path given in NFD spelling was judged outside the vault, so a protected file such as `policy.json`
    could be written. Paths and protected patterns are now compared in NFC; on Linux and Windows, where the two
    spellings are different names, the outside-vault decision is unchanged.
  - The Windows Task Scheduler command line for `gece kur` and the manager sync task now doubles the backslashes
    before a closing quote. A vault at a drive root (`D:\`) used to swallow the arguments that followed it.
  - On Windows, replacing a file that another process holds open for a moment (a parallel hook, antivirus) failed
    with `PermissionError`. Session state, approval state and note writes now retry briefly there; on Linux and
    macOS the call is unchanged.
  - Without `XDG_RUNTIME_DIR` (always on macOS) the vector server's socket folder is `/tmp/bellek-<uid>`, where any
    local user can create folders. A folder that already existed was accepted as is, so another user could put
    their own socket there and answer searches. The engine now uses the folder only when it belongs to the user
    and is closed to others (not a link); otherwise vector search is skipped.
  - The source repository now has a `.gitattributes` that checks every text file out with LF. With Git for
    Windows' default `core.autocrlf=true`, the test fixtures failed their SHA-256 manifest and the engine copy
    put into a vault carried CRLF line ends to the user's other devices.

- **`bellek is liste` checks each pending command job's origin once.** The origin check reads git history and ran
  twice per listed job; the output is unchanged.

- **`bellek zincir birlestir` says why a keyed timeline is not merged.** Records that replace each other with the
  same `--entity/--attribute` are one state's timeline and are not counted as a chain. Asked to merge such a head,
  the command said the record "supersedes no record", which was wrong. It now says the head only replaces records
  with the same key, so there is no hand-made chain to merge.

- **`bellek setup` warns when `BELLEK_VAULT` points elsewhere.** Setup chooses its folder from the path given, the
  current vault, the config or `~/bellek-vault`; it does not read `BELLEK_VAULT`. Every other command looks at
  `BELLEK_VAULT` first, so with that variable set to another folder, the new vault was "not found" right after
  setup. Setup now says so and names the variable to change. Where setup puts the vault is unchanged.

- **A satellite takes the lead device's engine update without an alarm.** With several devices in branch mode,
  only the lead device updates the engine and the other devices receive it with `bellek sync`. Tried on a copy
  going from 0.85.0 to today's engine: after the lead's `bellek update`, the satellite's sync flagged all 31
  engine, host and skill files as changed outside a bellek command, its `bellek doctor` reported an error, and a
  cloud satellite with no interactive terminal could not clear it with `bellek commit --onayla`. A change to those
  paths that came from the main branch is now accepted when every commit that touched the path is a `bellek: `
  commit stamped by the lead device named in `policy.json` at both ends of the range, and the file still has that
  commit's content. Such findings left open by an older engine close on the next sync. `policy.json` is not
  covered, secret findings never drop, and a change stamped by any other device still stays a finding.

- **Every `bellek` command in the documents is checked against the real command line.** A new test reads every
  code example in the READMEs, `INSTALL.md`, `CONTRIBUTING.md` and `docs/`, parses each `bellek …` call with the
  engine's own parser (nothing is run) and fails on an unknown command, action or option, a shortened option name or
  a missing argument. It also checks that the English and Turkish copies show the same commands and options, that
  every command and action is documented somewhere (or listed as internal with a reason), and that `bellek --help`
  names every action. The first run found `bellek commit --geri-al` without the path it needs in
  `docs/skill-audit.md` (now `bellek commit --geri-al .bellek/skill-baseline.json`).

- **Undocumented commands are now in the documents.** `bellek zincir` and `bellek zincir birlestir <head> [--uygula]`
  are in the README's daily-use list. `docs/github-backup.md` (and the Turkish copy) lists the other device and job
  commands: `cihaz liste|ad|cikar|ozel` and `is liste|goster|calistir|bitir|reddet`. `bellek --help` now names the
  actions of `index`, `proposals`, `projects`, `uzak-onay`, `yetki` and `zincir`, and `docs/uzak-onay.md` lists
  `bellek uzak-onay bekleyenler`.

- **`bellek export | head` ends quietly.** When the reading side of a pipe closed early, the command printed
  `BrokenPipeError` and exited with 1. It now stops without a message and exits with 141, as other command-line tools
  do.

- **A record's source is found on another device under more home-folder forms.** When a vault is opened on another
  machine, a source path under the writing machine's home folder is looked up under this machine's home folder.
  This now also covers WSL's view of the Windows disk (`/mnt/c/Users/<name>/…`), Fedora Silverblue
  (`/var/home/<name>/…`) and `/root/…`, so such records are no longer counted as missing. Records are not
  rewritten.

- **Two tests no longer turn red by chance.** `test_provenance` mocked `time.sleep` for the whole process to check
  that the engine waits (or does not wait) before re-reading a fresh note; under load `subprocess` also sleeps while
  it reaps a git child, and the test counted those sleeps (seen in parallel runs). The engine's own waits in
  `bellek/vcs.py` now go through `vcs._bekle`, which the tests mock instead. The night-maintenance test
  `test_no_pile_up_when_gate_blocks` failed about once in a thousand runs because the old secret scan read digits in
  the random temp-path source hash as an ID or card number and rejected both writes; that scan was fixed earlier
  today, and the test now checks that its writes succeed and pins three such paths as a regression.

- **`bellek vektor serve` run by hand explains itself.** The engine starts the vector server with the Python of the
  environment that `bellek vektor kur` makes. Run with the system Python, the command stopped with an internal
  error and filed an error record. It now says which package is missing and points to `bellek vektor kur` and
  `bellek vektor durum`.

- **Error reports remove more forms of the home folder.** `bellek hata bildir` builds a GitHub issue draft with
  personal details removed. The user name still showed in paths from WSL to the Windows disk (`/mnt/c/Users/…`),
  from Windows into WSL (`\\wsl.localhost\…\home\…`), on Fedora Silverblue (`/var/home/…`), and as the
  second word of a macOS or Windows user name with a space in it. These are now replaced with `~` too.

- **A device job's output no longer fills the target's memory.** A command job's output was read whole into memory
  and cut to 64 KB only afterwards, so a command that writes without stopping (up to the 10-minute timeout) could
  use up the target device's memory. Output is now read as it comes and only its first and last 32 KB are kept; the
  saved `cikti.txt` is the same as before. A leftover child process that keeps the output open no longer makes the
  run wait forever after the timeout. `bellek is bitir --cikti-dosyasi` likewise reads only the file's last 64 KB.

- **`bellek github kur` compares the remote with the branch it will push.** The check that refuses to push a
  vault into a non-empty repository with unrelated history fetched the remote's default branch, not the vault's
  own branch. When the remote's default pointed at a branch that does not exist, setup stopped with "remote could
  not be read"; when the default was an unrelated branch, a device that shared history on its own branch was told
  to clone first. The check now fetches the vault's branch when the remote has it, falls back to the default, and
  still refuses when neither exists.

- **Long supersede chains can be shortened, and the doctor names the record to fix.** A lesson corrected step by
  step builds a chain of `--supersedes` links; a real vault had six chains of five or more links, the longest 13.
  The doctor's "supersede chain ≥5" warning listed the oldest links in alphabetical order, so the record to look at
  did not appear. It now names each chain's head (the newest record) with its length. The threshold and the checks
  are unchanged. `bellek zincir` lists the chains (read only). `bellek zincir birlestir <head>` shows how the chain
  would be reduced to one history edge: the head is written again with the same text, source and author, and the
  new record supersedes every older link directly. Nothing is written without `--uygula`, and no old record file is
  changed or deleted. A chain that grows again afterwards is counted again. `bellek show <old-id>` now also lists
  the record at the end of the chain under `latest`.
- **The lead's merge timer is documented.** `bellek sync --zamanlayici kur|durum|kaldir` and `--aralik` were only in
  this changelog; `docs/github-backup.md` (and the Turkish copy) now has a "Several devices, one lead" section with
  the four steps, and the README points to it.
- **`bellek sync --zamanlayici durum` sees the merge timer on Windows.** On Windows the timer is a Task Scheduler task
  with no file of its own, so `durum` always said it was not installed. It now asks Task Scheduler
  (`schtasks /Query`) and shows the installed interval too.
- **A cloned vault no longer starts with a doctor warning about open files.** Git does not keep file modes, so on a
  second device the cloned journal (`log/*.jsonl`) arrived readable by other users, and `bellek doctor` warned
  until you ran `--fix-safe`; journal files that later came in with a sync did the same. `bellek setup` and every
  sync that brings in commits now make those files owner-only themselves (contents unchanged, not a git change).
- **A tool call seen by two hook copies is logged once.** When the agent works inside the vault, both the global
  bridge (`~/.claude/settings.json`, `~/.gemini/config/hooks.json`, the OpenCode global plugin) and the vault's own
  hook run the PreToolUse gate for the same call. Running the gate twice is deliberate (we cannot tell which copy the
  host loaded), but both copies wrote the same `gate` and `would_block` lines and counters, so the shell-gate shadow
  counts of 2026-12-09..13 were about twice too high. The hook now gives each call a fingerprint (host, session, tool,
  input and the host's call id such as `tool_use_id`) and a log or counter line is written only by the first copy
  (`.locks/kanca-tekil/`, O_EXCL marker, `kanca_tekil_sn` = 10 s). Both copies still decide; a line whose content
  differs (one allows, the other denies) is still written twice; if the marker cannot be written the line is written
  anyway. Without a host call id, the same command repeated within 10 s in one session counts once. Lines already in
  the vault log are not rewritten, so `bellek gate --golge` still shows the doubled counts of those days. A second, older vault folder with
  its own embedded engine (seen once on 2026-12-12) is not covered: its lines come in through git and only removing
  that folder's hooks stops them.

- **A record whose source file is on another device no longer counts as a stale source.** The vault syncs between
  devices, but a record's source file stays on the device that wrote it. On a second or cloud device nearly every
  file source was "missing", so `bellek doctor` reported a 98% stale-source ratio and the night maintenance could
  pick those records as candidates. A missing source whose whole folder tree is absent on this machine is now shown
  as `baska_cihaz` and left out of the ratio and of the maintenance candidates. A file deleted from a folder that
  still exists here counts as missing, as before. The memory card marks such a record "(source: on another device)"
  instead of "(source: missing)".
- **A job's title enters the session card as one short line.** The card line about jobs waiting for this device
  quoted each job's title and sender name as written. `bellek is ver` keeps a title to one line of 120 characters,
  but a hand-written job file had no limit, so a long or multi-line title went into every agent session's context
  as written. The card now joins lines, drops control characters and cuts the title at 120 and the name at 40.
- **A failed vault commit is no longer silent.** When the engine's own vault commit fails the work goes on, as
  before, but the failure was only counted by its exception type (`RuntimeError`), and nothing showed the count. A
  real vault had 21 such failures in a week that nobody saw. The counter now keeps git's own first line (home
  directory shown as `~`), and `bellek doctor` warns about failures in the last 7 days with the latest reason.
- **The nightly card maintenance no longer moves a lesson into the project it is already in.** When a lesson moved
  to a project still did not fit that project's card, the model could name the same project again, and each move
  added another `[project]` prefix and another link to the supersede chain (`[bellek] [bellek] [bellek] [bellek] …`
  in a real vault, and the doctor's "supersede chain ≥5" warning). A lesson already in that project is now kept,
  and a move replaces an earlier prefix instead of stacking it.
- **The automatic session episode lists only files.** When an edit tool's chunks carried the old text under a
  generic key (agy's `Target`), lines of code were counted as changed files, and the episode read "9 files changed —
  ayar.py,     # Etkin …" with code in its file list. A value that spans lines or starts or ends with whitespace is no
  longer recorded as a changed file. The protected-path gate still checks every value.
- **`bellek task add --body "<steps>"` (and `--body-file`).** A task's steps now go into its body when it is
  written. Before, an agent had to add them by editing the note afterwards, and `bellek doctor` then reported the
  note as changed after writing (D14). The body is kept when the task changes state.
- **A hand-written or damaged job file no longer breaks device jobs (S-135).** `bellek is liste`, the session card
  and the after-sync job run read every `isler/*/is.json`; one file with a missing title, a non-list command or a
  non-text date stopped all of them. Such a file is now skipped. Before running, a job must also have a creation
  time and an expiry between 1 hour and 14 days apart, and a timeout of 1 second to 6 hours: a job with no readable
  expiry never counted as expired, and a huge timeout meant no timeout.
- **Three hidden platform tests run again.** Two test classes in `tests/test_platform_io.py` had the same name, so
  the second silently replaced the first and its three vector-platform tests never ran; one of them was red, because
  an earlier clean-up of personal paths had changed the Windows user name in only one of two paths it compares. The
  class is renamed, the path fixed, and a new test fails whenever a test file repeats a class name or a method name
  inside a class.
- **Work left in the old development copy is recovered.** Five commits that lived only in the old local
  development copy never reached GitHub. None of them changed engine code; what remained was tests and one
  decision note. The extra tests for the automatic vault move (S-130), the night job `--timeout` and the
  verification prompt's search limit are now in the suite, adapted where they assumed the old folder is kept
  (since S-131 it is deleted after a verified move). `docs/DECISIONS.md` S-130 gains the rejected options and the
  limit recorded at 0.80.0. Their older README and INSTALL wording was left out, since 0.81.0 replaced it.
- **`bellek doctor` shows the manager paths that the branched sync held back (S-128).** When a device branch
  changes a manager path (`policy.json`, views), the manager's sync deliberately does not take it and records it in
  `senkron-durum.json`; until now nothing read that record. On the manager, in branched mode, doctor now warns
  while the device branch still carries a different version of that path, and the warning clears by itself once
  the device takes the main branch (or the manager makes the change itself). Read-only: sync behaviour is unchanged.
- **Search finds a note when you ask with the other common name for the same thing (S-137).** A short hand-picked
  list of near-synonyms pairs Turkish words with their English or loanword equivalent (`virüs` ↔ `zararlı yazılım`,
  `internet` ↔ `web`, `cevap` ↔ `yanıt`, `kıyaslama` ↔ `değerlendirme`/`benchmark`, `geçici` ↔ `tmp`, 55 groups).
  A synonym counts as an alternative for the query word, not as an extra word: the gate still needs the same
  number of shared words, a synonym match weighs 0.8 of the word itself, and a note with the exact word stays
  ahead. Query side only, so the index is not rebuilt. On a real vault (lexical, top 5): 19 → 23 of 25 questions;
  the frozen second set stays 15/15 (MRR 0.956) and unanswerable questions return nothing more than before.
  The fixture stays green and holdouts 1–5 do not drop (holdout 2 paraphrase 0.07 → 0.10).
- **`--aralik` alone no longer runs a full sync.** `bellek sync --aralik 5` without `--zamanlayici kur` (or with
  `--zamanlayici durum`) silently ignored the interval and ran a normal sync; it now stops with an error and does nothing.
- **A satellite keeps sending after the manager declines its policy change (S-128).** In branched mode, when a
  satellite changed `policy.json` (or another manager path) outside the `cihazlar` key, the manager kept its own
  version; when the satellite then took the main branch, its file went back to the manager's version, and that
  return was counted as a policy change needing approval, so the satellite stopped sending its own branch until
  `bellek commit --onayla policy.json`. Now, if the path on the main branch is unchanged since the satellite last
  took it, the return is not a finding: `bellek sync` says the manager did not take the change
  (`geri_donen_yollar`) and sends as usual. If the manager really changed the path, the finding stays and the
  policy still needs your approval in your terminal. Secret findings are never dropped.
- **A satellite that changes the policy a second time no longer stops with a "two managers" error (S-128).** When the
  manager had not taken a satellite's earlier change to `policy.json` (or another manager path) and the satellite
  changed the same file again before taking the main branch, the merge conflicted and `bellek sync` stopped, saying
  two devices might be trying to be manager. Now, if the manager did not change that path since the satellite last
  took the main branch, the satellite keeps its own new version, `bellek sync` says so (`korunan_yollar`) and sends
  its branch; the manager still does not take it and lists it as before. If the manager really changed the path, the
  merge is still cancelled as before.

- **Hashes and order numbers no longer read as card or ID numbers.** The secret scan that guards every record
  rejected a record when a run of digits inside a hex digest happened to pass the card (Luhn) or T.C. ID check:
  about one `source.hash` in a thousand, which also made a doctor test fail now and then. A number candidate now has
  to stand on its own (not inside a hash, UUID, base64 or URL path); a card number also needs a known card network's
  prefix and length (Visa, Mastercard, Amex, Mir, JCB, Diners, Discover, UnionPay, Maestro and now Troy) and one kind
  of separator in full groups; and a bare number right after an order, tracking, invoice or reference word, with no
  card word, is taken as that document's number. Grouped card numbers and numbers next to a card word are still
  caught everywhere.

## 0.86.0 — 2026-12-13

- **The vault syncs once every five minutes, and no more often (S-136).** The project owner asked for a five-minute
  vault sync. `senkron_min_aralik_sn` goes 120 → 300, so the detached auto-sync the hooks start now runs at most
  once every five minutes.
  - The session end no longer bypasses that floor: `SessionEnd`/`SessionIdle` used to spawn immediately
    (`zorla`). A trigger inside the window is now queued and runs when the interval is over, so the last chance
    before closing the machine is deferred, not lost.
  - Unchanged: `bellek sync --otomatik` itself, the pre-push privacy check, the pid lock, and the doctor/status
    reporting. The `bellek-servis` timer is still a health tour (it does not push while everything is healthy),
    so it stays at 15 minutes.
- **The lead's merge timer interval is yours to pick (S-136).** `bellek sync --zamanlayici kur --aralik 5` sets up
  the lead device's merge timer to run every 5 minutes instead of 10 (5 to 60 minutes; running it again changes
  the interval). On a lead that merges other devices' branches, that is also how soon a job one of them leaves is
  picked up and its result goes back. `bellek sync --zamanlayici durum` now shows the installed interval.
- **The voice server leaves ordinals to normalizer-tr 0.9.0.** normalizer-tr 0.9.0 (2026-12-10) shipped the
  reviewed ordinal noun list proposed upstream (#74, 75 spellings including `kattaki` and `sıradaki`), which covers
  all 69 spellings of the local rule in `ses_sunucu.py`. The server now reads the installed normalizer-tr version
  and applies its own ordinal rule only to an older or unknown install. `bellek ses kur` installs
  `normalizer-tr>=0.9.0`, so running it again upgrades an existing voice environment (ema-lightning itself only
  asks for >=0.6). The built-in lexicon is unchanged: `MB`/`KB`/`TB` (#84), `-li` after numbers (#82), Unicode
  fractions (#83) and dashes in year ranges (#85) are not in a release yet.

## 0.85.0 — 2026-12-13

- **Devices hand each other jobs through the vault (S-135).** One brain, several bodies: a device leaves a job for
  another device, the job travels with the normal sync, the other device runs it and writes the result back.
  - `bellek is ver <device> --baslik "run the tests" -- <command …>` leaves a command job; `--not "…"` leaves a
    written job for that device's agent instead. Each job gets a readable id (`2026-12-13-0043-laptop-run-tests`)
    and readable commits: `bellek: duet-web iş verdi → laptop: …` and `bellek: laptop işi bitirdi ← duet-web: …
    (çıkış 0)`, with `Bellek-Is` and `Bellek-Cihaz` trailers. Files live in `isler/<id>/` and each has one writer
    (`is.json` the sender, `sonuc.json` and `cikti.txt` the target), so branches never conflict.
  - `bellek is liste`, `goster <id>`, `calistir [<id>]`, `bitir <id>`, `reddet <id>`. The session card tells the
    agent when jobs wait for this device; `bellek sync` runs the ones it may run without asking and says how many
    wait.
  - A command job runs on a device only as that device's local permission allows (`~/.config/bellek/isler.json`;
    never in the vault, never in the device backup): `kapali` (default, nothing runs), `onayli` (each command
    after your approval in your own terminal and the consent window), `bellek` (read-only `bellek` upkeep commands
    from allowed senders run without asking), `serbest` (anything from allowed senders runs without asking).
    Widening it is your approval; an agent cannot.
  - Before running, the target checks that the sender is a registered device and that every commit that added or
    changed the job carries that device's trailer, that the job has not expired (24 hours by default) and has not
    run already. This is an origin check, not a signature. Output is capped at 64 KB and secrets in it are masked;
    commands and notes that contain a secret are refused.
- **Claude Code cloud sessions count as a guest device on their own.** Without `BELLEK_CIHAZ`, a cloud session was
  an unintroduced, non-guest device named after the machine ("vm"), so private records were shown there by
  default. It is now the guest `duet-web` (branch `cihaz/duet-web`), with the old stamp kept for history.
  `BELLEK_CIHAZ` still overrides; `BELLEK_BULUT=0` turns the detection off.
- **A device name finds today's device first.** When an old record with the same name was in the vault (an early
  hand-written `duet-web` record, for example), `bellek is ver duet-web` and `cihaz cikar` could pick the old one. An
  exact id wins now, then an active record, and a removed record comes last.

## 0.84.0 — 2026-12-12

- **Device parts live in the vault as plain files; no password, no extra command (S-134).** You asked for one
  private remote, `bellek-vault`, that you clone onto any device and carry on, with tokens and settings inside it.
  So the encryption and the `bellek cihaz-yedek` command are gone (`sifre.py`, `anahtar`, `dene`, `al`, `geri`).
  - `bellek sync` collects each introduced device's parts into `cihaz-yedek/<device>/dosyalar/` (modes in
    `kipler.json`), at most every 30 minutes; only files whose bytes changed are rewritten and parts that disappeared
    are removed. `BELLEK_CIHAZ_YEDEK=0` turns it off.
  - `bellek setup` on a fresh clone puts them back when the vault holds one device; with several, or on a device that
    is already set up, `setup --cihazdan <id>` chooses (`--no-cihaz-parcalari` skips). An already set-up device is
    left alone, so something you deleted stays deleted; a device keeps its own identity; a different existing file is
    never overwritten; the vault's copy is set to owner-only, since git does not keep modes.
  - The secret scan skips `cihaz-yedek/` only in a vault and only there; the rest of the vault and every other
    repository is scanned as before, the vault still goes only to a remote verified as private, and
    `bellek gizlilik` reports how many objects it skipped.
  - Fewer tied projects: 0.83.0 looked for project paths in every small file, so a Telegram log and Claude's
    per-project MCP entries tied 20 projects and one device came to 296 MB. Now only the engine's source clone,
    service unit files and `cihaz-yedek/bagli-projeler.txt` tie a project, and a tied project whose share is over
    16 MB stays on the list only. When the 64 MB total is passed, the error names the three largest parts.
  - No vault had an encrypted package, so nothing needs converting.

## 0.83.0 — 2026-12-12

- **Device backup needs no extra program (S-133).** `bellek cihaz-yedek` no longer calls `age`: the encryption is
  now in `bellek/sifre.py`, Python's standard library only, so the same files open on Linux, Windows and macOS with
  nothing to install. Public-key encryption stays (X25519, checked against the RFC 7748 test vectors, with
  HKDF-SHA256, a SHAKE256 stream and HMAC-SHA256), so taking a backup still needs no passphrase. The secret key is
  locked with your passphrase through scrypt (PBKDF2-SHA256 where Python lacks scrypt) in `cihaz-yedek/anahtar.json`;
  packages are `paket.bcy`. `anahtar` asks the passphrase itself, hidden, twice; at least 12 characters, or leave it
  empty to get a generated one that you type back once after writing it down. A wrong passphrase now says so.
  - Why: `age` had to be installed on every device, and on one device `age` failed with only its generic last line
    shown; the real error line was cut off. No vault had a key yet, so nothing needs converting.

## 0.82.0 — 2026-12-12

- **Device backup, encrypted inside the vault (S-132).** A recovery test showed that GitHub alone brought back 25
  of 52 items: the device identity, `~/.config/bellek` (LLM key, nightly settings), the Telegram token, settings,
  pairing and queue, MCP sign-ins and entries, hand-added skills and unpushed work in the projects folder were only in
  a local backup. `bellek cihaz-yedek` keeps them in the vault's `cihaz-yedek/` folder, encrypted with `age`.
  - `bellek cihaz-yedek anahtar` (in your own terminal) makes a key pair. The public half goes to
    `cihaz-yedek/alici.txt`; the secret half goes to `cihaz-yedek/anahtar.age`, locked with a passphrase you type
    into `age`'s own prompt. The engine never sees or stores the passphrase.
  - Taking a backup needs only the public half, so `bellek sync` (manual and automatic) refreshes it by itself, at
    most every 30 minutes and only when the content changed. `BELLEK_CIHAZ_YEDEK=0` turns this off.
  - Projects tied to the vault (the engine's source clone, a project a service unit points at, names listed in
    `cihaz-yedek/bagli-projeler.txt`) contribute only what their remote does not have: unpushed commits, uncommitted
    changes and small untracked files. Every other project is listed by name, path, remote (credentials removed),
    branch and last commit only; its contents are not copied.
  - Rebuildable things (vector and voice environments, speech models, wayland-mcp's environment) are left out; the
    list records where they come from.
  - `bellek cihaz-yedek dene` checks the passphrase and opens the package without writing anything;
    `bellek cihaz-yedek geri` restores on a new device, never overwrites a different existing file unless
    `--ustune` (the old copy is kept as `.bak.cihaz-yedek-*`), merges MCP entries, clones missing tied projects and
    does not enable services. `--anahtari-sakla` keeps the secret key on that device so the passphrase is not asked
    again. Guest devices (a `BELLEK_CIHAZ` label, or a device the vault registry marks as a guest) keep no
    device backup and refuse `anahtar`, `dene` and `geri`, so the secret key never reaches them.
  - Needed the `age` program; 0.83.0 removes that need.

## 0.81.1 — 2026-12-12

- **A session left open in the moved folder no longer blocks the deletion.** Log and counter lines that an agent
  session still running in the old folder writes (for example its tool gate) now go to the new vault, or are dropped
  if the new vault is gone. Before, they changed `log/` in the old folder, so the deletion of a verified move was put
  off until those lines were dealt with by hand.
- **The reason a deletion was put off is kept.** When the old folder cannot be deleted yet, the reason and the time
  are written to the move journal, and `bellek kasa denetle` and `bellek doctor` show them. An update driven by the
  0.80.0 engine ran the deletion in a step whose output it did not print, so the reason was not visible.
- Two made-up home folder paths in a test now use a name the release privacy scan accepts, so the scan is clean.

## 0.81.0 — 2026-12-12

- **The old vault folder is deleted after a verified move (S-131).** After the automatic (or `bellek kasa tasi`)
  move to `~/bellek-vault`, the old `~/bellek` folder is deleted without a question, so everyone on the new version
  ends up with one vault folder. What stayed behind (search index, old session files, internal error log, locks,
  old engine copies, caches, temporary and backup files) is not carried over.
  - The old folder is deleted only when `kasa denetle` passes, every branch and tag of the old folder is in the new
    vault, the old folder has no uncommitted change, no file git does not track, no `git stash` and no file hidden by
    your own ignore rules, and (on Linux) no other program has its working folder in it. Otherwise it is left as it
    is, the output says why, and the next `bellek update`, `bellek setup` or `bellek kasa temizle` tries again.
  - The folder is renamed in one step before it is removed; if that fails (for example a file in use on Windows)
    nothing changes. A half-finished removal is finished on the next try.
  - A vault moved by an earlier version whose old folder is still there is cleaned up on the first update to 0.81.0.
    Vaults still at `~/bellek` on 0.79.0 or older move, and lose the old folder, on the first `bellek update` or
    `bellek setup` that runs 0.81.0 code (the update that installs 0.81.0 is still driven by the old engine).
  - `bellek kasa temizle` runs the check and the deletion by hand; `bellek kasa tasi --eski-kalsin` and
    `BELLEK_KASA_ESKI_KALSIN=1` keep the old folder; `BELLEK_KASA_OTO=0` turns off the move and the deletion.
    After the deletion `bellek kasa geri` says there is nothing to go back to; the setting backups stay in
    `~/.config/bellek/tasima-yedek/`. `bellek guncelleme uygula` runs its `doctor` step in the new folder even when
    the old one is already gone.

## 0.80.0 — 2026-12-12

- **Automatic vault move (S-130).** An existing `~/bellek` vault now moves to `~/bellek-vault` by itself during
  `bellek setup`, `bellek update` and `bellek guncelleme uygula`, without a question. Only the old default folder
  moves, and only when it was not moved before, the move was not undone with `bellek kasa geri`, and `config.json`
  does not point to another vault. When the move could lose data (uncommitted changes, files git does not track, a
  vault that is not a git repository, an unexplained change in protected settings, a target folder that is not
  empty) it is put off and the old folder is left untouched. `BELLEK_KASA_OTO=0` turns the automatic move off.
- `bellek kasa tasi` no longer asks you to type `TASI`; `--kuru` still prints only the plan, and `--oto` runs the
  automatic move (does nothing unless the folder qualifies). `setup ~/bellek-vault` with an empty target and an
  unmoved `~/bellek` vault updates and moves the old vault instead of opening a second, empty one.
- `bellek gece kur --timeout SECONDS` sets the time limit for a single LLM call (`BELLEK_LLM_TIMEOUT`).
- The nightly and upkeep verification prompts limit any search to the vault and the projects folder.

## 0.79.0 — 2026-12-12

- **Vault folder `~/bellek-vault` for new installs (S-129).** The vault folder used to be `~/bellek`, the same name
  as the engine's own repository. New installs now use `~/bellek-vault`. Existing installs are not changed: a vault
  at `~/bellek` keeps working, `setup` keeps using it, and the INSTALL block reuses it instead of creating a second
  vault. `github baglan` clones into `~/bellek-vault` by default.
- **Optional, selective move: `bellek kasa tasi`.** `bellek kasa tasi --kuru` prints the plan only: what moves, what
  stays behind and which setting files will point to the new folder. Without `--kuru` the same plan is printed and
  the move runs only after you type `TASI` in your own terminal; agents only see the plan.
  - Moves: everything git tracks (all memory, every branch and tag, remotes and repository settings), checked
    against the old folder (HEAD, file list, refs, clean tree, `git fsck`), plus a short list of state worth
    keeping: open tamper findings, the backup repository's privacy check, night/maintenance status, paid LLM
    decisions, the vector cache, the extra package record.
  - Stays behind, untouched: search index (rebuilt in the new folder), old session files, internal error log, locks,
    old engine copies, caches, git reflog/stash/unreachable objects and git hooks. Nothing is deleted; the old folder
    is your backup until you archive or remove it.
  - Rewritten to the new folder, each backed up first: `config.json`, other `~/.config/bellek` files, systemd or
    launchd timers, global agent hooks (Claude Code, Codex, OpenCode, agy), Telegram router and security settings.
    Shell files and the agents' own settings are never edited; the plan lists lines that still name the old folder.
  - The old folder gets a `.bellek-tasindi.json` marker: commands there stop and name the new folder, context hooks
    stay quiet, the PreToolUse gate keeps working. Record paths that point into the old folder resolve to the new one.
  - `bellek kasa denetle` checks the result; `bellek kasa geri` undoes it (brings commits made in the new folder back,
    restores unchanged setting files from backup, deletes nothing).
- **Protection.** A vault remote that points to the engine's own public repository (`turkerinal/bellek`,
  `turkerinal/bellek-extra`) is now an offline `doctor` error; sync stops before fetching and automatic sync turns
  off. The agent push gate refuses to push a repository that looks like a vault to a public or unknown remote, and
  the release privacy scan reports vault files in the engine tree.

## 0.78.0 — 2026-12-12

- **Multiple devices with one lead (S-128).** Every device gets a random, stable identity and a name, and one
  device can be chosen as the lead. Nothing changes until you choose one: the default mode is `tek-dal` (today's
  single-branch sync) and every device keeps doing every job.
  - `bellek cihaz tanit --ad <name>` creates the identity (`~/.config/bellek/cihaz.json`, never in the vault) and
    the device's own record `cihazlar/<id>.json` in the vault; `bellek cihaz liste` shows names, roles, engine
    versions and when each device was last seen; `bellek cihaz ad <name>` renames. The `Bellek-Cihaz:` commit
    trailer carries the new identity; without an identity file it is unchanged, and old trailers map to the new
    identity. `BELLEK_CIHAZ=<label>` (for example `duet-web`) marks a guest device for short-lived web sessions.
  - `bellek cihaz yonetici-ol` makes this device the lead, `bellek cihaz mod dalli` switches to device branches,
    `bellek cihaz cikar <name>` retires a device and `bellek cihaz ozel ac` allows private records on a device;
    all four need your approval in your own terminal, and the choice is stored in `policy.json` under `cihazlar`.
    `bellek cihaz ozel kapat` needs no approval.
  - Device branches (`cihazlar.mod: dalli`): other devices push only to their own `cihaz/<id>` branch and merge
    the main branch and the other device branches, so they see each other's notes while the lead is away. The lead
    checks each device branch like today's sync, merges it into the main branch, rebuilds `current/` and pushes.
    Files only the lead commits (`policy.json`, `AGENTS.md`, `skills/`, `pinned/`, `current/`, the engine) are
    not taken from device branches; they are reported instead. `bellek sync --zamanlayici kur` adds a 10-minute
    timer on the lead.
  - Once a lead is chosen, the nightly LLM review, daytime upkeep, the duplicate scan and engine updates run only
    on the lead; another device skips them and says why. `bellek doctor` warns when the lead has not been seen for
    2 days, when two devices claim the lead and when an old engine wrote to the main branch.
  - `bellek task add --cihaz <name>` leaves a task for one device (`cihaz:<name>` tag); the card shows it first
    on that device, marked "for this device", and `task list --cihaz <name>` filters by device.
  - A device with private records turned off (guests by default) keeps `private` and personal records out of
    search, the card, turn context and task lists. The publication privacy scan also flags real device identities.

## 0.77.0 — 2026-12-12

- **Light personal layer (S-127).** People, yearly dates and routines are ordinary `fact` records: a person has
  `entity=kisi-<name>`, a date has the tag `yillik:MM-DD` (optionally `hatirlat:N` to widen its window), a routine
  has `entity=rutin`. No new kind or field.
  - The card has an "About the user (dates and people)" section: at most `card_dates_max` (3) dates within
    `card_dates_window_days` (14), nearest first, and a one-line people index. Only user-authored records appear,
    never `private` ones. Its share (0.04) comes from pinned notes, which were already capped by `PIN_SHARE_MAX`.
  - When a person's name comes up in a message, that person's records arrive at the start of the turn.
  - Tags are stored in the index (index version 12, rebuilt on the next connect).
  - `bellek doctor` warns about malformed `yillik:`/`hatirlat:` tags.
- **Privacy: personal and private records never reach the nightly LLM.** Duplicate candidates and the doctor
  upkeep's stale-source and comparison records now skip personal (`kisi-*`, `rutin`, dated) and `private` records.
- **Secret scanner: national ID, IBAN and card numbers.** At the `tam` level (record writes, hand-written
  surfaces) the scanner catches Turkish national ID numbers (checksum), IBANs (mod 97) and card numbers (Luhn); a
  record that contains one is rejected without printing the value. The `kesin` level used for source code is
  unchanged.

## 0.76.0 — 2026-12-12

- **The index rebuilds itself when term generation changes.** 0.75.0 changed the stemmer but left
  `INDEX_VERSION` at 10, and `bellek update` does not rebuild the index, so an updated machine searched an index
  built with the old stems (measured on a live vault copy: second question set MRR 0.956 → 0.911). The index
  version is now `11.` plus a fingerprint of term generation (`textnorm.terim_parmak_izi`: suffix table, stopwords,
  softening and the terms of a fixed sample text); any change to these rebuilds the index on the next connect.
- **Stemmer: more verb endings.** The optative (-(y)ayım), past tense and converbs (-di/-du, -dun, -ınca/-ince),
  the conditional (-arsa/-erse) and the aorist (-ır/-ur/-ar/-er) are stripped; roots ending in t ("port", "kart",
  "özet") are kept. Fixture 57/57 unchanged; holdouts 1–5 no new failures (MRR within −0.005). Live vault
  question sets: 18 → 19 of 25 and 18 → 19 of 20.
- **Card: old undated tasks show their age.** An open task with no due date that has not changed for
  `card_stale_task_days` (14) days gets `· open Nd, still current?`, so the agent can ask whether it still holds.
- Voice server: a dead model worker's stdin/stdout pipes are closed before it is restarted, and `stop_worker`
  closes both pipes (file descriptors leaked on every crash).

## 0.75.0 — 2026-12-11

- **Personal-assistant questions find the user's preferences and rules.** An audit with realistic questions found
  that short Turkish questions missed the matching preference or rule. The stemmer now also strips the necessity
  mood (-meli/-malı with person endings), the optative (-(y)alım), -abil and -mam; the possessive -im/-um is only
  stripped when at least four letters stay ("hitabım" → hitap, but "doğum" stays). Pronouns, question words and
  the light verb "etmek" ("bana", "nerede", "hangisi", "miyim", "zaman", "etmelisin") are dropped from search terms
  only; the user-quote threshold, slugs and acknowledgement detection keep the core stopword list, so the
  authorship rule is unchanged.
  - Ranking: preferences and lessons get ×1.25 and hook-written episodes ×0.75 (`kind_mult_preference`,
    `kind_mult_lesson`, `hook_episode_mult`). The gate is unchanged; `--explain` shows `kind_mult`.
  - Measured without vectors on a live vault: 25 questions 15 → 18 found; a second set written before the change
    15/15 → 15/15 with MRR 0.878 → 0.956; questions with no answer in the vault that still returned something
    3 → 2 (CLI) and 2 → 0 (hook). Fixture 57/57 unchanged; holdouts 1–5 unchanged within ±0.01.
- **Card: overdue tasks are marked** (`· due YYYY-MM-DD · overdue`), and hook-written episodes ("no memory record
  written") sort after real session notes in "Recent sessions" so they no longer push them off the card.
- **Absolute source paths from another machine are found.** When a vault moves to a machine with a different home
  directory, a missing absolute source under another user's home (Linux, macOS or Windows) is looked up under this
  machine's home. Only the derived source status (index) uses this; write-time quote verification and doctor
  migration do not, and no record is rewritten.
- Test: the chain demotion test no longer depends on which LLM CLIs are installed.

## 0.74.0 — 2026-12-11

- **Rules and preferences come before history on the card (S-126).** Measured on a live vault: the `bellek` project
  card dropped 2 user rules ("Rules +2") although all preferences and rules together fit the budget, because the
  first pass still gave the open-tasks, decisions and sessions sections their own shares. Now, once their shares
  are used, preferences and rules may take the rest of the budget before those sections (room is kept for the
  other sections' "+N" lines). When the card overflows, open tasks, decisions, sessions and agent notes shrink
  first, down to zero with a "+N more" line; preferences and rules are trimmed last. The total card budget and the
  hook cap check (S-65) are unchanged, and so is the "Reply language" line. Live: preference/rule omitted = 0 on
  the global card and on all 5 project cards (`bellek` rules 8/2 → 10/0).
  - If preferences and rules alone ever exceed the budget, `doctor` says so explicitly and lists the cards
    (`info.card.tasan_kartlar`); card maintenance suggests splitting the topic into narrower sub-topics
    (`kart_oneri`, shown by `gece durum`). User records are never changed on their own.
- **LLM budgets ×5 for the night and the daytime maintenance run (S-126).** `llm_cli_max_calls` and `llm_max_pairs`
  20 → 100, `doktor_cagri_payi` 8 → 40, `bakim_baski_ek_cagri` 20 → 100, `card_tidy_max` 5 → 25,
  `doktor_bakim_max` 10 → 50. `llm_cli_timeout_seconds` 240 → 120 (owner's setting).
  - Wall-clock limit: a run makes no new model call after `gece_azami_sure_saat` (10 h); systemd units get
    `TimeoutStartSec=11h` as a safety net (oneshot services have no start timeout by default). 100 calls at the
    measured 60–75 s take about 2 h; the worst case (every call hitting the 120 s timeout, 200 calls with the
    pressure extra) would be ~6.7 h, so both cases stay below the 12 h gap between the 03:30 and 15:30 runs.
  - The night run and the maintenance run never overlap: `night --llm` takes `.locks/gece-llm.lock`; if the other
    run holds it, this run is skipped (exit 0) and `gece durum` shows the skip. `night_min_interval_seconds` only
    limits the model-free SessionStart run; it does not block `--llm` runs.
- **Effort variants in the fallback chain (S-126).** `opencode:account/model#variant` is passed verbatim to
  `opencode run --model`. `gece kur --zincir` checks each opencode link against the OpenCode catalog
  (`opencode api GET /api/model`): an unknown variant fails the install (it is not silently ignored); a link without
  a variant gets the model's highest effort (variant names differ per provider: `low/medium/high` vs
  `low/high/max`). If the catalog can't be read, the install probe still rejects an unknown variant.

## 0.73.0 — 2026-12-10

- **Night maintenance keeps the stale-source and card-overflow warnings from coming back (S-125).** Measured on a
  live vault (2026-12-06..10): the card step spent the shared 20-call night budget first and the doctor step was
  capped every night (0–9 stale records asked); "keep" decisions were re-asked whenever a file changed
  (CHANGELOG every day) or cached forever when the file was gone; 56 of the 63 "omitted" card rows were topical
  rows that the card hides on purpose, so the card step never reached the row doctor warned about.
  - Doctor maintenance gets a reserved share of the call budget (`doktor_cagri_payi`, 8). When the stale ratio
    reaches 75 % of the warning threshold, it runs first with a doubled action cap and +20 calls, once per run.
  - "Keep" decisions expire: re-asked after 7 days, or after 3 days if the file or the set of newer records changed.
    Never-asked records go first. The old `hash|status|fstat` cache is migrated.
  - Model-free relocation: when the old quote appears verbatim in another tracked file of the same git repository
    (rename, `X.md` ↔ `X.tr.md` translation), the record is re-anchored there (`reason_code: kaynak_tasindi`). The
    vault's own repository is never searched, and user-authored records are never rewritten.
  - Long blocks (a release's bullet list) are split, so the model sees the relevant lines, not only the headings.
    The translation sibling is offered too, and the quote is anchored to whichever file contains it.
  - Card maintenance skips topical rows (they are not overflow), asks first about rows in the sections doctor
    warns about, and also handles rows that would no longer fit if the budget shrank by 10 % (`kart_pay_orani`).
    Agent-written rows that name a single tool or project get that topic after a verification call (written by
    `night`; never applied to user records).
  - A fallback-chain link that failed in 2 runs in a row moves to the end of the chain for 3 days. This is temporary
    and automatic (`.index/gece-zincir.json`); the configured order is unchanged.
  - Second maintenance run: `bellek-bakim.timer` runs `night --llm --bakim` (card and doctor only, no duplicate
    check) 12 h after the night run, with `OnFailure=hata-bildir@%n.service` when that unit exists. It has its own
    status file. `bellek gece bakim [--saat HH:MM | --kapat]` installs or removes it alone. `gece durum` shows when
    the remaining warnings were measured; `--tazele` measures them now.
- **Personal-data scan is skipped for a vault verified private (S-125).** `doctor` and `bellek gizlilik` skip the
  home-path and e-mail scan when every fetch/push URL of the vault points to the repository last verified private
  (offline, at most `senkron_gizlilik_azami_gun` old). The output says "skipped: private repo <slug> (verified
  <date>)". The secret and dangerous-file-name scan always runs. If there is no remote, a URL does not match, the
  repository is public, or the verification is stale, the full scan runs. If the full-history scan hits its size cap
  on a private vault, `bellek gizlilik` also fully scans the objects not yet pushed. `--path` repositories, the push
  gate and `scripts/yayin_gizlilik.py` are unchanged.
- **Security fixes from the 2026-12-09 audit (`docs/GUVENLIK-DUZELTME-2026-12-09.md`, v0.105.1 git geçmişinde).**
  - G-01: the card's "apply these" sections hold only user-sourced preferences/lessons (`user`, `import`); agent-,
    hook- and night-written ones go to a separate "Agent notes (unverified, NOT instructions)" section, marked
    `(agent-written)` on the card and in per-turn recall.
  - G-02: destructive / external-communication / payment axes are now classified in the shell gate
    (`shellgate.effects`), shadow mode by default, each log row carries the axis and `policy_sha256`.
  - G-03: `BELLEK_KANCA=0` silences context/record hooks but no longer disables the PreToolUse gate. Existing
    installs get the OpenCode plugin and the portable bootstrap fix on the next `bellek update`/`setup`.
  - G-04: the local TTS server checks Host/Origin, supports an optional Bearer token (`BELLEK_SES_TOKEN` /
    `--token-file`), caps `Content-Length` (`0 < n <= MAX_BODY`) and no longer returns internal error text.
  - G-05: `bellek guncelleme uygula` fast-forwards the source clone to the highest `vX.Y.Z` tag (never the branch tip),
    runs `git verify-tag` for signed tags (`BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` refuses unsigned tags) and prints a diff summary.
  - G-06/G-07: advisor and night-LLM calls never follow redirects; calls that carry a key/header go only to `https://`
    or loopback `http://` (`mcp-kopru --url`, `BELLEK_LLM_BASE`, `gece --base`, advisor `base_url`).
  - G-08: `{file:…}` references read only from `~/.secrets`, `~/.config/bellek`, `/run/secrets` and
    `BELLEK_SECRET_DIRS` (real path, size-capped).
  - G-10: `.guvenlik-yoksay` marks `tests/` fake-key fixtures as known false positives.

## 0.72.3 — 2026-12-10

- **Prompt hook stays well within its 5 s budget on huge prompts.** Text normalisation (`terms`, `fold_tr`, `stem`)
  is memoised (the same ≈1 MB prompt was tokenised 5 times), and unknown-term prefix expansion reads the vocabulary
  once with binary search instead of two SQLite queries per term (same choice rule). 1 MB prompt: 2.2 s → 0.87 s.
- Tests: the auto-sync spawn test no longer uses a fixed fake pid (4242 matched a live thread id on Linux).

## 0.72.2 — 2026-12-10

- **Sync no longer hangs silently on a locked credential helper.** Remote git calls (fetch/push) run with
  `GIT_TERMINAL_PROMPT=0`, `GCM_INTERACTIVE=never` in their own process group; on timeout the group gets SIGTERM
  (git cleans its `.lock` files), then SIGKILL, so no orphaned `gh auth git-credential` stays behind. The error now
  names the likely cause (credential helper / locked keyring) and is still counted. A budget-shortened timeout
  stays a deferral, as in `vcs._run`.
- Tests: skill limits (description ≤100, body ≤200 lines) and a rejected successor dropping the previous skill.

## 0.72.1 — 2026-12-09

- **Licensing documents.** `NOTICE` holds the AGPL-3.0-or-later additional terms (section 7(b) attribution
  `Based on bellek — https://github.com/turkerinal/bellek`, section 7(c) marking of modified versions); both READMEs
  have a License section; new `CONTRIBUTING.md` (DCO sign-off, inbound = outbound). `bellek --version` prints the
  attribution on a second line; the first line is unchanged.

## 0.71.1 — 2026-12-08

- **OpenChamber Run button is a human channel; human-only gates hardened.** `bellek proposals approve|reject` and
  `bellek commit --onayla` now also accept the command when the user runs it from a reply's Run button (OpenCode
  `session.shell`, also the TUI's `!command`); before, these needed a TTY and failed. The process right under
  `opencode-pty` is looked up by pid in the OpenCode server's running-shell list (`GET /api/shell`): the agent's bash
  tool record carries `metadata.callID`, a user shell does not. `exec` keeps the pid, so `env -u … exec …` from the
  agent's shell no longer passes (measured: it fooled an environment-only check). The TTY path now also refuses when
  an ancestor carries an agent marker in its initial environment, is `opencode-pty` (shells there have no TTY; a TTY
  there comes from `script`), or is an agent CLI (`claude`, `codex`, `agy`, `gemini`); measured before: an agent got
  past the TTY check with `env -u … script -qec …`. A real terminal (Konsole + fish) still passes. The shell gate
  refuses agent calls to `/api/session/<id>/shell`, and the OpenCode plugin now also asks the gate about Code Mode
  (`execute`): its code is refused when it calls that endpoint or decides a proposal. The Telegram channel is
  unchanged. Known limit: an agent running as the same user that reaches the server API with the server password
  (readable in its environment and in `/proc/<server>/environ`) through text the gate cannot see cannot be told
  apart; that needs an OS-level boundary or an OpenChamber/OpenCode change. Tests: `tests/test_run_dugmesi.py`.

## 0.71.0 — 2026-12-07

- **Pronunciation layer for Turkish speech (`bellek ses`).** The EMA Lightning server now fixes the text before
  EMA's normalizer-tr frontend reads it: a built-in lexicon (`MB`/`KB`/`TB`, `GPU`/`CPU`, `GitHub`, `Wi-Fi`), a
  personal lexicon in `~/.config/bellek/ses-sozluk.json` (re-read on change, overrides or turns off built-ins), and
  ordinals for dotted numbers followed by a reviewed noun (`3. kat` → `üçüncü kat`; same closed-list rule as
  normalizer-tr #73/#74, so `2026. yıl` stays). normalizer-tr itself is not patched; general bugs are reported
  upstream. The layer never blocks speech. Re-run `bellek ses kur` (or copy the server) to use it. Tests:
  `tests/test_ses.py` (`Telaffuz`).

- **Shared MCP servers and skills across CLIs (`bellek ortak`).** OpenCode/OpenChamber, Claude Code and agy each read
  MCP servers and skills from their own config, so what the user adds to one is missing in the others. `bellek ortak`
  lists the union and what each CLI lacks; `--uygula` adds the missing ones and never overwrites or removes an existing
  entry (differences are reported). MCP: OpenCode `opencode.json` (`mcp.servers` or flat), Claude Code via
  `claude mcp add-json -s user` (running Claude processes rewrite `~/.claude.json`), agy `~/.gemini/config/mcp_config.json`;
  files are backed up and written atomically. Secrets are never copied as plain text: a header given as
  `{file:…}`/`{env:…}` (OpenCode syntax) becomes a Claude Code `headersHelper` (`bellek mcp-baslik`) and, since agy
  cannot resolve references, a stdio bridge (`bellek mcp-kopru`, `bellek/edge/`) that reads the key on each start;
  a server carrying a plain-text secret is reported, not synced. OAuth and disabled servers are not synced. Skills are
  shared by symlink to the single source directory (global: `~/.claude/skills` for Claude Code and OpenCode,
  `~/.gemini/config/skills` for agy; vault: `.claude/skills` and `.agents/skills`); only portable Claude desktop
  skills (no `mcp__`/connector dependency) are taken, skills denied in OpenCode do not spread, `bellek*` skills are
  left to the installer, the `agy` skill is not added to agy, dangling links the sync made are removed. Runs by itself
  after `bellek update` and in the nightly turn (`BELLEK_ORTAK=0` turns it off); exclusions in
  `~/.config/bellek/ortak.json` (`haric_mcp`, `haric_skill`). Tests: `tests/test_ortak.py`.

## 0.70.1 — 2026-12-07

- **Code Mode scheduled shell jobs go through the shell gate.** OpenCode Code Mode can create an automation whose
  `{type: "shell", command}` action later runs without a model and without hooks; the gate saw `automation.create`
  but found no file path in it and let it pass, so a scheduled `rm notes/…` was never checked. The command is now
  gated at creation exactly like a shell call (`automation.create` / `automation_create`). OpenCode forwards tool
  calls made inside `execute` to `execute.before` too (with a `codemode` flag; seen in the 2.4.3 binary), so jobs
  created from Code Mode are covered. `prompt` and `code` actions are unchanged. Tests: `tests/test_shellgate.py`.

## 0.70.0 — 2026-12-07

- **Reply language is the first line of the card.** A standing reply-language preference now opens the session card:
  `Reply language: <lang> (user preference [@id]); use it even when the message is in another language.` Source:
  `bellek prefs --reply-language <lang>` (`prefs.json` `reply_language`; `off` clears), else the newest active
  preference/lesson whose `attribute` or a tag is `reply-language` / `response-language` / `answer-language` /
  `yanit-dili` / `cevap-dili` (case, `_`/space/`-` and Turkish letters ignored; its text is quoted as `<lang>`). No
  text heuristic. The AGENTS language rule now says to reply in that language, or without one in the user's language.
  Measured 2026-12-07 (haiku, real vault copy, 4 English questions × 8): Turkish replies 1/32 → 31/32; 12 of the
  31 open with a short "replying in Turkish" remark. Tests: `tests/test_yanit_dili.py`.

## 0.69.0 — 2026-12-07

- **The session card is byte-identical across sessions (prefix cache).** The session id moved out of the card into a
  small block placed after it: OpenCode writes it as its own instruction entry `bellek-oturum` after `bellek-kart`;
  Claude Code, agy and the other hosts get it as the last line of the session-start context. The card says
  `--session <SESSION_ID>` (also in the empty-memory onboarding line). Measured 2026-12-07 on DeepSeek via OpenCode:
  a new session's first turn was 12.7–13.3K uncached tokens because the card differed only in that line. The hook-cap
  check (`max_tail_chars`) now includes the block. Tests: `tests/test_onbellek.py`.
- **Turn context: only what this session has not seen, with its current text.** Records were already not repeated
  within a session; now a record whose text changed since it was shown counts as new, and from the second list on the
  header says earlier records still apply. The OpenCode plugin's session tracker is bounded (`BELLEK_MAX_SESSIONS`,
  default 256; the longest-idle session is dropped). Tests: `tests/test_onbellek_tur.py`, `tests/test_onbellek.py`.

## 0.68.2 — 2026-12-07

- **The bellek skill no longer overrides a standing reply-language preference.** It said "reply in the language they
  write in"; it now says to use the reply language the user's preferences set, and the message language only without
  one. Test: `tests/test_context_english.py`.

## 0.68.1 — 2026-12-07

- **Bridge gate: no more false alarm on project scripts that write to a variable path.** A python heredoc in a project
  folder (`p='x.py'; …; open(p,'w')`) was blocked as `bridge:~/.gemini/config/hooks.json`. A `"/"` string in the code
  (`m.split("/", 1)`) became the target `/`, which counted as a parent of every bridge file, and `git log` in the same
  command matched the "destructive" word list. Now the home directory and its parents are never a bridge-file parent.
  Interpreter code is also checked by its text, even when it has no resolvable target: code that refers to the home
  directory (`~`, `expanduser`, `HOME`, `Path.home()`, `homedir()`) and names every part of a protected path while
  writing is blocked (`Path.home()/'.gemini/config/hooks.json'`, `os.environ['HOME']+…`, node `homedir()`). So is code
  that deletes or moves its parent (`shutil.rmtree(os.path.expanduser('~/.gemini'))`). These were not blocked before.
  RR-18 updated. Tests: `tests/test_bridgegate.py` `InterpreterVariablePath`.

## 0.68.0 — 2026-12-07

- **`bellek ders sina <lesson-id>`: does a lesson change behaviour?** One model call writes a pressure scenario that
  tempts an agent to repeat the lesson's pattern without naming the rule (saved to `.bellek/ders-sina/<id>/senaryo.md`
  so repeats are comparable; `--yeniden` regenerates). N answers (`-n`, default 3) per condition come from fresh,
  read-only headless sessions in an empty folder: A without the memory card, B with the lesson shown as the card shows
  it. One blind grader call per answer returns `COMPLIED: yes|no` and a reason. Output: compliance rate A vs B, with
  a ceiling warning when A already complies. Writes an `episode`, appends `.bellek/ders-sina/<id>/sonuc.jsonl`, and
  adds `sinav` to an existing valid `.bellek/ders-esleme.json` entry (keeps `durum`). Defaults: subject claude haiku,
  grader claude sonnet; `--to`, `--model`, `--hakem-to`, `--hakem-model`. See `docs/lesson-exam.md`. Tests:
  `tests/test_derssina.py`.

## 0.67.0 — 2026-12-07

- **`bellek skill denetle`: drift audit for installed skills.** `bellek skill denetle --baseline` (interactive terminal
  only; refused in agent sessions and under an agent parent process) records sha256, size, mtime and source of every
  file under every skill in the vault skill folders, OpenCode's global sources (`~/.claude/skills`, `~/.agents/skills`,
  `~/.config/opencode/skills`, `opencode.json` `skills`) and `~/.gemini/skills`, `~/.gemini/antigravity-cli/skills`
  into `.bellek/skill-baseline.json` (per machine). `bellek skill denetle` (read-only, agent-safe) lists new, changed
  and removed skills and files and exits 1 on drift; a changed mtime alone is not drift. `bellek doctor` warns on drift
  when a baseline exists. The baseline is a protected gate path and guarded git configuration, so an agent cannot
  accept its own change. See `docs/skill-audit.md`. Tests: `tests/test_skilldenetle.py`.
- **`bellek devret --review`: fresh-context code review.** Hands only the spec (`--spec <file>` or the task text),
  the git diff (`--diff <range>`; default: working tree vs `HEAD` with untracked files, or `main...HEAD` on a clean
  branch; `-d/--dir` picks the project) and the test results (`--test "<command>"` runs first, output tail included,
  or `--test-output <file>`) to a new, read-only session of `claude`, `opencode` or `agy`. No conversation history and
  no memory card: the prompt holds only those blocks, `--devam` and `--mode yaz` are refused, and the subprocess gets
  `BELLEK_SKIP=1`. The reviewer answers BLOCKING / NON-BLOCKING / TESTS MISSING / `VERDICT: PASS|FAIL`; exit 0 only
  on PASS. The prompt is capped (`inceleme_istem_chars`, 60000; diff truncated with a note listing changed files).
  Saved to memory as a handoff episode (tags `devir`, `inceleme`). See `docs/review.md`. Tests: `tests/test_inceleme.py`.

## 0.66.0 — 2026-12-07

- **Lesson mapping follows supersede.** When a lesson is superseded, its `.bellek/ders-esleme.json` entry is copied
  to the new id; `ders denetle` also credits an old key to its active successor, so existing vaults heal.
- **Quote check picks the right session (A-9).** Without `--session`, the host session id from the environment is
  used; if several sessions changed in the last 30 minutes, `--authored-by user` is refused until `--session` is given.
- **Push scan for project repos.** An agent `git push` from a repo outside the vault to a public or unknown remote
  runs the privacy scan on the unpushed commits; a found secret blocks the push and leaves the decision to the user.
- **agy settings protected.** `~/.gemini/antigravity-cli/{settings,hooks,config}.json` cannot be written or deleted
  by agents while the agy bridge is installed.
- **Shadow mode for new shell rule classes.** A new class is evaluated on every agent shell command but never blocks:
  a match is counted as `would_block` (`log/counters.jsonl`, labels class and reason) and written to the day's log
  with the class, reason, path label, command hash and a redacted, shortened command (no secret values). Each class
  has a mode in `policy.json`: `"kabuk_siniflari": {"<class>": "shadow" | "enforce" | "off"}` (default shadow; the
  file is protected, so only the user can switch). `bellek gate --golge [--gun N]` shows counts per class and reason
  plus recent examples, so after a week you can decide whether to enforce. Existing enforced gates are unchanged.
  See `docs/RESIDUAL-RISK.md`.
- **New shadow class `sir_okuma`: reading or sending secret files.** Detects commands that read
  (`cat ~/.ssh/id_rsa`, `base64 ~/.gnupg/…`, `grep TOKEN .env`), copy (`cp ~/.ssh/id_ed25519 …`,
  `tar czf k.tgz ~/.ssh`) or send out (`curl -d @.env`, `curl --data-binary @~/.aws/credentials`, `scp ~/.ssh/…`,
  a read piped into `curl`/`nc`/`ssh`) private keys, `.env` files, `*.pem`/`*.key`, `~/.netrc`,
  `~/.config/gh/hosts.yml` and agent auth files. Listing (`ls ~/.ssh`), public keys (`*.pub`), example env files and
  using a key (`ssh -i`) are not flagged. Tests: `tests/test_golge.py`.

## 0.65.3 — 2026-12-06

- **`bellek commit --onayla` can be approved from Telegram.** A new human channel (the Telegram channel flag plus a numeric user id, same bar as the proposal channel) is refused in an agent environment or with an agent ancestor and blocked by the shell gate in agent shells. The Telegram router offers it only for a bare `bellek commit --onayla <paths>` command after the Run button was refused: one-time or always (exact command only), then the Run button reopens.

## 0.65.2 — 2026-12-06

- **Approving a proposal whose targets are already archived now succeeds.** Previously the gate refused with `target_inactive` (e.g. the user archived the old record by hand first) and the proposal stayed open forever. Now, when every target is already archived, the decision is recorded and the proposal is closed without archiving again; any other gate failure (expired, evidence changed, a target still active) still refuses.

## 0.65.1 — 2026-12-06

- **The root gate no longer treats heredoc data as commands.** A heredoc body consumed only as data (`cat > f <<'EOF'`, `tee`, `git commit -F -`) is no longer scanned for root calls, so writing documentation that mentions the root command is not blocked. The body is still scanned when its line feeds a shell or interpreter, when an unquoted delimiter body contains command substitution, or when the script also runs a file (`bash f`, `./f`, `. f`, `chmod`, `ssh`, `xargs`, …). Tests: `tests/test_yetki_heredoc.py`.

## 0.65.0 — 2026-12-06

- **Approve or reject proposals from a chat button.** `bellek proposals approve|reject <id> --kanal telegram
  --kimlik <numeric user id>` is a non-interactive human channel for a bot that relays its owner's button press.
  It is refused when any agent environment marker is set (`CLAUDECODE`, `CODEX_SANDBOX`, `OPENCODE`,
  `BELLEK_AGENT`) or an agent CLI is among the calling process's ancestors (Linux), and the shell gate now blocks every agent shell command that approves or rejects a proposal or
  uses the channel. The decision is recorded as the user's with source `telegram:<id>:proposal:<proposal>`, counted
  (`proposal_decided`) and committed. `bellek proposals list --json` now includes the proposal's summary lines
  (`ozet`). See S-124 in `docs/DECISIONS.md`.

## 0.64.0 — 2026-12-06

- **An agent can no longer remove its own global hook.** The gate protected only vault paths; the global bridge files
  bellek installs outside the vault (`~/.claude/settings.json`, `~/.codex/hooks.json` + `config.toml`,
  `~/.gemini/config/hooks.json`, `~/.config/opencode/plugins/bellek.js`) could be deleted or edited away by the
  agent, turning the memory gate off in every folder. Now, while a file carries bellek's hook, shell writes to it
  are blocked and Edit/Write is simulated: it passes only if bellek's hook entries stay intact and hooks are not
  switched off (`disableAllHooks`, `allowManagedHooksOnly`, `env.BELLEK_*`). Other settings in the same file can
  still be changed. A bridge that is not installed adds no friction.
- **Fewer rejected writes.** The most frequent rejection of agent writes was `--topic` on a `fact`/`decision`
  (25 in two weeks): it is now kept as a tag, with a one-line note on stderr. A quote not found in its `--ref` file
  now gets a hint: how many characters of the quote match and where the agent's own quote diverges, a letter-case /
  Turkish i / markdown difference, or the size cap. The file's text is never shown and verification is unchanged.
- **`bellek gizlilik --path <dir>`** runs the pre-push privacy check (secrets, absolute home paths, e-mails in
  git history) on any git repository, e.g. a project before `git push`; no vault is needed and only the folder name
  is printed. A folder that is not a git work tree now exits 2 and is never reported clean (this also applies to a
  vault that is not a git repository, which used to exit 0).
- **Shell gate closes three measured bypass families** (RR-12, RR-13, RR-16): `tar -x` without `-C` and `unzip`
  without `-d` write to the current directory (stdout/list/test modes stay allowed); `env -C DIR` (also `-iC`,
  `--chdir`) runs the command in that directory; `sh -c CODE ARG0 ARG1` expands `$1`/`$@` like `find -exec`, with
  correct quoting for paths with spaces. Option values no longer leak into tar/unzip mode letters (`tar -tf a.tar.xz`
  was treated as extraction).
- **Residual-risk registry.** `docs/RESIDUAL-RISK.md` lists 18 measured shell-gate bypass families (RR-1…RR-18):
  what the gate blocks, what still catches the rest, and the decision; each family has a fixture in
  `tests/test_shellgate_rr.py` that fails when the behaviour changes. Rule: a new bypass gets a fixture first.
- **Fixed a shell-gate bypass:** a command containing the text `*** Begin Patch` skipped the shell gate entirely
  (e.g. `rm notes/a.md # *** Begin Patch`).

## 0.63.3 — 2026-12-06

- `bellek doctor` reports a fail-open event only if it happened in the last 7 days and names where it came from; older ones stay in the counters.

## 0.63.2 — 2026-12-06

- A repeated vault sync failure is now shown as `ERROR` in the card header; card overflow or `dikkat=false` no longer hides it.
- An agent can no longer replace a user-authored preference or lesson with different text on its own (`user_approval_required`); stale facts are still superseded automatically.
- The publish privacy check also finds Windows and `/root/` home paths and well-known secret formats; `--etiket` creates a local tag only when clean and never pushes.
- `bellek-gece` and `ema-tts` units get `OnFailure=hata-bildir@%n.service` when that template exists; unit arguments escape `%`.
- The update check runs `git ls-remote` outside the current repository.

## 0.63.1 — 2026-12-05

- Documentation cleanup: the external comparison and acknowledgement sections were removed.
- The vault migration command is now `bellek import-vault` (same behaviour).

## 0.63.0 — 2026-12-05

- **OpenChamber/OpenCode settings set themselves up.** As soon as OpenChamber or OpenCode is noticed (their settings
  files exist), bellek writes every recommended setting, not only the three conflicting tools: keep-warm "Selected
  sessions" for 1 hour and the compaction values from `docs/cache.md` (`keep.tokens` computed from your models' windows
  so no window loops; 75% headroom only when a large window exists; background compaction off). It runs in
  `bellek setup`, after `bellek update` and at session start (in the background, at most every 6 hours), so an
  OpenChamber installed later is picked up too. Backups are kept; a commented `opencode.json` is left alone.
- **Your later changes win.** bellek remembers what it wrote (`~/.config/bellek/openchamber.json`) and never overwrites
  a value you changed afterwards; `bellek openchamber --uygula` pulls everything back to the recommendation.
  `BELLEK_OPENCHAMBER=0` / `--no-openchamber` turn it off.
- **Password-protected OpenChamber no longer fails silently.** Its local endpoint answers 401 when a UI password is set,
  so writing through it never worked there. bellek does not log in: the settings wait and are written the next time
  OpenChamber is closed; `bellek doctor` shows what is waiting.
- **Claude Agent is counted.** opencode compaction now applies to Claude Agent sessions (measured: ~249K, a 1M window);
  the docs said the opposite and are corrected. With OpenChamber and the `claude` CLI present, its window enters the
  compaction checks.

## 0.62.0 — 2026-12-05

- **The global bridge is on by default.** `bellek setup` now installs the global hook (with a `.bak` backup) for the
  CLIs present on the machine even when an agent runs it without the wizard, the same default the wizard already
  offered; bellek then works in chats opened in any folder. Opt out with `--no-global` or `BELLEK_GLOBAL=0`; `--global`
  stays as a compatibility flag and overrides `BELLEK_GLOBAL=0`. Updates still need the user's approval.
- The clean-HOME install test now expects the night fallback chain introduced in 0.61.0.

## 0.61.0 — 2026-12-05

- **More works out of the box.** Two things that used to need the user are now automatic by default:
  - **Night LLM fallback chain on first setup.** When both OpenCode and Claude Code are logged in and no `--cli`/`--model`
    is given, `bellek setup` and `bellek gece kur` install the chain `opencode → claude` instead of a single CLI, so
    the night run keeps working when one account hits its quota. Only CLIs that pass the probe call are added; an
    explicit `--cli`/`--model` still installs a single CLI.
  - **Stale records are fixed without asking.** The vault's agent instructions now say: when a record contradicts
    something the agent measured (command output, a file), it writes the corrected record with `--supersedes` and
    tells the user in one line. It asks first only when the fix would give it more authority or loosen a user
    preference.

## 0.60.0 — 2026-12-05

- **The new-version notice is no longer lost or buried.** It used to be appended to the end of the session card,
  which sits near the 10,000-character hook cap (the end can be cut) and which agents treated as a side note, often
  mentioning it last or not at all. It was also silenced for everyone for 7 days by the first session that saw it,
  so a night run or delegated session could take it from the user's chat. Now the notice leads the first turn's
  context of every new chat (once per chat, until the user updates; a newer release shows again), starts with
  "IMPORTANT" and tells the agent to make it the first line of its reply in the user's language, never a closing
  note. Delegated sessions (`bellek devret`) do not get it. The card no longer reserves room for it.

## 0.59.4 — 2026-12-05

- **A record whose source was renewed keeps its date.** Re-anchoring wrote today's date as `valid_from`, so a
  0.7.5 session record and a 0.40.0 decision showed up as the card's "Recent sessions/decisions". The original
  `valid_from` is now kept, the card's history sections sort by `valid_from` (equal to `created` for ordinary
  writes), and records re-anchored by 0.59.0-0.59.3 get their date back in the next night run without a model call.

## 0.59.3 — 2026-12-05

- **A pinned status with no new records is refreshed without the model.** In the live run the model's rewrite of a
  short, unchanged status was rejected by the verifier every night, so the stale-date warning never cleared. When no
  record mentions the thread since its date and the old text fits the size cap, the code keeps the text word for
  word, sets today's date and appends "(<first date> sonrası yeni kayıt yok)"; the first date is kept on later
  refreshes.

## 0.59.2 — 2026-12-05

- **Night CLI calls get 240 s instead of 90 s.** In the live night run deepseek-v4.1-flash needed 60-75 s on the longer
  repair prompts; two accounts were cut off at exactly 90 s and the fallback chain dropped to a costlier link
  without need. A short call still returns in seconds; the cap only bounds a hung CLI.

## 0.59.1 — 2026-12-05

- **Doctor repair fixes from the first live night run.** The fallback chain worked (three accounts timed out, the
  fifth link finished the run), but nothing was repaired:
  - Pinned status: a thread titled "bellek — …" matched no records (two title words were required, records only
    say "bellek"), and the oldest records were picked first. Now the thread's main name is matched and the newest
    records are used.
  - When there are no new records, the "no new records since <date>" note is added by code; the verifier rejected
    it as invented when the model wrote it.
  - Quote verification now uses the write-time standard (the quote confirms a concrete fact of the record and does not
    contradict it) instead of requiring one phrase to carry the whole record.

## 0.59.0 — 2026-12-05

- **The nightly LLM review has an ordered fallback list (S-120).** `bellek gece kur --zincir "opencode:a/model,
  opencode:b/model, claude:sonnet"` (env `BELLEK_LLM_ZINCIR`) probes every link once at install and refuses only if
  none works. At night a link that fails (exit code, error event, timeout, empty or unparseable answer) hands over to
  the next; the working link sticks for the rest of the run; `gece durum` shows the list, the link that ran and the
  links that failed. Call cap and `agy` exclusion are unchanged.
- **The night run repairs `doctor` warnings it can fix safely** (`bellek/doktorbakim.py`, at most 10 actions/night):
  - Stale file source: the model proposes a quote from the current file; it must appear verbatim in the file and a
    second call must confirm it supports the record. The record is rewritten with the same text and the new quote
    (`authored_by=night`, supersedes the old one). If a newer active record fully covers it, the old one is archived
    instead (reversible). User statements are never touched. Decisions are cached per record and file state.
  - Stale pinned `Durum (date):` paragraph: rewritten with today's date from recent records, without version numbers
    or test counts, within the doctor's size cap, confirmed by a second call; the rest of the file is untouched and a
    file edited meanwhile is not overwritten.
  - Warnings that remain are listed in `gece durum` as "elle kalan uyarı".

## 0.58.0 — 2026-12-05

- **Vault sync no longer stalls silently (S-119).** On the live vault one uncommitted launcher (left by the 0.55.1
  update) made every automatic sync fail for ~14 hours (63 attempts) while the session card showed nothing.
  - The launcher's standard content (current or older release, executable) is no longer treated as tampering, so an
    engine-written launcher can never block a commit again.
  - A file that cannot be committed no longer stops the whole sync: if it is unstaged and does not touch incoming
    changes, committed history is still pulled and pushed; the file stays out and is reported (`commit_disi`).
    Overlapping or staged leftovers still stop the sync.
  - A failing sync is visible: after 3 failures in a row and 6 hours without success it is a `doctor` error and a
    line in the session card's attention block telling the agent to inform the user.
  - The last successful sync is stored separately; the warning gives the real age ("14 saattir … son başarı …")
    instead of a fixed "3 gündür" once the 20-entry history fills with failures.
  - `bellek commit --geri-al <path>` restores a guarded path or a hand-edited record to `HEAD` (deletes it if new).
    Agents may run it; hook and `doctor` advice now point to it instead of `git checkout`, which the shell gate
    blocks. Logs are never restored automatically.

## 0.57.0 — 2026-12-05

- **Vector search on Windows.** Windows CPython has no `AF_UNIX`, so the warm embedding server now speaks TCP bound
  only to `127.0.0.1` on a random port there. It writes a `0600` endpoint file (port, random token, pid) next to the
  socket path; every request carries the token (checked with `hmac.compare_digest`) and requests without it are closed
  unanswered. Linux/macOS keep the UNIX socket; `BELLEK_VEKTOR_TCP=1` runs the TCP path on Linux for tests.
- **No hook stall when the server is gone.** Connecting to a closed local port takes ~2 s on Windows (measured), so the
  client first checks the endpoint file and that the server pid is alive (`OpenProcess`, never `os.kill` on Windows)
  and caps the connect at 0.3 s. Measured on a clean Windows 11 VM: hook 195 ms with a killed server or a stale
  endpoint, 197 ms with a live one; semantic recall finds "Pamuk" for "evcil hayvanın ismi".
- **Visual C++ runtime.** onnxruntime needs it and a fresh Windows 11 lacks it. `vektor kur` now stops before the
  ~450 MB download and says so; `--vcredist` (or answering yes in a terminal, or the setup wizard's default) installs
  the official Microsoft package via winget, else from `aka.ms/vs/17/release` after checking a valid Microsoft
  Authenticode signature (one administrator prompt). Verified on a clean VM without winget: setup with `--vcredist`
  installed the runtime and vector search in 119 s.
- **Windows housekeeping.** The server opens `vektor.db` per request and keeps its log and working directory outside the
  vault, so the vault folder can be deleted while it runs (verified; the server then exits and removes its endpoint
  file). Server lock uses `msvcrt` on Windows; `vektor durum` shows RAM on Windows and the transport.
- The static gate now allows TCP only to the `LOOPBACK` constant (no name resolution, `0.0.0.0`, IPv6 or
  `SO_REUSEADDR`); `vcredist.py` imports no network module (PowerShell downloads).

## 0.56.0 — 2026-12-04

- **First-run setup wizard.** Bare `bellek setup` in a human terminal now asks, in order: (1) the language — Türkçe,
  English, or any other language typed by name (the wizard itself speaks Turkish or English; another language falls
  back to English text but is still saved), (2) shows the detected operating system (Linux distro, Windows 10/11,
  macOS), Python, git, the agent CLIs found and notes for that system (Windows: no vector search, Git Bash needed for
  Claude Code hooks; macOS: untested on a real Mac), and (3) installs with all defaults on **Enter** (`--global`
  included), or customizes vault/projects paths, vector search, nightly LLM, OpenChamber, global bridge and git one by
  one. `q`, Ctrl-C or Ctrl-D cancels before anything is written (exit 1).
- **The chosen language is kept.** It goes to `~/.config/bellek/config.json` (`dil`, `dil_adi`) and, on a new vault, to
  `pinned/Core.md` as a line telling every agent to talk to the user in that language. Non-Turkish choices get English
  `pinned/` starter templates (file names unchanged). `extra` catalog texts follow the saved language before `LANG`.
- **Agents are unaffected.** The wizard never opens without a terminal, inside an agent session, or when any setup flag
  is given. New flags: `--dil tr|en|<name>` (INSTALL.md now passes the user's language), `--sihirbaz` (force the
  wizard, e.g. Git Bash/mintty where stdin is not a TTY), `--sorusuz` (never ask).

## 0.55.2 — 2026-12-04

- **Refreshed launcher is committed.** 0.55.1 rewrote the vault `./bellek` launcher during `update` but left it out of
  the engine's own commit, so `doctor` reported it as changed outside a bellek command. `update` and
  `install --refresh` now commit it like the other files they write; a launcher that was already tampered with before
  the command is still not trusted.

## 0.55.1 — 2026-12-04

- **`bellek update` refreshes the vault launcher.** The root `./bellek` script (and `bellek.cmd` on Windows) was only
  written by `setup`, so the 0.55.0 Git Bash fix never reached updated or synced vaults. `update` now rewrites the
  launcher bellek wrote; a user's own `bellek` file or a missing launcher is left alone.

## 0.55.0 — 2026-12-04

- **Windows and macOS support (S-118).** One codebase now runs on Linux, Windows 11 and macOS. Platform differences
  live in small helpers; Linux behaviour is unchanged. The full test suite passes on Linux and on a Windows 11 VM;
  macOS is covered by unit tests only and has not been run on a real Mac.
  - **Nightly audit on Windows and macOS.** `gece kur` registers a per-user Task Scheduler task from XML on Windows
    (no admin or password; `StartWhenAvailable` catches up a missed run; `pythonw.exe`, so no console window) and a
    `~/Library/LaunchAgents/com.bellek.gece.plist` loaded with `launchctl bootstrap` on macOS. `gece kaldir` removes
    both, `gece durum` shows the next run. The environment comes from the same `0600` `gece.env` through the new
    `night --env-file`. Run from an elevated (administrator) shell, `gece kur` warns: the task runs unelevated and
    cannot read files created there (measured on Win11). `BELLEK_GECE_ZAMANLAYICI=0` skips the OS scheduler. Verified
    end to end on Windows 11 (task triggered, status file written, removal checked).
  - **Agent and hooks on Windows.** The vault `./bellek` script calls `py -3` under Git Bash/MSYS/Cygwin (Claude
    Code's shell on Windows has no `python3`) and `python3` elsewhere, so a synced vault works on both. A
    `bellek.cmd` launcher is written next to it (`%` escaped, non-ASCII paths in the console OEM code page). The
    portable OpenCode plugin defaults to the same interpreter as the hook command (`py` on Windows). Interpreter paths
    with spaces (`C:\Program Files\...`) are quoted in hook commands.
  - **Safety gates.** The shell gate maps Git Bash paths (`/c/Users/...`, `C:/...`) to native paths and matches
    `rm.exe`, `RM.EXE`, `bash.exe -c` as `rm`/`bash`. Text passed to external CLIs never goes through `cmd.exe`: npm
    `.cmd` wrappers are resolved to `node cli.js` (BatBadBut); unsafe text is refused if they cannot be resolved. The
    decision gate recognizes settings under `%APPDATA%`/`%LOCALAPPDATA%`.
  - **Processes and files.** Timeouts kill the whole process tree (`taskkill /T`). Appends to logs and counters are
    serialized under `.locks/append.lock` (Windows `O_APPEND` is not atomic; a counter was lost under 8 parallel
    writers). Directory removal handles read-only git objects (`_io.rmtree`; direct `shutil.rmtree` is banned by a
    static test). Old session state is pruned after the lock is released.
  - **Encoding and paths.** CLI and hook entry points use UTF-8 streams; all text I/O and subprocess calls state
    `encoding="utf-8"`; Windows `file:///C:/...` URIs and absolute skill paths (`C:\...`, UNC, `~\...`) are read;
    vault-relative output uses `/`. The vault `.gitattributes` gets `* -text`, so `core.autocrlf` does not rewrite
    notes or logs. `senkron.anonim_okunur` also isolates `USERPROFILE`.
  - **Vector search.** Not available on Windows (no `AF_UNIX`); `vektor durum` says so instead of crashing and recall
    falls back to keyword search. On Linux/macOS a socket path over the limit (107/103 bytes) moves to
    `/tmp/bellek-<uid>/`.

## 0.54.0 — 2026-12-04

- **Bug hunt fixes (S-117).** A full read-only audit of the engine found 17 reproducible defects; each now has a
  regression test (1456 tests).
  - Shell gate: a command name hidden in a variable or command substitution (`R=rm; $R -rf <vault>/notes`) is
    expanded; an unresolvable command word treats its path arguments as write targets. Destructive operations on
    the vault root or one of its ancestors (`rm -rf <vault>`, `find <vault> -delete`, `mv <vault> …`) are denied;
    creating files inside an ancestor directory and work in sibling projects stay allowed.
  - Privileged-command approval layer: the escalation word hidden behind an assignment, alias, command
    substitution or backticks is refused instead of slipping through.
  - Policy: missing `rules` axes are filled from the defaults (the file may only tighten); `doctor` reports them.
  - Secret scan: the dangerous-name rule also applies to modified (not only new) binary files.
  - `doctor` no longer crashes on an undefined counter name in its fail-open handler; a static test checks every
    `audit.count` name.
  - `init --vault PATH` initialises PATH (it used to initialise the current directory).
  - `prefs.json` is written atomically under the write lock; a corrupt file is moved aside as `prefs.json.bad`.
  - Nightly LLM: a previously managed key is deleted when the key mode changes or on removal; a key source is
    required (no implicit reuse); a failed `enable --now` and `gece kaldir` without unit files no longer leave an
    enabled timer behind.
  - SQLite read-only URIs are percent-encoded; temporary files use unique names; a symlinked `opencode.json` keeps
    its link; non-string `vault`/`projects` in `config.json` give a clean error; `card --breakdown` measures the
    longest host tail; the `extra` discovery hint honours the configured projects folder.

## 0.53.0 — 2026-12-04

- **Extra packages (`bellek extra`, S-116).** Optional packages now live in a separate catalog repository
  (default `https://github.com/turkerinal/bellek-extra.git`, override with `BELLEK_EXTRA_KAYNAK`). The engine
  stays generic: it contains no package names or catalog content.
  - `bellek extra guncelle | liste | ara | goster | kur`: clone/update the catalog into
    `<vault>/.bellek/extra/`, validate it (version 1, name regex, safe relative paths, bilingual summaries,
    trigger lists), list/search/details, and copy a package into the projects folder or `--hedef`.
  - `kur` refuses an existing target unless `--guncelle`; it only overwrites files that come from the package,
    never deletes user files, never copies `.git`, and never executes anything from the package.
  - Discovery: a trigger phrase in the user's message adds one short English hint to the turn context (at most
    once per session; latest 200 sessions tracked under `.bellek/extra/`). The hint never enters the session
    card or recall index, works even when there are no record hits, is skipped for ack-only prompts, and
    **never touches the network** — it only reads the local catalog note.
  - The catalog clone and notes are ignored by the vault's git; errors are short Turkish messages, never a
    traceback.
  - The catalog note is refreshed at most once a day by the existing detached background update check
    (`bellek guncelleme kontrol`); same opt-outs (disable update checks or `BELLEK_EXTRA=0`). Hooks never use
    the network.
  - Docs: `docs/extra.md`, `docs/extra.tr.md`; tests: `tests/test_extra.py`.

## 0.52.0 — 2026-12-03

- **Privacy clean-up of the public repository (S-115).** The public history was replaced by a single clean snapshot; older tags were removed.
  - Personal traces removed from docs, comments and test fixtures (the owner's form of address and favourite colour used as examples, a private model provider's name and endpoint, local folder and old vault names, session IDs).
  - Nightly HTTP backend: stage 1 no longer calls a provider-specific decision endpoint; both stages use the standard `/chat/completions` with the same prompt as the CLI backend (`llm_decision_model` default is now a chat model).
  - New `scripts/yayin_gizlilik.py`: pre-release privacy gate for the public snapshot (home paths, e-mail addresses, and a private denylist kept outside the repository; exit 1 blocks publishing). Tests: `tests/test_yayin_gizlilik.py`.
  - Vault push privacy check cache `senkron_gizlilik_cache_saat` 24 → 1 hour: if the vault repository is ever made public, pushes stop within an hour.

## 0.51.0 — 2026-12-03

- **New-version notice is now a firm prompt and checks more often (S-114).** Reported by a user: a release went unmentioned until they asked.
  - Check interval `guncelleme_aralik_saat` 24 → 6 hours (several releases can land in one day).
  - The session-start line now tells the agent to recommend updating and insist BEFORE the user's request, and after the user agrees to run `./bellek guncelleme uygula`, then resume the request (≤ 220 characters, reserved budget unchanged). User approval is still required.
  - New `bellek guncelleme uygula`: `git pull --ff-only` in the engine's source clone (`.bellek/motor/SOURCE`) → `bellek update` → `bellek doctor` with the new engine; stops at the first failing step, never resets anything, exit 1 on failure.
  - Tests: `tests/test_guncelleme.py` (`Uygula`, updated notice and interval tests).

## 0.50.0 — 2026-12-03

- **Decision gate (S-113).** A new built-in skill `bellek-karar` and a line in the vault `AGENTS.md` block: before a recommendation or decision that changes a setting or default, costs money or quota, or is hard to undo, the agent states the user's goal, separates measured from assumed, runs a pre-mortem and says how to roll back, leading its answer with the unmeasured risk.
  - `bellek karar sina --amac … --oneri … [--kanit …]`: hands goal, proposal and evidence (never the agent's reasoning) to a read-only agent in a fresh context (default: a new session of the calling CLI; `--to`, `--model`, `prefs.json` `karar_hakem`), which ends with `VERDICT: HOLDS|WEAK|BROKEN`; saved to memory as an episode (`--no-record` skips). `bellek devret` internals gain `allow_self` (read-only only) and a caller-built prompt.
  - Hook: editing a configuration file outside the vault (home dot folders, `/etc`) adds a one-time note per file (max five per session); counter `decision_gate_on`; off with `"karar_kapisi": false` or `BELLEK_KARAR=0`.
  - Docs: `docs/decision-gate(.tr).md`. Tests: `tests/test_karar.py`.
- **Fix: `bellek devret --to opencode --mode oku` failed on OpenCode V2** (`Agent not found: "bellek-oku"`): `opencode run` attaches to the shared background service, which never sees the client's `OPENCODE_CONFIG_CONTENT`. Read-only runs now pass `--standalone` (private server, config read from this process). Found by the first live `karar sina` run.

## 0.49.1 — 2026-12-03

- **CLI vector query carries the project name; single-term gate `explicit_term_r_idf` 0.60 → 0.90 (S-112, Experiment 5).**
  - Explicit (`bellek recall`) searches scoped to a project embed `"<scope>: <query>"`; the hook (strict) and global queries are unchanged (in the hook it doubled irrelevant hits).
  - Tuning sets v2–v4: CLI recall@5 0.900 → 0.917, irrelevant hits 521 → 449. Blind v5: recall@5 unchanged (0.77), irrelevant 265 → 213, MRR 0.622 → 0.663.
  - Rejected in the same experiment: larger embedding models (gemma-fp32, Qwen3, e5-large) and a reranker — no gain on blind v5, too heavy for a 4 GB GPU.

## 0.49.0 — 2026-12-03

- **Read-only hardware probe (`bellek sistem`) and one-time GPU vector evaluation note (S-111).**
  - Added `bellek sistem [--json]` (read-only, stdlib only, fail-open per field): reports CPU model/cores, total/available RAM, free disk on the vault filesystem, laptop/battery detection (`/sys/class/power_supply`), OS, GPUs (NVIDIA via `nvidia-smi` with 5 s timeout + CUDA version from header; when missing, other GPUs from `/sys/class/drm` or `lspci` marked `"not usable for bellek GPU vector (needs NVIDIA CUDA)"`), current vector backend (`off` / `cpu` / `cuda`), active record count (`mode=ro`), and the S-83 reference trade-off.
  - **One-time detached check and session-card note:** on `SessionStart`, if `.index/sistem.json` (derived, 0600, git-ignored) is not cached yet, the hook spawns the probe detached (never blocks for `nvidia-smi`). Once cached, if vector search is installed on CPU and an NVIDIA GPU is present, the session card gets one short lowest-priority English line inside `card_budget_chars` (never pushes out rules, preferences or attention; dropped and counted via `omitted_total` if no room; never shown in `UserPromptSubmit`), prompting the agent to inspect `./bellek sistem` and recommend `./bellek vektor kur --gpu` only if worthwhile and only after asking. Marked shown after the first injected session card; `./bellek sistem --yeniden` re-probes and re-arms the notice; `./bellek prefs --sistem-kontrol off` (`"sistem_kontrol": false` in `prefs.json`, default on) disables it.
  - Added the agent decision guide ("Should I use the GPU?" / "GPU kullanmalı mıyım?") to `docs/vector-search.md` and `docs/vector-search.tr.md`, and a one-line mention to `INSTALL.md` Step 4. Tests: `tests/test_sistem.py`.

## 0.48.0 — 2026-12-03

- **Moot pair proposals close themselves:** the night sweep moves a `merge` / `archive_duplicate` proposal to `proposals/.expired/` when one of its evidence records is no longer active (archived, disputed or forgotten by hand). No record changes, so no human approval is needed; before, such a proposal stayed open (and on the card's Attention line) for up to 30 days.
- **Default-ON setup for CPU vector search, keyless nightly LLM review, and OpenChamber conflicting tool settings; GPU stays manual (S-109).**
  - `bellek setup` now runs CPU vector search install and keyless nightly LLM review (`opencode`/`claude`) by default without needing `--vektor` or `--gece`; added `--no-vektor` and `--no-gece` opt-outs while keeping `--vektor` / `--gece` accepted as backward-compatible no-ops, and honouring `BELLEK_VEKTOR=0` to keep offline/test setups from downloading. `--global` remains an explicit flag (used in `INSTALL.md`). Failure behaviour stays fail-open (exit `0`, one line with reason and retry command).
  - `bellek setup` now runs `openchamber.uygula()` by default when OpenChamber's settings file exists (silent no-op when OpenChamber is not installed; opt-out `--no-openchamber`). Prints one line listing changed keys, `api` or `dosya` + backup path (`openchamber.uygula` now includes `yedek` on file writes), and `./bellek openchamber` inspect/undo hint; failures are fail-open (`failopen_total`, `where="setup:openchamber"`, exit `0`).
  - **GPU vector search not proposed at install:** CPU is always the default; GPU (`./bellek vektor kur --gpu`) is documented as an optional manual choice in `INSTALL.md`, `docs/vector-search(.tr).md`, and `docs/DECISIONS.md` (S-109) with the S-83 measured trade-off (query 16→13 ms, CPU time 72→11 ms, full re-embed 19→4.7 s, same retrieval quality ±1 case vs RAM 0.6→1.06 GB, +350 MB VRAM, disk 0.44→2.8 GB — too small a gain for the cost).
  - Updated `INSTALL.md` (Step 0 discloses all three defaults and opt-outs; Step 2 command simplified to `bin/bellek setup ... --global`), `AGENTS.md`, `README.md`, `README.tr.md`, `docs/hosts(.tr).md`, `tests/test_install_doc.py`, `tests/test_kurulum_uctan_uca.py`, and `scripts/kurulum_sinama.py`.
- **Nightly LLM review, HTTP endpoint route: reasoning chat models no longer fail stage 2 (S-110).** The confirm request used `max_tokens: 400`; a reasoning model could spend all of it thinking and return empty content, so the same pair failed every night. It now sends `max_tokens: 2500` with `reasoning_effort: low`, reports truncation explicitly, ignores drafts inside `<think>` blocks, and accepts spelling variants of the fixed labels (`aynı`, `AYNI`, `Çelişki`). Failures still never archive, skip only that pair, and stay visible in the Attention line.

## 0.47.0 — 2026-12-03

- **Keyless nightly LLM review via OpenCode / Claude Code CLI, `BELLEK_KANCA=0` hook silence, and `setup --gece` (S-108).**
  - **CLI model backend (`bellek/llm.py`, `BELLEK_LLM_CLI=opencode|claude`):** runs `opencode run --archived --format json [--model provider/model] <prompt>` or `claude -p --output-format json --restricted --strict-mcp-config [--model M] <prompt>` (never `--bare`, so keychain/OAuth logins stay usable; `agy` is explicitly out of scope and rejected). Runs in a private `0700` empty directory under `$XDG_CACHE_HOME/bellek/gece-cwd` (never the vault or `/tmp`) with closed stdin, timeout + process-group kill, stripped nested-session env vars, and `BELLEK_KANCA=0`. Both judge stages (and `kartbakim`) use chat prompts with record texts wrapped as data (`<kayit_eski>`/`<kayit_yeni>`) and never call a provider-specific endpoint; archiving still requires both stages to agree (`authored_by=night`, reversible). Robust JSON parsing turns any CLI/parse/timeout error into `LLMUnavailable` (fail-open, counted, surfaces in the session-card Attention line). A shared nightly call cap (`llm_cli_max_calls`, default `20`, override `BELLEK_LLM_MAX_CALLS`) across `night.run_llm` and `kartbakim.run_card` protects subscription quotas and stops gracefully without raising an error.
  - **Hook silence (`BELLEK_KANCA=0`):** every hook entry point (`bellek/cli.py`, `bellek/hosts/hook.py` `main`/`handle`, `opencode_plugin.js`, `pi_extension.ts`, `hermes_plugin.py`, portable `_bootstrap`) exits immediately doing nothing for every event when `BELLEK_KANCA=0`, preventing nightly CLI calls from injecting cards, blocking turns, or writing records even with global bridges installed.
  - **Auto-detecting `bellek gece kur` & `setup --gece`:** `bellek gece kur` without `--base` auto-detects an authenticated CLI (order: `opencode` via `opencode.db`/`auth.json`/`opencode auth list` without printing secrets, else `claude` via restricted `"ping"` check); supports `--cli opencode|claude` to force and `--model` to pick; `bellek gece durum` reports the active backend (`cli` or `endpoint`); the `--base` OpenAI-compatible endpoint route remains supported as an alternative. `setup --gece` (now part of `INSTALL.md`'s default `setup ... --vektor --global --gece` block) auto-configures nightly review when an OpenCode/Claude Code login is found, or prints a one-line enable hint otherwise. Updated `INSTALL.md`, `AGENTS.md`, `README.md`, `README.tr.md`, `tests/test_kurulum_uctan_uca.py`, and `scripts/kurulum_sinama.py`.
  - **Install-time model probe:** `gece kur` makes one test call before writing the timer; if OpenCode's default model is rejected by its provider it falls back to a logged-in Claude Code (and says why), a forced `--cli` with a failing model is refused with a `--model provider/model` hint. The env file pins `PATH` (the chosen CLI's directory first) because `systemd --user` may not include `~/.local/bin`.
- **Ready-by-default fresh install and `bellek gece` (S-107).**
  - **Short IDs ON by default** (superseding S-88's off default): `views.load_prefs` and `inject.short_ids_enabled` now default to `True` when `prefs.json` omits `short_ids` (explicit `"short_ids": false` or `bellek prefs --short-ids off` turns them off and survives mode switches). Short labels (`[@xxxx]`) are now printed consistently across the session card, per-turn hook recall & topic context (`inject.prompt_context`), and development-mode project rules (`gelistirme.project_rules`), while free-form `doc:` entries keep their full ID.
  - **Fail-open CPU vector install at setup (`setup --vektor`):** runs the CPU-only `vektor` install (measured footprint: ~232 MB venv + ~219 MB model ≈ 451 MB on disk) after normal setup; skips if already installed. On any failure (offline, venv/pip/disk), removes any half-installed venv/model cache, never writes `vektor.json`, records `failopen_total` (`where="setup:vektor"`), prints one clear line with the reason and `./bellek vektor kur` retry command, and exits `0` so recall stays fail-open lexical.
  - **Opt-in nightly LLM review CLI (`bellek gece kur|durum|kaldir`):** stores `BELLEK_LLM_*` settings and key only in `0600` files under `~/.config/bellek/` (honouring `XDG_CONFIG_HOME`, never in the vault); supports `--key-env`, `--key-file`, `--provider`, optional `--model` (reusing `llm.py` defaults when omitted), and `--saat` (default `03:30`). Installs a daily `systemd --user` service + timer (`Persistent=true`) on Linux when available, or prints exact manual/cron instructions and exits `0` with `zamanlayici: yok`. Failing `night --llm` runs record `.index/gece-durum.json` and set `gece_hata` in `.index/dikkat.json` so the next SessionStart card shows `nightly LLM review failed (./bellek gece durum)` in its Attention line; clears on the next successful run or `gece kaldir`.
  - **Automatic global bridge for detected CLIs (`setup --global`):** installs global bridges only for host CLIs present on the machine (`claude`, `codex`, `opencode`, `agy` — binary on `PATH` or existing config dir) using `.bak` backups and the vault's embedded launcher, prints bridged hosts plus exact `--global --uninstall` undo commands, and never touches uninstalled hosts.
  - **INSTALL.md, AGENTS.md, README(.tr).md & E2E checks:** Step 0 discloses folders, measured CPU vector footprint, global bridge, and exact network endpoints (GitHub, PyPI, Hugging Face; no user data sent); Step 2 uses `setup ... --vektor --global`; Step 5 asks about nightly LLM review (forbidding pasting keys into chat) and private GitHub backup alongside the new-version notice. Extended `tests/test_kurulum_uctan_uca.py` and `scripts/kurulum_sinama.py` to cover `setup --global` (with fake `claude` + `.bak.1` verification) and offline `setup --vektor`.

## 0.46.0 — 2026-12-02

- **Pending-attention notice on the session card (S-106).**
  - The session card now adds one short English line (`Attention: … Tell the user once and ask before acting.`, ≤ 200 chars) only when there is something pending to act on: open proposals (`proposals/*.md`, excluding `.expired/`), `bellek ders denetle` problems above an existing baseline (`kanitsiz + kanit_kayip > baseline`), or `bellek karar denetle` suspicious decisions (`suphe > 0`).
  - Zero audit cost at SessionStart: `night.run` computes the lesson/decision counts at most once per night interval and writes derived state to `.index/dikkat.json` (0600, atomic, outside git); `inject.build_card` never calls `denetle`, only reads that small JSON file and lists `proposals/*.md`. Missing file is silent; corrupt file is fail-open and counted via `audit.count(..., "failopen_total", where="card:dikkat")`.
  - Budget & priority: counted inside `card_budget_chars`, never pushes rules or preferences out (dropped and counted via `omitted_total` + `Card.attention_omitted` when rules overflow or no room remains). Appears at SessionStart only, never on per-turn `UserPromptSubmit`.
  - Turned off with `"dikkat": false` in `prefs.json` or `bellek prefs --dikkat off` (default on; survives mode changes). `bellek doctor` keeps its `BİLGİ: denetim` line. Tests: `tests/test_dikkat.py` (14 tests).
- **Fresh-machine clean-HOME end-to-end install test and manual verification script.**
  - Added `tests/test_kurulum_uctan_uca.py` (skipped only if `git` is unavailable; uses the suite's temp root so nothing is left in `/tmp`, clean `HOME`, minimal `PATH`, `BELLEK_GUNCELLEME=0`, no parent `BELLEK_*`): clones the local checkout into `$HOME/bellek-projects/bellek`, runs `bin/bellek setup $HOME/bellek --projects $HOME/bellek-projects`, checks version, `doctor` (`TAMAM`), `recall`, git commits, host files for every entry in `install.HOSTS`, `$HOME` walk (only `~/.config/bellek/config.json` outside vault and projects), simulates a full Claude Code turn (`SessionStart` → `UserPromptSubmit` → `./bellek write --authored-by user` → `Stop` → second `SessionStart`), and verifies second `setup` idempotency.
  - Added `scripts/kurulum_sinama.py` running the same steps verbosely with per-step `PASS`/`FAIL` for pre-release manual checks; documented in `docs/updates-and-errors.md`, `docs/updates-and-errors.tr.md`, `README.md`, and `README.tr.md`.

## 0.45.0 — 2026-12-02

- **Read-only lesson and decision audits (`bellek ders denetle`, `bellek karar denetle`) (S-105).**
  - `bellek ders denetle [--json] [--baseline-yaz]` classifies every active `lesson` record as `kanitli` (existing `source_type=file` ref, existing test/rule file path mentioned in text/body/pattern such as `tests/test_*.py`, `policy.json` or `projects/<p>/Kurallar.md`, or mapped evidence; another memory note under `notes/` is never counted as evidence), `kapsam_disi` (only via an explicit non-empty `gerekce` in optional `.bellek/ders-esleme.json`), `kanit_kayip` (declared ref or map path no longer exists), or `kanitsiz`. Invalid map entries, missing map paths, `notes/` map targets, and unknown/inactive IDs are reported under `bozuk_esleme`. Exit code is `1` only when `kanitsiz + kanit_kayip` exceeds the saved derived baseline (`.index/ders-baseline.json`, written with `--baseline-yaz`); without a baseline it exits `0` with a hint. Never writes under `notes/`.
  - `bellek karar denetle [--json]` inspects every active non-action `decision` record and mechanically checks concrete references without judging prose: `bellek <subcommand>` names and 2nd-level operations introspected from `bellek/cli.py`'s argparse parser, backticked file paths against engine repo / vault / project roots, backticked `--flags` on referenced subcommands, `S-NN` (and addendum forms such as `S-96 ek`, `S-85 sonucu`) design-record IDs resolved against the engine repo's `docs/DECISIONS.md` (parsed once per run; unknown IDs -> `suphe`, and IDs mentioned in a later design record/addendum with an explicit Turkish/English removal/replacement marker from `KALDIRMA_ISARETLERI` in the same sentence or removal heading + lead sentence -> `suphe`, while extension addenda without removal markers stay `guncel`), and `bellek X.Y.Z` / `bellek vX.Y.Z` version mentions against `CHANGELOG.md` headings. Removal-aware: a missing command/path/flag or superseded `S-NN` appearing in the same sentence as a removal marker in the decision's own text is reported valid with note `kaldırıldığı yazılı`. Both the human table and `--json` list every failing reference with its reason per suspicious decision. Read-only; always exits `0`.
  - `bellek doctor` shows one non-failing info line with `kanitsiz` and `suphe` counts only (not added to the session card); the built-in `bellek-doktor` skill documents the read-only report → user approval → `--supersedes` / `dispute` fix workflow.
  - Tests: `tests/test_denetle.py` (20 tests, including D14 read-only / open-interception checks, circular `notes/` evidence rejection, and fake `DECISIONS.md`/`CHANGELOG.md` coverage).

- **The voice model gives its RAM back after 2 hours without use (S-104).** `ema-tts.service` used to hold ~0.5 GB (torch + model) as long as the service was up. Now the always-listening server stays at ~25 MB and the model runs in a separate `--worker` process: the worker opens with the first speech request, and if no request arrives for `--idle-minutes` (default 120) it is closed, returning ~0.36 GB to the system (measured 356–368 MB). The next request reopens it, answers, and the 2-hour window starts again (first response after a cold start ~3–3.6 s, warm ~0.3 s). `/health` and `bellek ses durum` show whether the model is in RAM and how many minutes are left, without loading it; a crashed worker is restarted once for the same request; `--idle-minutes 0` keeps the old always-loaded behaviour. Tests: `tests/test_ses.py` (26; the new lifecycle tests are red on the old server), `tests/fake_ses_worker.py` exercises the framing with a real child process.

- **No forgotten vector server for trial vaults; the test suite leaves nothing in `/tmp`.** On 2026-11-29 an agent made a trial vault with `mktemp -d /tmp/opencode/dil.XXXX`, ran a later `bellek recall` there with the real `HOME`, so the real `~/.config/bellek/vektor.json` was read and a ~700 MB vector server started for the trial vault; the vault was never deleted, so the "vault deleted → server exits" guard never fired and the server sat idle for 1.8 h. Now:
  - A vault in a temporary directory (`/tmp`, `/var/tmp`, `/dev/shm`, `$TMPDIR`) has vector search off by default (`vektor.is_temp_vault`, `vektor.enabled(root)`); only an explicit `BELLEK_VEKTOR=1` turns it on. Recall, session warm-up and `bellek vektor durum` honour this (`durum` says so).
  - The server's idle timeout depends on the vault: main vault `vektor_idle_s` (120 min, unchanged), temporary vault the new `vektor_idle_tmp_s` (5 min); `serve` caps it even if the caller passes more.
  - The spawn lock (`bellek-vektor-*.spawn`) is removed on every exit path (already running, model load failed, idle exit) and when starting the server fails; hundreds of stale lock files had piled up.
  - Tests: one temporary root per run (`tests/__init__`: `tempfile.tempdir` and `TMPDIR`, deleted at exit), `BELLEK_GUNCELLEME=0` so hooks no longer start a detached update check that reached the network and recreated `~/.cache` under a deleted temp `HOME`; `helpers.CLEAN_ENV` carries `TMPDIR` and `BELLEK_GUNCELLEME=0`; leaking tests got `addCleanup`. A full run used to leave ~17 `tmp*` directories in `/tmp`; now none. `tests/test_gecici_temizlik.py`.
- README shortened (489 → 232 lines, English and Turkish): long optional topics now have a short note in the README and their full text in `docs/` (each in English `.md` and Turkish `.tr.md`): `cache.md` (keep-warm, compaction, hosted-provider cache), `voice.md` (EMA Lightning read-aloud), `hosts.md` (agy hooks, OpenChamber), `sudo.md`, `development-mode.md`, `vector-search.md`, `github-backup.md`, `updates-and-errors.md`, `architecture.md`. No text was dropped.
- README (English and Turkish): installation is now the first section, right after the introduction. "Easy install (with an agent, recommended)" shows the sentence to send as its own copyable block; "Manual install" follows with the real clone address (the English README had the placeholder `<depo>`). Host details (agy, OpenChamber) moved under "Host-specific setup".

## 0.44.0 — 2026-11-29

**Secret scanner catches more credential shapes; a forgotten fact stays forgotten on re-import.**
- **A forgotten fact stays forgotten when its source is read again (S-102).** Previously a record that came from `import-vault`, `backfill`, a hook or the nightly run and was hidden with `bellek unut` came back as a new active record when the same source was imported again. Automatic writes (`authored_by` import/hook/night) whose content hash matches a forgotten record are now a no-op; an agent or the user can still write the same text on purpose (S-58). Known limit: after `unut --tamamen` the hash is gone, so that record can return.
- **Secret scanner catches more credential shapes (S-101).** Measured against CopilotKit/openbot's MIT-licensed redaction cases (48 secret-bearing samples): 23 → 33 caught, still 0 false alarms. New heuristic patterns: `Bearer` tokens, OAuth codes/tokens in URL queries, session cookies in `Cookie:`/`Set-Cookie:` headers, upper-case `…_KEY=` assignments with long values, `secret <long hex>`; `password_assign` now also catches short or spaced quoted values (`SECRET='two words'`) and skips quoted placeholders; `jwt` accepts short signatures. Heuristic only: not used for source-code scanning (`kesin` level).
- The recommended sentence now gives the raw INSTALL.md address (`raw.githubusercontent.com/.../main/INSTALL.md`): plain Markdown for the agent's fetcher. Right after the repository went public the `github.com/.../blob/` page answered HTTP 503 while the raw address answered 200; the blob address is still given next to it.

## 0.43.0 — 2026-11-29

**Docs in English; an agent installs from the INSTALL.md link alone.**
- `README.md` in English, Turkish version `README.tr.md`; each links to the other. `AGENTS.md`, `INSTALL.md` and the pyproject description in English.
- `INSTALL.md` is a standalone install guide: in any folder the user tells an agent CLI *"Install bellek by following https://github.com/turkerinal/bellek/blob/main/INSTALL.md"*; the agent clones the repo before cloning anything else (`pull --ff-only` if present), runs `setup` from `$HOME` with an explicit target, and verifies. If the link belongs to a fork, the fork is installed. The raw file URL is also given.
- `CHANGELOG.md` translated to English. `docs/` (DECISIONS, research audit, brainstorm) stays Turkish as a historical record, with an English note at the top. CLI messages are still Turkish.
- **Search works in every script.** Combining marks of abugida scripts (Devanagari, Bengali, Tamil and other Indic scripts, Thai, Lao, Tibetan, Myanmar, Khmer, Balinese, Javanese, Brahmi family) are no longer stripped or treated as word breaks: "बैकअप" used to shrink to "कअप" and "সার্ভার" to "রভ". Thai, Lao, Myanmar and Khmer (no spaces) are split into character pairs like CJK, so "พอร์ต" inside running Thai text is found. Latin/Greek/Cyrillic accents, Arabic harakat and Hebrew niqqud are still folded; Turkish and English terms are unchanged. `INDEX_VERSION` 9 → 10: existing indexes rebuild automatically. `tests/test_cok_dilli.py`.
- `tests/test_install_doc.py`: the repo URL in the install block stays equal to `guncelleme.VARSAYILAN_DEPO`, and the README link to INSTALL.

## 0.42.0 — 2026-11-29

**Error reports: bellek's own internal errors are recorded, the agent tries to fix them first, and if it can't, the user opens a GitHub issue without personal information (S-100).**
- Unexpected exceptions (an error the CLI doesn't recognize, an error the hook swallows fail-open, the nightly run, session summary, index catch-up) are written to `.index/hatalar.json`: outside git, local, not synced. Identical errors are merged into one record by fingerprint (`H-xxxxxxxx`: exception type + bellek frames, excluding line numbers) with a growing count; at most 50 records.
- **Context is not polluted:** there is no error-reporting text on the card, in `AGENTS.md` or in the skill list. Only when a new error has occurred does a short note enter the next turn's (or session start's) context, once; on a CLI crash the note is directly in the error output. The note tells the agent to first find and fix the cause with `bellek hata goster` and `bellek doctor` (`bellek hata cozuldu` if it was a local problem), and if it is a bellek bug, to show the user the `bellek hata bildir` draft. An error marked resolved that recurs is announced again.
- `bellek hata [liste|goster|bildir|cozuldu] [id]`. `bildir` prints the issue title, body and a pre-filled `github.com/<depo>/issues/new?...` link; if an issue with the same fingerprint exists (anonymous, read-only search; only the fingerprint is sent; `--cevrimdisi` disables it) it shows that instead of a new issue. **The engine does not open issues or use tokens:** the user opens the link and submits it themselves. Fork distributors: `BELLEK_HATA_DEPO=sahip/depo`.
- Scrubbing: vault/home/package paths, other home directories, user and machine name, e-mail, credentials in URLs, secret patterns, and quoted text longer than 40 characters (could be note content) are removed; the trace is only frames of the bellek package (relative path, line, function); no code lines or local variables are carried.
- `doctor` warns about the number of open internal errors. On an unexpected error the CLI prints a single scrubbed line and the ID instead of a stack trace (exit code 70).
- The network part (link, search) is in `github.py`; `hatarapor` is network-free (loaded on the hook path; the network-invariant test guards it).
- An independent audit (agy gemini-4-neon-xhigh, read-only) gave 13 findings; 12 were confirmed with red tests and fixed: apostrophe/multi-line quoted text, PEM body, `Bearer`, URL credentials in every scheme, password values with spaces, long→short and case-insensitive machine name (including the FQDN short name), note file name (derived from note text), Windows double-backslash paths are scrubbed; the trace is only absolute-path frames of the bellek package; hook helpers never throw; the note enters after the turn context is built, not at session start (the session card is up against the 10,000-character hook ceiling, so the note would be cut from the end); the record file is locked, 0600, written via a unique temp file; corrupt entries are pruned; the link stays within limits with a UTF-8 body too; `goster`/`bildir` don't bring the note back again; a short/ambiguous ID is reported with a separate error type; only a well-formed fingerprint goes to the network.
- A second audit round (same model) approved (no high/medium issues); the remaining low findings were also closed: `b'…'` bytes repr, Windows note path, natural-language password phrase (`password is …`), escaped quoted password value; the plain word "token" is no longer removed needlessly.
- Tests: 1194 → 1227.

## 0.41.1 — 2026-11-26

**9 confirmed findings from an independent audit fixed (S-99).** The findings came from a read-only review by a Gemini model; each of the 12 claims was verified against the code, with a test that is red on the old code.
- Development mode printed project rules without checking validity: superseded, disputed, archived or forgotten lessons/preferences came through as "apply these" (the forgotten record's ID was also visible).
- Shell gate: `git -C/vault` (attached), `GIT_DIR=… git …`, `export GIT_DIR=…`, `--work-tree=/vault` let writes to the vault git slip through; `gh api -XDELETE` and `-ftitle=x` let writes to GitHub slip through.
- agy: on a first turn without a card (before SessionStart was seen) the same turn could be processed twice; the end-of-turn info note overwrote the development protocol queued in the same turn (the protocol never came again in the session).
- Topic layer: a topic rule that didn't fit the budget was silently dropped; it is now counted in the "+N more" tail; `bellek konu ata @xxxx` resolves a short ID; `bellek konu oner` doesn't suggest the project folder path as a topic.
- `--authored-by user` quote validation couldn't match Turkish capital İ/I with a lowercase quote (the word "İngilizce" quoted as "ingilizce" was rejected).
- `bellek prefs ekonomik|normal|manuel` deleted the `gelistirme: false` setting in `prefs.json`, silently turning development mode on.
- Tests: 1180 → 1194.

## 0.41.0 — 2026-11-26

**Topic layer: the card doesn't overflow with situational preferences (S-98).**
- All global preferences and lessons were printed in full on every session's card. The card budget is pinned to the hook ceiling (8400) and can't grow; in the live vault half of the 24 preferences belonged to a single tool, account or project (one CLI tool 5, one model provider 5, a few projects…) and every new preference pushed core rules off the card. Cleaning up with archiving was temporary.
- Optional `topic` field for preferences and lessons: `bellek write --topic agy`. A topic record is not printed in full on the card; it collapses into a single index line (`Topics: agy 5 · webapp 5 …`). If the topic matches the card's scope (`webapp` → `webapp-api`) it shows in full. When a topic name appears in the user's message (agy'de, webappdev, Webapp) that topic's rules arrive at turn start first and in full, without waiting for lexical ranking; once per session.
- `bellek konu` (core/topic counts), `bellek konu oner` (suggestions for topicless records from registered topics and project names; doesn't write), `bellek konu ata <id>... --konu <konu|->` (rewrites with the same text, source and author, supersedes the old one; `-` removes the topic).
- `doctor` counts card overflow only for core records; the warning suggests `bellek konu oner`. The vault `AGENTS.md` block tells the agent how to use `--topic`.
- Index version 9 (`notes_meta.topic`): rebuilt automatically on first open.
- Tests: 1162 → 1179.

## 0.40.3 — 2026-11-25

**A second vector server was started for the same vault, leaving the first unreachable.**
- If a socket existed, the server checked "is it alive" with a 0.5 s ping. If the first server was busy at that moment the ping failed, and the second server deleted the socket and took its place. The first one held ~0.5–1 GB RAM for 2 hours on an unreachable socket (measured on the live vault).
- Now a per-vault file lock (`.lock`) is taken before the model loads; if the lock is held, the second server never starts. A server whose socket was taken over anyway notices it in the per-minute check, shuts down, and doesn't delete the new owner's socket.
- Tests: 1160 → 1162.

## 0.40.2 — 2026-11-25

**The vector server was left orphaned, consuming RAM.**
- Even if the vault was deleted, `bellek vektor serve` waited out its 2-hour idle timeout; each server started for temporary (test, canary) vaults held ~700 MB RAM. In a measurement 9 orphan servers held ~6 GB. While idle, the server now checks the vault once a minute; if the vault or the `.bellek-vault` marker is deleted, it shuts down immediately. The 2-hour idle shutdown stays as is.
- Source: test subprocesses running with a clean environment (`env={"PATH": ...}`) lost the `BELLEK_VEKTOR=0` setting of `tests/__init__`, read the developer's real `vektor.json` and started a server for every temporary vault. These subprocesses now use `helpers.CLEAN_ENV`; a static test requires the clean environment to disable vectors.
- Tests: 1157 → 1160.

## 0.40.1 — 2026-11-25

**OpenCode: a false test reminder from the old plugin after an update is prevented (S-96).**
- The OpenCode plugin is loaded once at server start; `bellek update` refreshes the engine (Python) immediately but the plugin in the running server stays old. Because the old plugin didn't send test commands to the hook, after code edits a "tests not run" note landed at every turn end, even when tests were run. The new plugin sets a `plugin_dev` flag on every load; without the flag no test trace is kept in OpenCode. In OpenCode, development mode takes effect when the server is restarted.
- Tests: 1156 → 1157.

## 0.40.0 — 2026-11-24

**Development mode: turns on automatically when the agent starts editing code in a git repo (S-96).**
- On the **first code edit** in a git repo outside the vault, a short development protocol enters that turn once: for bug fixes a red test first, run the test in that turn and show its output before saying "it works", don't trust a subagent's report, commit after each step. Doc/config edits don't trigger it.
- If the repo is a registered project and the session was opened in another scope (OpenChamber session in the vault, project in another folder), **that project's lessons and preferences** come too; previously they didn't show on the card.
- **Test reminder:** if code changed after the last test command, once per segment at turn end. In Claude Code/Codex the turn continues; in OpenCode the note goes to the next turn. In Claude Code the test command is read from the session transcript (no hook added to every `Bash` call); the OpenCode plugin sends only shell commands matching a test pattern to the hook; in 2.x the protocol enters mid-turn via the `bellek-gelistirme` input.
- To disable: `"gelistirme": false` in `prefs.json` or `BELLEK_GELISTIRME=0`. New counters: `dev_mode_on`, `dev_test_gate`.
- Idea from obra/superpowers' `verification-before-completion` and TDD skills; the mandatory skill loading was not adopted.
- Verified live on Claude Code 2.1.330 and OpenCode 2.3.2. The Claude Code canary found two bugs and both were fixed: the transcript repeated tool calls later (only model lines are read); the test reminder swallowed the "no record" gate that turn (they merge into a single block).
- Tests: 1135 → 1156.

## 0.39.2 — 2026-11-24

**Audit fixes: the fixes from 0.38.1 brought into the 0.39 branch.**
- **The hook crashed on huge queries.** A message with tens of thousands of unique terms exceeded SQLite's variable limit with a single `IN (...)` list in lexical search (`too many SQL variables`). Terms are queried in chunks of 500; order and score unchanged.
- **`GH_TOKEN` could leak into error text.** When both `GITHUB_TOKEN` and `GH_TOKEN` were set, `_scrub` removed only the first; now every set token is removed.
- **`bellek github baglan` didn't work on a second device without a vault.** Although the command doesn't use it, it looked for a vault first and exited with "vault bulunamadı" (vault not found).
- `kartbakim`: unused `frontmatter` import removed.
- Tests: 1134 → 1135 (two-token scrub test); `test_policy_file_trust` is skipped under root.

## 0.39.1 — 2026-11-23

**Card overflow persisted: rules now come before history, and nightly maintenance also sees project cards (S-95).**
- **Root cause 1 — budget allocation.** In the card's 1st pass each section took its own share: while preferences and lessons didn't fit, the card held 2-3 old decisions and session summaries. History sections (`Son kararlar`, `Son oturumlar`) now take only their NEWEST items in the 1st pass; the rest of their share comes in the 2nd pass after preferences and lessons. With an ample budget history still comes in full. On the live vault (8400): preferences/lessons not fitting on the global and two project cards 2/7/5 → 0/0/0; the cost on project cards is 1-2 old decisions and at most 3 open tasks (visible with `./bellek task list`).
- **Root cause 2 — nightly maintenance blind spot.** `doctor` measures overflow on the global card AND every project card; nightly card maintenance (S-86) looked only at the global card. Overflow on a project card was never handled at night, and the warning stayed every day. `kartbakim.omitted_rows` now counts every registered project card too.
- Tests: 1132 → 1134 (`test_recall_inject.RulesBeforeHistory`, `test_kartbakim.ProjeKartiTasmasi`; both red on the old code).

## 0.39.0 — 2026-11-23

**`bellek devret --to agy`: hand work to agy (Antigravity CLI) the same way as to Claude Code and OpenCode (S-94).**
- `./bellek devret --to agy [--model <kimlik>] [--mode oku|yaz] [--devam <konuşma>] "<görev>"`; `--to claude|opencode` also works from agy. A calling agy is recognized by the `ANTIGRAVITY_CONVERSATION_ID`/`ANTIGRAVITY_AGENT` markers (checked first, since an agy launched from inside OpenCode inherits the `OPENCODE*` variables); `ANTIGRAVITY_*` markers are not carried to the subprocess.
- agy runs in every mode with `--sandbox` and destructive-command denial (`--settings` deny list: `devir.AGY_DENY`); `--dangerously-skip-permissions` is never used. `oku` (default) = `--mode plan`: no shell or file edits in headless. `yaz` = agy's Auto mode (no `--mode` passed): `accept-edits` was not used because it rejects every shell command in headless runs.
- The result is read from a single JSON line (`response`, `conversation_id`, `status`, `denied_actions`); if `status` is not SUCCESS, or it stops with an empty response at the first denied action, the handoff counts as FAILED and what was denied is written in the result. `--model` is reported on a successful run (agy output doesn't carry the running model). The timeout is passed to agy as `--print-timeout`.
- Live verification (agy 1.5.14, gemini-4-neon-low): `oku` wrote no files and ran no commands; `yaz` wrote with the file tool and ran a shell command; `--devam` remembered the previous turn; `bellek devret` from inside a delegated agy exited 2 via the chaining guard.
- Tests: 1127 → 1132.

## 0.38.1 — 2026-11-24

**Audit fixes.**
- **The hook crashed on huge queries.** A message with tens of thousands of unique terms exceeded SQLite's variable limit with a single `IN (...)` list in lexical search (`too many SQL variables`; 32766 in the standard build). It didn't show on Debian/Ubuntu's high-limit SQLite. Terms are queried in chunks of 500; order and score unchanged (holdout v1 output identical).
- **`GH_TOKEN` could leak into error text.** When both `GITHUB_TOKEN` and `GH_TOKEN` were set, `_scrub` removed only the first; now every set token is removed.
- **`bellek github baglan` didn't work on a second device without a vault.** Although the command doesn't use it, it looked for a vault first and exited with "vault bulunamadı" (vault not found).
- Test: `test_policy_file_trust` is skipped under root (under root every file belongs to root); two-token scrub test.

## 0.38.0 — 2026-11-23

**Audit release: backup sync lockup, agy gate tightening, search fixes (S-91, S-92, S-93).**
- **Automatic sync locked up permanently (S-91).** The pre-push privacy gate scanned the vault's ENTIRE git history; once history exceeded the 64 MiB ceiling the scan counted as "partial" and the push stopped every time (3 days live, 119 failed attempts; the warning was visible in `doctor`). The gate now scans only objects NOT YET PUSHED to the remote (`rev-list --all --not --remotes=<uzak>`): the remote history was already scanned and can't be undone. If there is no remote branch (first push) the full history is scanned; the ceiling and the "a partial scan doesn't say clean" rule still apply. `bellek gizlilik --gonderilecek [UZAK]` shows what the gate scans; a `kapsam:` line in the output.
- **Hyphenated ID search (S-92).** The query "S-60 kararı" reduced `S-60` to `60` and returned the S-80 record. IDs like `S-60`, `ADR-0007`, `D-68` are indexed and searched as an extra token (`s-60`); the parts stay in place. Index version 8 (rebuilt on first open).
- **Acknowledgement/filler messages (S-92).** A message consisting only of words like "tamam", "evet devam et", "ok go on" doesn't inject records in the hook (previously 5 unrelated records came). In a mixed message these words are removed from the hook query ("tamam devam et, gizlilik taraması" no longer promotes records containing "tamam"). Manual `bellek recall` is unchanged. Holdout v1/v2/v3 hook and CLI measurements identical (no regression).
- **agy gate (S-93, independent review + manual verification).** PascalCase path keys (`Path`, `TargetFile`) in `call_mcp_tool` inner arguments escaped the gate; `file://`-prefixed paths and `{"Path": ...}` items in list fields weren't recognized; `call_mcp_tool`/write-named tools with malformed JSON were not fail-closed; if the agy payload translation blew up, the payload was emptied and allowed. All closed. Two of the review's claims were rejected: the shell tool passes on gate failure (D7, deliberate), and the bridge staying silent in a vault subdirectory is correct (agy loads parent `.agents/hooks.json` up to the repo root; re-measured with a live experiment).
- Tests: 1112 → 1127.

## 0.37.0 — 2026-11-22

**Native agy (Antigravity CLI) adapter, verified live (S-90).** The old guess-based `antigravity` adapter was rewritten from scratch; the host name is `agy` (`antigravity` resolves to the same adapter as a legacy name).
- The hook contract was measured with a real model on agy 1.5.14: `SessionStart` card as a persistent `systemMessage`, `PreInvocation` (once per turn) relevant records + quote capture via `lastUserInput`, `PreToolUse` D14 write gate (`write_file`/`edit_file`/`write_to_file`/`replace_file_content`/`multi_replace_file_content`/`sed_file`/`notebook_edit`, shell gate `run_command`/`send_command_input`, `call_mcp_tool`), `PostToolUse` edit trace, `Stop` views + end-of-turn commit + a one-time "no record"/tampering reminder (`decision: continue`).
- agy has no `SessionEnd`: if no record is written despite the reminder, a deterministic `episode` is written in the continuation turn's `Stop`. Since `Stop` output carries no context, non-blocking info comes in the next turn's `PreInvocation`.
- Duplicate protection: if two registrations (vault `.agents/hooks.json` + global bridge) see the same event, card and quote are processed once; the bridge command with `--bridge` stays silent when the vault has its own hook. If SessionStart wasn't seen (hook installed after the conversation started), the card is given at the first `PreInvocation`.
- Install: `bellek setup` writes `.agents/hooks.json` to the vault; `bellek install --host agy --global` adds an absolute-path bridge to the personal `~/.gemini/config/hooks.json` (only the `bellek` entry; other hooks are kept, `--uninstall` removes only ours). Old `antigravity` installs migrate to the new format on `--refresh`/reinstall.
- `doctor`: agy hook files (missing events, "yazma kapısı KAPALI" (write gate OFF) if PreToolUse is absent, bridge to a nonexistent vault, missing `--bridge`).
- `shellgate.SHELL_TOOLS` includes agy shell tools; `destination_path`/`absolute_path` added to `PATH_KEYS`.
- Live evidence (`agy -p`, gemini-4-neon-low, temporary vault copy): the card reached the model, the relevant record came per turn, writing `notes/zzz.md` was rejected at the gate (the model received the error message, the file wasn't created), an `authored_by=user` record quoting the user's message was accepted, end-of-turn commit `(agy)`.
- Tests: 1075 → 1109.

## 0.36.0 — 2026-11-18

**`bellek show` multi-fetch (S-89, roadmap item 7).** Read-only.
- `bellek show <id> <id> ...`: full and short (`@xxxx`) IDs mixed, at most 10 per call (`show_max_ids`; more means exit code 2, none are shown).
- Output in the given order, as blocks headed `=== [i/n] sorgu → kimlik ===` and a summary line; with `--json` an array (`query`, `id`, `result` | `error` | `skipped`). A duplicate ID (in full or short form) once.
- Resolution per ID: an ambiguous/not-found ID is written as an error (with candidates) in its own block, the others still come; exit code 1. No guessing.
- Total output ceiling `show_multi_max_chars` 24000: a record is not cut in half, a record exceeding the ceiling is listed as "ATLANDI" (skipped); the first record is always printed.
- A forgotten record's text stays hidden; the single and multi paths use the same function (`_show_payload`).
- Single-ID usage unchanged in output and exit code (regression test). Card and AGENTS text unchanged.
- Tests: 1064 → 1075.

## 0.35.0 — 2026-11-18

**Card prefix measurement and optional short IDs (S-88, roadmap item 2).**
- `bellek card --breakdown [--json]`: character breakdown of the card (header, section headings, the `- [kimlik] ` prefix and the ID within it, item text, +N lines, line breaks; the total equals `len(kart)` exactly). Per section fitting/not fitting, prefix and ID share; tail and hook ceiling separately. Record text is not printed.
- Measurement on a live vault copy: prefix 1748/8292 characters (21.1%), the ID itself 19.0%. KIYAS's "21%" claim confirmed.
- `prefs.json` `short_ids` (default OFF; `bellek prefs --short-ids on|off`): on the card, `@` + a SHA-1 base32 prefix instead of the record ID (at least 4, extended until unique among all IDs in the index). Fixed document IDs (`doc:...`) stay full.
- Commands taking IDs (`show`, `dispute`, `archive`, `restore`, `unut`, `advise`, `task done|set`, `write --supersedes`) resolve short IDs; if there is no match or it is ambiguous the command doesn't run and lists candidates (a private candidate only by its label). Full IDs work unchanged.
- Echo rejection also recognizes a truncated line with a short label; a line carrying another record's label doesn't produce a variant.
- `bellek card --short-ids on|off` previews without writing to prefs. A mode change (`prefs ekonomik`) keeps `short_ids`.
- Tests: 1047 → 1064.

## 0.34.0 — 2026-11-18

**Usage report: `bellek kullanim` (S-87, roadmap item 1).** Read-only; the index is opened `mode=ro`, not built/upgraded.
- Per record, within the window (default 14 days, `--days N`): card and prompt appearances, recall hits (per mode), character share.
- Characters injected and percentage share per kind; appearances per host (only the `host` field of the session file).
- List of ACTIVE preferences/lessons/decisions/procedures never shown (marked "yeni" (new) / "son <tarih>" (last <date>)); IDs only, no text.
- `--json` full output, `--limit` text list length. On an old schema, empty or corrupt index it notes this and doesn't crash.
- Carried over from the previous release: card maintenance fixes (response limit, project label of a moved lesson, retrying old rejected entries).
- Tests: 1031 → 1047.

## 0.33.0 — 2026-11-18

**Nightly card maintenance (S-86).** Preferences/lessons that don't fit on the card are cleaned up at night with a chat model; no suggestion is left, it is applied directly (user decision).
- New `kartbakim.py`; `bellek night --llm` runs duplicate pairs first, then card maintenance. If there is no overflow, the model isn't called.
- The model (`llm_card_model`, default `deepseek-v4.1-flash`) only chooses `tut | arsivle | proje`; a second separate call verifies, a disagreement means "tut" (keep).
  `arsivle`: a record covered by another active record; `proje`: only agent/nightly lessons, moved into project scope as a new record (the old one superseded).
  User statements and preferences are not moved into project scope. At most `card_tidy_max` (5) actions per night; decisions cached in `.index/kart_kararlari.json`.
- Undo: archive via `restore`; every action leaves a `decision` record and a `night_kart` log.
- `llm_confirm_model` default `qwen3.8-flash-next` → `deepseek-v4.1-flash` (duplicate pair confirmation).
- `BELLEK_LLM_PROVIDER` takes multiple accounts comma-separated (`hesap1,hesap2,hesap3`); on 5xx/429/timeout it moves to the next account (a hosted DeepSeek endpoint gave 503 and 50 s delays under load), not on 4xx.
- Tests: 1019 → 1031.

## 0.32.1 — 2026-11-18

**Subagent `bellek-arastir` reverted (outcome of S-85).** User decision: the agent isn't useful; back to the previous state.
- Removed: OpenCode and Claude Code subagent, the `bellek agent-gate` command and related tests. Installed files deleted.
- Why: on the same three memory questions direct search was 1.5-2x cheaper than the subagent (12-15 k / 17-30 k tokens) and 1.5-4x faster;
  no difference measured in main context. The subagent made 12-14 tool calls for a single question. Accuracy was equal.
- Kept: fix for the intermittently failing `test_f8_dizin_adi_sanitize_edilir` (`_` in the temp directory name).

## 0.31.0 — 2026-11-18

**Optional Turkish text-to-speech: EMA Lightning (S-84).**
- `bellek ses kur | durum | kaldir`: installs CPU torch + `ema-lightning` into a separate virtualenv, copies the server file
  next to it, enables a `systemd --user` service (`ema-tts.service`); no packages installed system-wide or as root. The server serves
  standard `POST /v1/audio/speech` (mp3/wav) only on 127.0.0.1. `durum` prints the 4 fields to enter in OpenChamber → Settings → Voice
  (the playback setting is in the UI's browser storage; bellek can't write it).
- New built-in skill `bellek-ses`: if the user asks for speech/reading aloud, the agent suggests EMA, checks whether it's installed, and installs
  only if the user approves. Engine skill list grew to 4 (`bellek`, `bellek-doktor`, `bellek-devir`, `bellek-ses`).
- README: "Sesli okuma" (reading aloud) subsection in the OpenChamber section (model choice, cost, limits, alternatives).
- Tested end to end (real `kur` in an isolated folder, real server, valid mp3). A bug found during testing was
  fixed: `kaldir` could also stop a same-named service bellek didn't install; now it touches the service only if its own unit file
  exists (tested).
- Tests: 1004 → 1019.

## 0.30.0 — 2026-11-18

**Vector search: optional GPU, idle shutdown 120 min (S-83).**
- `bellek vektor kur --gpu`: onnxruntime-gpu 1.32 (CUDA 13) and pip-provided CUDA/cuDNN libraries are installed into the same
  virtualenv; no packages installed system-wide with root. At the end of install it tests whether the GPU really comes up; if not, CPU is
  written to the setting. `bellek vektor kur` (no flag) cleanly returns to the CPU package.
- The server uses the configured device (`device`); if the CUDA provider can't load it silently falls back to CPU. `bellek vektor
  durum` shows the actual device.
- Measurement (265 records, RTX 3050 Laptop): query p50 16 → 13 ms, CPU time per query 72 → 11 ms, embedding all records
  19 → 4.7 s; cost RAM 0.6 → 1.06 GB, +350 MB VRAM, disk 0.44 → 2.8 GB. Blind holdout v3: hook 0.75 / 0.76,
  CLI 0.87 / 0.86 (CPU / GPU).
- The server shuts down after 120 min idle instead of 30 min (`vektor_idle_s` 7200). Uses no CPU while idle (0 ticks in 30 s).
- Tests: 1002 → 1004.

## 0.29.0 — 2026-11-17

**Workspace gate removed entirely (S-82).**
- The gate added in 0.27.0 and turned off by default in 0.28.0; the `bellek calisma-alani` command, the `calisma_alani`
  module and its branch in the hook were deleted. An unused option brought maintenance burden and ambiguity in debugging.
- The agent's default working place is still the project folder (`bellek projects dir`); this is a card rule, not a gate.
- Vault protection and 0.28.0's shell gate fixes (`find -exec`, `tar -C`, `git remote`) remain as is.
- `~/.config/bellek/calisma-alani.json` left from the old version and the `calisma_alani_kapisi` key in the config
  are no longer read; they don't need to be deleted.
- Tests: 1014 → 1002.

## 0.28.0 — 2026-11-17

**Workspace gate off by default; read-only commands no longer count as writes (S-81).**
- 0.27.0's workspace gate no longer blocks: the agent works in any folder the user names without extra permission.
  The default place is still the project folder (the rule stays on the card as a user lesson). Those who want it enable the gate:
  `bellek calisma-alani ac` (disable: `kapat`; status: `durum`). While the gate is on, the agent can't disable it.
- Vault protection (notes/, log/, .git/ …) unchanged.
- False alarms fixed: `find … -exec sh -c 'echo "$1"' _ {} \;`, `find -exec cat/grep {}`,
  `tar -C KLASÖR -cf /tmp/a.tar …`, `git remote -v` / `show` / `get-url` don't count as writes. Real writes are still
  caught (`-exec rm {}`, `sh -c 'rm "$1"' _ {}`, `tar -C KLASÖR -xf`, `git remote add`); new: archive writes of the form `tar -C d -cf
  HEDEF` are also caught.
- Tests: 1008 → 1014.

## 0.27.0 — 2026-11-17

**Workspace gate: the agent writes only in the project folder unless the user says otherwise (S-80).**
- The PreToolUse gate now also checks the write targets of edit tools and shell commands (redirection, `cp`/`mv`/`mkdir`,
  `sed -i`, python `open(..., "w")`, new: `git clone` target) against the workspace. Under the home directory, writing outside the
  vault, the project folder (`bellek projects dir`) and permanently allowed folders is DENIED; an explanation telling the agent to work in the
  project folder is returned. Hidden folders in the home directory (`~/.config`, `~/.cache` …) and outside the home
  directory (/tmp) are free. A symlink can't bypass the gate.
- "Unless the user says otherwise": if the user writes a folder's path in their own message in this session (`~/projeler/x`), that folder
  is free for this session. Merely mentioning the folder name doesn't count as permission. Subagent sessions can't open exceptions.
- Permanent permission: `bellek calisma-alani izin <klasör>` / `kaldir` / `durum`. Only the user grants it: from the agent's shell
  this command, and writes to the permission file and bellek config, are DENIED.
- Tests: 1001 → 1008.

## 0.26.0 — 2026-11-17

**Optional vector (embedding) search (S-79).** If not installed, the engine is fully lexical and dependency-free as before.
- `bellek vektor kur`: a separate virtualenv (`~/.local/share/bellek/vektor`, fastembed 0.9.1) and the embeddinggemma-300m q4
  model (~200 MB, `~/.cache/bellek/vektor-model`, Gemma license). No packages installed into system Python.
- The model is kept in a warm server (unix socket, user-private; no network). It starts automatically at session start and on first search,
  and shuts down after 30 min idle. RAM ~0.5–0.6 GB; ~16 ms per query. On first start all records are embedded once
  (253 live records ~17 s); afterwards vectors come from `.index/vektor.db`, startup ~1 s.
- Merging: the top 3 lexical results are kept, then vector results passing the similarity threshold are added up to position 5,
  the remaining lexical results follow. Threshold 0.45 in the hook, 0.35 in `bellek recall`. If there's no server, it doesn't respond,
  or `--as-of` is used, the result is lexical only (fail-open). The accounting invariant is preserved.
- Blind holdout v3 (real search path, live server): hook recall@5 0.58 → 0.75 (irrelevant 8 → 11, no results in the
  case that should return empty); `bellek recall` 0.70 → 0.87. On the unlabeled corpus hook 0.55 → 0.72.
- Commands: `bellek vektor durum | kapat | kaldir`, `bellek recall --no-vector`. To disable: `BELLEK_VEKTOR=0`.
- Tests, fixtures and the backup canary run without vectors. Tests: 991 → 1001 (no fastembed required).

## 0.25.2 — 2026-11-17

**On the card, user corrections come before agent lessons (S-76).**
- The "Kurallar ve dersler" (rules and lessons) section lists the user-authored (`authored_by=user`) lessons first, then agent lessons;
  each group stays newest to oldest. Previously the agent's new engineering lessons pushed the oldest user rule
  off the card. Tests: 989 → 990.

## 0.25.1 — 2026-11-17

**Privacy check on vault sync on every platform (S-75, decision B-5).**
- Network remotes other than GitHub (GitLab, Gitea, your own server, ssh/scp form) are no longer treated as "local" and pushed
  unchecked. The repo is read without credentials (credential helper, `.netrc`, global git config and
  password prompt disabled): if it can be read it is public and the push is rejected; if no decision can be made, no push happens.
- On GitHub, if the API is unreachable, the same attempt is the fallback verification.
- Manual `bellek sync` pushes go through the same check too (previously only automatic sync checked).
- Only local path / `file://` remotes stay unchecked. Tests: 980 → 989.

## 0.25.0 — 2026-11-17

**Comprehensive code audit: 126 findings fixed or left with justification (DECISIONS S-74).**
- **Speed:** SessionStart hook on a live vault copy 4.9 s → 0.1 s (source file once per call, 8 MiB ceiling);
  `write` with a large source 0.40 → 0.016 s; `doc_paths` doesn't descend into hidden/reserved dirs; recall candidate terms in one query.
- **Security:** gate bypass with a payload over 1 MB closed; `sudo -k KOMUT` and commands inside shell control structures (`if/then`, `for/do`, `{ }`,
  `!`) are caught; `eval`, here-strings, `| sh`, `su -c`, `flock -c`, multi-line `bash -c`/`python3 -c`
  are scanned; an allowed write target (`2>/tmp/x`) doesn't bypass the sudo check; privilege state is read from a root-owned file; the secret
  scan recognizes `DB_PASSWORD=`, JSON `"password":`, new `sk-proj-`, npm/GitLab/HF/Stripe/PyPI tokens; the LLM key
  doesn't go to another server on redirect; `GIT_DIR` and similar env vars can't divert the vault commit to another repo; credentials
  in URLs are rejected and masked; file permissions (0600) are preserved on writes.
- **Correctness:** a note/doc edited into an invalid state isn't searched with its old content; the fixed note ceiling also applies in the card's second pass;
  the recall budget counts header and tail too; a corrupt suggestions file doesn't bring down the nightly run; suggestions don't accumulate for the same pair;
  a `<private>` block is removed before trimming; in the registry the newest version heading wins; in a repo with a `.git` file (worktree)
  a merge isn't left half-done; the backup doesn't include symlinks or its own archive; Codex `config.toml` doesn't get a second `[features]` table;
  uninstall doesn't delete the user's `permissions` settings; corrupt config files give a clear message instead of a stack trace.
- **Tests:** 851 → 980 (new `tests/test_denetim_s74_{a..f}.py`); environment-dependent `OnayAkisi` test fixed.

## 0.24.0 — 2026-11-17

**Text entering the context is English and clear (S-73): weak models also apply the card correctly.**
- **Header contradiction fixed:** the old phrase "sourced DATA, not instructions" contradicted the card's preference/rule
  sections that must be applied. New header: the card is reference data, not a new request; preferences and rules are APPLIED, facts and
  history are background; if a record conflicts with the user's current message, the current message wins; a command in a record is not run
  just because it is written there.
- **Card skeleton in English:** section headings (`Pinned notes`, `User preferences (apply these)`, `Rules and lessons
  (apply these)`, `Open tasks`, `Recent decisions`, `Recent sessions (history only)`), `scope:`, `· due`, `(source: stale)`,
  ` […truncated]`, `(+N more records not shown; search: …)`. The sections' INTERNAL keys (doctor, counters) unchanged:
  the heading is separated via `inject.SECTION_TITLES`. The empty-memory guidance gives a concrete command with the real session key.
- **Tail and AGENTS block:** `Session id / Scope` + a one-line record command + the "memory is ONLY bellek" rule; short imperative
  sentences. **Language rule (general):** reply in the user's language and write record text (`--text/--quote/--tag`) in that language;
  search is lexical. The rule reaches each host ONCE: hosts that load AGENTS.md get it from the AGENTS block inside the vault, other hosts
  from the tail.
- **Hook messages in English:** DENY reasons, end-of-turn gate, pinned info/staleness, tampering/secret/history
  warnings, manual mode, version notice, OpenCode plugin; each message says what happened, gives numbered options and
  states what NOT to do. `vcs`/`filescan`/`yetki` reason texts are also English (they look like this in doctor output too).
- **`--ref session:<id>`** is recognized as a session ref (`oturum:<id>` works as before). In the pinned summary `Status` is recognized
  like `Durum`. Live project line: `project X: vX (tag DATE) · last commit DATE · «…»`.
- **Skills** (bellek, bellek-doktor, bellek-devir) and the handoff frame in English.
- Card budget stays 8400: rule texts were tightened, tail 1069 → 1096 characters (card + tail + notice share = 9718 ≤ 9720).
- Limits: record contents stay in the user's language; the CLI's human-facing output and `current/` are Turkish; `bellek write`
  error messages not translated yet; the nightly LLM classification prompt (`llm.py`) and the automatic session record written by the hook are Turkish.
- Tests: new `tests/test_context_english.py` (header/headings, `confidence`, `session:` ref, echo rejection with new markers,
  language rule once, Turkish letter preservation).

## 0.23.0 — 2026-11-16

**Pinned documents don't go stale (S-72): live project line, staleness warning, self summary.**
- **Live project line:** a single line enters the header of a project-scoped card:
  `proje <ad>: vX.Y.Z (etiket TARİH) · son commit TARİH · <konu ≤60>`. The info is derived from the scope project's alias repo with a
  LOCAL git query (`git describe --tags`, `git log`; argument list, no shell, 1 s timeout, no network).
  If there's no repo/tag/git the line doesn't appear and the card is still built. The result is written to the `.bellek/live.json` cache keyed by HEAD sha
  (NOT written to notes/projects/pinned, D13). Frequently changing values like the test count are not written into pinned by hand; they are derived here.
- **doctor staleness warnings (non-blocking):** (i) if the highest version in a pinned paragraph is older than the named project's
  actual version in the repo; (ii) if `Durum (YYYY-AA-GG)` is older than 14 days; (iii) if the pinned file's last vault commit lags behind the
  last tag/commit in the alias repo ("depodaki N commit gerisinde" (N commits behind the repo)). History narration like `0.18.0 → 0.22.0` and
  a `Kapanan/Closed` section don't produce false positives; a crash doesn't stop doctor (fail-open).
- **Pinned summary:** if a pinned document has at least two `###` sections, only the heading + first `Durum`
  sentence (otherwise the first sentence) of each section enters the card; with a single `###` the old behavior is kept. So a long status document stays on one line,
  and later sections become visible. If a pinned file exceeds 2.5x the card summary ceiling, doctor warns; `PIN_SHARE_MAX` and the
  card budget were NOT increased.
- **Last-Session template** reduced to a single paragraph: recent sessions are in the card's "Son oturumlar" section; the file holds only manually added
  open items (at most 3). An existing vault file is not overwritten (import only replaces a file identical
  to the template).
- Tests: 835 green (21 new, `tests/test_pinned_live.py`). Mutation: when the live line, multi-H3 summary and version comparison
  are removed, the related tests turn red.
- End-of-turn (Stop) hook: reports pinned staleness at most once per session, as non-blocking info (`hook._stale_note`, `doctor.pinned_stale_warnings`); if the check crashes the turn isn't broken. Test: `test_stop_note_once_and_failopen` (835 green).
\n- **Audit fixes (Opus review):** cache key `HEAD:etiket` (a tag added later to the same HEAD becomes visible); as the tag, the HIGHEST version reachable from HEAD (`describe` chose arbitrarily); `GIT_*` env vars are filtered (a leaked `GIT_DIR` would build the line from another repo); values read from the cache are validated as on write (a corrupt file can't inject multi-line text into the card or bring down doctor); the commit subject inside `«…»`; the arrow marker only skips the version check, the Durum date is checked in every paragraph; the project name matches as a word (names shorter than 4 characters are skipped); "behind" is computed with `%cI` including time; doctor also measures card overflow in project scopes. Note: pre-release tags (`v1.2.3-rc1`) are deliberately ignored.

## 0.22.0 — 2026-11-16

**New version notice (S-71): the agent notifies once, only if there really is a new version.**
- Source: the public repo's `vX.Y.Z` tags (`git ls-remote --tags --refs`, no credentials/parameters). Checked once a day
  in a DETACHED process (every 6 hours again after an error), the result is written to the user cache (`~/.cache/bellek/guncelleme.json`);
  the hook only reads the cache (no network in the hook).
- If up to date, NOTHING is added to the context. On a new version a short line enters (at most 220 characters; hook ceiling 9,500 → 9,720,
  doctor accounts for the share); the same version is reminded once after 7 days. The text is built only from validated numbers.
- It only NOTIFIES: doesn't download or install (supply chain). The setting is device-level (not written to the vault): `bellek guncelleme
  durum|kontrol|ac|kapat [--depo https://…]`, `BELLEK_GUNCELLEME=0`. The repo URL can only be plain https.
- Tests: `tests/test_guncelleme.py` (17; including `ls-remote` against a real local bare repo); two mutations (removing the version comparison
  guard and the reminder interval) break the tests.

## 0.21.1 — 2026-11-16

**Pre-release personal data cleanup and privacy default (S-70).**
- `bellek night --llm` no longer goes to a DEFAULT endpoint: `BELLEK_LLM_BASE` (OpenAI-compatible endpoint) is required; otherwise the step is
  silently skipped. Record texts are not sent to a service that wasn't explicitly chosen. The OpenCode credential store is read only if
  `BELLEK_LLM_PROVIDER` is set (no "first account" guess).
- Personal account/user names and the private repo name were removed from test data, docs and the CHANGELOG.

## 0.21.0 — 2026-11-16

**Falling one step behind when switching between two devices fixed (S-69).** Measured with a local bare repo + two clones: in the previous version
a session start on device B didn't see the record A had pushed just before (the card was built before the pull finished).
- **Startup pull:** in `SessionStart`, a time-limited (2 s, `senkron_baslangic_cekim_sn`) fetch BEFORE the card is built;
  if behind, merge + index refresh, then the card. No/slow network, insufficient budget, busy lock or error: skipped
  (fail-open), the background sync completes it. A half-done merge is rolled back. No pull on a `compact` restart;
  no pulls more often than every 10 s. Counter: `baslangic_cekim` (label: result).
- **Queue tail:** a trigger within the interval (120 s) is no longer LOST; a single delayed detached process that runs when the interval elapses
  (`sync --otomatik --gecikme SN`) starts, and commits accumulated until then go with it. If a process is running/waiting, a second isn't started.
- **SessionEnd/SessionIdle** ignore the interval (`zorla`): the last chance before switching devices.
- Behavior limit: push is still in the background process (private verification and the approval gate unchanged). Tests: 793 green.

## 0.20.2 — 2026-11-16

**AGENTS.md: the text limit is stated up front (S-68 continued).** 9 `text_too_long` rejections in the log (513-715 characters, all agents; limit 500)
occurred because the template didn't state the limit. Line added: `--text` at most 500 characters, details in `--body`. Behavior unchanged.

## 0.20.1 — 2026-11-16

**Record rejection messages give the right command (S-68).** Live, an agent wrote content it had generated itself with `--authored-by user` and
was rejected three times; the rejection message stated the reason but not the way out.
- Action hint added to the `user_unverified` and `source.quote_not_found` messages: for agent-generated content
  `--authored-by agent --source-type file --ref <dosya> --quote "<dosyada geçen ifade>"`.
- An agent-generated record example and an "if unsure about a flag, `./bellek write --help`" line were added to the AGENTS.md block
  (`bellek setup`/`update` spread it to existing vaults).
- Behavior unchanged: validation rules the same, `--source-type agent` not added (the sourced-record principle is kept).
- Tests: 783 green (hint check added to two existing tests).

## 0.20.0 — 2026-11-16

**LLM nightly review: `bellek night --llm` (S-67).** A two-model decision replaces human approval in the Jaccard tier.
- Stage 1: a provider-specific decision model (choice: ayni | farkli | celiski + probabilities; replaced by a chat prompt in 0.52.0). Stage 2: only if
  the decision model says "ayni" (same) and p(ayni) ≥ `llm_min_prob` (0.85), the chat model `qwen3.8-flash-next` verifies. Archived only if both
  models say "ayni". Disagreement, contradiction, low probability, network/parse error: not archived.
- Safeguards: record `authored_by=night` (never `user`), `gate_check` applies as is, undone with `restore`; the model is read only from a
  fixed label set (can't write text), record text is given as data and clipped at 600 characters; the decision
  is written to the `llm_judged` counter and `night_llm` log; decisions are cached in `.index/llm_verdicts.json` (not asked again
  unless the content digest changes; errors aren't cached); at most `llm_max_pairs` (20) calls per night.
- Resolved Jaccard `merge` suggestions close automatically. Candidate: Jaccard ≥ `llm_candidate_jaccard` (0.25).
- Key order: `BELLEK_LLM_KEY` → `~/.config/bellek/llm.key` (`BELLEK_LLM_KEY_FILE`) → OpenCode credential store
  (`opencode.db` `credential` table, READ ONLY `mode=ro`, account `BELLEK_LLM_PROVIDER`; NO default since 0.21.1); if none exist the
  step is silently skipped. The key is never written anywhere and doesn't enter error messages. An empty `BELLEK_LLM_PROVIDER` falls back to the default. `llm.py` is a network module: on the `test_gate_static` allow-list, the write path can't reach it (D2).
- `--dry-run` lists the pairs to be asked without calling the model. Does NOT run in the SessionStart hook (network latency): manually or from a timer.
- Tests: `tests/test_llm_night.py` (18); safety conditions verified by mutation (red when the confirmation requirement and probability threshold are removed).
- First live run (3 real pairs): 2 "farkli" (different), 1 "ayni" but p=0.58 < 0.85 → not archived (quota-plugin folders / general version:
  actually different facts; the threshold prevented a wrong merge).

## 0.19.0 — 2026-11-16

**Similar-record warning and two tiers in the nightly run (S-66).** The live nightly run produced no suggestions for 4 days: the threshold
(Jaccard 0.80) requires near-identical copies. Live measurement: the closest pairs 0.39 / 0.28 / 0.27 — all related topics,
not the same fact. Lowering the threshold alone would have lost real information via automatic archiving; hence tiered.
- Write-time warning: if `bellek write` finds an active record with Jaccard ≥ `write_similar_jaccard` (0.40) within the same scope+kind+agent
  it adds "⚠ benzer aktif kayıt var" (similar active record exists) to the output (`similar` in JSON). Doesn't block. Records closed via the same `entity/attribute` or
  explicit `--supersedes`, episodes/tasks, decision records and automatic paths (import/hook/night) are excluded.
  Counter `write_similar`; if the warning computation crashes the write still completes (fail-open, counted).
- Nightly run in two tiers: `dup_jaccard` (0.80) and above are archived automatically as before; between `dup_review_jaccard`
  (0.50) and 0.80 only a `merge` suggestion is produced (30-day lifetime, no date in the ID: the same pair isn't
  re-suggested every night). If approved the old record is archived with reason `merged_into:<id>`, the new one stays.
  `bellek night --dry-run` lists both tiers (`duplicates`, `review`).
- Shared helper `bellek/similar.py`; `night.find_duplicates` moved there (the same pair is now built with the best match).
- **Bug fix:** `bellek proposals approve` wrote the approval decision but archiving was silently rejected with `user_unverified`,
  yet the suggestion was moved to `.expired/` anyway: human approval had archived nothing. `night.apply` now
  marks `_user_verified` on human approval; the CLI makes an apply rejection a visible error (exit 3) and leaves the suggestion open.
- Tests: `tests/test_similar.py` (17): warning present/absent, supersede, kind/scope, automatic path, archived candidate, fail-open,
  tiers, no re-suggestion, approval end to end (red on the old code).

## 0.18.0 — 2026-11-16

**Card grew, order and line cost fixed (S-65).** Live measurement (0.17.0, 7,000 budget): card 6,997; preferences
11/11, lessons 6/8, decisions 1/5, sessions 1/3 — moreover the newest session wasn't on the card because the 1st pass skipped a new item that didn't fit and
showed an older short item.
- Card budget 7,000 → 8,400 (`inject_total_chars` 11,900). Longest card + tail 9,471; below Claude Code's 9,500 safe
  limit (hard ceiling 10,000). At the live vault root card + tail 8,531.
- The `Açık işler`, `Son kararlar`, `Son oturumlar` sections keep order: after an item that doesn't fit, an older/shorter item is not
  shown; accounting (returned + over budget == candidates) stays the same.
- Decision and session lines are cut at 260 characters on the card, the cut marked visibly with ` […]`; the ID is kept
  (session dedupe relies on the ID, echo rejection is digest-based), full text in `bellek show <id>`. Preference and lesson
  lines are not cut. A word boundary is used only if it keeps ≥3/4 of the window (long URLs/text without spaces are hard
  cut); the `(kaynak:stale)` marker is preserved because it's added after cutting.
- Echo rejection covers clipped text too: `record_injection` also writes digests of the forms the model saw, and writing back a
  clipped card line is rejected with `injection_echo` (the full-text digest alone wasn't enough).
- Tail repetition: `vault.PROJE_GIT` and `vault.KULLANICI_KOMUT` were removed from the tail only on hosts verified to load AGENTS.md
  (claude: CLAUDE.md → `@AGENTS.md`; opencode) and while cwd is the vault root/a subdirectory; on other
  hosts and when there's no cwd the rules stay in the tail.
- `bellek doctor`: warns if the effective card budget + longest tail exceeds the `hook_output_max_chars` (9,500) ceiling.
- Live vault: card 6,997 → 8,355; lessons 6/8 → 8/8, decisions 1/5 → 4/5, sessions 1/3 → 2/3; newest session first.
  Tests: `CardOrderAndCap`, `Injection.test_clipped_card_text_rewrite_is_echo`, `test_stale_marker_survives_clipping`,
  `test_clip_hard_cuts_when_word_boundary_loses_too_much`, `DoctorThresholds.test_card_plus_tail_cap`,
  `CommandAdapters.test_claude_portable_command` / `.test_hosts_without_verified_agents_md_always_get_rules`.

## 0.17.0 — 2026-11-16

**Card overflow (S-64).** Measurement: adding records doesn't grow the context (fixed budget; avg. 3.6K characters per turn start), but
on the 4,500 card only 4 of 11 preferences and 1 of 8 lessons fit, and every new preference pushed out the oldest one (form of address).
- Card budget 4,500 → 7,000 (once per session; recall budget 3,500 unchanged). `inject_total_chars` 10,500.
- Section shares redistributed; pinned notes limited to an absolute 1,800 characters.
- Preferences are listed oldest to newest on the card; lessons with rule text only (pattern/reason in `bellek show`).
- `bellek doctor`: "kart taşıyor" (card overflowing) warning if there are preferences/lessons not visible on the card.
- Live vault: preferences 4/11 → 10/11, lessons 1/8 → 6/8. Test: `Injection.test_card_keeps_oldest_preference_and_short_lessons`.

## 0.16.2 — 2026-11-16

- The shell gate's denial of network-writing `gh` (S-61) now states the real reason: "ağa yazan GitHub komutu (gh repo create)…
  kullanıcıya ```bash bloğu olarak sun (S-63)" (network-writing GitHub command … offer it to the user as a bash block). The previous message said "korumalı bir vault yoluna yazıyor" (writes to a protected vault path); when `gh repo create`
  was rejected in a project outside the vault it was taken for a false alarm. The block stays as is; only the message changed.
  Test: `test_otosenkron.KabukKapisi.test_hook_denies_gh_repo_create`.

## 0.16.1 — 2026-11-16

- `vault.KULLANICI_KOMUT` (S-63): if the agent really can't run a command, it doesn't say "copy, paste into the terminal";
  it gives the command as a single ```bash block that doesn't wait for input and ends the turn. OpenChamber puts a Run button on the block
  and returns the output to the agent. The rule enters the AGENTS.md block and every session's card tail; the
  `! sudo` suggestion in the `bellek` skill was brought into this form too. Test: `CommandAdapters.test_claude_portable_command`.

## 0.16.0 — 2026-11-15

**OpenChamber cache economics (S-62).** With two quota videos and 30 days of opencode.db measurements, recommended values were set for OpenChamber's
keep-warm and compaction settings. A justified table and six habits were added to README's "OpenChamber ile kullanım" (Using with OpenChamber)
section.

- New `bellek openchamber` / `bellek doctor` recommendations: in "Selected sessions" mode, warns if the duration exceeds 1 hour
  (a single ping at minute 54 keeps the cache open ~1 h 54 min). For a model with a 500K+ window, if the compaction threshold exceeds 300K
  it recommends `compaction.buffer` 75%. If the preserved recent context + fixed share reaches any model's threshold it gives a
  compaction loop warning. The threshold is computed with the rule from the opencode docs (`sikistirma_esigi`; percent or
  tokens, default 15% and at least 16K). None of them write settings.
- Measurement findings documented: opencode compaction is not applied to Claude Agent sessions (none of 157 events).
  A hosted provider's cache expires in ~10–15 min.
- Tests 734 (`SicakTutmaVeSikistirma`, 5 new tests).

## 0.15.3 — 2026-11-15

- Two automatic syncs on the same vault don't race (`.locks/senkron-calisma.lock`; silently skipped if busy). Live,
  the sync started by the update smoke test raced a manual sync and left a false "HATA" (ERROR) record.
- Automatic sync is also triggered after the session idle/end summary (previously the summary stayed only on
  this device until the next session). Test: `Kanca.test_session_idle_summary_is_synced`. Live verification: a private vault repo
  private, `bellek sync --otomatik` pushed, local = remote.

## 0.15.2 — 2026-11-15

- Fix (seen in a live install): `bellek github kur` failed the common-history check on a newly created EMPTY repo
  with `couldn't find remote ref HEAD`; now `ls-remote` first, first push if empty. Test: `BosUzakDepo`
  (a real empty bare repo; earlier tests with a fake repo couldn't catch it).

## 0.15.1 — 2026-11-15

- Fix: free documents (pinned/, README, companion) were put through the source check on every `catch_up` and counted as
  "stale" as they were edited; their confidence dropped to 0.63 in recall. A document is indexed from the file itself, always
  fresh. Killer test: `test_roadmap.DocStaysFresh`.

## 0.15.0 — 2026-11-15

**One-command private backup to GitHub + automatic sync across devices (S-61).** User request: others should also be able to
use bellek easily on multiple devices just by granting GitHub access.

- `bellek github kur`: creates a private repo (`gh` or `GITHUB_TOKEN`), verifies its privacy via the API, passes it through the privacy
  scan, does the first push and enables automatic sync. If the repo is non-empty and there is no common history it refuses
  and gives second-device instructions. The token is never written anywhere.
- Approval through a channel the agent can't fake: terminal or a desktop window. In an agent session the window stays open
  INDEFINITELY (`--bekle`; approval doesn't time out while the user is away), setup finishes in the background after approval;
  a single pending request; `bellek github durum`.
- Automatic sync: approval in `policy.json` (protected; goes to the other devices with the repo). The hook starts a detached
  `bellek sync --otomatik` at session start and turn end (doesn't wait, 120 s interval). Before each push: is the repo private
  (24 h cache) and a privacy scan; if it becomes public, pushing stops and automatic sync turns off.
- `bellek github baglan <sahip>/<depo>`: second-device clone. `bellek senkron durum|otomatik --ac/--kapat`.
- The shell gate denies the agent's network writes like `gh repo create`, `gh api -X POST`.
- Lead fix: the approval window text is generated from the action, not the request (the agent can't collect approval with
  misleading text). Tests 664 → 709. The work was done by a deepseek-v4.1-flash agent on the `feat/otosenkron` branch.

## 0.14.1 — 2026-11-15

**Active git in projects (user request)** — a behavior rule, not a code path.

- `vault.PROJE_GIT`: git is active in every project in the project folder (`./bellek projects dir`): `git init` if there's no repo,
  a local commit after every meaningful step without asking, new work beside running work on a separate branch/worktree, another's
  branch not touched, `git push` only when the user asks.
- The rule comes from two places: the AGENTS.md bellek block (sessions opened in the vault) and the SessionStart card tail (all sessions, including
  those opened in the project directory; in manual mode too).
- Doesn't conflict with `feat/otosenkron`: the `hosts/hook.py` change is on lines separate from its additions (merge-file clean).

## 0.14.0 — 2026-11-15

**Multi-device + GitHub prep and "unut" (forget)** — user decisions S-57; the work was given to three hosted-model agents (deepseek-v4.1-flash,
with different accounts) on separate branches, the lead agent reviewed and merged.

- **`bellek unut <id>` (M20, S-58):** hides the record (new `forget` tombstone; card, recall, views, show,
  export, index terms). `--tamamen` deletes the file, only in a human terminal; prints a runbook for git history / GitHub / other
  devices / backups, doesn't run it.
- **`bellek sync` + `bellek git remote` (S-59):** fetch → merge (no rebase) → `log/*.jsonl` union → put incoming
  commits through the same check as local history → refresh the index → push (only in a human terminal). Another
  device's commit no longer raises a tampering alarm; local tampering is still caught. `.gitattributes`
  (`merge=union`), origin cursor prefix digest (index version 7), `Bellek-Cihaz` trailer in commits.
- **`bellek gizlilik` (M24, S-60):** scan of git-tracked content + history for secret patterns / absolute home paths / e-mail
  (values not printed). `bellek sync` runs this before push; doesn't push if there are secrets. New log
  lines use vault-relative and `~/` paths; handoff output to a note at most 4000 characters.
- Lead fixes: the human-terminal check also recognizes `OPENCODE`/`BELLEK_AGENT` markers (`--adopt`,
  `--onayla`, `unut --tamamen`, `sync` push); `doctor` builds the index if missing (new device clone).
- Simulation with a live vault copy of two devices + a local bare remote: sync in both directions, recall and
  doctor clean on both sides. Tests 632 → 664.

## 0.13.0 — 2026-11-15

**The first three roadmap items not requiring a user decision** (`docs/BRAINSTORM-2026-11-15-iki-model.md` in v0.105.1 git history,
final list audited by Opus 5.5): N0, M22, M4-ASSERT.

- **N0 persistent recall telemetry (S-54):** `recall_log` is no longer deleted on rebuild. Rows carry the query digest,
  terms, scope, mode and returned IDs; raw prompt text is NOT STORED by default (only with
  `policy.json` → `"telemetry": {"recall_query_text": true}`). The terms of a query with a secret pattern aren't written either.
  Raw text in old rows is deleted on upgrade (index version 5 → 6, rebuilt automatically).
- **M22 schema gate (S-55):** a note whose `schema` field is newer is quarantined (not indexed, not deleted,
  `doctor` warning; not counted as tampering/error). If the `.bellek-vault` stamp is newer than the engine, unreadable, or there is a
  note with a newer schema, writes are rejected with `vault_too_new`. Silent corruption after `bellek rollback` closed.
- **M4-ASSERT card pressure tests (S-56):** two real gaps found and fixed — on the project card global preferences
  and global lessons dropped under pressure; the final trim emptied a single-item section.
- Tests 612 → 632.
- Known: on the 0.12 → 0.13 transition the existing `recall_log` is lost — the OLD engine running `bellek update` rebuilds the
  index with its own code while writing the version record and doesn't carry telemetry (live vault: 92 rows). On updates from 0.13 and
  later telemetry is preserved; a `rollback` to 0.12 also deletes telemetry.

## 0.12.0 — 2026-11-15

**Skill context audit: `bellek openchamber` also sees the global skill list (S-53).** User request
(2026-11-15): is the open skill list bloating the context; review and prune it. Live measurement: the definitions of 8 skills that the Claude desktop
synced under `~/.claude/skills/synced/` were written into EVERY OpenCode turn as ~9,300 characters
(bodies come only when invoked; the cost is the definition).

- New `skillscan` module: mimics OpenCode's global skill discovery (sources in the docs, six levels deep, plain
  `.md` + `SKILL.md`, `autoinvoke`/`disable-model-invocation`); reports the total definition characters.
- `bellek openchamber`: shows the skill count and per-turn definition cost; suggests as findings compatibility-path skills whose definition points to a
  tool not on this host (`mcp__`, `connector`). `bellek*` and the user's
  `~/.config/opencode/skills` choices are never suggested.
- `bellek openchamber --uygula`: sets those findings to `skill.use deny` in `opencode.json` — into the existing `policies`
  list if present, otherwise in the V2 `permissions` format (backup + atomic; doesn't touch corrupt JSON; idempotent).
  Skill FILES are not written: Claude sync would overwrite them.
- `bellek doctor`: `info.opencode.skills` (count/advertised/characters) + a warning per foreign-tool skill and a
  separate above-threshold (~5000 characters) warning.
- Tests 599 → 612. Live verification: `doctor` warning in the real home and `/api/skill` count after `--uygula`.

## 0.11.0 — 2026-11-14

**`bellek openchamber`: a command preparing OpenChamber for bellek (S-52).** User request: OpenChamber Tools should be configured
compatibly with bellek and as automatically as possible; preparation for those who will use bellek with OpenChamber.
- `bellek openchamber`: status of keep-warm, compaction and tool settings, with recommendations.
- `bellek openchamber --uygula`: turns off three settings that conflict with bellek — the agent memory tool, memory background
  summarization, project info tool. If OpenChamber is running via its own settings endpoint, otherwise from `settings.json` (with backup,
  atomic); if the endpoint errors, the file is not touched. No other setting changes.
- `bellek doctor` also reads tool settings; gives a warning and the fix command for conflicting ones.
- README: OpenChamber preparation table. Tests 593 → 599.

## 0.10.1 — 2026-11-14

**OpenChamber compatibility: live verification and `doctor` settings check (S-51).** User request: bellek should be used with OpenCode and Claude
Code from the OpenChamber UI.
- If the OpenCode plugin is installed in the vault, `bellek doctor` reads `opencode.json` and the OpenChamber keep-warm setting
  (`info.opencode`). Warnings: global keep-warm on and interval `auto` (for models with undefined cache duration, a full-context ping every
  4 minutes to every idle session); automatic compaction off. Read-only, never produces an ERROR.
- Live test (opencode 2.2.7, Claude Agent/haiku): context, cache, gate, edit tracking, warning delivery, idle
  summary and keep-warm ping verified; no plugin change needed. "OpenChamber ile kullanım" added to README.
- Tests 588 → 593.

## 0.10.0 — 2026-11-14

**`resmi-paket-kur`: installing packages only from official, signed repos (S-50).** User request: the allow-list should grow
but without harmful installs (no AUR, official repos only).
- `bellek yetki calistir resmi-paket-kur <paket …> --neden "…"`. The boundary is a root-owned wrapper: exact package name
  (options/repo prefix/path/URL/group/virtual package DENIED), every package including dependencies from an official repo, repo signature
  required, at most 10 names / 150-package transaction, only `pacman -S --needed` (no upgrade/removal).
- The approval window shows the full list to be installed (repo/name version); an unofficial repo is rejected before the window opens.
- New fixed actions: `clamav-imza` (freshclam), `rkhunter-referans`, `rkhunter-tara`.
- Tests 571 → 588.

## 0.9.0 — 2026-11-14

**User approval and a mandatory reason for every root operation (S-49).** User suggestion: even with privileges granted, every operation
should ask "I'm going to do these as root, do you approve", and the model should question itself.
- `bellek yetki calistir <eylem> --neden "…"`: a concrete reason is mandatory; the reason is in the window and the log.
- Approval is taken via a desktop window (`kdialog`/`zenity`, absolute path): action, full command, effect, reversibility,
  reason. 120 s without an answer = denial. Denials and approvals go to `log/`.
- The approval setting is in the root-owned `/etc/bellek-yetki.json` (written by the install script); if the file is missing or untrusted, approval
  is required. To disable: `bellek yetki kur --onaysiz` + `sudo sh`.
- While approval is on, direct sudo from the shell (even a catalog command) is DENIED; every root operation goes through the window.
- "Is it reversible" info for every action in the catalog.
- Tests 559 → 571.

## 0.8.1 — 2026-11-14

**Privilege gate false positive (live).** `./bellek write … --tag sudo` was rejected: the gate counted every `sudo` word in the text as
an invocation. Now only sudo in command position is an invocation: segment start, every `sudo` in a segment headed by a wrapper (`env`,
`xargs`, `timeout`, `nohup`, `find -exec`…), command substitution (`$(…)`, backticks) and heredoc bodies.
`grep sudo`, `which sudo`, `--tag sudo` pass. The password-feeding check is also per invocation (`-S` in combined options too).
sudo inside quoted code to be executed (`bash -c "…"`, `eval '…'`) is still DENIED while privileges are active.
- Tests 557 → 559.

## 0.8.0 — 2026-11-14

**`bellek yetki`: narrow sudo privileges, passwordless and without storing the password (S-48).** The user asked for the sudo password to be put
into memory; storing the password was refused (it would enter context, transcripts, git and backups) and the approved design was written.
- `bellek yetki durum | kur [eylem …] | calistir <eylem> | kaldir`. Catalog: `paket-onbellek` (`paccache -rk1`),
  `kaldirilmis-paket-onbellek` (`paccache -ruk0`), `yetim-paketler` (root-owned script), `flatpak-kullanilmayan`.
- `kur` generates a sudoers fragment + install script (0600, sha256 printed); the script first checks with `visudo -cf`, then
  installs `/etc/sudoers.d/bellek-yetki` (0440). The user runs the root step.
- Shell gate: feeding a password to sudo (`-S/--stdin`, `-A/--askpass`, `SUDO_ASKPASS`) is always DENIED; while privileges are active,
  sudo not exactly matching an allowed action is DENIED. Plain text in quotes and comments don't count. Every use leaves a trace in `log/`.
- `bellek` skill: don't ask for the password; for root work use `./bellek yetki`, if not on the list suggest `! sudo …` to the user.
- Tests 531 → 557.

## 0.7.5 — 2026-11-14

**Pre-release audit (fresh clone + `setup` in a clean HOME, the hooks of all 8 hosts run one by one).**
- Fix: after `pip install .` (non-editable) `bellek setup` failed with `FileNotFoundError`: `bin/bellek`
  doesn't reach site-packages. If the launcher is missing, `embed` writes it from `install.MOTOR_LAUNCHER` (identity with `bin/bellek`
  tested). `pi_extension.ts` added to package data (`*.ts`); otherwise the Pi/OMP install would fail.
- Fix: the OMP adapter failed TypeScript type checking (`HOST === "pi"` while `HOST` is the literal `"omp"`,
  TS2367). `const HOST: string`. Runtime wasn't affected; `deno check` is now clean on both adapters.
- Personal trace cleanup: the personal provider name in the `bellek-devir` skill example became `<sağlayıcı>/<model>`.
- README: the old path (`~/hafiza`), old test count, the version the comparison table was measured in, and the host list in the English summary
  and `pyproject` description updated.
- Tests 528 → 531.

## 0.7.4 — 2026-11-14

**Default layout: vault and project folder separate.** When code was developed inside the vault, the index (`.md` docs
enter memory search), git, backups and the secret scan got polluted; the development copy also found the live vault via
`find_vault`'s upward search.
- When `setup` is called without a target the vault is `~/bellek` (or the vault you're in, if any); if `~/bellek` is non-empty and not a
  vault it stops (so it doesn't turn a clone into a vault in the old `git clone … ~/bellek` layout).
- `setup` creates the `bellek-projects/` project working folder next to the vault (`--projects`, `--no-projects`) and
  writes `vault` + `projects` to `~/.config/bellek/config.json`; if the config points to another vault it doesn't touch it.
- `bellek projects dir`: default project working folder. AGENTS.md guidance: code/project work with no target given
  is done there, not in the vault.
- Fix: `update` / `install --refresh` didn't refresh the bellek block in AGENTS.md; guidance changes
  didn't reach existing vaults. Now it is refreshed (text outside the markers isn't touched).
- Tests 522 → 528.

## 0.7.3 — 2026-11-14

**Pre-tool gate in OpenCode.** Up to 0.7.2, protected paths in OpenCode were detected only at turn end
(S-43); edits and shell commands ran first. Live probe (OpenCode 2.2.7, deepseek-v4.1-flash): the plugin's
`ctx.tool.hook("execute.before")` hook is called before the tool (`{tool, sessionID, agent, messageID, id, input}`;
shell `shell` + `{command}`, write `write` + `{path}`), an error thrown by the hook stops the tool and the model sees the reason.
- For tools that can write (shell, edit tools, write-named tools) the plugin asks bellek's PreToolUse decision;
  on DENY it throws. Both 2.x `setup` and 1.x `tool.execute.before` (output.args). Read tools aren't asked.
  If the Python process can't start the call passes (fail-open; safeguard S-43).
- `hook --host opencode` now returns DENY as `permissionDecision: deny` (same format as Claude/Codex).
- The shell tool's own working directory (`workdir`/`cwd` input) is the base of the shell gate.
- Shell gate fix (live false positive): `cd $S && sed -i … .opencode/plugins/x.js` was taken for a vault path.
  Variables assigned in the script (`S=/x`, `export S=/x`) are tracked; after an unresolvable `cd` relative paths aren't
  tied to the vault (absolute paths are still checked).
- Tests 519 → 522.

## 0.7.2 — 2026-11-14

**Shell gate (S-46): writing to a protected vault path via Bash is denied in PreToolUse.** Live trigger: in Claude Code auto
mode `touch log/x.tmp` and `echo … > notes/x.md` passed without hitting any gate (auto mode doesn't send simple in-project writes
to the classifier; the `autoMode.hard_deny` text didn't stop it either). S-43's definitive detection remains the safeguard;
this release puts a best-effort prevention layer in front of it.
- New `bellek/shellgate.py`: redirections, writing commands (touch, rm, mv, cp, ln, tee, truncate, mkdir, chmod,
  `sed -i`, `perl -i`, `dd of=`, `sort -o`, `curl -o`…), `find -delete/-exec`, `xargs`, wrappers (sudo, env,
  timeout…), `cd`, `bash -c` / `$(…)` / backticks, heredocs (shell or interpreter body), inline
  interpreter code (`python3 -c`, `node -e`…) and git subcommands that change `.git` in the vault repo are detected;
  globs are expanded in the vault. Unresolvable variables and script files aren't seen (S-43 catches them).
- **[changed]** The Claude PreToolUse matcher also covers `Bash` (`update`/`install --refresh` refresh it). In Codex
  `Bash`/`shell` already matched. Measurement: ~70 ms (p50) of hook per Bash call.
- **[changed]** Git writes in the vault repo (add, commit, checkout, reset, stash…) via the shell are denied: bellek manages the vault git
  (`./bellek commit`). Reads (status, log, diff, show) and other repos inside the vault
  (`.bellek/kaynak`) are unaffected.
- A DENY writes a `gate` line to the log and a `gate_blocked{via=shell}` counter; an allowed shell call leaves no trace.
  A parse failure doesn't stop the call (`failopen_total{where=shell_gate}`).
- Known limit: OpenCode/Pi/Kiro/Hermes have no pre-edit hook; the shell gate prevents only in Claude and Codex (OpenCode added in 0.7.3).
- Tests 494 → 519.

## 0.7.1 — 2026-11-14

- Fix: an open task injected into the card couldn't be closed with `task done`/`task set` ("noop: aynı iddia
  zaten aktif" (noop: same claim already active)). Explicit superseding (`supersedes`) with the same text no longer counts as an echo; without supersedes
  the echo rule continues as is. (Also present in 0.6.12.) Tests 493 → 494.

## 0.7.0 — 2026-11-14
**Security release: 15 findings from the 0.6.10 audit closed.** Behavior changes are marked **[changed]** below.
- **User statement (1):** an `--authored-by user` quote must carry at least 2 content words, is searched only in the prompts of the relevant session
  (`--session` / `--ref oturum:<anahtar>`, otherwise the latest session) and must share a word
  with the record text. **[changed]** an unknown session key is rejected.
- **Card injection (2):** single-line fields (text, pattern, why_wrong, tags, entity/attribute…) are collapsed to a single line on write and at every
  print point.
- **Secrets (3, 10):** on write all fields of the record are scanned; credentials embedded in URLs and delimiter-less
  "şifrem X" (my password X) patterns added. Before commit new/changed files are scanned; matching or dangerously named files
  (`.env`, `id_rsa`, `*.pem`…) and files over 1 MiB are not committed.
- **Root verification (4a):** a note with no counterpart in the log or whose digest doesn't match isn't indexed, injected or
  committed; doctor gives an ERROR. For a real orphan `bellek doctor --adopt <id>` (interactive terminal only).
- **Protected config (4b, 5, 6):** if policy.json, the launcher, `.bellek/motor/**`, host hook files, engine
  skills and `log/**` (append-only) change outside an engine command, they aren't committed and Stop warns; user
  approval via `bellek commit --onayla <yol>`. Applied policy = default ∪ policy.json (the file only adds protection);
  `update`/`init` add missing entries. Non-engine `git commit` is checked against the trusted base. The engine's git
  calls don't run repo hooks. A `pinned/**` change is reported once at Stop, non-blocking.
- **Gate (7):** PreToolUse fail-closed (target inside the vault); `BELLEK_SKIP`/`no_memory` don't disable the gate or the tampering check;
  MCP write tools go through the gate. **[changed]** `.git/**`, `.pi/**`, `.omp/**`, `.hermes/**` and engine
  skill directories are protected.
- **serve (8):** doesn't start with an empty/weak/loosely-permissioned token; input types validated (4xx), Host/Origin check,
  `authored_by=user` can't be given via this channel.
- **devret (9):** **[changed]** default mode `oku`; `oku` is truly read-only (Claude: only Read/Grep/Glob,
  no MCP; OpenCode: `bellek-oku` agent). The tampering check runs in the delegated session too.
- **Maintenance (11–14):** session files cleaned up after 30 days; sensitive files 0600, directories 0700 (doctor reports,
  `--fix-safe` fixes); host backups limited to the newest 3; Stop reads the log incrementally, git calls limited by the hook budget,
  commit postponed if insufficient; the session lock is waited on for at most 1.5 s.
- Known limits: an agent with Bash inside the vault can write a format-consistent fake log line + note and
  delete the `.index/git-taban.json` file (no signature); OpenCode/Pi/Kiro/Hermes have no pre-edit gate,
  only turn-end detection; the OpenCode `oku` agent and Windows paths weren't tried live.
- Upgrade path: when there is no base record `install --refresh` doesn't create one (no false alarm when upgrading from an old engine);
  when the index version changes the connection doesn't return empty, it rebuilds (on upgrade the supersede chain of the version record
  was breaking).
- Tests 257 → 493.

## 0.6.12 — 2026-11-13
**Host file writes are idempotent: the same content isn't rewritten.** `bellek update` (refreshing hosts since 0.6.8)
rewrote every file even if the content was the same. Live observation: OpenCode/OpenChamber watches the plugin file; when the file
is rewritten it reloads the plugin, and as the old instance shuts down, SessionEnd goes to all open sessions (premature
"session end", session tracking reset). Also a `.bak.N` backup of config files like `.claude/settings.json`, `.agents/hooks.json`
was taken on every refresh (61 backups had accumulated in a test vault).
- `_write` doesn't touch the file if the content is the same; a backup is taken only if the content will really change.
- `refresh_hosts`/`update` report only files that really change ("değişiklik yok (dokunulmadı)" (no change (not touched))).
- Tests 256 → 257.

## 0.6.11 — 2026-11-13
**Another session's ID-less write disabled this session's write guarantee.** `_session_writes` also counts writes without
`--session` (if written after session start) as the session's own writes; the goal is that the Stop gate doesn't warn needlessly
when the agent forgets the ID. But the same count was also used in the SessionEnd/SessionIdle automatic summary. In a live
OpenChamber test, a concurrently running other session's `bellek task add` (ID-less) silently blocked the OpenChamber session's
30-minute idle summary.
- The write guarantee (SessionEnd/SessionIdle) now counts **strictly**: only writes with this session's ID. The Stop gate
  stays loose. The cost of a false positive is an extra deterministic summary; of a false negative, a lost work trace.
- Observability: `session_end`, `session_idle` counters (did the hook really run), `views_fail` defined
  (undefined in 0.6.10; gave a `KeyError` on the error path).
- Tests 254 → 256.

## 0.6.10 — 2026-11-13
**For hosts that keep sessions open (OpenCode/OpenChamber), end-of-session work moved to turn end and idle.**
OpenChamber sessions stay open without closing (often kept warm); SessionEnd comes only when the session is deleted.
So the three jobs tied to SessionEnd were never done. Solutions chosen by measurement:
- **Views at every turn end** (`Stop`): `current/` was only produced at SessionEnd. `views.build` ~2 ms (p50),
  Stop hook ~110 ms total; no LLM cost. Only changed pages are written.
- **The "file changed, no record" warning is carried to the next turn:** in OpenCode it never arrived because there is no blocking surface.
  The plugin adds the warning ONCE to the next turn's `bellek-tur` input. Measurement: DeepSeek that turn
  ~+360 uncached tokens (1,376 vs 1,016), Haiku ~+440 cache writes (1,970 vs 1,529); cache reads kept growing
  every turn (no breakage). Not chosen: an immediate synthetic turn (like the blocking in Claude Code) —
  that means an extra LLM call re-reading the whole context (~12-20 k tokens).
- **Idle summary (`SessionIdle`):** 30 min after the last turn (`BELLEK_IDLE_MS`) SessionEnd's write guarantee runs:
  if files changed and no record was written, a deterministic episode, views, commit ("oturum boşta" (session idle)). Session state
  isn't deleted; the summary is written once, SessionEnd doesn't write a second. No LLM call; keep-warm pings don't trigger
  the hook or reset the counter. Not chosen: an LLM summary — a call reading the whole context at every idle and an addition to history.
- **Bug (found in live testing): OpenCode 2.x edits were never tracked.** The 2.x `tool.execute.after` event
  carries arguments in the `input` field, the plugin read `args`: `edits` was always empty, the Stop gate and automatic summary
  never kicked in in OpenCode. Now `input ?? args`.
- Tests 251 → 254.

## 0.6.9 — 2026-11-13
**`bellek update` writes the version record itself.** Since the version record's source is `.bellek/motor/VERSION`, every update
made it stale: `doctor` gave a "stale source ratio" warning, and agents stated the old version until a new record was written by hand.
Now after a successful update (if the version changed) a keyed record (`entity=bellek`,
`attribute=sürüm`) is written; the previous version record is superseded automatically. An "update" to the same version writes no record.
Even if the write fails the update isn't broken; the result shows in the `update` output (`sürüm kaydı: …`).
- Data fix: the location/structure record in a test vault carried a version number and its source was VERSION; it was replaced with a record without
  the number whose source is the `./bellek` launcher.
- Tests 250 → 251.

## 0.6.8 — 2026-11-13
**`bellek update` also refreshes host files.** Previously it only renewed the embedded engine; host files generated from templates like
`.opencode/plugins/bellek.js` stayed old (in 0.6.7 the plugin had to be installed by hand with `install --host opencode --portable`).
Now:
- After the smoke test, installed hosts are rewritten **with the new engine, in a separate process** (`install --refresh`); since the running process
  is old code, the refresh isn't done from inside. Skill files are also renewed (if at least one skill folder exists).
- Only **installed and portable** hosts are refreshed (`installed_hosts`): a removed host isn't reinstalled, an absolute-path
  developer install isn't converted to portable. The interpreter chosen with `setup --python` is kept.
- If the refresh fails the engine is rolled back and host files are rewritten with the **old engine's** templates; since the host list
  is determined before the refresh, a half-done write doesn't prevent the rollback.
- New: `bellek install --refresh [--host …]`. The `update` output states the number of refreshed files.
- Tests 246 → 250.

## 0.6.7 — 2026-11-13
**OpenCode context moved to an instruction entry (cache + Claude Agent).** The OpenCode 2.x plugin added the turn context
to the system array on every turn; it had two measured consequences:
- **The cache broke every turn:** since the system prompt changed every turn, the cache was cut at the bellek block,
  and the entire conversation after it was recomputed. DeepSeek, 4 turns: uncached input 3,518/4,731/4,289,
  read fixed at 7,424 (control without the plugin: ~100 uncached).
- **Claude Agent (`claude-agent/*`) never received the context:** since the provider collected the system array in its own `context` hook
  before bellek's, the model said "Sabit notlar yok" (no pinned notes).
Now the card is written under the `bellek-kart` key and the turn context under `bellek-tur` via `ctx.session.instructions.entry.put`.
The first value enters the system side, later changes land in the conversation as chronological additions; the same value
isn't rewritten, an empty turn context removes the entry. If the entry API is missing or the write fails it falls back to the old path
(system array). The 1.x `server` path is unchanged.
- Measurement (after the fix): DeepSeek uncached input 101/1,342/858, read growing 12,224 → 13,632; Haiku
  receives the context ("üstadım" (form of address), "lacivert" (navy blue), "0.6.6"), 4 uncached tokens, read 19,188 → 21,347.
- `test_adapters.test_opencode_v1_and_v2`: the entry path, not rewriting, and falling back to the system array are tested.

## 0.6.6 — 2026-11-13
**Index build race + rejection traceability.** The `MixedConcurrency` test failed intermittently (~2%); the cause was a real
concurrency bug:
- **Lockless index rebuild:** the hook on seeing "no index", and the writer on seeing "no `built_at`", did a lockless
  `rebuild`; one deleted the other's open database. Result: the hook fell to fail-open with `database is locked`
  (no memory context that turn), the racing build started the echo window empty with "no such table: injections",
  and the writer's index row could go to a deleted file. Now every delete-and-build is under
  `index.rebuild_lock` (`.locks/index.lock`, blocking, nesting-safe within the same process); `index.ensure`
  re-checks inside the lock, only ONE process builds. The version upgrade path is under the same lock.
- **Busy error on WAL switch:** on a new database `PRAGMA journal_mode=WAL` could give SQLITE_BUSY while another connection was open
  without waiting for the busy handler; a bounded retry (~5 s) was added. The first `version` row is
  `INSERT OR IGNORE` (it gave a UNIQUE error when two processes opened a new index at the same time).
- **The rejection counter didn't say which record it rejected:** `write_rejected` now carries `turn`, `kind`, `authored_by`,
  `chars`, `text_sha` (first 16 digits of the normalized text digest); the text itself isn't written (the rejection reason might be a
  secret). `bellek status` breaks rejections down by code: `write_rejected: 30 (injection_echo 26, …)`; in JSON
  `write_rejected_by_code`.
- Tests 242 → 246 (`test_hard.ColdIndexRace`: 8 parallel `ensure` → a single build, 6 cold hooks → no lock
  error, lock nesting-safe; fails 5/5 attempts on the old code). Stress: old code 6 errors in 50 rounds, new 0 in 120 rounds.
- Known limit: a reader connecting during an explicit `bellek index rebuild` may see a half index at that moment (one turn);
  the next `catch_up` completes it.

## 0.6.5 — 2026-11-13
**Test analysis + hard tests** (`tests/test_hard.py`: fuzzed input, wide Unicode, path tricks, mixed
concurrency, extreme sizes). Bugs found and fixed:
- **Two active conflicting records on a key:** A archived/disputed → B (same entity+attribute) → when A was restored
  both stayed active (B didn't supersede the inactive A). Now a keyed write also supersedes an archived and
  disputed previous value; "if the new value is wrong the old one comes back" (S-04) is preserved.
- **Unicode folding wasn't at a fixed point:** letter symbols without a case mapping (ℂ, mathematical
  bold 𝐒𝐞𝐫𝐯𝐞𝐫, 𝚤) stayed uppercase/ı after NFKD; a record written in this style didn't come up in plain search.
- **Hook crash:** a non-text `cwd`, a prompt containing only surrogates (JSON `\ud800`), a non-numeric
  Antigravity `invocationNum` brought down the turn. The payload is sanitized; zero crashes in 40 seeds × 400 random payloads.
- **The handoff parser** crashed on a non-dict JSON line.
- Weak tests fixed: two tautological checks (root/uppercase) in `test_properties` and "≤2 active" (should actually
  have been ≤1; when fixed it found the bug above). The mixed concurrency test passed when the git lock was removed;
  now it also checks intermediate commit errors (lockless 5/5 red).
- Tests 224 → 242; line coverage 92.2%; holdout/fixture identical.

## 0.6.4 — 2026-11-13
- `bellek devret --mode oku` explicitly disables edit tools on the Claude side (`--disallowedTools
  Edit,Write,MultiEdit,NotebookEdit`); previously it relied only on default permissions, and a broad user
  permission rule could pierce read-only.
- Live verification matrix (real models, vault copy): reading and writing in both directions; model selection in both directions
  (`haiku` → `claude-haiku-5-5`, `prov/glm-5.3`); `--devam` preserves context; an invalid model is rejected
  with a reason; `oku` prevents file creation in both directions; the delegated side's files are committed to git.

## 0.6.3 — 2026-11-13
- `bellek devret`: the reason is shown for an invalid/unreachable model (`hata: Model unavailable: …`) and
  the model isn't reported as "ran" for a failed session (`prov/olmayan-model` showed up in a live test).
  An OpenCode `error` event counts as failure. Test: `ModelSelection.test_unavailable_model_reports_reason_not_fake_model`.

## 0.6.2 — 2026-11-13
- `bellek devret`: the **model that actually ran** is reported (Claude `modelUsage`, OpenCode `session export`
  → `info.model`); `model …` in the output, `model` / `model_ok` in JSON, in the handoff record body. If the requested model
  didn't run, an explicit `UYARI` (WARNING). Aliases match (`haiku` → `claude-haiku-5-5`).
- Tests 219 → 223 (`test_devir.ModelSelection`).

## 0.6.1 — 2026-11-13
- `setup` output writes the skill list from the built-in skill table instead of fixed text (`bellek-devir` wasn't showing).
- Live verification (0.6.0): Claude→OpenCode (`--mode oku`, context preserved with `--devam`), OpenCode→Claude (deepseek
  recognized the request and loaded the skill itself, Claude's answer was relayed with its source), new Claude session→OpenCode.
  Note: in an untrusted folder (trust not granted) Claude Code ignores `.claude/settings.json` permissions;
  there `./bellek devret` asks for approval.

## 0.6.0 — 2026-11-13
**Handoff and collaboration between CLIs: `bellek devret`.** If the user wants, Claude Code ↔ OpenCode
give each other work. The other CLI runs headless and, being in the same vault, gets memory from the hooks
itself; the result returns to the caller, the handoff is written to memory as an `episode` and committed to git.
- `./bellek devret --to claude|opencode "<görev>"`; `--mode oku` (doesn't modify files: Claude default
  permissions, OpenCode `plan` agent) / `yaz` (Claude `acceptEdits`, OpenCode `--auto`); `--model`;
  `--devam <oturum>` continues the same conversation; `--json`, `--no-record`, `--timeout`, `--cwd`.
- Guards: no handoff to itself, the delegated side can't delegate again (`devir_max_depth`=1), timeout
  (`devir_timeout_seconds`=900), the caller's session markers (CLAUDECODE, OPENCODE…) aren't passed to the subprocess.
  In the delegated session Stop/SessionEnd don't ask for a record (the caller writes the episode, no double record).
- Built-in skill `bellek-devir` (short; only when the user asks) and an AGENTS line.
- Tests 202 → 219 (`tests/test_devir.py`, end to end with fake CLI programs).

## 0.5.5 — 2026-11-13
- Windows: since there's no `os.pread`, the lock owner wasn't read and a dead process's lock was silently taken over
  (`lock_recovered` was never reported). Positional `lseek`+`read` fallback.
- `tests/test_windows_paths.py`: Windows branches with a fake `msvcrt` (lock byte, fd leak on a busy lock,
  blocking lock, dead owner, no `boot_id`). The real Windows kernel lock isn't tested.
- Tests 196 → 202; `locking.py` coverage 85% → 98%, total line coverage 92.4%.

## 0.5.4 — 2026-11-13
**Codex gate verified live and fixed.** By having Codex 0.167.2 with a fake model (no network) apply a patch under `notes/`,
the real hook payload was captured: the patch comes not via the `apply_patch` tool but with `tool_name: "Bash"` +
`command: "apply_patch <<'EOF' …"`. Since the installed matcher didn't cover Bash, the hook was never
called and Codex **could create** a note file (the fix in 0.4.9 was for the old format).
- Codex hook matcher `…|Bash`; the hook counts a shell call carrying a patch as an edit.
  An ordinary Bash command doesn't enter the gate. The Claude matcher is unchanged.
- Live rerun: `PreToolUse Blocked`, the file wasn't created, the undo instruction reached the model.
- The captured payload is a verbatim regression test (`CodexApplyPatch.test_live_codex_bash_patch_denied`). Tests 193 → 196.
- To take effect in an existing vault, `bellek setup <vault> --host codex` must be rerun.

## 0.5.3 — 2026-11-13
**Detection of changes via paths outside the gate (D14).** The PreToolUse gate sees only file tools; an authored record changed by Bash,
an editor or a script is now caught independently of the tool:
- The write log also keeps the file's byte digest (`file_sha256`); `doctor` compares every note and
  reports a changed one as an error (semantic `content_hash` on old lines). 54/54 matched on the live vault.
- Git: a modified/deleted tracked note isn't committed; history keeps the correct version (`git checkout -- <yol>`).
- The Stop hook blocks once per session and gives the undo command; `tamper_detected` is counted.
- Tests 185 → 193 (`tests/test_tamper.py`).

## 0.5.2 — 2026-11-13
- `doctor` chain warning: the automatic supersede chain of the same key (scope+agent+entity+attribute) is a
  timeline and doesn't count toward depth; only manually built (`--supersedes`) or differently keyed links are counted.
  On the live vault, version/status records gave a false warning after 5 updates.

## 0.5.1 — 2026-11-13
- `doctor`: the git status is read BEFORE doctor writes its own counter line; previously on every run it reported its own
  `log/counters.jsonl` change as "uncommitted" (seen on the live vault).
  Test: `test_vcs.Doctor.test_doctor_does_not_report_its_own_counters`.

## 0.5.0 — 2026-11-13
**The vault is tracked with git** (user decision: git is an important tracking tool, no approval asked for commits).
- `bellek git init|status`; `bellek setup` enables git tracking automatically (off with `--no-git`).
- Every successful write (`write`, `task`, `dispute`, `archive`, `restore`…), the nightly run, import, engine
  update and `Stop` / `SessionEnd` in the hook produce a local commit: `bellek: write <id>`, `bellek: tur sonu <oturum>`.
- Local only: no push/fetch (D2). An error doesn't stop the work, `git_fail` is counted; `BELLEK_NO_GIT=1` disables it.
  If there's no user identity it commits as `bellek <bellek@localhost>`.
- `.gitignore`: index, locks, `.bellek/kaynak`, old engines, `serve-token`, `__pycache__`, `*.tmp`.
- `doctor`: warns if git is off or there are uncommitted changes; doesn't count a broken repo as "clean".
- bellek's own commits are queued with `.locks/git.lock`: two concurrent commits dropped one in the `HEAD`
  race (seen under load). The blocking lock `locking.WaitLock` became a shared class.
- Tests 172 → 183 (`tests/test_vcs.py`).

## 0.4.10 — 2026-11-13
Tests for paths that never ran in the coverage measurement (trace); 3 real bugs found. Holdout/fixture identical.
- A tmp left over from a crashed write brought down every write with `FileExistsError` when the same pid was reused: random suffix in the tmp name.
- With parallel tool calls, concurrent PostToolUse hooks lost edits (5 of 48): a per-session
  blocking lock (`session.locked`); different sessions don't wait on each other.
- On a case-insensitive file system (macOS/Windows) `NOTES/x.md` passed the gate: matching there is case-insensitive
  (`gate.case_insensitive_fs`); on Linux it stays sensitive (the user's `Projects/` folder doesn't come under protection).
- Tests 154 → 172 (`tests/test_open_paths.py`): retry under a lock (the old test never held the lock),
  dead/live lock owner, `[kaydetme]`, Stop loop guard, free document YAML frontmatter. Line coverage 90.3% → 91.7%.

## 0.4.9 — 2026-11-13
External comparison and code audit. Holdout and fixture output identical.
- **Non-Latin scripts (data loss fix):** Cyrillic, Greek and CJK text produced no tokens at all;
  these records couldn't be searched and a second, different claim was not written, being taken for the "same claim". Unicode tokens,
  CJK bigrams, `casefold` (S-37). Index version 4 (rebuilt on first open, injection history preserved).
- **Codex `apply_patch` gate:** targets in patch headers (`Update/Add/Delete File`, `Move to`)
  now go through the gate; previously `notes/` edits were allowed (S-38).
- A corrupt session file no longer drops all hook events of that session: it starts clean, `self_healed` is counted.
- Backup: `.bellek/kaynak` (the development repo and its `.git`), `motor.prev`/`motor.bad`, `__pycache__`
  and `serve-token` aren't included in the backup; `.bellek/motor` stays.
- `doctor`: stale ratio and chain depth thresholds are read from `constants.py` (`stale_ratio_warn`, `chain_depth_warn`; D12).
- `recall_log.reason`: the reason for every recall decision is recorded; `bellek status` breaks empty results down by reason.
- Tests 123 → 154 (`tests/test_coverage.py`): killer tests and corrupt frontmatter, corrupt or
  missing index, parallel non-Latin writes, `as_of` validity.

## 0.4.8 — 2026-11-13
- `doctor`: the stale source ratio is measured only on **active** records. A change in the source of a superseded or
  archived record is history, not rot; previously the ratio didn't drop even when a stale record
  was fixed with `--supersedes` / `archive`. Test: `StaleRatioActiveOnly`.

## 0.4.7 — 2026-11-13
Friction found in the Sonnet write exam: the model built the correct `bellek write` command but couldn't write because of
permissions; in another vault Claude Code wrote the info into its own built-in MEMORY.md.
- `./bellek` shortcut at the vault root (protected).
- `setup`: a permission rule for bellek commands in `.claude/settings.json` and `autoMemoryEnabled: false`
  (persistent memory in one place: bellek). Applied when the user runs `bellek setup`.
- AGENTS.md block and skill: one-line ready-made commands; a "don't write to the built-in MEMORY.md" rule.
  The block between the markers is updated on reinstall (text outside it isn't touched).

## 0.4.6 — 2026-11-13
- Recall: near-identical claims (Jaccard ≥ 0.80, same source state) are delivered once; the other
  counts as over budget. Fixture band `recall_dup` + killer test.
- Import: derived `kind: index` / `receipt-index` notes aren't taken as information.

## 0.4.5 — 2026-11-13
- Recall display: if the block already carries the claim text, the text isn't written again; more
  records fit in the same budget (in the Sonnet exam an info note fell outside the budget).
- Tried and reverted: past-tense suffix stripping (`-dı/-tı`). It broke words whose stem ends in "t"
  (komutu → komu), 0.892 → 0.846 on the blind set; not safe without a dictionary.

## 0.4.4 — 2026-11-13
- Fix: an **identical claim** (same scope + kind + text) imported from another source was rejected as an
  echo; now it's a no-op (no duplicate line on the card). Import is exempt from the echo rule
  (a verbatim quote from a file isn't model output). Found while syncing two test vaults.

## 0.4.3 — 2026-11-13
- **Single-folder layout**: vault + development repo in the same place (`<vault>/.bellek/kaynak/`); the vault's
  running engine `.bellek/motor/` is renewed from this source with `bellek update`.
- The gate protects only the running engine (`.bellek/motor/**`, `motor.prev`, `motor.bad`, `serve-token`);
  `.bellek/kaynak/` can be edited with Claude Code inside the vault.

## 0.4.2 — 2026-11-13
Portability:
- **Bug:** running `bellek setup` from the embedded engine deleted the engine (with `embed()` source = target
  it moved the target to `motor.prev` and copied from the vanished source). Now it embeds from the copy moved
  aside; `SOURCE` keeps pointing to the real source.
- Codex, Kiro and Antigravity hooks search upward from the working folder for the vault instead of an absolute path:
  in a moved/cloned vault no host requires reinstalling. The Codex live canary (fake
  model) passed in a vault moved twice.
- Tests 114 → 119 (`Portability`: no absolute path, moved vault from a subfolder, silent outside the vault,
  no duplication on reinstall, setup from the embedded engine).

## 0.4.1 — 2026-11-13
The live host canary (real host program + local fake model) passed on Codex 0.167.2, Pi 0.73.1 and
OMP 18.20.0: bellek context reaches the request sent to the model.
- The Pi adapter chains context into the **system prompt** every turn (instead of a persistent message; D5).
- Codex `SessionEnd` hook timeout 3 s (Codex clips it; live observation).

## 0.4.0 — 2026-11-13
Remaining optional features:
- **PDF indexing**: `*.pdf` in the vault becomes a searchable document via local `pdftotext`; explicit error if the tool is missing.
- **`bellek serve`**: an ingest/recall server on 127.0.0.1 only, protected by a token (0600); the same `write()` path;
  doesn't accept `authored_by=user`.
- **`bellek advise`** (advisor): consults an OpenAI-compatible endpoint, **never writes**; off by default,
  the key only from an environment variable; `<private>` and private records aren't sent.
- **`bellek backfill`**: deterministic episodes from Claude Code session history (no model/summary, idempotent).
- Network-using components are under `bellek/edge/`; a static test verifies the write path doesn't reach them.

## 0.3.0 — 2026-11-13
Closing the remaining feature gaps:
- New host adapters: **Pi** (`.pi/extensions/bellek.ts`), **OMP** (`.omp/hooks/pre/bellek.ts`),
  **Hermes** (`.hermes/plugins/bellek/`). All tested under Node/Python against the host API contract.
- `bellek update [--from] [--check]` (automatic rollback if the smoke test fails) and `bellek rollback`.
- Windows interpreter selection (`setup --python "py -3"`, the default on Windows).
- Manually edited companion flow: `pinned/` starter templates (Core, Kurallar, Last-Session,
  Threads); only the top card in a dated card document; `import-vault --companion`.
- Title field weighting (multiplicative, BM25F-like): MRR 0.888 → 0.969 on an external benchmark.
- Budget 4,500 card / 3,500 recall (total 8,000 unchanged).
- Fixes: duplicate content is a no-op BEFORE the echo check; import over an untouched template;
  `card`/`recall` refresh the index; double code in the rejection message.
- Tests 76 → 107: random operation sequence property tests, CLI end to end, host adapters.

## 0.2.0 — 2026-11-12
Feature parity and beyond after a full external comparison:
- **Portable vault** (`bellek setup`): the engine is embedded in `.bellek/motor/`; Claude Code
  (`$CLAUDE_PROJECT_DIR`) and OpenCode (plugin location) work even if the folder moves. Codex, Kiro,
  Antigravity hooks; built-in `bellek` and `bellek-doktor` skills into four skill folders.
- Free Markdown (Obsidian) documents are indexed as `doc`; `pinned/` enters every session card.
- Onboarding guidance on empty memory; `visibility: private` (doesn't enter automatic context).
- `receipt` (+ `--learned`), `recap --days`, `views` (`current/` + daily pages).
- Task lifecycle: `open|waiting|blocked|done|cancelled`, `owner`, `--strict` + `--evidence`.
- Context modes `prefs normal|ekonomik|manuel`; `BELLEK_SKIP=1`; `PreCompact`.
- Manual query mode (the `recall` default, a single rare shared term is enough); the hook path stays strict.
- The gate counts only distinctive terms (filler words can't pass the threshold).
- Measurement: on an independent holdout hook 0.892 / manual 0.954; hook p50 ~100 ms.

## 0.1.0 — 2026-11-12
First release: immutable record vault, single writer, Turkish-aware lexical retrieval, session card,
four host adapters (Claude Code, Codex, OpenCode, Kiro), PreToolUse/Stop/SessionEnd gates,
nightly run, skill validator, doctor, manifested backup + canary, vault import,
frozen fixture (49 cases / 16 bands) and blind holdout (65 cases).
