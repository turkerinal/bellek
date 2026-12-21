#!/usr/bin/env python3
"""Holdout6 üzerinde iki arama çalıştırmasını karşılaştırır.

    python3 scripts/arama_karsilastir.py kos --cikti once.json [--vektor]
    python3 scripts/arama_karsilastir.py kos --cikti sonra.json [--vektor]
    python3 scripts/arama_karsilastir.py karsilastir once.json sonra.json [--json]

`kos --vektor` ölçümden önce sunucuyu başlatır ve bütün kayıtlar gömülene dek bekler. `kos` mevcut Holdout6 ölçümünü (`scripts/holdout6.py`: veri, kurulum ve puanlama) kullanır; her yolda
(strict, explicit, otomatik bağlam) Recall@5, MRR@5, yanıtsız sorgularda dönen sonuç ve vektör isteklerinin
durumunu kaydeder. `karsilastir` iki kaydı vaka vaka karşılaştırır.

Çıkış kodu: 0 gerileme yok · 1 gerileme var · 2 karşılaştırma geçersiz (farklı veri ya da vektör ayarı,
vektörlü kayıtta sözcüksel geri düşüş). Motoru ve sabit veri setlerini değiştirmez; vektör kapalıyken ağ
kullanmaz.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import time  # noqa: E402

from bellek import __version__, index, inject, recall, vektor  # noqa: E402
import holdout6  # noqa: E402

FORMAT = 1
PATHS = ("strict", "explicit", "prompt")
VALID = {"ok", "empty"}
LEAKS = ("forbidden", "private", "foreign")


def _data_digest(folder: Path = holdout6.DATA) -> str:
    return hashlib.sha256((folder / "MANIFEST.sha256").read_bytes()).hexdigest()


def _search(root, conn, case, mode, vector: bool):
    res = recall.search(root, case["query"], scope=case["scope"], as_of=case.get("as_of"), now=holdout6.NOW,
                        mode=mode, vector=vector, limit=5, log=False, conn=conn)
    return [h.id for h in res.hits], res.vector_status


def _prompt(root, conn, case):
    session = f"karsilastir-{case['id']}"
    text, stats = inject.prompt_context(root, case["query"], case["scope"], now=holdout6.NOW, session=session,
                                        turn_id="1")
    ids = [r[0] for r in conn.execute(
        "SELECT note_id FROM injections WHERE session=? GROUP BY note_id ORDER BY MIN(rowid)", (session,))]
    return ids, stats.get("vector_status", "disabled")


def vector_summary(rows: list[dict]) -> dict:
    statuses = Counter(r["vector_status"] for r in rows)
    requested = sum(n for s, n in statuses.items() if s not in ("disabled", "as_of", "skipped"))
    valid = sum(statuses[s] for s in VALID)
    return {"requests": requested, "valid": valid, "ok": statuses["ok"], "empty": statuses["empty"],
            "fallback": requested - valid, "statuses": dict(sorted(statuses.items()))}


def path_summary(rows: list[dict]) -> dict:
    total = holdout6.summarize(rows)
    negative = [r for r in rows if r["recall5"] is None]
    total["negative_returned"] = sum(bool(r["got"]) for r in negative)
    total["vector"] = vector_summary(rows)
    return total


def wait_for_server(root: Path, limit: float) -> dict:
    """Vektörlü ölçümden önce sunucuyu başlatır ve tüm etkin kayıtlar gömülene dek bekler. Hazır olmayan
    sunucuyla yapılan ölçüm sözcüksel kalır; bu yüzden süre dolarsa hata verir."""
    cfg = vektor.load_config()
    if cfg is None or not vektor.enabled(root):
        raise RuntimeError("vektör araması kurulu ya da açık değil (bellek vektor kur, BELLEK_VEKTOR=1)")
    with closing(index.connect(root)) as conn:
        want = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE action IS NULL AND kind != 'doc'").fetchone()[0]
    vektor.spawn(root, cfg)
    t0 = time.monotonic()
    while time.monotonic() - t0 < limit:
        st = vektor.request(root, {"op": "stat"}, 2.0)
        if st and st.get("count") == want:
            return {"records": want, "ready_s": round(time.monotonic() - t0, 1), "model": st.get("model"),
                    "device": st.get("device")}
        time.sleep(0.5)
    raise RuntimeError(f"vektör sunucusu {limit:.0f} sn içinde {want} kaydı gömmedi")


def record(root: Path, notes, cases, vector: bool, wait_s: float = 900) -> dict:
    lookup = {n["key"]: n for n in notes}
    keys = holdout6.build(root, notes)
    server = wait_for_server(root, wait_s) if vector else None
    try:
        rows = _measure(root, cases, keys, lookup, vector)
    finally:
        if vector:
            vektor.request(root, {"op": "quit"}, 2.0)
    return {
        "format": FORMAT, "version": __version__, "data": _data_digest(), "vector": vector, "notes": len(notes),
        "server": server, "paths": {m: path_summary(rows[m]) for m in PATHS},
        "cases": {m: {r["id"]: {k: r[k] for k in ("got", "recall5", "rr", "wrong_first", "vector_status", *LEAKS)}
                      for r in rows[m]} for m in PATHS},
    }


def _measure(root: Path, cases, keys, lookup, vector: bool) -> dict:
    rows = defaultdict(list)
    with closing(index.connect(root)) as conn:
        for case in cases:
            for mode in ("strict", "explicit"):
                ids, status = _search(root, conn, case, mode, vector)
                rows[mode].append(dict(holdout6.score(case, [keys[n] for n in ids], lookup), vector_status=status))
            if "as_of" not in case:
                ids, status = _prompt(root, conn, case)
                rows["prompt"].append(dict(holdout6.score(case, [keys[n] for n in ids], lookup), vector_status=status))
    return rows


def run(vector: bool = False, folder: str | None = None, wait_s: float = 900) -> dict:
    notes, cases = holdout6.load()
    env = {"BELLEK_GUNCELLEME": "0", "BELLEK_EXTRA": "0", "BELLEK_VEKTOR": "1" if vector else "0"}
    with tempfile.TemporaryDirectory(prefix="bellek-kars-", dir=folder) as d, patch.dict(os.environ, env):
        return record(Path(d), notes, cases, vector, wait_s)


def _case_change(a: dict, b: dict) -> str | None:
    """Tek vakada B, A'ya göre kötüleştiyse nedeni; değilse None."""
    if a["recall5"] is None:  # yanıtsız vaka
        if not a["got"] and b["got"]:
            return "yanıtsız sorgu sonuç döndürdü"
    else:
        if b["recall5"] < a["recall5"]:
            return "Recall@5 düştü"
        if b["rr"] < a["rr"]:
            return "doğru kayıt geriledi"
    for leak in LEAKS:
        if len(b[leak]) > len(a[leak]):
            return f"{leak} sızıntısı"
    return None


