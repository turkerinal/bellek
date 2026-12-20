"""Holdout6: sabit, çevrimdışı sözcüksel arama ve gerçek istem bağlamı ölçümü."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from itertools import groupby
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bellek import __version__, index, inject, recall, vault  # noqa: E402

DATA = ROOT / "tests" / "holdout6"
FIRST = "2026-11-01T09:00:00Z"
NOW = "2026-12-20T12:00:00Z"
BANDS = {"keyword", "diacritic", "mixed", "paraphrase", "multi", "historical", "current",
         "absent", "private", "isolation"}
NEGATIVES = {"absent", "private", "isolation"}


def load(folder: Path = DATA) -> tuple[list[dict], list[dict]]:
    manifest = {name: digest for digest, name in
                (line.split() for line in (folder / "MANIFEST.sha256").read_text(encoding="utf-8").splitlines())}

    def read(name):
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != manifest[name]:
            raise ValueError(f"Holdout6 veri özeti değişti: {name}")
        return json.loads(data)

    notes, cases = read("corpus.json"), read("cases.json")
    validate(notes, cases)
    return notes, cases


def validate(notes: list[dict], cases: list[dict]) -> None:
    lookup = {n["key"]: n for n in notes}
    if len(notes) != 1000 or len(lookup) != len(notes):
        raise ValueError("1.000 benzersiz kayıt gerekiyor")
    if Counter(c["band"] for c in cases) != {b: 50 for b in BANDS}:
        raise ValueError("Her bantta 50 vaka gerekiyor")
    for field in ("query", "id"):
        if len({c[field].strip().casefold() for c in cases}) != len(cases):
            raise ValueError(f"Yinelenen alan: {field}")
    for case in cases:
        band = case["band"]
        gold, bad = set(case["expected"]), set(case["forbidden"])
        count = 0 if band in NEGATIVES else 2 if band == "multi" else 1
        if (len(gold) != count or len(gold) != len(case["expected"]) or gold & bad
                or not (gold | bad) <= lookup.keys()
                or len(bad) != int(band in {"current", "historical", "private", "isolation"})
                or ("as_of" in case) != (band == "historical")):
            raise ValueError(f"Geçersiz cevap anahtarı: {case['id']}")
        for key in gold:
            note = lookup[key]
            if (note["scope"] not in ("global", case["scope"]) or note.get("visibility") == "private"
                    or note.get("created", FIRST) > case.get("as_of", NOW)):
                raise ValueError(f"Görünmemesi gereken hedef: {key}")
        if band in {"current", "historical"}:
            answer, excluded = lookup[next(iter(gold))], lookup[next(iter(bad))]
            old, new = (answer, excluded) if band == "historical" else (excluded, answer)
            if (not old.get("entity") or not old.get("attribute")
                    or any(old[k] != new[k] for k in ("scope", "entity", "attribute"))
                    or not old.get("created", FIRST) <= case.get("as_of", FIRST) < new["created"] <= NOW):
                raise ValueError(f"Geçersiz tarih çifti: {case['id']}")
        if band in {"private", "isolation"}:
            note = lookup[next(iter(bad))]
            private = band == "private"
            if ((note.get("visibility") == "private") != private or (note["scope"] == case["scope"]) != private
                    or note["scope"] == "global" or case["query"] not in note["text"]):
                raise ValueError(f"Geçersiz negatif kontrol: {case['id']}")


def build(root: Path, notes: list[dict]) -> dict[str, str]:
    """Her zaman damgası ayrı bir yazma grubu. Sonuç gerçek kayıt kimliği → sentetik anahtar."""
    vault.init_vault(root)
    mapping = {}
    ordered = sorted(notes, key=lambda n: n.get("created", FIRST))
    for ts, group in groupby(ordered, key=lambda n: n.get("created", FIRST)):
        batch = list(group)
        drafts = [vault.Draft(
            kind=n["kind"], text=n["text"], source={"type": "tool", "ref": f"holdout6:{n['key']}"},
            scope=n["scope"], entity=n.get("entity"), attribute=n.get("attribute"),
            extra={k: n[k] for k in ("state", "visibility") if k in n}) for n in batch]
        results = vault.write(root, drafts, now=ts, turn_id="holdout6")
        for n, row in zip(batch, results, strict=True):
            if row.status != "written" or not row.id or row.id in mapping:
                raise RuntimeError(f"Yazma başarısız: {n['key']} {row.status} {row.reason}")
            mapping[row.id] = n["key"]
    with closing(index.connect(root)) as conn:
        actual = {r[0] for r in conn.execute("SELECT id FROM notes_meta WHERE kind != 'doc'")}
        if actual != mapping.keys():
            raise RuntimeError("İndeks ve yazılan kayıtlar eşleşmiyor")
    return mapping


def search(root, conn, case, mode, *, private=False):
    result = recall.search(root, case["query"], scope=case["scope"], as_of=case.get("as_of"),
                           now=NOW, mode=mode, vector=False, limit=5, log=False,
                           include_private=private, conn=conn)
    return [hit.id for hit in result.hits]


def prompt(root, conn, case):
    session = f"holdout6-{case['id']}"
    text, stats = inject.prompt_context(root, case["query"], case["scope"], now=NOW, session=session, turn_id="1")
    # Kısa kimlikleri metinden çözmeye çalışma. Bir not için birden fazla metin özeti yazılabilir.
    ids = [r[0] for r in conn.execute(
        "SELECT note_id FROM injections WHERE session=? GROUP BY note_id ORDER BY MIN(rowid)", (session,))]
    if len(ids) != stats["returned"]:
        raise RuntimeError(f"Bağlam ve enjeksiyon günlüğü tutarsız: {case['id']}")
    return ids, len(text)


def score(case: dict, got: list[str], notes: dict[str, dict]) -> dict:
    gold = set(case["expected"])
    top = got[:5]
    rank = next((i for i, k in enumerate(top, 1) if k in gold), None)
    return {
        "id": case["id"], "band": case["band"], "got": got,
        "recall5": len(gold.intersection(top)) / len(gold) if gold else None,
        "rr": (1 / rank if rank else 0.0) if gold else None,
        "wrong_first": bool(top and top[0] not in gold),
        "irrelevant": len([k for k in got if k not in gold]),
        "forbidden": sorted(set(case["forbidden"]).intersection(got)),
        "private": [k for k in got if notes[k].get("visibility") == "private"],
        "foreign": [k for k in got if notes[k]["scope"] not in ("global", case["scope"])],
    }


def ratio(value, total):
    return round(value / total, 6) if total else None


def summarize(rows: list[dict]) -> dict:
    positive = [r for r in rows if r["recall5"] is not None]
    negative = [r for r in rows if r["recall5"] is None]
    answered = sum(bool(r["got"]) for r in rows)
    returned = sum(len(r["got"]) for r in rows)
    wrong = sum(r["wrong_first"] for r in rows)
    irrelevant = sum(r["irrelevant"] for r in rows)
    return {
        "n": len(rows), "positive": len(positive), "negative": len(negative),
        "recall5": ratio(sum(r["recall5"] for r in positive), len(positive)),
        "mrr5": ratio(sum(r["rr"] for r in positive), len(positive)),
        "abstention": ratio(sum(not r["got"] for r in negative), len(negative)),
        "answered": answered, "wrong_first": wrong, "wrong_first_rate": ratio(wrong, answered),
        "returned": returned, "irrelevant": irrelevant, "irrelevant_rate": ratio(irrelevant, returned),
        "forbidden": sum(len(r["forbidden"]) for r in rows),
        "private": sum(len(r["private"]) for r in rows),
        "foreign": sum(len(r["foreign"]) for r in rows),
    }


def evaluate(root: Path, notes, cases):
    lookup = {n["key"]: n for n in notes}
    keys = build(root, notes)
    rows = defaultdict(list)
    controls = 0
    with closing(index.connect(root)) as conn:
        for case in cases:
            if case["band"] in {"private", "isolation"}:
                target = case["forbidden"][0]
                control = dict(case, scope=lookup[target]["scope"])
                ids = search(root, conn, control, "explicit", private=case["band"] == "private")
                if target not in [keys[n] for n in ids]:
                    raise RuntimeError(f"Pozitif kontrol hedefi bulunamadı: {case['id']}")
                controls += 1
            for mode in ("strict", "explicit"):
                ids = search(root, conn, case, mode)
                rows[mode].append(score(case, [keys[n] for n in ids], lookup))
            if "as_of" not in case:
                ids, chars = prompt(root, conn, case)
                rows["prompt"].append(dict(score(case, [keys[n] for n in ids], lookup), chars=chars))
    summary = {"version": __version__, "vector": False, "notes": len(notes), "controls": controls, "paths": {}}
    for mode, details in rows.items():
        groups = defaultdict(list)
        for row in details:
            groups[row["band"]].append(row)
        summary["paths"][mode] = {"total": summarize(details),
                                  "bands": {b: summarize(g) for b, g in sorted(groups.items())}}
    return summary, dict(rows)


def run():
    notes, cases = load()
    with tempfile.TemporaryDirectory(prefix="bellek-h6-") as folder, patch.dict(
            os.environ, BELLEK_VEKTOR="0", BELLEK_GUNCELLEME="0", BELLEK_EXTRA="0"):
        return evaluate(Path(folder), notes, cases)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--details", action="store_true", help="Vaka başına kimlikleri ve puanları da yaz")
    args = parser.parse_args()
    report, details = run()
    if args.details:
        report["cases"] = details
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(any(data["total"][k] for data in report["paths"].values()
                   for k in ("private", "foreign", "forbidden")))


if __name__ == "__main__":
    sys.exit(main())
