# Narrow sudo permission (`bellek yetki`)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

So that the agent can do some maintenance tasks (package cache, orphan packages, unused Flatpak runtimes) **without
asking for a password and without storing a password**. This device's password is not kept anywhere; the boundary is the operating system's sudoers:

```bash
bellek yetki durum                    # catalog, enabled actions, sudoers permission
bellek yetki kur [eylem …]            # enables + generates ~/.config/bellek/yetki-kur.sh (does not run it)
sudo sh ~/.config/bellek/yetki-kur.sh # YOU, once: if the visudo check passes, /etc/sudoers.d/bellek-yetki
bellek yetki calistir paket-onbellek --neden "…"  # agent: approval code the user types, or Telegram, then sudo -n; trace in log/
bellek yetki calistir resmi-paket-kur clamav --neden "…"  # installs packages only from the official + signed repository (S-50)
bellek yetki kaldir                   # generates the removal script
```

sudoers permits only the **exact** commands in the catalog (no wildcards); the agent cannot extend this. The hook always rejects feeding a
password to sudo (`-S`, `SUDO_ASKPASS`), and rejects sudo outside the allowlist while the permission is enabled. Every run requires a concrete
justification and the user approves by typing a code in the chat, in their own terminal or on Telegram (shown: action, command, effect, reversibility, justification);
this setting is in root-owned `/etc/bellek-yetki.json`, the agent cannot turn it off. Rationale: DECISIONS S-48, S-49.

Passwords of your other devices can be stored if you want; the agent uses them without seeing them: [device-passwords.md](device-passwords.md) (S-210).