def _validity(a: dict, b: dict) -> list[str]:
    problems = []
    if a.get("format") != FORMAT or b.get("format") != FORMAT:
        problems.append("kayıt biçimi uyumsuz")
    if a["data"] != b["data"]:
        problems.append("veri seti farklı")
    if a["vector"] != b["vector"]:
        problems.append("vektör ayarı farklı")
    for name, run_ in (("önce", a), ("sonra", b)):
        if run_["vector"]:
            fb = sum(p["vector"]["fallback"] for p in run_["paths"].values())
            if fb:
                problems.append(f"{name} kaydında {fb} sözcüksel geri düşüş (tam vektörlü değil)")
    return problems


def compare(a: dict, b: dict, tolerance: float = 0.0) -> dict:
    problems = _validity(a, b)
    paths, worse, better = {}, [], []
    for mode in PATHS:
        sa, sb = a["paths"][mode], b["paths"][mode]
        paths[mode] = {k: (sa[k], sb[k]) for k in ("recall5", "mrr5", "negative_returned", "wrong_first", *LEAKS)}
        paths[mode]["vector_valid"] = (f"{sa['vector']['valid']}/{sa['vector']['requests']}",
                                       f"{sb['vector']['valid']}/{sb['vector']['requests']}")
        ca, cb = a["cases"][mode], b["cases"][mode]
        if set(ca) != set(cb):
            problems.append(f"{mode}: vaka kümeleri farklı")
            continue
        for cid in sorted(ca):
            why = _case_change(ca[cid], cb[cid])
            if why:
                worse.append({"path": mode, "id": cid, "reason": why})
            elif _case_change(cb[cid], ca[cid]):
                better.append({"path": mode, "id": cid})
    drops = []
    for mode, m in paths.items():
        for k in ("recall5", "mrr5"):
            if m[k][0] is not None and m[k][1] is not None and m[k][1] < m[k][0] - tolerance:
                drops.append(f"{mode} {k}")
        for k in ("negative_returned", *LEAKS):
            if m[k][1] > m[k][0]:
                drops.append(f"{mode} {k}")
    code = 2 if problems else (1 if worse or drops else 0)
    return {"code": code, "invalid": problems, "paths": paths, "metric_drops": drops,
            "worse": worse, "better": better}


