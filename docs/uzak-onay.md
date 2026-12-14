# Remote approval: answer on-screen approvals from Telegram in two steps (S-139)

When enabled, every question that bellek asks through the desktop dialog or the terminal (sudo maintenance actions
with `bellek yetki calistir`, GitHub backup and auto-sync, device roles) and a Telegram-button `commit --onayla` is also sent to Telegram. It is
answered in two steps: a button (✅ Onayla / ❌ Reddet) showing the request summary, then a PIN that bellek itself
verifies. The first answer wins; the other channel is closed. Without a desktop or terminal (a rented remote PC),
Telegram alone asks. Needs telegram-yonlendirici 0.7.1 or later (0.7.0 reads the old settings path and announces
nothing); the chat id is `chat_id` in `~/.local/state/telegram-yonlendirici/durum.json`.

Enable/disable in your own terminal only: `./bellek uzak-onay kur --sohbet <chat id>`, `./bellek uzak-onay durum`,
`./bellek uzak-onay kapat` (without `--sohbet`, `kur` lists the known chats to pick from by number); `./bellek uzak-onay bekleyenler` lists the requests still waiting for an answer. Off by
default. Requests are single-use, expire (default 10 min), are bound to a SHA-256 digest of their full content, and
accept answers only from allow-listed chats. The settings live
in the root-owned `/etc/bellek-uzak-onay.json` (S-141): `kur` asks for your sudo password, the location cannot be
changed through the environment, and a missing or wrongly owned file means the feature is off. The PIN (12+ characters,
letters and digits) is stored only as a scrypt derivative; 3 wrong PINs burn a
request, 5 in 15 minutes lock the channel for 15 minutes. Rejecting needs no PIN. Every event is audited. Nothing is
ever auto-approved. Threat model, residual risks and protocol: [uzak-onay.tr.md](uzak-onay.tr.md).
