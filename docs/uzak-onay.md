# Approval levels, PIN and approving from Telegram (S-139, S-144)

> Back to the [README](../README.md). Türkçesi: [uzak-onay.tr.md](uzak-onay.tr.md).

Every job an agent does falls into one of three levels. The table lives in one place (`bellek/duzey.py`) and is the same
in OpenCode, Claude Code, agy and on Telegram.

| Level | What it covers |
|---|---|
| No approval | reading, editing inside a project, tests, local commits and branches, writing memory, vault sync, a plain `git push` to a repository of your own GitHub account, reversible `gh` work in your own repositories (pull requests, issues, labels, re-runs), deleting temporary, test, regenerable or git-restorable files, files inside the active project folder, and anything under the projects folder's `tmp/` |
| One tap | reversible but far-reaching: a push or a `gh` write to someone else's repository, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, a private `gh repo create`, git operations in the vault that do not touch its permission or hook files, `commit --onayla`, proposal decisions, device and auto-sync settings, a package from the official repository. **New vaults run these without asking** (see [autonomous mode](#autonomous-mode-never-ask-s-150)) |
| PIN | root commands (never run by `bellek iste`: only the optional `bellek yetki` catalog runs as root, see [sudo.md](sudo.md)), irreversible deletes (files outside the project, unknown targets, SSH deletes, `DROP TABLE`), package publishing (`npm publish`, `twine upload`), a push that rewrites or deletes remote history, deleting a repository or changing its visibility, sending a secret or vault content out, payments, loosening the approval system itself (`policy.json`, agent hooks, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Root commands may not run code the agent can change: a script, program, Makefile or working directory you can write to is
refused, and such a command is handed to you to run yourself.

An unclear job takes one tap; an unclear job that cannot be undone takes the PIN.

## How the agent asks: `bellek iste`

The shell gate lets no-approval commands through. For anything above that it refuses the direct call and tells the agent
to ask:

```
./bellek iste --neden "<why>" -- <command>
```

bellek classifies the command itself and asks you on every open channel: an approval code you type in the chat (every agent CLI), your terminal and Telegram.
The first answer wins and the others close. After approval the command runs once. What runs is what you saw: a push is
pinned to the commits shown, `gh` is pinned to the repository shown (also when `GH_REPO` is set), files named in the
command are hashed, and everything is prepared and compared again after your answer. If anything changed meanwhile, it
does not run. `gh auth`, `codespace`, `alias`, `config` and `extension` are never offered, a push is scanned for secrets
first, and the vault is never pushed this way.

To let the agent publish releases of chosen repositories without asking, add them to `policy.json` yourself:
`"onaysiz_yayin": ["owner/repo"]`. It covers only `gh release create`, `upload` and `edit`.

## Autonomous mode: never ask (S-150)

When nobody can press Approve (a remote server over SSH, the agent CLI's own remote mode, Telegram, your own agent),
turn on autonomous mode. While it is on, jobs that need approval are not asked in a window, a terminal or Telegram; they
run at once.

```
./bellek otonom ac          # one-tap jobs run without asking
./bellek otonom durum       # mode and the last 10 auto-approvals
./bellek otonom kapat       # back to asking (no approval needed)
```

New vaults start with one-tap jobs running without asking (S-158). Existing vaults keep their setting. At install:
`bin/bellek setup ... --otonom kapali` (ask for everything). The setting lives in `policy.json` (`"otonom": "dugme"`) and
travels with the vault, so every synced device gets it. PIN-level jobs (very dangerous or irreversible) are always asked:
the old `pin` level was removed in 0.108.0 (S-166); an old `"pin"` value counts as `dugme`.

- From your own terminal (SSH included) `otonom ac` turns it on at once. If the agent asks for it, you are asked once;
  with no channel it stays off.
- One-tap jobs pass the gate directly, with no `bellek iste` step (S-161, counted as `otonom_gecis`). PIN-level jobs are
  still asked: a random 4-digit code you type in the chat or in your terminal, or the 4-digit code on Telegram.
- Every auto-approval is counted in that day's `log/counters-YYYY-MM-DD.jsonl` (`otonom_onay`).
- Unchanged: jobs no approval allows (e.g. `git push` of the vault), root commands (only the
  `bellek yetki` catalog runs as root), and `uzak-onay` setup needing your own terminal.
- The `--pin` option was removed in 0.108.0 and is now ignored with a notice. Autonomous mode never covers PIN-level jobs,
  such as changing `policy.json` or agent hooks.

## PIN-level jobs on Telegram: a random 4-digit code (S-146)

No PIN is needed. When a PIN-level job asks on Telegram, you press ✅ Onayla and bellek sends **a random 4-digit code to
that same chat**. Type the same four digits into the chat, or tap them on the keypad under the code and press ✅ Tamam.
The router deletes the digits you typed and never passes them to the assistant or the log.

- The code is made for that one request and that one chat, with a cryptographic random generator. It works once, for
  5 minutes at most; after that the request is cancelled.
- 3 wrong codes (typed and keypad count together) cancel the request. Pressing Onayla again does not renew the code or the
  tries. Five wrong keys or codes in 15 minutes lock the channel for 15 minutes. The comparison is constant-time.
- bellek sends the code itself, only to the allow-listed chat, and never to the agent that asked: not in its output, the
  request file, the socket answer, the audit or any memory record. When the request closes, the code message is edited
  and the code is gone from the chat.
- If Telegram cannot be reached, no approval comes out: with no approval code or terminal the agent gets an error and you
  approve at the computer. A button never approves a PIN-level job by itself.

In the chat and in the terminal a PIN-level job is approved by typing a random 4-digit code, with a warning. The fixed PIN and its root helper were removed in 0.105.0 (S-161); `bellek iste` no longer runs root commands. If an old helper is still
installed, `./bellek doctor` names the files to delete.

## Turning Telegram approval on

Off by default. In your own terminal only: `./bellek uzak-onay kur --sohbet <chat id>`, `./bellek uzak-onay durum`,
`./bellek uzak-onay kapat` (without `--sohbet`, `kur` lists the known chats to pick from); `./bellek uzak-onay bekleyenler`
lists waiting requests. It needs telegram-yonlendirici 0.8.0 or later for one-tap jobs; PIN-level jobs need 0.10.0 or later (older routers cannot
use the keypad and must not be paired with this engine).
The settings live in the root-owned `/etc/bellek-uzak-onay.json` (S-141).

Requests are single-use, expire (default 10 minutes), are bound to a SHA-256 digest of their content and accept answers
only from allow-listed chats. Three wrong codes burn a request. Five wrong keys in 15 minutes lock the channel for 15
minutes. The approval text is never cut: a long one is split into several messages, and one over 14,000 characters is not
asked remotely. Every event is audited and nothing is approved by itself.

## Answering a second device (satellite) from Telegram (S-197)

When the bot runs on your main device, an approval waiting on another device (say a home server) can be answered in the
same chat. The bot token is **not copied** to the satellite. Its terminal question stays as it is; the first answer wins
and the other closes.

1. On the main device (an agent may ask for it; you are asked at PIN level):
   `./bellek uzak-onay uydu-ekle --cihaz <name> --ssh <user@host> --kimlik <SSH key file> --bellek-yolu <vault on the satellite>/bellek`.
   It creates a signing key used only for this and prints the public half (`./bellek uzak-onay uydu-anahtar` shows it again).
2. On the satellite, **once and by hand**, in an interactive terminal (an SSH app on your phone will do):
   `./bellek uzak-onay uydu-kur --onaylayan '<public key>'`. The settings go to a root-owned file, so `sudo` asks for your
   password. Never type that password into Telegram. The fingerprint shown must match the main device's.
3. The relay must run on the main device: `./bellek uzak-onay uydu-role` (user service example in
   [uzak-onay.tr.md](uzak-onay.tr.md)).

The relay connects to the satellite over SSH itself (`uydu-dinle`); the satellite gets no access to the main device. The
message shows the device name, the full command and the folder. PIN-level jobs still need the code. The decision is signed
over the device id, the request id, the content digest (command, folder, level and expiry included) and the answer, and the
satellite checks it against the request in its own memory: a decision for another device, a changed command, an expired or a
repeated one is refused. The message says "approved" only after the satellite accepted it. A satellite can have at most 3
open questions. To remove: `./bellek uzak-onay uydu-cikar --cihaz <name>` on the main device, `./bellek uzak-onay kapat` on
the satellite.

**Without SSH (devices on different networks):** if the two devices are paired through the [vault mailbox](kutu.md), use
`--ssh kasa` in step 1 and leave out `--kimlik`. The request and the signed decision travel through the private vault on
GitHub; the signature and the check on the satellite are the same, only the route changes. Each message takes seconds to
arrive. A request that appears to contain a secret is not written to the repository and can only be answered on the
satellite's own screen.

## What this does not protect against

- **Satellite approval trusts the main device.** A process running arbitrary code as you there can read the signing key and
  forge an approval. The gate refuses direct use of the key but may miss an indirect one. The same process can already run
  commands on the satellite with the SSH key; it does not reach the satellite's root this way.

- A one-tap approval proves access to the approval channel, not knowledge of a secret. A process running as you that
  already executes arbitrary code can read the bot token and race the router for a button press, or write a
  fake user message into the CLI's history. One-tap jobs are limited to reversible ones for that reason.
- **The code proves access to the Telegram chat, not a secret you know.** The code arrives in the same chat you answer in.
  A process that runs as you, reads the bot token and races the router for `getUpdates` sees the button press and then
  the digits you type, and can submit them first. What it gets that way is only approval of the very request you were
  answering (the key, the code, the chat and the digest are bound to it); it cannot approve another request, cannot learn
  the code before you act (bot messages are never delivered through `getUpdates`), and cannot brute-force: the key is
  needed to even try and there are 3 tries. Anyone holding your unlocked Telegram can approve. Answer only requests you
  expect, and read the command in the message first.
- An approved script file is shown by name and hash, not by content.
- An agent that knows the bot token can burn tries or lock the channel for 15 minutes by sending wrong keys: a denial of
  service, never an approval.

Threat model and protocol in detail: [uzak-onay.tr.md](uzak-onay.tr.md).
