# Remote approval: answer on-screen approvals from Telegram (S-139, S-142)

When enabled, every question that bellek asks through the desktop dialog or the terminal (sudo maintenance actions
with `bellek yetki calistir`, GitHub backup and auto-sync, device roles) and a Telegram-button `commit --onayla` is
also sent to Telegram by bellek itself. Simple approvals (GitHub backup, auto-sync, `commit --onayla`) take one button
(✅ Onayla / ❌ Reddet). Root actions and device roles take the button and then a random 4-digit code that bellek sends
to the same chat; typing the same digits approves that one action. The first answer wins; the other channel is
closed. Without a desktop or terminal (a rented remote PC), Telegram alone asks. Needs telegram-yonlendirici 0.8.0 or
later.

Enable/disable in your own terminal only: `./bellek uzak-onay kur --sohbet <chat id>`, `./bellek uzak-onay durum`,
`./bellek uzak-onay kapat` (without `--sohbet`, `kur` lists the known chats to pick from by number);
`./bellek uzak-onay bekleyenler` lists the requests still waiting. There is no PIN: `kur` reads the bot token from the
router's own token file and asks for your sudo password. Off by default. The approval key lives only inside the
Telegram buttons (never on disk or on the socket), so a same-user agent cannot approve its own request. Requests are
single-use, expire (default 10 min), are bound to a SHA-256 digest of their content, and accept answers only from
allow-listed chats. 3 wrong codes burn a request, 5 failures in 15 minutes lock the channel for 15 minutes. A code
approves only its own request, and root is granted only for that fixed catalog action. The settings live in the
root-owned `/etc/bellek-uzak-onay.json` (S-141). Every event is audited; nothing is auto-approved. Note: the code is
sent and typed in the same chat, so it proves access to that Telegram chat, not knowledge of a secret. Threat model,
residual risks and protocol: [uzak-onay.tr.md](uzak-onay.tr.md).

GitHub writes (S-143): with remote approval on, the shell gate's block on an agent's GitHub write (`gh release create`,
writing `gh api`, force/delete `git push` to GitHub…) tells the agent to ask via
`./bellek github-yaz --neden "<why>" -- <command>`; bellek shows you the exact command and repository on Telegram and runs
it once, without a shell, only after you approve. Releases and plain pushes take the button; deletes, force pushes,
repository changes and writing `gh api` calls also take the code; account and secret commands are never offered. The vault itself is never pushed this way (it goes through `bellek senkron`). With
remote approval off nothing changes. Details: [uzak-onay.tr.md](uzak-onay.tr.md).
