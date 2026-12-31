# Passwords of your other devices

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

So that you don't type the password every time an administrative task runs on one of your own devices. The password is kept **sealed** in KWallet or
the Secret Service; on a system without a desktop, in a file only root can read ([below](#a-system-without-a-desktop-debian-minimal)). Only a small root-owned broker opens the seal; the agent uses the password but cannot see it. Linux only, and off until you install it.

What is stored is the `sudo` password of the account on the other device. The `sudo` password of this device is not stored. SSH login uses the
broker's own key, not a password, so your login password is not stored either.

## Setup (once)

```bash
bellek yetki durum                     # actions already enabled
bellek yetki kur cihaz-araci           # if you have enabled actions, name them too: the list is rewritten
sudo sh ~/.config/bellek/yetki-kur.sh  # YOU, after reading it
```

## A system without a desktop (Debian minimal)

Without KWallet or the Secret Service no extra package is needed. The record stays sealed under `/etc/bellek-cihaz-araci/kayit/`; only root can read
the folder, so the agent cannot even see the seal. You are asked when you add a device. The difference: the record is not locked with your login
password. If the disk is not encrypted, whoever gets the disk can open the password.

**If bellek runs on this system** it needs `openssh-client` and `sudo`. As root (`su -`):

```bash
apt install openssh-client sudo
```

If your account has no sudo rights, run the setup script with `su - -c 'sh ~<account>/.config/bellek/yetki-kur.sh'`. It cannot be set up when
bellek itself runs as root: this boundary does not work against root.

**If this is the device whose password you store**, create a separate account for it. When a root password was given during the Debian installation,
`sudo` is not installed. As root:

```bash
apt install sudo openssh-server
adduser yonetim
adduser yonetim sudo
```

Then add it on your main device with `--hedef yonetim@address`. Do not put the agent's SSH key into this account.

**If the device is paired with bellek** (`bellek cihaz kur`), note two things:

- The agent can log in to the account bellek is installed in. Do not store that account's password; use the separate account above.
- If you install `cihaz-araci` or any other root permission on that device, the Telegram approval that came with pairing is switched off
  (RESIDUAL-RISK OC-14). `yetki kur` says so. To keep it, run `bellek uzak-onay uydu-anahtar` on the main device and run the command it prints once on that device.

## Add, delete, revoke

All in your own terminal. Do not type the password in the chat; adding does not work in an agent session anyway.

```bash
bellek cihaz parola                                             # numbered menu: pick a device, add, refresh or revoke
```

The password is tested first: connection, password and administrator rights. If the test passes you are asked "1) Kaydet (save) 2) Vazgeç (cancel)";
unless you choose 1 nothing is stored and the previous record stays valid. If the broker's SSH key is not on the device, it offers to add it and uses
the same password; if you then cancel, that key stays on the device and you are told how to remove it. A wrong password is tried at most twice per
account in 15 minutes; the root broker keeps the count. A connection lost after the password was sent counts too; the SSH login that adds the
broker's key does not. If the account needs no `sudo` password (NOPASSWD), you are told that what you typed was not verified.

The same with commands:

```bash
bellek cihaz parola-ekle laptop --hedef kullanici@laptop.local  # asks invisibly, tests, then asks whether to save
bellek cihaz parola-ekle laptop                                 # refresh after a password change: you retype the account, the old record is revoked
bellek cihaz parola-ekle nas --hedef kullanici@nas.local --port 2222 --islem gunluk-hata --islem apt-temizle
bellek cihaz parola-durum                                       # devices, key store, broker and the list of actions
bellek cihaz parola-sil laptop                                  # removes the record and its current backup
bellek cihaz parola-iptal laptop                                # also makes old copies permanently invalid
```

`--islem` narrows the allowed actions, and the root broker enforces it. A refresh keeps the narrowing; write `--islem hepsi` to widen it. If the port
is not 22, write `--port` when refreshing too. Before typing the password, read the account, SSH identity, allowed actions and backup state on screen.

Each device has one valid record, and the root broker keeps track of which one. A refresh and `parola-iptal` revoke that record; a copied old seal
does not run even if the local list was changed or deleted. `parola-sil` does not revoke copies.
If the broker has no valid record under that name, `parola-iptal` says so, lists the valid names and exits with an error. `parola-durum` also shows
records that are missing from the list but still valid in the broker. After a revocation the names that are still valid are printed: if the device's password is also
stored under another name, revoke that one too.

`bellek cihaz cikar` and `bellek cihaz kur … --geri-al` revoke the removed device's password by themselves, also when the device was renamed.
With `--json` the `parola` field lists what was revoked (`iptal`), records that may belong to it (`supheli`) and what failed (`eksik`).
If the list has no record, `parola-sil` cleans every key store; one that is installed but unreachable (no desktop session) is an error.
If a revocation cannot be written the
command says "TAMAMLANMADI" (not completed) and exits with 1; treat the password as still valid then and repeat the command. This covers only the
computer you run it on: if you stored the password on another computer too, run `parola-iptal` there. If you added the device before pairing it and
it was renamed later, the record is not tied to the device; `cihaz cikar` prints the names of such records, run `parola-iptal` with the old name.

After a rename you can refresh under the old or the new name; adding under the new name revokes the password under the old one. If another device
took the old name, adding stops and asks for `parola-iptal` first.
If you think the password leaked, revoking is not enough: change it on the device with `passwd`.

## Adding from Telegram

If you use [telegram-yonlendirici](https://github.com/turkerinal/bellek-extra), send `/cihaz sifre`. You pick the device with a button, the bot shows the
account and SSH identity, and you type the password as a plain message. The bot deletes the message once read, tests the password and shows a Save button.

- If the broker's SSH key is not on the device yet, it is added without a further question, using the password if needed. It stays there even if you do
  not save.
- **The password passes through Telegram.** A deleted message may remain on Telegram's servers, in a phone notification or in another client. If you
  do not want that, use the menu in the terminal.
- A new record may only run read-only actions (`dene`, `gunluk-hata`); use the terminal menu to widen it. A refresh keeps the scope.
- The account is shown from the local record; you do not type it. Check the address and SSH identity before typing. If the identity differs from the
  record, the password is not asked for.
- A password added this way is not backed up.

## Use

```bash
bellek yetki calistir gunluk-hata --cihaz laptop --neden "…"                         # read only, not asked
bellek yetki calistir servis-yeniden-baslat ornek.service --cihaz laptop --neden "…" # one tap
bellek yetki calistir apt-kur jq tree --cihaz laptop --neden "…"                     # official archive only, one tap
bellek yetki calistir apt-yetim --cihaz laptop --neden "…"                           # orphaned packages: always asks
bellek yetki calistir apt-guncelle --cihaz laptop --neden "…"                        # broad: always asks
```

| Action | Approval |
|---|---|
| `dene`, `gunluk-hata`, `apt-kur-plan`, `apt-yetim-plan` | not asked: they change nothing |
| `servis-yeniden-baslat`, `apt-temizle`, `pacman-temizle`, `apt-kur` | one tap (not asked in autonomous mode) |
| `apt-yetim`, `apt-guncelle`, `pacman-guncelle`, `dnf-guncelle`, `yeniden-baslat`, `kapat` | always, also in autonomous mode |

The list is fixed; there is no free-form command. `servis-yeniden-baslat` accepts only a running or failed service, by its real name, and refuses
services that shut down or suspend the device, open a root shell or run a bulk upgrade (such as `systemd-poweroff`, `debug-shell`,
`apt-daily-upgrade`), as well as failed one-off jobs (`oneshot`). If the device rejects the password it is not tried again until you refresh it (so the account does not lock).

`apt-kur` and `apt-yetim` work on Debian 12 and 13 only. A plan is computed first and the approval lists every package; if the plan changed after the
approval, nothing is done.

- `apt-kur` does not consult the device's own repository list: only `deb.debian.org` with Debian's archive key. At most 10 names per call and 250 packages in total;
  a plan that removes or upgrades anything is refused. Debian may start the service of an installed package by itself.
- `apt-yetim` keeps configuration files. If an AppImage, a program outside the package manager, a service or a cron job is found to use one of the packages, nothing is removed; the same if a
  file cannot be read. It cannot see commands you type yourself or the compressed inside of an AppImage: read the list when approving.
  Protected packages such as `fuse`, `sudo` and `openssh-server` are not removed but marked as manually installed.

## Optional encrypted backup

```bash
bellek cihaz parola-yedek ac     # shows the recovery key ONCE: write it on paper or in a password manager
bellek cihaz parola-yedek        # what is backed up
bellek cihaz parola-geri         # on a new computer: asks for the key and restores the records
bellek cihaz parola-yedek kapat  # removes the backup files from the vault
```

The backup is made at the moment you type the password and goes only to your private vault (`parola-yedek/`). It is not written if the vault's remote is
public or cannot be verified as private. `parola-geri` overwrites an existing record only when you give its name, and does not restore an old backup
while the same device has a valid password under another name. If `parola-geri` offers to add the broker's SSH key to the device, you type the account yourself; the port and
SSH identity are shown from the sealed part of the backup. The key that opens it is never written to a file, the vault or a repository; if you lose it, the backup cannot be opened.

## Threat model

| Threat | Status |
|---|---|
| The agent reads the key store directly | **Blocked:** it gets the seal; the key that opens it belongs to root |
| The agent looks at process lists, the environment, logs or memory | **Blocked:** the password is only on `ssh`'s standard input |
| The agent has the password sent to its own server | **Blocked:** the target and its SSH identity are inside the seal; if the identity changed, the password is not sent |
| The agent asks for another command or another device | **Blocked:** the catalog is in a root-owned file; the seal is bound to the device name |
| The command's output prints the password | **Blocked:** known encodings are searched for; if found, the output is not shown |
| The vault repository leaks | **Protected:** the backup does not open without the recovery key |
| The computer's disk is stolen | As protected as your key store lock and disk encryption; without a desktop, only disk encryption protects it |
| The agent runs an action without asking | **Slowed:** the hook refuses, the broker does not enforce it (2 below) |

### Remaining risks

1. **If the target account is compromised, the password can be captured.** Whoever can log in to that account can add a line to its shell start-up file and
   read the input. If the agent has an SSH key for that account, this includes the agent. Strongest setup: a separate `sudo` account on the device for this only, without the agent's key.
2. **bellek asks for approval; the broker does not enforce it.** An agent that deliberately gets past the hook can run something from the catalog
   (such as a restart) unasked. It still cannot see the password. Leave out actions you don't want with `--islem`: the root broker refuses those.
3. **An environment that was tampered with before you type** (a changed engine or terminal, a key logger) captures the password. Look at the address on screen before typing.
4. Old encrypted backups in git history always open with the recovery key. If the key leaks, change the device passwords.
5. The "output contains the password" message gives someone who tries guesses one bit per run. Use a long password.
6. **Any process of the same user can change the record list.** So a refresh does not take the target from it, you type it; "same as the local record" is
   not proof by itself. Revocation does not rely on the list either. Such a process can also delete, damage or revoke a record, and make the broker retry a rejected password (the account may lock).
7. Restarting a service can drop the sessions that depend on it (for example a network or desktop service). A service of your own that upgrades or
   shuts down under another name, and is running at that moment, is not recognised.
8. The broker runs `ssh` as root; the encryption is built from known primitives but has not been independently audited.
9. **Whoever can write to the vault can plant a forged backup.** It cannot open the real password, but `parola-geri` may show you that person's server.
   Type the account from memory and compare the SSH identity with the one on the device.

10. **A password entered from Telegram also passes through Telegram and the bot process.** Whoever has access to your Telegram account, the bot token or
    the bot's memory can see it. A process of the same user can also change the local list so that the bot shows another address.

Full list: [RESIDUAL-RISK.md](RESIDUAL-RISK.md) DP-1…DP-15. Rationale: DECISIONS S-210, S-212, S-213, S-214, S-215.

**A safer option:** if bellek is also installed on the other device, set up `bellek yetki` there and hand the task over with `bellek is`; then no password is stored at all.

### A short trial on your own computer

Before using a real password, try it with a temporary account and a made-up password on the device: add it, run `dene` and `gunluk-hata`, revoke it, then
delete the account. To see that the key store holds a seal: `secret-tool lookup uygulama bellek-cihaz-parola cihaz laptop`. Without a
desktop: `sudo ls /etc/bellek-cihaz-araci/kayit`.
