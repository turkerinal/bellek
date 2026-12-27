# GitHub backup / multiple devices

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

The vault is backed up in a **private** GitHub repository and devices sync automatically (S-61).
Three steps:

```bash
gh auth login                                # (1) GitHub identity — or GITHUB_TOKEN in the environment
./bellek github kur                          # (2) private repository + first push + automatic sync
./bellek github baglan <sahip>/bellek-vault  # (3) the other device: clone
cd ~/bellek-vault && ./bellek setup          #     and install; the approval came with the repository, automatic sync is on
```

What `bellek github kur` does: if the repository doesn't exist it creates it as **private**, **verifies** with GitHub that it is private
(public/unknown → rejects), if the repository is non-empty it looks for shared history with this vault (rejects if unrelated: foreign history is not pushed
into an existing repository, clone it instead), writes the remote as `origin`, runs the `bellek gizlilik` scan
(rejects if there are secrets), does the first push and turns on automatic sync. A human gives the approval; the approval
lives in `policy.json` (the agent can't write that file, it can only turn it off), and because it travels with the repository, every device
that clones the repository syncs automatically.

**One approval path.** From your own terminal the question is asked right there. From an agent session the same
question gives a 4-digit approval code that you type into the chat yourself, or asks on Telegram if
remote approval is set up (`bellek uzak-onay`); without either the command stops and asks you to run it in your own
terminal. Nothing waits in the background.

Automatic sync: at every session start and turn end (after the commit), a detached, silent
`bellek sync --otomatik` runs; at most once per `senkron_min_aralik_sn` (300 s = 5 minutes), without overlapping.
The session end does not bypass that floor either: a trigger inside the window is queued and runs when the interval
is over, so nothing is lost.
Before every push, it re-verifies that the repository is private (1-hour cache, S-115; if it can't be verified, it pushes if the last
successful verification is less than 7 days old). If the repository turns out to be public, pushing stops, automatic sync
is turned off and `bellek doctor` reports an ERROR. Verification is platform-independent (including manual `bellek sync`): on GitHub via the
API; on other servers (GitLab, Gitea, your own server) and when the API is unreachable, it tries to read the repository without credentials;
if it can be read, the repository is public and nothing is pushed. Only a local path/`file://` remote is unchecked. Automatic sync is **on by default** (from a fresh install and on existing vaults): no `senkron` entry in `policy.json` means on; only an explicit `senkron.otomatik=false` turns it off. It never force-pushes: a conflict with the remote is an explicit error, and a missing credential or unreachable remote shows as an error in `bellek sync durum` and `bellek doctor` without breaking the work. To turn it off: `./bellek sync otomatik --kapat` (no approval needed; safe).

The vault goes only to its own repository (S-151). The repository is pinned on the first push; before every push bellek asks git where the push would really go (`insteadOf` applied) and refuses, with the reason and without a question, if it is not the pinned repository. Git settings given through environment variables (`GIT_CONFIG_GLOBAL`, `HOME`, `XDG_CONFIG_HOME`, `GIT_SSH_COMMAND` and the like) do not apply to vault sync. To move the vault to another repository on purpose, run `./bellek sync hedef --sabitle` in your own terminal; an agent session cannot, autonomous mode included. `./bellek sync hedef` shows the pinned and current target.

```bash
bellek gizlilik                 # check BEFORE push: secrets, absolute home paths, e-mail
bellek gizlilik --path <dir>    # same pre-push check on any git repository (no vault required)
bellek sync                     # fetch, merge, push (also from agent/timer/service: no terminal needed; fast-forward only)
bellek github durum             # approval status + last sync
```

`bellek gizlilik` scans the HEAD tree and the reachable git history; if it finds a secret, the exit code is
non-zero and it doesn't print the value, only `yol:satır (desen)`. A secret that has once entered the history
stays in the clone and the remote copy: it must be cleaned before pushing (`filter-repo` in the terminal).
The repository must be **private**; `.index`, session state, locks and `serve-token` stay out of git.
`bellek backup` produces an unencrypted tar.gz — **don't upload** this archive to the cloud or a repository.

## Device backup

GitHub carries the vault, but not what lives only on a device. The vault (S-132, S-134) keeps those
parts inside the vault, in `cihaz-yedek/`, as **plain files**: one private remote, `bellek-vault`, is the whole
backup, and cloning it onto any device brings everything back. There is no password and no separate repository.
This means the tokens in it (Telegram, LLM key, MCP sign-ins) are readable by anyone or any session that can read
the vault, and the vault must stay private: `bellek sync` checks that before every push and refuses a public
remote.

| File in the vault | What it is |
| --- | --- |
| `cihaz-yedek/<device>/dosyalar/` | that device's parts, by their path under home (`ev/…`), MCP sections (`mcp/<agent>.json`), tied projects' unpushed work (`proje/<name>/…`) |
| `cihaz-yedek/<device>/kipler.json` | file modes (git keeps only the executable bit) |
| `cihaz-yedek/<device>/icerik.json` | summary: item names and counts |
| `cihaz-yedek/<device>/projeler.json` | info-only list of the projects folder: name, path, remote (credentials removed), branch, last commit |
| `cihaz-yedek/bagli-projeler.txt` | optional: extra project names (one per line) whose unpushed work is kept |

Kept: `~/.config/bellek` (device identity, LLM key, nightly settings), Telegram router settings, token, pairing
and queue, `~/.config/bellek-servis`, the OpenCode MCP sign-in file, the MCP sections of `~/.claude.json`,
`opencode.json` and agy's `mcp_config.json`, skills you added by hand (the engine's own skills come with `setup`),
the Telegram/voice/error-notice service units, and, for projects tied to the vault (the engine's source clone, a
project a service unit points at, names in `bagli-projeler.txt`), only what their remote lacks: unpushed commits as
a git bundle, uncommitted changes, small untracked files. A tied project whose share is over 16 MB stays on the list
only. Left out: vector and voice environments, speech models, wayland-mcp's environment (rebuilt; their source is
listed), files over 2 MB, `*.bak.*` copies; a device over 64 MB in total takes no backup and names its largest parts.

