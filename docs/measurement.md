# Measurement (honest)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

| Set | Written by | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (19 bands, frozen + SHA-256) | engine author | 57 | 1.000 | 1.000 |
| `tests/holdout` v1 (9 bands) | a separate agent that never saw the engine | 65 | 0.923 | 0.923 |

Holdout v1 is no longer blind. Its failed queries were examined during development, and the rises from 0.892
(v0.128.0) to 0.908 (v0.129.0) and 0.923 (v0.130.0) came from two synonym groups that match two of its previously
failing queries ("bütçe, budget" and "yazı tipi, font, typeface"). Read 0.923 as a development score that shows
regressions on known cases, not as an estimate for new queries. Blind sets written after a version is frozen are the
measure of generalisation.

A 1.0 on its own set is not proof by itself; every threshold has a **killer test** (breaking the threshold must turn the
corresponding band red) and a blind holdout was run. In pure lexical mode, the synonym (`paraphrase`) band is **0.44** —
a structural limit of lexical search. `--tag` synonyms at write time and default local CPU vector search (`bellek vektor`,
blind test hook recall@5 0.58 → 0.75) address this; CPU is always the default (optional manual GPU:
`./bellek vektor kur --gpu`). Details: [`tests/holdout/README.md`](../tests/holdout/README.md) and
[docs/vector-search.md](vector-search.md).

[Holdout6](../tests/holdout6/README.md) adds 500 synthetic queries over 1,000 records. With vectors off,
v0.130.0 reached **96.57% Recall@5** and **0.9657 MRR@5** on 350 queries with known answers. All 150
negative queries returned no records. Across 450 prompts, the added context used 45.53% fewer tokens
than in v0.129.0 with cl100k_base encoding. The examples were used during development. The report also
covers the v0.128.0 scale benchmark up to 100,000 records.

Live host canary (Claude Code, tools disabled, single turn): a word written to the vault that could not be in the
training data appeared in the model's answer — confirming injection reaches the system side.
