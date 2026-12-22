# Updates and error reporting

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

## Automatic updates

bellek updates itself. When a new version tag (`vX.Y.Z`) signed by the project owner is
published, a background process installs it **without asking**.
For one day afterwards the agent mentions it once per chat, in one line, with the command that turns it off.

- **What it runs:** the same steps as `./bellek update uygula`: `git fetch --tags`, then move the clone to the highest `vX.Y.Z`
  tag (never the branch tip: `git merge --ff-only <tag>`), `./bellek update` in the vault (rolls back if the smoke test
  fails), then `./bellek doctor` with the new engine.
- **Signatures:** the release signature is checked with the public key inside the engine already installed on your computer, not
  with one from the download. Your git, gpg and ssh settings are not used; `ssh-keygen` must be available. An engine
  without a key installs nothing by itself.
- **By hand it is looser:** `./bellek update uygula` also accepts an unsigned tag, after you agree, and reports it as such. Set
  `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` to refuse unsigned tags there too. A tag signed with git must pass `git verify-tag`.
- **When it does not install:** the clone has uncommitted changes, is on a branch other than `main`/`master`, cannot be
  fast-forwarded, or cannot be fetched. The clone is left as it is. A version that failed is not tried again until a newer one
  appears. An unsigned or unverified version is not installed by itself either.
- **If it could not install,** the agent says so as the first line of its reply in every new chat and offers to try by hand; once
  you agree it runs `./bellek update uygula` and shows you the output. If a step fails the rest do not run and nothing is reset.
- **By hand:** `cd <bellek clone> && git fetch --tags && git merge --ff-only <vX.Y.Z> && cd <vault> && ./bellek update` (look first with `--check`).
- **Network behavior:** at most once every 6 hours, in a detached process, `git ls-remote --tags` (only tag names in the public repository);
  the new version is fetched only when there is one.
  Hooks don't go to the network. No vault content, paths or user information are sent; no credentials are used.
- **To turn it off** (both the check and automatic updates): `bellek update kapat` (or the environment variable `BELLEK_GUNCELLEME=0`); to turn it on, `bellek update ac`;
  status, `bellek update durum`. The setting is per device/user (`~/.config/bellek/guncelleme.json`), not written to the vault.
- **Fork/your own repository:** `bellek update ac --depo https://sunucu/sahip/depo` (plain https address only).

### One-time lossless migration for pre-`0.126.2` clones

On 2026-12-20, `main` was cleaned of automated bot author/co-author metadata while keeping `v0.126.1` untouched.
New clones fast-forward cleanly to `v0.126.2` and later tags. Existing clones created on the older `main` history
refuse to fast-forward (by design, `bellek update uygula` never force-resets). If your clone has no local changes
(`git status --porcelain` is empty), switch once without losing history:

```bash
cd ~/bellek-projects/bellek
git branch yedek-eski-main
git fetch origin main --tags
git checkout -B main v0.126.2
cd ~/bellek-vault && ./bellek update && ./bellek doctor
```

If you have local commits or uncommitted edits, keep them on your branch and rebase/cherry-pick after inspecting.

### Release signing key (maintainer)

- **Create once,** in your own terminal, with a passphrase: `ssh-keygen -t ed25519 -C bellek-surum -f ~/.ssh/bellek-surum`.
  Add the single line in `~/.ssh/bellek-surum.pub` to `bellek/imza_anahtarlari` and commit it. Never share the file without `.pub`.
- **Sign each release** on the release commit: `python3 scripts/surum_imzala.py --anahtar ~/.ssh/bellek-surum`. It creates the
  tag and does not push it. Do not use `git tag -s`: engines before S-183 cannot verify it and could no longer update.
- **Replace the key:** publish a release signed with the old key whose `bellek/imza_anahtarlari` lists both keys. Sign later
  releases with the new key and remove the old one. Anyone who skipped that release updates once by hand.
- **If the key leaks or is lost,** publish a release without it and with a new key. Computers that still trust only the old
  key do not install it by themselves; each user updates once by hand. Until then a leaked key still works on them.

## Error reporting (`bellek hata`)

If an unexpected error happens in bellek's own code, the agent tells you and first tries to fix it itself; if it is a bug in
bellek, it shows you a GitHub issue draft that carries no personal information. When there are no errors, nothing is added to the context.

- The error is written to `.index/hatalar.json` (local, not included in git or backups). The same error is collected under a single ID (`H-xxxxxxxx`).
- The agent note comes only for a new error, once. If the cause is local (corrupt file, permissions, missing dependency), the agent fixes it and
  runs `bellek hata cozuldu <id>`.
- A `bellek doctor` warning about failed vault commits or fail-open events is closed with evidence once fixed:
  `bellek hata cozuldu git_fail --kanit "<measurement>"` (or `failopen:<place>`). A nightly failure closes by itself
  after a later clean full nightly run. History is kept; a new event opens the warning again.
- `bellek hata` lists, `bellek hata goster <id>` shows the text to be sent exactly as is, `bellek hata bildir <id>`
  prints the draft and a pre-filled issue link. **You open the issue:** you click the link and submit it;
  bellek does not open issues and uses no GitHub token. If the same error has already been reported, it gives that link (anonymous search,
  only the error ID is sent; `--cevrimdisi` turns it off).
- The draft contains no paths, user/machine names, e-mail, keys or long text that might contain note content; the trace is only
  bellek's own file/line/function names. Still, take a look before sending.
- If you distribute your own fork: `BELLEK_HATA_DEPO=sahip/depo`.

## Pre-release clean-HOME install check

Before tagging a release, you can run the full `INSTALL.md` procedure on an isolated temporary `HOME` (no network; clones the local checkout, runs `bin/bellek setup`, verifies `doctor`, host files, `~/.config/bellek/config.json`, a simulated Claude Code turn, and `setup` idempotency):

```bash
python3 scripts/kurulum_sinama.py                  # verbose PASS/FAIL per step (cleans up temp dir; pass --keep to inspect)
python3 -m unittest tests/test_kurulum_uctan_uca.py -v
```

## Pre-release privacy gate for the public snapshot

The public repository receives a snapshot of a release tag. Before publishing, scan that tag (S-115):

```bash
python3 scripts/yayin_gizlilik.py --ref vX.Y.Z      # exit 0 = clean; 1 = findings (do not publish); 2 = no denylist
```

Built-in rules flag real home-directory paths and e-mail addresses (placeholders, example domains and GitHub noreply
are allowed). Personal terms (names, accounts, providers, forms of address) go in a denylist that is **never committed**:
one case-insensitive regular expression per line in `~/.config/bellek/yayin-yasak.txt` (or `BELLEK_YAYIN_YASAK`).
