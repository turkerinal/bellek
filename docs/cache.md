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
| Headroom before the limit (`compaction.buffer`) | **75%** | 50% in a 1M window leaves compaction at 524K. With 75%, 1M compacts at ~262K, 512K at ~131K, 256K at ~65K |
| Preserved recent context (`keep.tokens`) | **30,000** | With 75%, 256K models compact at 65K. 50K preserved + system + summary immediately hits the threshold again (compaction loop) |
| Compact in background (experimental) | off | An unused summary also spends tokens. The only gain is waiting time |
| Automatic model routing | off | When the model changes mid-session, the new model reads the entire history at full price (each model's cache is separate) |

Measured facts:

- **Compaction settings do not apply to Claude Agent sessions.** Claude Agent manages its context itself inside Claude
  Code; none of the 157 compactions in opencode.db are `claude-agent`. The settings only affect opencode's own
  providers. The tool on the Claude side: open a new session when the work is done.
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

`bellek openchamber` and `bellek doctor` check for deviations from this table: global keep-warm + `auto` interval, a duration over
1 hour, a compaction threshold above 300K in a large window, compaction-loop risk, auto compaction turned off. bellek
does not change these, it only recommends; you enter the values in the OpenChamber settings.
