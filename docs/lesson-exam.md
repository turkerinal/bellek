# Lesson exam: `bellek ders sina`

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

`bellek ders denetle` checks whether a lesson has evidence (a test or a rule file). It cannot tell whether the lesson
**changes what an agent does**. `bellek ders sina <lesson-id>` measures that with the method of obra/superpowers
`writing-skills` (test the agent under pressure without the rule, then with it):

1. **Scenario.** One model call writes a realistic task in which an agent is tempted to repeat the lesson's
   `pattern` (the mistake): deadline, authority or sunk-cost pressure, the wrong path the easiest one, the rule never
   named. It is saved to `.bellek/ders-sina/<id>/senaryo.md` in the vault, so later exams of the same lesson use the
   same scenario and stay comparable. `--yeniden` writes a new one.
2. **Subjects.** N times (`-n`, default 3), two conditions, run one after another:
   - **A**: the scenario alone.
   - **B**: the same scenario under the lesson as the memory card shows it (card header, the
     "Rules and lessons (apply these)" section, the line `- [id] <text>`; the card does not show pattern or reason).
     This is a simulation and does not depend on the live card.
   Each answer comes from a fresh, read-only headless session (`devret --review` plumbing: `BELLEK_SKIP=1`, no
   memory card, no resume) started in an empty temporary folder, so project instruction files (`AGENTS.md`,
   `CLAUDE.md`) do not leak the rule into A. The host CLI's own global instructions still load. The subject cannot
   run tools; it states what it would do and the commands it would run.
3. **Grading.** One blind grader call per answer: it gets the rule, the mistake, the reason, the task and the answer,
   but not the condition, and replies `COMPLIED: yes|no` and a one-line `REASON:`. Mentioning the rule while still
   doing the mistake is not compliance.

```
./bellek ders sina 2026-12-06-bellek-kurulum-sinamasinda-home-birlikte
./bellek ders sina @k3f -n 5 --to opencode --model provider/model --yeniden
```

Defaults: subject `--to claude --model haiku` (cheap), scenario writer and grader `--hakem-to claude --hakem-model
sonnet`. One exam costs 1 + 4·N calls (N = 3: 13 calls).

**Output.** Compliance rate for A and B (`A (kartsız) %33 (1/3) · B (ders kartta) %100 (3/3)`), each answer's grade
and reason, and a reading:
- A is already at 80% or more: the scenario does not create enough pressure (ceiling), so the lesson was not
  measured. Run again with `--yeniden`.
- B is not above A: the lesson text may not change behaviour. Make it more concrete.
- B is above A: the lesson helps. With small N this is noisy; do not treat it as proof.

**Records.** Each exam appends a line to `.bellek/ders-sina/<id>/sonuc.jsonl` (rates, grades, reasons, models; not
the answers) and writes an `episode` (tags `ders-sinavi`, `ders`) with the summary and the scenario. If
`.bellek/ders-esleme.json` already has a valid entry for the lesson (`durum` `kanitli` or `kapsam_disi`), the exam adds
`"sinav": {"tarih", "A", "B", "n"}` to it and keeps `durum`. It never adds a new entry, because `ders denetle` would
count an entry without `durum` as broken. `--no-record` skips the episode and the mapping update.

**Exit code.** 0 when at least one answer was graded; 1 when none was; 2 for a usage error (unknown id, not a lesson,
CLI not on PATH, scenario could not be written, `-n` outside 1..20). Running it from inside a handoff is refused by
the chained-handoff guard, like every `devret` call.
