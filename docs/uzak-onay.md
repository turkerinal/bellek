# Approval levels, PIN and approving from Telegram (S-139, S-144)

> Back to the [README](../README.md). Türkçesi: [uzak-onay.tr.md](uzak-onay.tr.md).

Every job an agent does falls into one of three levels. The table lives in one place (`bellek/duzey.py`) and is the same
in OpenCode, Claude Code, agy and on Telegram.

| Level | What it covers |
|---|---|
| No approval | reading, editing inside a project, tests, local commits and branches, writing memory, vault sync, a plain `git push` to a repository of your own GitHub account, reversible `gh` work in your own repositories (pull requests, issues, labels, re-runs), deleting temporary, regenerable or git-restorable files |
| One tap | reversible but far-reaching: a push or a `gh` write to someone else's repository, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, a private `gh repo create`, git operations in the vault that do not touch its permission or hook files, `commit --onayla`, proposal decisions, device and auto-sync settings, a package from the official repository, a recursive delete whose target cannot be resolved |
| PIN | root commands, irreversible deletes, a push that rewrites or deletes remote history, deleting a repository or changing its visibility, sending a secret or vault content out, payments, loosening the approval system itself (`policy.json`, agent hooks, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Root commands may not run code the agent can change: a script, program, Makefile or working directory you can write to is
refused, and such a command is handed to you to run yourself.

An unclear job takes one tap; an unclear job that cannot be undone takes the PIN.

## How the agent asks: `bellek iste`

The shell gate lets no-approval commands through. For anything above that it refuses the direct call and tells the agent
to ask:

```
./bellek iste --neden "<why>" -- <command>
```

bellek classifies the command itself and asks you on every open channel: the desktop window, your terminal and Telegram.
The first answer wins and the others close. After approval the command runs once. What runs is what you saw: a push is
pinned to the commits shown, `gh` is pinned to the repository shown (also when `GH_REPO` is set), files named in the
command are hashed, and everything is prepared and compared again after your answer. If anything changed meanwhile, it
does not run. `gh auth`, `codespace`, `alias`, `config` and `extension` are never offered, a push is scanned for secrets
first, and the vault is never pushed this way. `./bellek github-yaz --neden "<why>" -- <command>` is the old name of the
same command.

To let the agent publish releases of chosen repositories without asking, add them to `policy.json` yourself:
`"onaysiz_yayin": ["owner/repo"]`. It covers only `gh release create`, `upload` and `edit`.

## PIN

Set it once, in your own terminal: `./bellek pin kur` (also changes it), `./bellek pin durum`, `./bellek pin kaldir`.
It is 6 to 12 digits and is checked by a small root-owned helper (`/usr/local/libexec/bellek-pin`), so an agent running
as you can neither read the stored hash nor try PINs offline. Five wrong PINs lock it for 15 minutes, then longer each
time, up to 24 hours. `kur` also asks whether root commands requested by the agent may run with the PIN; the default is
no.

You enter the PIN in the desktop window, at the terminal prompt, or on a button keypad that bellek sends to Telegram.
The keys carry random codes made for that one request, so the PIN is never a chat message, and the router neither stores
nor logs what you press. Never type the PIN into the chat.

Until a PIN is set, PIN-level jobs cannot be approved from Telegram (the message says why); on the desktop and in the
terminal they are asked as a plain yes/no with a warning.

## Turning Telegram approval on

Off by default. In your own terminal only: `./bellek uzak-onay kur --sohbet <chat id>`, `./bellek uzak-onay durum`,
`./bellek uzak-onay kapat` (without `--sohbet`, `kur` lists the known chats to pick from); `./bellek uzak-onay bekleyenler`
lists waiting requests. It needs telegram-yonlendirici 0.8.0 or later; the PIN keypad needs 0.9.0 or later.
The settings live in the root-owned `/etc/bellek-uzak-onay.json` (S-141).

Requests are single-use, expire (default 10 minutes), are bound to a SHA-256 digest of their content and accept answers
only from allow-listed chats. Three wrong PINs burn a request. Five wrong keys in 15 minutes lock the channel for 15
minutes. The approval text is never cut: a long one is split into several messages, and one over 14,000 characters is not
asked remotely. Every event is audited and nothing is approved by itself.

## What this does not protect against

- A one-tap approval proves access to the approval channel, not knowledge of a secret. A process running as you that
  already executes arbitrary code can read the bot token and race the router for a button press, or fake a desktop
  answer. One-tap jobs are limited to reversible ones for that reason.
- Such a process cannot approve a PIN job on its own, but it could steal the PIN while you enter it: Telegram reports each
  press together with the keypad, so whoever holds the bot token and races the router can read it, and a fake keypad or a
  modified copy of bellek can ask for it. Enter the PIN only for a request you expect; entering it at the computer keeps
  it away from the bot token. If in doubt, change it with `./bellek pin kur`.
- An approved script file is shown by name and hash, not by content.
- An agent can lock the PIN by failing on purpose; run `./bellek pin kur` again to clear it.

Threat model and protocol in detail: [uzak-onay.tr.md](uzak-onay.tr.md).
