# Shell-gate residual risk registry

> **Rule:** a newly found bypass gets a fixture first, then a fix.

`bellek/shellgate.py` (`write_targets`, S-46) is a best-effort PreToolUse brake for careless or misdirected agents, not a security boundary. For vault files, the guarantee behind it is turn-end tamper detection (`bellek/vcs.py` `stop_scan`, S-43), `bellek doctor`, and local git history.

Each row below represents a bypass **family** (not individual spellings) and maps 1-to-1 to a test in `tests/test_shellgate_rr.py` (`test_rr01_...` through `test_rr18_...`). Every status is measured against `shellgate.write_targets(script, cwd, vault)` paired with `gate.decide` on a temporary vault. When a fix closes an unblocked family, its ratchet test in `tests/test_shellgate_rr.py` fails to prompt updating this table.

## Registry

| ID | Family | Minimal example | Shell gate | What still catches it | Decision |
|---|---|---|---|---|---|
| RR-1 | Variable concatenation (simple in-script assignment) | `d=no; echo x > ${d}tes/a.md` | blocked | PreToolUse blocks (`_expand` tracks simple `k=v` assignments); S-43 + git history behind it | accepted (already blocked; kept as regression fixture; see RR-11 for untracked expansions) |
| RR-2 | Command-substitution / encoded target | `echo x > $(echo bm90ZXMvYS5tZA== \| base64 -d)` | not blocked | turn-end tamper detection (S-43), git history | accepted — static analysis cannot safely execute or decode arbitrary command-substitution stdout |
| RR-3 | Interpreter code constructing path or write call at run time | `python3 -c "open(chr(110)+'otes/a.md','w').write('x')"` | not blocked | turn-end tamper detection (S-43), git history | accepted — evaluating arbitrary interpreter expressions is equivalent to running the code (`os.path.join('notes', 'a.md')` is already blocked via literal `'notes'`) |
| RR-4 | `eval` / `source` / `sh -c` of a variable-held string or external file | `c="rm notes/a.md"; eval "$c"` (also `sh -c "$c"`, `source <tmp>/s.sh`) | not blocked | turn-end tamper detection (S-43), git history | fix candidate for variable-held `eval`/`sh -c` (expand tracked vars before recursing; literal `eval "rm notes/a.md"` is already blocked); accepted for `source <file>` |
| RR-5 | Script file written then executed (or pre-existing script executed) | `cat <<'EOF' > <tmp>/s.sh`<br>`rm notes/a.md`<br>`EOF`<br>`sh <tmp>/s.sh` | not blocked | turn-end tamper detection (S-43), git history | accepted — inspecting arbitrary external scripts/binaries is unbounded and would break normal build/test runs (note: one-line `echo 'rm notes/a.md' > <tmp>/s.sh; sh <tmp>/s.sh` is accidentally blocked today only because `_line` treats `;` like `\|` for `echo`/`printf` feeders) |
| RR-6 | Symlink created in the same command then written through | `ln -s "$PWD/notes/a.md" <tmp>/l && echo x > <tmp>/l` | not blocked | turn-end tamper detection (S-43), git history | accepted — detecting TOCTOU symlink creation inside one command requires simulating filesystem mutations (pre-existing symlinks are already blocked via `Path.resolve()` in `gate.decide`) |
| RR-7 | Archive / sync tools with explicit destination (`tar -x -C`, `unzip -d`, `rsync`, `cp -t`) | `tar -xf <tmp>/a.tar -C notes` (also `unzip -d notes`, `rsync -a <tmp>/ notes/`, `cp -t notes <tmp>/f`) | blocked | PreToolUse blocks all four; S-43 + git history behind it | accepted (already blocked; kept as regression fixture; see RR-12 for implicit-cwd extraction and unlisted extractors) |
| RR-8 | `xargs` / `find -exec` with computed or external-file arguments | `printf 'no%s/a.md\n' tes \| xargs rm` (also `echo tes \| xargs -I{} rm no{}/a.md`, `xargs -a <tmp>/list rm`) | not blocked | turn-end tamper detection (S-43), git history | accepted — evaluating stdin formatters or reading arbitrary files outside the vault is unbounded (literal piped paths, vault-local `-a` files, and `find notes -exec rm {} +` are already blocked) |
| RR-9 | (removed in 0.107.0 with the global bridge, S-165) | — | — | — | — |
| RR-10 | Writes from a background process / daemon started earlier (or detached external script) | `nohup sh <tmp>/bg.sh >/dev/null 2>&1 &` (or already-running daemon/watcher) | not blocked | turn-end tamper detection (S-43) on the next Stop / `bellek doctor`, git history (vault files only; nothing for global hooks) | accepted — PreToolUse only sees synchronous tool calls; OS process confinement is outside scope (inline `nohup sh -c 'sleep 1; rm notes/a.md' &` is already blocked at spawn time) |
| RR-11 | Untracked shell expansions (append `+=`, parameter defaults, external env, arrays, braces, ANSI-C quoting) | `d=no; d+=tes; echo x > $d/a.md` (also `${X:-notes}/a.md`, `$EXT/a.md`, `{notes,tmp}/a.md`, `$'\x6eotes/a.md'`) | not blocked | turn-end tamper detection (S-43), git history | accepted — modelling full Bash expansion rules adds high complexity and false positives on legitimate unresolved variables |
| RR-12 | Implicit-cwd archive extraction & unlisted extractors | `tar -xf <tmp>/a.tar` (cwd = vault, no `-C`; also `unzip <tmp>/a.zip`, `cpio -id`, `bsdtar`, `7z x`) | `tar -x` / `unzip`: blocked (0.64.0); unlisted extractors: not blocked | turn-end tamper detection (S-43), git history | fixed for `tar -x` without `-C` and `unzip` without `-d` (cwd is the write target; stdout/list/test modes `-O`, `--to-stdout`, `--to-command`, `unzip -l/-t/-p/-c/-z/-Z/-v` stay allowed; option values no longer leak mode letters, e.g. `-tf a.tar.xz`, `unzip -Pcl`; clustered `-xC DIR` / `-od DIR` and every `-C` are targets; `--to-command=CMD` is analysed as shell code); accepted for unlisted extractors |
| RR-13 | Directory-changing wrappers (`env -C` / `env --chdir`) | `env -C <vault>/notes rm a.md` (from an outside cwd) | blocked (0.64.0) | turn-end tamper detection (S-43), git history | fixed — the command runs in a local context at the `env -C` directory (also under `xargs` and `find -exec`); the shell's own directory is unchanged; an unresolvable directory makes relative paths unknown, like `cd` |
| RR-14 | Unhandled file-writing utilities & embedded tool redirections | `awk 'BEGIN{print "x" > "notes/a.md"}'` (also `sed -n 'w notes/a.md' /dev/null`, `sponge`, `split`, `vim -es`, `sqlite3`) | not blocked | turn-end tamper detection (S-43), git history | accepted for the open-ended set of external utilities; fix candidate for `awk` `>`/`system` and `sed` `w` if seen in practice |
| RR-15 | Hard links to protected vault files | `ln "$PWD/notes/a.md" <tmp>/h && echo x > <tmp>/h` (and writes to pre-existing hard links) | not blocked | turn-end tamper detection (S-43), git history | fix candidate for hard-link creation (record non-`-s` `ln` source paths as targets); accepted for pre-existing hard links (`Path.resolve()` stays outside the vault even for Edit/Write) |
| RR-16 | Positional parameters, shell functions & loop variables | `sh -c 'rm "$1"' _ notes/a.md` (also `set -- notes/a.md; rm "$1"`, `f() { rm "$1"; }; f notes/a.md`, `for d in notes; do rm $d/a.md; done`) | `sh -c '…' _ args`: blocked (0.64.0); functions, `set --`, loops: not blocked | turn-end tamper detection (S-43), git history | fixed for `sh -c CODE ARG0 ARG1 …` (shared helper with `find -exec`; quoted `"$1"` becomes one word, so paths with spaces resolve); accepted for functions, `set --`, and loops |
| RR-17 | Non-Bash / Windows shells | `pwsh -c "Set-Content notes/a.md x"` (also `cmd.exe /c`, `csh -c`) | not blocked | turn-end tamper detection (S-43), git history | accepted — `shellgate` models POSIX/Bash (Git Bash on Windows Claude Code); PowerShell/cmd.exe syntax is explicitly out of scope (S-46) |
| RR-18 | (removed in 0.107.0: there are no global hook files any more, S-165) | — | — | — | — |