def render(res: dict) -> str:
    out = []
    head = {0: "GERİLEME YOK", 1: "GERİLEME VAR", 2: "KARŞILAŞTIRMA GEÇERSİZ"}[res["code"]]
    out.append(head)
    for p in res["invalid"]:
        out.append(f"  ! {p}")
    out.append(f"{'yol':9} {'Recall@5':>19} {'MRR@5':>19} {'yanıtsızda dönen':>17} {'vektör geçerli/istek':>23}")
    for mode, m in res["paths"].items():
        f = lambda v: "-" if v is None else f"{v:.4f}"  # noqa: E731
        out.append(f"{mode:9} {f(m['recall5'][0]):>9}→{f(m['recall5'][1]):<9} {f(m['mrr5'][0]):>9}→{f(m['mrr5'][1]):<9}"
                   f" {m['negative_returned'][0]:>8}→{m['negative_returned'][1]:<8}"
                   f" {m['vector_valid'][0]:>11}→{m['vector_valid'][1]:<11}")
    out.append(f"kötüleşen vaka: {len(res['worse'])} · iyileşen vaka: {len(res['better'])}")
    for w in res["worse"][:20]:
        out.append(f"  ✗ {w['path']} {w['id']}: {w['reason']}")
    for d in res["metric_drops"]:
        out.append(f"  ✗ toplam: {d}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("kos", help="Holdout6'yı çalıştırıp kaydı yazar")
    k.add_argument("--cikti", required=True)
    k.add_argument("--vektor", action="store_true", help="vektör aramasını aç (kurulum gerekir; sunucu hazır olana dek beklenir)")
    k.add_argument("--bekle", type=float, default=900, help="vektör sunucusunun kayıtları gömmesi için en uzun bekleme (sn)")
    c = sub.add_parser("karsilastir", help="iki kaydı karşılaştırır")
    c.add_argument("once")
    c.add_argument("sonra")
    c.add_argument("--tolerans", type=float, default=0.0, help="toplam Recall@5/MRR@5 için izin verilen düşüş")
    c.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "kos":
        rec = run(vector=a.vektor, wait_s=a.bekle)
        Path(a.cikti).write_text(json.dumps(rec, ensure_ascii=False, indent=1), encoding="utf-8", newline="")
        for mode, s in rec["paths"].items():
            v = s["vector"]
            print(f"{mode:9} Recall@5={s['recall5']} MRR@5={s['mrr5']} yanıtsızda dönen={s['negative_returned']} "
                  f"vektör geçerli={v['valid']}/{v['requests']} (ok {v['ok']}, empty {v['empty']})")
        return 0
    res = compare(json.loads(Path(a.once).read_text(encoding="utf-8")),
                  json.loads(Path(a.sonra).read_text(encoding="utf-8")), a.tolerans)
    print(json.dumps(res, ensure_ascii=False, indent=1) if a.json else render(res))
    return res["code"]


if __name__ == "__main__":
    sys.exit(main())
