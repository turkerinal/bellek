# Architecture

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

```
vault/
├── notes/YYYY/MM/<tarih>-<slug>.md   authored, IMMUTABLE (JSON frontmatter = valid YAML)
├── projects/<id>.md                  project identity + path aliases
├── proposals/ (.expired/)            night-pass proposals; expired ones are moved, not deleted
├── skills/<ad>/SKILL.md              DERIVED from procedure+skill records (.rejected/ authored)
├── log/YYYY-MM-DD.jsonl              append-only audit (policy_sha256 on every line)
├── log/counters-YYYY-MM-DD.jsonl     counters (fail-open visibility); the older counters.jsonl stays and is still read
├── policy.json                       gate policy (protected paths, four axes)
├── .index/index.db                   DISPOSABLE: `bellek index rebuild` gives the same result
└── .locks/write.lock                 single writer
```

| Module | Responsibility | Does not |
|---|---|---|
| `vault.py` | the single write path: validate, echo/secret/source checks, supersede, atomic write, log | network, model, scoring |
| `index.py` | derived index, validity computation, source state | write to authored files |
| `recall.py` | candidates → length-independent gate → relative-idf score → boost → block → budget | write files |
| `inject.py` | session card (including derived pending-attention notice from `.index/dikkat.json` + `proposals/*.md`, turned off with `"dikkat": false` in `prefs.json`) + per-turn recall, budget and accounting | know host APIs |
| `kartozet.py` | derived card lines that merge related user rules (`.index/kart-ozet.json`), verified; a rule that still does not fit comes with the first message | change records |
| `gate.py` | four axes, fail-closed, `policy_sha256` | write files |
| `night.py` | deterministic proposals + gated application + TTL; reversible archiving on the agreement of two models in the LLM review | resolve a contradiction with one model or without an audit record |
| `skill.py` | skill validator, derived SKILL.md | write to protected paths |
| `doctor.py` | orphans, contradictions, index, source rot, counters | repair authored files |
| `backup.py` | manifested backup + canary restore | count a backup as "existing" |
| `senkron.py` | multiple devices: fetch → merge → index; automatic push + debounce | write notes, make decisions |
| `github.py` | GitHub identity, create/verify private repository, clone (network ONLY here) | ask for approval, write policy |
| `githubkur.py` | the `github kur` flow: repository → privacy → first push → automatic approval | obtain approval |
| `onay.py` | indefinite approval process (detached window), pending request state | make the installation decision |
| `hosts/` | hook adapters (the core doesn't import them) | business logic |

Ranking: the candidate set comes from the inverted term index; `idf(t)=ln((N+1)/(df+1))+1`,
`r_idf=idf/idf_max`; the gate is length-independent (`Σr_idf ≥ g`, `min_shared=2` for multiple terms, and for a single
term additionally `df/N ≤ 0.60`); ranking is `Σr_idf / ln(10+|V|)` × source multiplier; boost
comes **after** the threshold. All constants live as data in `bellek/constants.py` and each one is tied to a
fixture band or a `PROVISIONAL` marker.

Invariants, deviations and their rationale: [`DECISIONS.md`](DECISIONS.md).

## Failure modes and safeguards

Agent memory breaks in two ways: the model forgets what to write (memory stays empty) or writes everything (memory fills
with its own echo). `bellek` ties both to a **machine gate** instead of leaving them to the model:

| Problem | `bellek`'s answer | Test |
|---|---|---|
| Memory is silently lost | Single writer (`flock`), atomic single file, no in-place edits | 8 parallel writes: 0 lost, 0 partial files |
| The model writes its own injection back | Text injected in the last 24 hours is rejected on the automatic path | `injection_echo` band |
| It says "there is a source" but there isn't | Every record carries a source; a file quote is verified **verbatim** at write time | rejection of fixed literal / missing quote |
| The source is deleted, the claim remains | The record is not deleted; it becomes `missing`, and its confidence and rank drop | `stale` band |
| Outdated information comes back | `supersedes` chain; the old file is not touched, validity is computed | `superseded` band |
| Project information leaks | `scope` = project identity; out-of-scope records are never returned | `scope` band |
| The agent edits files by hand | The `PreToolUse` gate **rejects** authored paths in the vault | hook test |
| The agent says "it works" but never ran tests | Development mode: if code changed after the last test, it reminds once at turn end | `test_gelistirme` |
| The agent finishes work and doesn't record it | `Stop` blocks once; if still nothing is written, `SessionEnd` writes a deterministic episode | hook test |
| The model counts itself as "the user" | `authored_by=user` only if the quote is found in a real user message captured by the hook | `user_unverified` |
| Secrets get into memory | API key / token patterns are rejected; `<private>…</private>` is stripped, an unclosed `<private>` to the end of the text | `secret_detected` |
| Silent failure | Every fail-open is a counter; `bellek status` turns red | static `except` audit |
| "There is a backup" but it doesn't work | `bellek canary`: unpack into an empty directory, verify hashes, rebuild, spot check; produces its own red | `--self-test` |

## Folders and engine development

```text
~/bellek-vault/                vault — second brain (agent CLIs open here)
├── notes/ pinned/ current/ …  memory
└── .bellek/motor/             running engine (protected; called by hooks)
~/bellek-projects/             default project working folder (outside the vault)
└── bellek/                    engine source repository (git) — editable
```

Develop in `~/bellek-projects/bellek/`, run the suite, then `./bellek update` in the vault (reads `.bellek/motor/SOURCE`
and rolls back if the smoke test fails):

```bash
python3 -m unittest discover -s tests -t .         # full stdlib test suite
python3 scripts/fixture_run.py                     # frozen fixtures, per-band breakdown
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/holdout6.py
python3 scripts/perf_olcek.py --sizes 100 1000 --samples 8
python3 scripts/kurulum_sinama.py                  # clean-HOME install check (no network, PASS/FAIL per step)
```