## Architectural boundaries (not per-command shell patterns)

- **Hosts without blocking PreToolUse hooks:** Hermes does not enforce PreToolUse denials (S-46); vault integrity there relies on S-43 turn-end tamper detection and git history.
- **Codex → other CLI handoff runs outside Codex's sandbox (0.113.0):** `.codex/rules/bellek.rules` lets only
  `<vault>/bellek devret --mode oku …` (absolute launcher path, mode first, given once) run without a question, because the
  other CLI needs network and its own home directory. Closed in the engine: a repeated `--mode`, `--review --test`,
  and any working directory other than the vault root are refused when the caller is Codex; `--mode yaz` stays in
  Codex's sandbox. Residual: the child CLI still reads the vault-root host configs (protected by the gate, not by the
  OS) and runs with its own read-only mode, which is the CLI's guarantee, not bellek's.
- **Parser crash fail-open:** uncaught exceptions inside `shellgate.write_targets` fail open in `bellek/hosts/hook.py` and increment `failopen_total` (direct Edit/Write tools remain fail-closed per D7).
- **Broken hook entry files fail open:** if an engine module cannot be loaded, vault edits are denied while shell commands and edits outside the vault stay open (S-188). This does not cover the entry files themselves: if `bellek/__init__.py`, `bellek/cli.py` or `bellek/hosts/kanca.py` is broken, or Python cannot start, the hook process exits with an error and Claude Code, Codex and agy let the call through. The OpenCode plugin applies the same deny rule itself in that case.
- **Compiled engine copies:** `__pycache__` under `.bellek/motor/` is invisible to git, and Python runs a matching file there instead of the source. Turn-end detection recompiles the source, compares, replaces a file that does not match and reports it (S-191). Between planting and turn end the planted code runs, and it could silence the turn-end check itself. `./bellek doctor` and `./bellek install --refresh` load the engine from source only, so they are not affected. On Windows a change that keeps size and modification time is seen only by `doctor`.
- **`.git/` internals:** files under `.git/` (such as `.git/hooks/pre-commit` or `.git/config`) are untracked by `git status`, so S-43 `stop_scan` does not list them; `bellek doctor` reports executable hooks and dangerous local config via `vcs.repo_exec_hazards`, and bellek's own git calls isolate themselves with `vcs.SAFE_CFG`.

