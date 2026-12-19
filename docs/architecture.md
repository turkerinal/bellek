# Architecture

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

```
vault/
├── notes/YYYY/MM/<tarih>-<slug>.md   authored, IMMUTABLE (JSON frontmatter = valid YAML)
├── projects/<id>.md                  project identity + path aliases
├── proposals/ (.expired/)            night-pass proposals; expired ones are moved, not deleted
├── skills/<ad>/SKILL.md              DERIVED from procedure+skill records (.rejected/ authored)
├── log/YYYY-MM-DD.jsonl              append-only audit (policy_sha256 on every line)
├── log/counters.jsonl                counters (fail-open visibility)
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
