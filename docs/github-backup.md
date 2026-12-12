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

**If you're away from the computer, the approval isn't lost.** If the agent session has a desktop window (or you pass `--bekle`),
the approval window opens in a separate process **indefinitely**; the command returns immediately, and when you come back and
press "Onayla" (Approve), the installation proceeds by itself. Only one window opens at a time; the result is shown by
`bellek github durum` (or `bellek senkron durum`): pending / done / rejected / error.
If you run `./bellek github kur` from your own terminal, you approve instantly.

Automatic sync: at every session start and turn end (after the commit), a detached, silent
`bellek sync --otomatik` runs; at most once per `senkron_min_aralik_sn` (120 s), without overlapping.
Before every push, it re-verifies that the repository is private (1-hour cache, S-115; if it can't be verified, it pushes if the last
successful verification is less than 7 days old). If the repository turns out to be public, pushing stops, automatic sync
is turned off and `bellek doctor` reports an ERROR. Verification is platform-independent (including manual `bellek sync`): on GitHub via the
API; on other servers (GitLab, Gitea, your own server) and when the API is unreachable, it tries to read the repository without credentials;
if it can be read, the repository is public and nothing is pushed. Only a local path/`file://` remote is unchecked. To turn it off: `./bellek senkron otomatik --kapat` (no approval needed; safe).

```bash
bellek gizlilik                 # check BEFORE push: secrets, absolute home paths, e-mail
bellek gizlilik --path <dir>    # same pre-push check on any git repository (no vault required)
bellek sync                     # manual: fetch, merge, push (push only from the terminal)
bellek github durum             # approval status + last sync
```

`bellek gizlilik` scans the HEAD tree and the reachable git history; if it finds a secret, the exit code is
non-zero and it doesn't print the value, only `yol:satır (desen)`. A secret that has once entered the history
stays in the clone and the remote copy: it must be cleaned before pushing (`filter-repo` in the terminal).
The repository must be **private**; `.index`, session state, locks and `serve-token` stay out of git.
`bellek backup` produces an unencrypted tar.gz — **don't upload** this archive to the cloud or a repository.

## Device backup

GitHub carries the vault, but not what lives only on a device. `bellek cihaz-yedek` (S-132) keeps those parts in
the vault's `cihaz-yedek/` folder, encrypted. Nothing extra to install: the encryption (S-133) uses only Python's
standard library, so the same files open on Linux, Windows and macOS. It is public-key encryption (X25519, checked
against the RFC 7748 test vectors) with HKDF-SHA256, a SHAKE256 stream and HMAC-SHA256; the secret key is locked
with your passphrase through scrypt.

| File in the vault | What it is |
| --- | --- |
| `cihaz-yedek/alici.txt` | public key (not a secret); taking a backup needs only this |
| `cihaz-yedek/anahtar.json` | secret key, locked with your passphrase (scrypt) |
| `cihaz-yedek/<device>/paket.bcy` | that device's encrypted package |
| `cihaz-yedek/<device>/icerik.json` | plain summary: item names and counts, no values |
| `cihaz-yedek/<device>/projeler.json` | info-only list of the projects folder: name, path, remote, branch, last commit |
| `cihaz-yedek/bagli-projeler.txt` | optional: extra project names (one per line) whose unpushed work goes into the package |

In the package: `~/.config/bellek` (device identity, LLM key, nightly settings), Telegram router settings, token,
pairing and queue, `~/.config/bellek-servis`, the OpenCode MCP sign-in file, the MCP sections of `~/.claude.json`,
`opencode.json` and agy's `mcp_config.json`, skills you added by hand (the engine's own skills come with `setup`),
the Telegram/voice/error-notice service units, and, for projects tied to the vault, only what their remote lacks
(unpushed commits as a git bundle, uncommitted changes, small untracked files). Left out: vector and voice
environments, speech models, wayland-mcp's environment (rebuilt; their source is listed), files over 2 MB.

```
./bellek cihaz-yedek anahtar        # once, in your own terminal: choose the passphrase, write it on paper
./bellek cihaz-yedek dene           # asks the passphrase, opens the package, writes nothing
./bellek cihaz-yedek durum          # what is set up, last backup
./bellek cihaz-yedek al --kuru      # what would go into the package
```

`bellek sync` (manual and automatic) refreshes the package without a passphrase, at most every 30 minutes and only
when something changed (`BELLEK_CIHAZ_YEDEK=0` turns it off). On a new device, after cloning the vault and running
`setup`: `./bellek cihaz-yedek geri --kuru`, then `./bellek cihaz-yedek geri` (add `--anahtari-sakla` to keep the
secret key on that device). A different existing file is not overwritten without `--ustune`; services are restored
but not enabled. Without the passphrase the package cannot be opened, by anyone: keep a copy of it off the device.
A guest device (a `BELLEK_CIHAZ` label, or one the vault registry marks as a guest, such as a web session) takes
no backup and refuses `anahtar`, `dene` and `geri`, so the secret key never reaches it.
