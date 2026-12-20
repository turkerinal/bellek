# Updates and error reporting

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

## Updates and new-version notice

When a new version is released, the agent tells you **as the first line of its reply** in every new chat, once per
chat, until you update (the notice leads the first turn's context and is marked IMPORTANT, so it is neither cut from
the card nor mentioned last); if you're up to date, nothing is added to the context. The notice is based on version tags (`vX.Y.Z`).

- **Recommends before your request, never installs without approval.** When a new version exists, the agent recommends
  updating and insists before doing what you asked. Once you agree it runs `./bellek guncelleme uygula`: `git fetch --tags`,
  moves the clone to the highest `vX.Y.Z` tag (never the branch tip: `git merge --ff-only <tag>`; a signed tag must pass `git verify-tag`, an unsigned one is
  reported as such; set `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` to refuse unsigned tags; a diff summary is printed), `./bellek update` in the vault (rolls back if the smoke test fails), then `./bellek doctor` with the new
  engine; then it returns to your request. If a step fails the rest do not run and nothing is reset; the agent shows you
  the output. To do it by hand: `cd <bellek clone> && git fetch --tags && git merge --ff-only <vX.Y.Z> && cd <vault> && ./bellek update` (look first with `--check`).
- **Network behavior:** at most once every 6 hours, in a detached process, `git ls-remote --tags` (only tag names in the public repository).
  Hooks don't go to the network. No vault content, paths or user information are sent; no credentials are used.
- **To turn it off:** `bellek guncelleme kapat` (or the environment variable `BELLEK_GUNCELLEME=0`); to turn it on, `bellek guncelleme ac`;
  status, `bellek guncelleme durum`. The setting is per device/user (`~/.config/bellek/guncelleme.json`), not written to the vault.
- **Fork/your own repository:** `bellek guncelleme ac --depo https://sunucu/sahip/depo` (plain https address only).

### One-time lossless migration for pre-`0.126.2` clones

On 2026-12-20, `main` was cleaned of automated bot author/co-author metadata while keeping `v0.126.1` untouched.
New clones fast-forward cleanly to `v0.126.2` and later tags. Existing clones created on the older `main` history
refuse to fast-forward (by design, `bellek guncelleme uygula` never force-resets). If your clone has no local changes
(`git status --porcelain` is empty), switch once without losing history:

```bash
cd ~/bellek-projects/bellek
git branch yedek-eski-main
git fetch origin main --tags
git checkout -B main v0.126.2
cd ~/bellek-vault && ./bellek update && ./bellek doctor
```

If you have local commits or uncommitted edits, keep them on your branch and rebase/cherry-pick after inspecting.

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
