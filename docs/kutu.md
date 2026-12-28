# Vault mailbox: giving work to an agent on another device (S-198)

`bellek kutu` carries agent jobs, their state, messages and approvals between your devices. The route is the vault's private
repository on GitHub: no SSH, shared network or open port is needed. Each device writes only its own mailbox
(`refs/bellek-kutu/<device>`). A mailbox is one signed file and each new one replaces the last; no commits are added to the
vault's branches.

## One-command setup

Installs and pairs a new Linux device from the main one, with nothing to run on the new device:
`./bellek cihaz kur <user@address> --ad <name>`. Your SSH key must already be accepted there (`ssh-copy-id`). It first shows the full
list of what it will do and skip, then asks for one PIN approval; if it is interrupted, the same command continues. `--plan` only
shows the list, `--hesapsiz` skips account sign-ins. Tokens, cookies and the bot key are not copied.

To give up on an unfinished setup, add `--geri-al` to the same command. It removes only what that setup added: permissions, GitHub deploy
keys, folders, programs, services and sign-ins. Files that existed before or that you changed, and folders with unsent work, stay and are
listed. A finished setup cannot be undone this way.

By default the new device can do what the main device can:

- All four agents take jobs; a job without a project may also write files and run commands.
- Deleting, publishing, spending and security changes are asked through the main device's Telegram bot.
- Projects in your own GitHub account are cloned. Each private repository gets its own key that opens only that repository; public ones are
  read-only. Projects without a remote are not moved.
- Missing `rg`, `jq`, `gh` and `node` are installed without root.

`--dar` turns all of this off: Claude only, read-only jobs without a project, no projects. `./bellek cihaz fark <name>` shows what is still
missing there and why. It also reports, like `doctor`, when Codex was updated by hand but its two helper programs stayed old.

## Manual setup

Vault sync must be on and the device introduced on both sides. Nothing is allowed by default.

1. On both devices, `./bellek kutu kur` creates a signing key and prints its public half and the command to run on the other.
2. On both devices, add the other: `./bellek kutu es-ekle <name> --anahtar '<public key>'`. Add `--is-al` if this device
   should also **take jobs** from it. You are asked at PIN level; compare the fingerprint.
3. On the device that takes jobs, allow agents: `./bellek kutu izin claude,agy` (to turn off: `./bellek kutu izin kapali`).
4. On that device, for each project that may be changed:
   `./bellek kutu proje <name> --yol <folder> --dal main --test "python3 -m unittest" --gonder --birlestir`.
   If the folder is missing, `--uzak <private repository URL>` clones it. To remove: `./bellek kutu proje <name> --cikar`.
5. On both devices, `./bellek kutu servis-kur` installs a user service (Linux). To keep it running while you are logged out,
   `loginctl enable-linger` is needed. Without systemd, start `./bellek kutu calis` yourself.

`./bellek kutu es-cikar <name>` removes the trust, `./bellek kutu servis-kaldir` removes the service.

## Giving a job

`./bellek kutu ver <device> --ajan claude --proje <name> --baslik "Short name" --metin "What to do"`. `./bellek kutu durum`
shows whether the devices are up and lists the jobs; `./bellek kutu iptal <job>` stops one.

- A job without a project is **read-only**.
- A job with a project runs on the branch `is/<job>` in a separate working folder; yours is not touched. When it ends, the
  target branch is merged in, the `--test` command runs, and if it passes the result is pushed to the target without force.
- A conflict or a failing test leaves the target branch as it was. The branch is kept; `--devam <job>` continues from it.
- A job starts only once. If the device goes down while it runs, it becomes `kesildi` and is not started again by itself.
- If the device is off, the job waits (24 hours by default, `--sure`) and is then dropped.

Results are not pushed to a repository that cannot be confirmed as private. A job, summary or diff containing a secret is not
written.

## Delay

The service checks every 8 seconds while a job, message or approval is open and every 30 seconds otherwise, plus network time.
A device not heard from for 11 minutes counts as off. This is separate from the vault sync interval and does not sync records.

## Internal actions

Used by the Telegram bot and the satellite relay: `bellek kutu ilet`, `bellek kutu gelen`, `bellek kutu gordu`,
`bellek kutu bildirildi`, `bellek kutu onay-koprusu`; by `bellek cihaz kur`: `bellek kutu esle-bilgi`, `bellek kutu esle-kabul`. You do not need them.

Risks: [RESIDUAL-RISK.md](RESIDUAL-RISK.md) OC-10 to OC-14.

### Directly opened sessions

Paired devices see at most 30 sessions of the last 24 hours in `kutu durum --json`. Vault sessions are recorded by the bellek hooks. Hooks are
not loaded in other folders; sessions there are read, read-only, from each tool's own local store (OpenCode, Claude Code, Codex, agy).
Not listed: subagents, handed-over, box and scheduled jobs, sessions whose first message contains `[kaydetme]`, the system temporary folder,
and paths with a `tmp`, `temp`, `.cache`, `test` or `tests` folder.
The title is made of fixed topic labels plus, outside the vault, the last folder name after secret masking (`~` for the home folder). Full paths,
first messages and conversation text are not sent. The summary travels with the existing signed publication, normally every 5 minutes.