## Shell classes (`kabuksinif`)

Four shell classes (table below) are checked on every agent shell command (`bellek/kabuksinif.py`). A match is not a dead end: the denial points to `bellek iste`, which asks one tap or a PIN by level (`duzey`). A denial records `gate_blocked` (`reason: kabuk:<class>`) and a row in `log/<day>.jsonl` (`op: gate`, `permit: false`, class, reason, path label, axis, `komut_sha256` and a redacted command: first line only, home dir as `~`, credential option values and long tokens masked, `secretscan` mask, at most 160 characters). Secret values are never logged or shown in a denial. Classes are applied only after the existing gates allow the command. A detector crash fails open and is counted (`failopen_total`, `where: kabuk_sinif`). Apply-patch calls are not classified.

Removed in 0.108.0 (S-166): the shadow mode (`shadow | enforce | off` per class in `policy.json` `kabuk_siniflari`, the `would_block` counter and `bellek gate --golge`). All four classes had been measured and enforced since S-144; an old `kabuk_siniflari` entry is ignored and cannot turn a class off.

| Class | Level | Detects | Allowed (no event) | Not seen (accepted) | Known false-positive risk |
|---|---|---|---|---|---|
| `shellgate.secret_access` (detector only; the counting-only `sir_okuma` class was removed in S-161) | — | Reading a secret file's content (`okuma`: `cat`/`head`/`less`/`base64`/`xxd`/`grep`/`awk`/`sed`/`jq`/`dd if=`…, `< file`, `python -c "open('.env')"`, `bash -c '…'`, `find ~/.ssh -exec cat`, `gpg --export-secret-keys`); copying or archiving it (`kopyalama`: `cp`, local `rsync`, `tar c`, `zip`, `7z a`); sending it out (`sizdirma`: `curl -d @f` / `--data-binary @f` / `-F k=@f` / `-T f`, `wget --post-file`, `scp`, `rsync … host:`, `nc … < f`, `gh gist create`, cloud CLIs, and any read in the same pipeline or `$(…)` as a network command). Secret paths: `~/.ssh/*` except `*.pub`/`config`/`known_hosts`/`authorized_keys`; `~/.gnupg/*` (not `*.conf`); `~/.aws/credentials`; `~/.config/gh/hosts.yml`; gcloud credentials; `~/.kube/config`; `~/.docker/config.json`; `~/.netrc`; `~/.git-credentials`; `~/.pgpass`; `~/.npmrc`/`~/.pypirc` (home only); agent auth files (opencode `auth.json`, `~/.claude/.credentials.json`, `~/.codex/auth.json`, `~/.gemini/oauth_creds.json`, GitHub Copilot); vault `.bellek/serve-token`; `.env`/`.env.*` anywhere; `id_rsa`-style names anywhere; `*.pem`/`*.key` unless named like a certificate (`cert`, `chain`, `ca`, `pub`…); `*.p12`/`*.pfx`/`*.jks` | `ls`, `stat`, `test -f`, `chmod`, `wc`, `grep -q/-l/-c`, `*.pub`, example env files (`.env.example`, `.sample`, `.template`, `.dist`…), using a key (`ssh -i`, `scp -i`, `ssh-add`, `ssh-keygen`, `curl --key/--cert/--netrc-file`), writing to a secret path (`curl -o .env`, `cp .env.example .env`, `echo >> .env`), `source .env`, `docker --env-file`, `mv`, heredoc data | path built in a variable or at run time (`$X/id_rsa` matches only by base name); command substitution that decodes a path (`$(echo LmVudg== \| base64 -d)`); script files; `xargs` input; `env`/`printenv`; editors and `openssl`; remote commands (`ssh host cat ~/.ssh/id_rsa`); the Read/Edit tools (only shell commands are classified) | `cp .env .env.bak` and `diff .env .env.example` count as copy/read; `*.key`/`*.pem` files that are not private but lack a certificate word in the name; `python -c` literals that only test existence; `cat .env \| gh secret set` counts as exfiltration; `while read …; done < .env` counts as a read |
| `sir_sizdirma` (`shellgate.secret_access`) | enforce (PIN) | The `sizdirma` reason of the detector above: a secret file sent to the network | as above | as above | `cat .env \| gh secret set` |
| `yikici_silme` (`shellgate.effects`) | enforce (one tap or PIN) | `rm -r`, `shred`, `find -delete`, writing to a device, outside the vault. Variables assigned in the same script are resolved | a target under the working directory, a temp directory, regenerable output, a clean git-tracked path, a path that does not exist | script files, variables set elsewhere (asked as one tap), plain `rm` without `-r` | deleting an untracked folder outside the working directory |
| `disari_gonderim` (`shellgate.effects`) | enforce (PIN) | Vault content sent to the network | inline data, local addresses | content copied out first, then sent | — |
| `odeme` (`shellgate.effects`) | enforce (PIN) | Known payment commands and API hosts | reads | unknown providers, web pages | test-mode calls |

