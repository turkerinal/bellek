# Commands, record kinds and health

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

`bellek --help` lists daily commands; `bellek --help-all` lists every command; `bellek <command> --help` shows options.
Inside the vault folder run them as `./bellek …`; plain `bellek` works when it is on your `PATH`.

```bash
bellek write --kind preference --text "<preference>" --session <session> --user-quote "<user's exact words>"
bellek recall "server port" --as-of 2026-03-01T00:00:00Z    # what was valid at that date
bellek task done <id>
bellek show <id> [@short ...]                                # up to 10 IDs in order, duplicates once
bellek show @short --detay                                   # full metadata, source digest, quote, history
bellek proposals show <id> --detay                           # include evidence digests
bellek dispute <id> --reason "wrong measurement"             # writes a decision record; original file untouched
bellek card --breakdown [--short-ids off]                    # character share of prefix/ID/text
bellek recap --days 7                                        # recent events
bellek prefs ekonomik                                        # normal | ekonomik | manuel
bellek prefs --short-ids off                                 # toggle [@xxxx] short IDs (on by default)
bellek prefs --dikkat off                                    # toggle pending-attention line on card (on by default)
bellek prefs --reply-language Turkish                        # set reply language on card's first line (`off` clears)
bellek update --check && bellek update                       # refresh embedded engine (rolls back on failure)
bellek update durum                                          # version notice: durum | kontrol | ac | kapat | uygula
bellek sync                                                  # sync now: fetch, merge, index, push
bellek sync durum                                            # sync settings: durum | otomatik | hedef
bellek rollback
bellek doctor && bellek status
bellek zamanla liste                                         # scheduled agent tasks (docs/automation.md)
bellek model                                                 # which model does light/medium/strong work (docs/models.md)
bellek web "QUESTION" --site example.com                     # read-only web task on the sites you name
bellek web izle [name|run-id] [--acma] [--json]              # read-only local live view of running web tasks
bellek istatistik --gun 7 --donem gun                        # local anonymous model/effort/token/quota summary
bellek ders denetle [--baseline-yaz]                         # audit active lessons for test/rule evidence
bellek karar denetle                                         # audit active decisions for missing refs (read-only)
bellek backup && bellek canary <archive>                     # backup + unpack/verify/rebuild check
```

- **Record kinds:** `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`, `lesson` (`--pattern`,
  `--why-wrong`), `task` (`open|done`, `--due`). `--private` records stay off the card and never go to nightly LLM runs;
  national ID, IBAN, and card numbers are rejected by the scanner.
- **Health panel (`bellek status`):** separates events from the last 7 days from older ones (`--detay` shows history);
  open local errors count regardless of age. Open failures or critical sync issues turn the panel red, sync warnings or
  stale ratio above threshold turn it yellow, otherwise green. For notifications, read only `pano` from
  `bellek status --json` (missing readings are `null` in `bayat_oran` and `oneriler`; top-level `senkron` may contain
  destinations and error text).
- **`sync` and `update`:** on their own they sync the vault and refresh the engine; with an action they show or change
  the settings. The older spellings `bellek senkron durum|otomatik|hedef` and
  `bellek guncelleme durum|kontrol|ac|kapat|uygula` still work and ask for the same approvals.
- **Updates and errors:** a newer `vX.Y.Z` tag in the official repository is installed in the background without asking, and rolled back if its smoke test
  fails (turn off with `bellek update kapat`; by hand: `./bellek update uygula`). Internal errors
  are logged locally; `bellek hata bildir <id>` prints a personal-data-free issue draft. Details:
  [docs/updates-and-errors.md](updates-and-errors.md).
