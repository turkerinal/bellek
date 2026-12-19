# Cache, keep-warm and compaction: recommended settings

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

Most tokens don't go to the model's answer. The whole conversation is resent with every request. Measurement (this setup, 30 days,
33,600 requests): **95.5% of input is history read from cache**, output is 0.6%. So the real saving is keeping history short and
the cache warm; asking for short answers saves very little. The settings are based on: OpenChamber 2.7.0 code
(`session-warming/runtime.js`), opencode 2.3.0 documentation (warming, compaction) and the user's `opencode.db` measurement.

| Setting (OpenChamber → Settings → Defaults) | Recommendation | Why |
|---|---|---|
| Keep idle sessions warm | **Selected sessions** | "All sessions" is opencode's global `warming` and, if the model has no `cache.ttl`, sends a full-context ping every 4 minutes to **every** idle session. Selected sessions mode knows the Claude subscription's 1-hour cache itself and sends the ping at minute 54 |
| Keep-warm duration | **1 hour** | A single ping (minute 54) keeps the cache open for ~1 h 54 min. 2–3 hours sends one more ping per extra hour. For a break that long, closing the session and opening a new one with the bellek card is cheaper: ~20K of new context, not a rewrite of 100K+ of history |
| Which session to keep warm | Only **Claude Agent** and work you will return to | The ping refreshes a session's cached prefix. The cost per ping is reading the prefix (~0.05–0.1×); on a cold return the prefix is rewritten (1-hour write 2×). If the work is done, don't keep it warm, close the session |
| Auto compact | on | When off, a session that hits the limit stops with an error |
| Headroom before the limit (`compaction.buffer`) | **60%** | opencode has no per-model headroom, so one value balances large and small windows. With 60%, 1M compacts at ~400K and 256K at ~105K. At 75%, 256K models compacted at ~65K; context after compaction is ~31K, so subagents compacted every 5–14 requests (measured 2026-12-19). 50% leaves 1M at 524K |
| Preserved recent context (`keep.tokens`) | **30,000** | Preserved + system + summary must stay below the threshold, otherwise it hits the threshold again at once (compaction loop). bellek lowers it for small windows |
| Compact in background (`compaction.background`) | **on** (V2 default) | The summary is written before the threshold and everything after it is kept verbatim (measured: Claude Agent ~61K after compaction), so less is lost and the session doesn't wait. An unused summary still spends tokens. The old `experimental.background_compaction` has no effect in V2; bellek removes it |
| Automatic model routing | off | When the model changes mid-session, the new model reads the entire history at full price (each model's cache is separate) |

Measured facts:

- **Compaction settings apply to Claude Agent sessions too** (measured 2026-12-05, opencode 2.4.3: in 14 days 47
  `claude-agent` auto compactions, all at ~249K, i.e. a 1M window with 75% headroom). An earlier measurement (opencode
  2.3.0) found none; that changed. bellek therefore counts the Claude Agent window when OpenChamber and the `claude` CLI
  are present. opencode has one global `compaction.buffer`; there is no per-model value.
- **A hosted provider's cache expires in ~10–15 minutes** (it doesn't publish a fixed TTL). Hit rate by time between two requests:
  <5 min 95%+, 5–10 min 93%, 10–15 min 79%, 15–30 min ~57%, 30–45 min 32%, over 60 min 0%. Input read from cache
  counts toward the daily quota "with reduced weight" (`/v1/quota` documentation; the ratio is not published). Since the weight is unknown,
  don't keep such sessions warm. If you do, leave the ping at the default 4-minute interval: in a controlled test,
  at a 5-minute interval hits dropped to 2 of 6; at longer intervals every ping burns the full context.
- The longest 10% of sessions over 30 days burned 63% of tokens. 61% of Claude Agent tokens were in 150–300K contexts.

Habits (the part settings can't solve):

1. **New session when the work is done.** The old work's history adds nothing to the new work; it is only reread every turn. bellek's
   session card and `Last-Session` handoff exist to make this transition cheap.
2. **Choose the model and thinking level at the start of the session.** Changing models mid-session resets the cache.
   If you're switching to a cheaper model, open a new session.
3. **Time your breaks to the end of a session.** On the Claude subscription the cache lasts 1 hour. Before a long break, finish the work or
   run `/compact`. Compacting after the break is the most expensive: the whole history is first read cold.
4. **Don't put large output into context.** Read logs or test output filtered with `grep` and `tail`, not in full.
   opencode `tool_output` (default 2000 lines / 50 KB) writes output exceeding it to disk; only a preview enters the context.
5. **Give exploration to a subagent**, but don't build an army of agents for every task. Subagents are not cheap in total; they keep the main session light.
6. **Shrink the fixed load.** Unused tool and skill definitions are written into every turn (`bellek openchamber --uygula`).

**bellek sets this table up by itself** (0.63.0): as soon as OpenChamber or OpenCode is noticed on the machine (their
settings files exist), the recommended values are written, nothing to enter by hand. It happens in `bellek setup`, after
`bellek update`, and at session start (in the background, at most every 6 hours, so an OpenChamber installed later is
picked up too). Details:

- `keep.tokens` is computed from your models' windows: at most 30,000, lower when a small window would otherwise loop.
  `compaction.buffer` is set to 60% only when a large (≥500K) window is present; otherwise opencode's default stays.
- Compaction keys go to `~/.config/opencode/opencode.json` (backup `opencode.json.bellek-yedek-*`, other keys untouched;
  a commented/unreadable file is left alone). Keep-warm and the tool switches go through OpenChamber's local endpoint
  when it runs, otherwise into its files with a backup. When OpenChamber runs behind a UI password, its endpoint answers
  401: bellek does not log in, the settings wait and are written the next time OpenChamber is closed (any session start,
  the night job or an update). `bellek doctor` shows what is waiting.
- **Your own changes win.** bellek remembers what it wrote (`~/.config/bellek/openchamber.json`); if you later change a
  value, it is left alone and only reported. `./bellek openchamber --uygula` pulls everything back to the
  recommendation. Turn the automation off with `BELLEK_OPENCHAMBER=0` (or `--no-openchamber` at setup).
- Automatic model routing is off by default in OpenChamber, so bellek does not touch it; `bellek doctor` warns if it is on.

## bellek's own context and the prefix cache

Measured 2026-12-07 (OpenCode 2.4.3, DeepSeek, 4-turn sessions): within a session the card never broke the cache, but
**a new session's first turn was almost entirely uncached** (12.7–13.3K tokens), because the card differed between
sessions only in its `Session id:` line near the end. Since then:

- **The card is byte-identical between sessions** while the vault does not change. The session id is no longer in the
  card: it comes in a small separate block right after the card (OpenCode: its own instruction entry `bellek-oturum`,
  written after `bellek-kart`; Claude Code, agy and the other hosts: the last line of the session-start context). The card
  text says `--session <SESSION_ID>`; the block gives the value. Things that still change the card are vault changes
  (a new record, an attention line, a one-time system note, the sync-error hours).
- **The turn context sends only records not yet shown in this session.** A record shown in the card or an earlier turn
  is not resent; a record whose text changed since (same id, or a superseding record) counts as new. From the second
  list on, the header says that records shown earlier still apply. When nothing is new, nothing is sent.
- The OpenCode plugin's session tracker is bounded (`BELLEK_MAX_SESSIONS`, default 256): the longest-idle session is
  dropped and gets its card again if it comes back.

Expected effect (not yet re-measured): a new session's first turn reads the card prefix (~2.5K+ tokens; more if the
provider caches what follows) from cache instead of writing it again; the session-specific part is ~40 tokens.
