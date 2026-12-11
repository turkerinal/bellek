#!/usr/bin/env python3
"""Donmuş Türkçe fixture'ı geçici bir vault'ta koşar.

Çıkış: 0 yeşil · 13 bant boş/eşik altı · 15 vaka kümesi boş · 16 manifest uyuşmazlığı.
Kullanım: scripts/fixture_run.py [--json] [--cases DOSYA --corpus DOSYA] [--no-manifest]
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bellek import constants as C  # noqa: E402
from bellek import fixture as F  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cases")
    ap.add_argument("--corpus")
    ap.add_argument("--no-manifest", action="store_true", help="dış (holdout) fixture için")
    a = ap.parse_args()
    try:
        if not a.no_manifest:
            F.verify_manifest()
        corpus = json.loads(Path(a.corpus).read_text(encoding="utf-8")) if a.corpus else F.load("tr_corpus.json")
        cases = json.loads(Path(a.cases).read_text(encoding="utf-8"))["cases"] if a.cases else F.load("tr_cases.json")["cases"]
        if not a.no_manifest:
            F.check_coverage(cases)
        elif not cases:
            raise F.FixtureError(F.EXIT_EMPTY_SET, "vaka kümesi boş")
        with tempfile.TemporaryDirectory() as d:
            km = F.build(Path(d) / "vault", corpus)
            res = F.run_cases(Path(d) / "vault", cases, km, corpus["now"])
    except F.FixtureError as e:
        print(f"KIRMIZI: {e}", file=sys.stderr)
        return e.code
    except (OSError, ValueError, KeyError, TypeError) as e:  # eksik/bozuk --cases/--corpus dosyası
        print(f"KIRMIZI: girdi okunamadı: {type(e).__name__}: {e}", file=sys.stderr)
        return F.EXIT_EMPTY_SET
    floor_r, floor_m = C.get("fixture_recall5_floor"), C.get("fixture_mrr_floor")
    if not a.no_manifest:
        base = F.load("baseline.json")
        floor_r, floor_m = max(floor_r, base["recall5"]), max(floor_m, base["mrr"])
    green = res["recall5"] >= floor_r and res["mrr"] >= floor_m
    res["verdict"] = "green" if green else "red"
    res["floor"] = {"recall5": floor_r, "mrr": floor_m}
    if a.json:
        print(json.dumps({k: v for k, v in res.items() if k != "details"}, ensure_ascii=False, indent=2))
    else:
        print(f"{res['verdict'].upper()} · n={res['n']} · recall@5={res['recall5']} · MRR={res['mrr']} (taban {floor_r}/{floor_m})")
        for b, v in res["bands"].items():
            print(f"  {b:20s} n={v['n']:<2} recall@5={v['recall5']:.4f} MRR={v['mrr']:.4f}")
        for d in res["failed"]:
            print(f"  ✗ {d['id']} [{d['band']}] {d['query']!r} → {d['got'][:5]} {d['fails']}")
    return 0 if green else 13


if __name__ == "__main__":
    raise SystemExit(main())