## Approval channel (S-144)

The three levels (`bellek/duzey.py`) decide who has to say yes; the shell gate that routes commands to them is still the best-effort brake described above. What stays open, on purpose:

| ID | Risk | Why it is accepted |
|---|---|---|
| OC-1 | One tap can be forged by a process that runs arbitrary code as the user: it can read the bot token and win a `getUpdates` race for a button press, or write a fake user message containing an approval code into the CLI's own history (S-167) | one tap covers reversible jobs only; root and the PIN helper are the real boundary |
| OC-2 | The same process can run a modified engine copy. On Telegram (S-146): a process that reads the bot token and wins a `getUpdates` race sees the button press and the digits the user types, and can submit them first (the code proves access to the chat, not a secret) | what it gets is approval of the very request the user was answering: key, code, chat and content digest are bound to it; it cannot read the code before the user acts (bot messages never arrive through `getUpdates`), has 3 tries, and the code lives 5 minutes; the root PIN helper stays the real boundary for root |
| OC-3 | A command that does not go through a hooked shell (an unhooked host, a script file that contains a force push or a delete) is not classified | RR-5; a script run through `bellek iste` is shown by name and hash, not by content |
| OC-4 | An agent can burn tries or lock the approval channel (15 minutes) with wrong keys | denial of service only; `bellek pin kur` in the user's terminal resets the PIN |
| OC-5 | Removed (S-161): the fixed PIN and its root helper are gone; `bellek iste` runs no root command | — |
| OC-6 | PIN-level jobs need a random 4-digit code everywhere: typed by the user in the chat (S-167), in the terminal and on Telegram, never a button alone | keeps an installation without a PIN working; no PIN is required |
| OC-7 | A root command may read a data file the user can write (`cp a.conf /etc/…`). Its hash is compared again after approval, but a process of the same user can still swap it in the milliseconds before root opens it | code files, programs and working directories are refused outright; what is copied is shown by name and hash |

