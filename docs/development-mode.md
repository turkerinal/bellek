# Development mode (S-96)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

It turns on by itself the **first time** the agent edits a **code file** in a git repository (outside the vault); there is no keyword
guessing, the trigger is the edit itself. Documentation and config files (`.md`, `.toml`…) don't turn it on.

- **Protocol, once:** a short development protocol enters that turn (for a bug fix, a red test on the old code first;
  before saying "it works", run the tests in that turn and show the output; a subagent's "I succeeded" report is not proof; commit after
  each step). If the repository is a registered project and the session was opened in another scope (e.g. an OpenChamber session in the vault,
  the edited project in another folder), **that project's lessons and preferences** come too; they weren't visible on the card.
- **Test reminder, once per episode:** if code changed after the last test command, it reminds at turn end.
  In Claude Code and Codex the turn continues (`decision: block`); OpenCode has no blocking surface, the note goes to the next
  turn. When a test command (`pytest`, `unittest`, `npm test`, `cargo test`, `go test`, `make check`… full list in
  `bellek/gelistirme.py`) runs, the episode closes; a new code edit opens a new episode. If there are no tests, the agent says so
  in one sentence.
- To turn it off: `"gelistirme": false` in `prefs.json`, or `BELLEK_GELISTIRME=0` in the environment.
- In Claude Code the test command is read from the session transcript (`transcript_path`): no hook process is added to
  every `Bash` call. In OpenCode the plugin sends only shell commands matching the test pattern to the hook; since the plugin is loaded at server
  startup, in OpenCode the mode takes effect after the server is restarted following an update. In agy and the others the test
  command doesn't reach the hook; there only the protocol works (in agy, at the start of the next turn).

The idea was adapted from the `verification-before-completion` and TDD skills of [obra/superpowers](https://github.com/obra/superpowers);
the mandatory skill loading and the per-session intro text were not taken.