There is no separate command. `bellek sync` (manual and automatic) collects the parts on every device that has been
introduced (`bellek cihaz tanit`), at most every 30 minutes; only files whose bytes changed are rewritten and parts
that disappeared are removed (`BELLEK_CIHAZ_YEDEK=0` turns this off). The secret scan skips `cihaz-yedek/` in a
vault and nothing else: the rest of the vault, and any other repository, is scanned as before, and
`bellek gizlilik` says how many objects it skipped there.

On a new device, clone the vault and run `./bellek setup`. If the device has no identity yet and the vault holds one
device's parts, setup puts them back; with several devices, choose with `./bellek setup --cihazdan <id>`
(`--no-cihaz-parcalari` skips this). On a device that is already set up, setup does not bring parts back by itself,
so something you deleted stays deleted; `--cihazdan <id>` takes another device's parts, and the device keeps its own
identity. A different existing file is never overwritten. MCP entries are merged, missing tied projects are cloned,
services are restored but not enabled, and the vault's copy is set to owner-only (0600). A guest device (a
`BELLEK_CIHAZ` label, or one the vault registry marks as a guest, such as a web session) collects nothing and gets
nothing put back.

## Several devices, one lead

When several devices share the vault, one of them can be the lead (S-128): the nightly LLM review, upkeep and
engine updates then run only there.

1. On every device: `./bellek cihaz tanit --ad <name>` (`--surekli-acik` marks the always-on one).
2. On the always-on device: `./bellek cihaz yonetici-ol` (your approval in your own terminal).
3. Optional, on any device: `./bellek cihaz mod dalli` (your approval). The other devices then push to their own
   `cihaz/<id>` branches and the lead merges them into the main branch.
4. In branched mode, on the lead: `./bellek sync --zamanlayici kur` installs the merge timer (only from your own
   terminal). It merges every 10 minutes; `--aralik 5` picks another interval from 5 to 60 minutes, and running it
   again changes it. `--zamanlayici durum` shows whether it is installed and its interval, `--zamanlayici kaldir`
   removes it. The timer is a `systemd --user` unit on Linux, a LaunchAgent on macOS and a Task Scheduler task on
   Windows. Without it the lead merges only when one of its own agent sessions syncs.

The same interval is how soon a job that another device leaves with `bellek is ver` reaches a device and its result
comes back. A device runs command jobs only as far as you allow with `bellek is izin` (default: off).

Other device commands:

- `bellek cihaz` (same as `cihaz durum`) shows this device, its role and the mode; `bellek cihaz liste` lists every
  registered device with its engine version and when it was last seen.
- `bellek cihaz ad <name>` renames this device; `bellek cihaz cikar <name|id>` (your approval) marks a device as
  removed, and jobs it leaves are no longer run. To really cut it off, revoke the GitHub token on that device.
- `bellek cihaz ozel ac|kapat` lets this device index and show `private` and personal records or not (`ac` needs
  your approval).
- `bellek task add --cihaz <name>` leaves a task for one device, and `bellek is ver <device> --baslik "…" -- <command>`
  leaves a command job.
- `bellek is` (same as `is liste`) lists the jobs and this device's permission, `bellek is goster <id>` shows one
  job with its result and output, and `bellek is calistir [<id>]` runs the jobs waiting for this device.
- A note job (no command) is closed with `bellek is bitir <id>` (`--hata` if it failed); `bellek is reddet <id>`
  turns a job down without running it.
- To give work to an **agent** on another device, see [kutu.md](kutu.md) (`bellek kutu`).