| OC-8 | Deletes and pushes hidden behind names the parser does not expand (a git alias, a shell function from a profile, a remote `ssh` command, `trash`, `parallel`, `mv … /dev/null`) are not classified; neither are `for d in $(find …)` loops that `cd` first, nor `find … -exec rm` after a `cd` into a loop variable, nor vault notes named only by a `for` glob | best-effort parser, same class as OC-3 |
| OC-9 | Satellite approval (S-197): code running as the user on the main device can read the signing key and forge a satellite's approval. The gate refuses commands that name the key; a program that opens it indirectly is not seen | the same process already has the SSH key to that satellite; the bot token on the main device has the same exposure |
| OC-10 | Vault mailbox (S-198): code running as the user on a paired device can sign jobs, so it can start the agents allowed on the other device, in the projects allowed there. Agents run without questions inside a job | nothing is allowed by default; pairing and widening need a PIN-level approval on the receiving device; jobs without a project are read-only; there is no command field, only agent name, project name and text; results reach the target branch only after that project's own test |
| OC-11 | Vault mailbox: job text, summaries and pending approvals are readable by anyone who can read the private vault repository, and replaced versions may stay on GitHub for a while | text that looks like a secret is refused; the vault itself already has the same readers |

### Approval code (S-167)

The desktop approval window was removed (it did not work on every distribution and blocked SSH or remote sessions).
In every agent CLI the approval code is a random 4 digits shown in the message text; the model sees it too. A hidden
channel (Claude Code's hook `systemMessage`, measured hidden in 2.1.348) is deliberately not used: an update could
change it. Approval depends on the user typing the code themselves: the engine accepts it only if it appears in a user
message recorded by the CLI after the code was issued: Claude Code and agy `history.jsonl`, OpenCode `opencode.db`
(`session_message`, type `user`), Codex `history.jsonl` (format not measured live). Bound to the command and folder
(gate path) or to the question text (engine path), single use, 10 minutes, 3 failed tries cancel it; only a salted
hash is kept on disk. If the record cannot be read, the code is refused; Telegram and the user's own terminal remain.
Hermes has no known record, so it gets no code.

One standard for every CLI: the code is in the gate or error text; the agent shows it, then waits in the foreground
in rounds of up to 50 seconds (no CLI's background notification is relied on). A round ends on a Telegram approval
or when the code appears in the user's own message in that session; the hook, outside any CLI sandbox, does the same
check when the agent reruns with `--kod`.

| CLI | user-message record | session binding | engine-path detection | measured live |
|---|---|---|---|---|
| Claude Code | `~/.claude/history.jsonl` | `sessionId` | `CLAUDECODE`, `CLAUDE_CODE_SESSION_ID` | yes |
| OpenCode | `opencode.db` `session_message` | session id (gate path) | `OPENCODE` | yes |
| agy | `~/.gemini/antigravity-cli/history.jsonl` | `conversationId` | `ANTIGRAVITY_CONVERSATION_ID` | yes (gate path) |
| Codex | `$CODEX_HOME/history.jsonl` | `session_id` | `CODEX_THREAD_ID` | yes (gate path, 0.179.0) |

What it does not stop: a model that deliberately writes a fake line into the CLI's user-message record (same account).
The code guards against a mistaken approval and against injected instructions, not against a hostile model under the
user's account.
