"""Ölçüm aleti (Faz 0'): donmuş Türkçe korpus + vaka koşucusu.

- Korpus ve vakalar `tests/fixtures/*.json`'da DONDURULMUŞTUR; SHA-256'ları
  `tests/fixtures/MANIFEST.sha256`'da durur. Hash tutmazsa koşu kırmızıdır (sessiz
  fixture değişikliği yok).
- Boş küme = HATA: vaka yoksa exit 15, bir bant boşsa exit 13 (A2). 0/0 hesaplanmaz.
- Beklenen listesi boş vaka (negatif): dönen HERHANGİ bir id kırmızıdır.

Bu modül YAPMAZ: motorun eşiklerini okuyup kendine göre ayarlamaz; vakaya özel durum yok.
"""

from __future__ import annotations

import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from . import index, inject, projects, recall, vault

FIX_DIR = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
EXIT_EMPTY_BAND = 13
EXIT_EMPTY_SET = 15
EXIT_MANIFEST = 16


class FixtureError(RuntimeError):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def verify_manifest(fix_dir: Path = FIX_DIR) -> None:
    man = fix_dir / "MANIFEST.sha256"
    if not man.exists():
        raise FixtureError(EXIT_MANIFEST, "MANIFEST.sha256 yok")
    for line in man.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise FixtureError(EXIT_MANIFEST, f"MANIFEST satırı bozuk: {line!r}")
        digest, name = parts[0], parts[1].strip()
        target = (fix_dir / name).resolve()
        if Path(name).is_absolute() or fix_dir.resolve() not in target.parents:
            raise FixtureError(EXIT_MANIFEST, f"MANIFEST yolu fixture dizini dışında: {name}")
        try:
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError as e:
            raise FixtureError(EXIT_MANIFEST, f"fixture okunamadı: {name} ({e.__class__.__name__})") from None
        if actual != digest:
            raise FixtureError(EXIT_MANIFEST, f"fixture değişmiş: {name} (MANIFEST güncellenmeli ve gerekçesi yazılmalı)")


def load(name: str, fix_dir: Path = FIX_DIR) -> dict:
    return json.loads((fix_dir / name).read_text(encoding="utf-8"))


def build(root: Path, corpus: dict) -> dict[str, str]:
    """Korpusu boş bir vault'a deterministik olarak kurar; anahtar → id eşlemesi döner."""
    root = Path(root)
    now = corpus["now"]
    vault.init_vault(root)
    for rel, content in corpus.get("sources", {}).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="")
    for pid, alias in corpus.get("projects", {}).items():
        projects.add(root, pid, [alias], pid, now)
    common = corpus.get("common_suffix", "")
    drafts, keys = [], []
    rnd = random.Random(corpus["filler"]["seed"])
    vocab = corpus["filler"]["vocab"].split()
    for n in corpus["notes"]:
        body = n.get("body", "")
        if n.get("body_words"):
            words = [rnd.choice(vocab) for _ in range(n["body_words"])]
            mid = len(words) // 2
            body = " ".join(words[:mid]) + " " + n.get("body_insert", "") + " " + " ".join(words[mid:])
        body = (body or n["text"]) + (f"\n\n{common}" if common else "")
        src = n.get("source") or {"type": "tool", "ref": f"fixture:{n['key']}"}
        # S-76: holdout v2 yazma anı eşanlam etiketlerini (`tags`) ve ders alanlarını taşır.
        extra = {k: n[k] for k in ("state", "due", "tags", "pattern", "why_wrong") if k in n}
        drafts.append(vault.Draft(kind=n["kind"], text=n["text"], source=src, scope=n.get("scope", "global"),
                                  body=body, entity=n.get("entity"), attribute=n.get("attribute"),
                                  authored_by="agent", extra=extra))
        keys.append(n["key"])
    for i in range(corpus["filler"]["count"]):
        words = [rnd.choice(vocab) for _ in range(corpus["filler"]["words_per_note"])]
        txt = f"Dolgu {i:03d}: " + " ".join(words) + "."
        drafts.append(vault.Draft(kind="fact", text=txt, source={"type": "tool", "ref": f"fixture:filler-{i}"},
                                  body=txt + (f"\n\n{common}" if common else "")))
        keys.append(f"filler-{i}")
    keymap: dict[str, str] = {}
    for k, dr in zip(keys, drafts):
        (r,) = vault.write(root, [dr], now=now, turn_id="fixture-build")
        if r.status != "written":
            raise FixtureError(1, f"korpus kaydı yazılamadı: {k}: {r.status} {r.reason}")
        keymap[k] = r.id
    for op in corpus.get("after", []):
        _after(root, now, op, keymap)
    index.catch_up(root, now)
    return keymap


def _after(root: Path, now: str, op: dict, keymap: dict) -> None:
    kind = op["op"]
    if kind == "archive":
        (r,) = vault.write(root, [vault.Draft(kind="decision", text=f"{keymap[op['target']]} arşivlendi: {op['reason']}",
                                              source={"type": "tool", "ref": f"fixture:archive:{op['target']}"},
                                              extra={"action": "archive", "target": keymap[op["target"]], "reason_code": op["reason"]})],
                           now=now, turn_id="fixture-after")
        if r.status != "written":
            raise FixtureError(1, f"arşiv kararı yazılamadı: {r.reason}")
    elif kind == "delete_source":
        (root / op["ref"]).unlink()
    elif kind == "edit_source":
        (root / op["ref"]).write_text(op["content"], encoding="utf-8", newline="")
    elif kind == "inject":
        conn = index.connect(root)
        try:
            inject.record_injection(conn, now, "fixture", "fixture-inject", [("fixture-inject", op["text"])],
                                    {"fixture-inject": op["text"]})
        finally:
            conn.close()
    elif kind == "write_echo":
        (r,) = vault.write(root, [vault.Draft(kind="fact", text=op["text"], source={"type": "tool", "ref": "fixture:echo"})],
                           now=now, turn_id="fixture-echo")
        if r.status != "rejected" or "injection_echo" not in r.reason:
            raise FixtureError(1, f"yankı reddedilmedi: {r.status} {r.reason}")
    else:
        raise FixtureError(1, f"bilinmeyen after op: {kind}")


def run_cases(root: Path, cases: list[dict], keymap: dict[str, str], now: str, vector: bool = False) -> dict:
    if not cases:
        raise FixtureError(EXIT_EMPTY_SET, "vaka kümesi boş")
    inv = {v: k for k, v in keymap.items()}
    bands: dict[str, list] = {}
    details = []
    for c in cases:
        res = recall.search(root, c["query"], scope=c.get("scope", "global"), now=now, log=False,
                            mode=c.get("mode", "strict"), vector=vector)
        got = [inv.get(h.id, h.id) for h in res.hits]
        exp = c["expected"]
        fails = []
        if exp:
            top = got[:5]
            r5 = sum(1 for e in exp if e in top) / len(exp)
            rank = next((i + 1 for i, g in enumerate(got) if g in exp), None)
            rr = 1 / rank if rank else 0.0
        else:
            r5 = rr = 1.0 if not got else 0.0
            if got:
                fails.append(f"negatif vakada dönen: {got}")
        bad = [f for f in c.get("forbidden", []) if f in got]
        if bad:
            fails.append(f"yasak id döndü: {bad}")
        for f in c.get("forbidden_top", []):
            if f in got and any(e in got and got.index(e) > got.index(f) for e in exp):
                fails.append(f"{f} beklenenlerin üstünde")
        if c.get("order"):
            pos = [got.index(o) if o in got else None for o in c["order"]]
            if None in pos or pos != sorted(pos):
                fails.append(f"sıra bozuk: beklenen {c['order']}, gelen {got}")
        for k, heading in (c.get("block_heading") or {}).items():
            hit = next((h for h in res.hits if inv.get(h.id) == k), None)
            if not hit or not hit.block_heading.endswith(heading):
                fails.append(f"blok başlığı {heading!r} değil: {hit.block_heading if hit else None!r}")
        if fails:
            r5 = rr = 0.0
        bands.setdefault(c["band"], []).append((r5, rr))
        details.append({"id": c["id"], "band": c["band"], "query": c["query"], "got": got,
                        "recall5": r5, "rr": rr, "fails": fails, "vector_status": res.vector_status,
                        "vector_fallback": res.vector_fallback})
    out_b = {}
    for b, vals in sorted(bands.items()):
        if not vals:
            raise FixtureError(EXIT_EMPTY_BAND, f"bant boş: {b}")
        out_b[b] = {"n": len(vals), "recall5": round(sum(v[0] for v in vals) / len(vals), 4),
                    "mrr": round(sum(v[1] for v in vals) / len(vals), 4)}
    n = len(details)
    return {"n": n, "recall5": round(sum(d["recall5"] for d in details) / n, 4),
            "mrr": round(sum(d["rr"] for d in details) / n, 4), "bands": out_b,
            "vector_status_counts": dict(Counter(d["vector_status"] for d in details)),
            "vector_fallbacks": sum(d["vector_fallback"] for d in details),
            "failed": [d for d in details if d["fails"] or d["recall5"] < 1.0], "details": details}


def required_bands() -> tuple[str, ...]:
    return ("exact", "diacritic", "suffix", "mixed_en", "scope", "superseded", "stale", "abstention",
            "injection_echo", "single_term_rare", "single_term_common", "multi_term_shared", "boost_scale",
            "passage_coverage", "suffix_pair", "stopword_trap", "explicit_single_shared", "title_salience", "recall_dup")


def check_coverage(cases: list[dict]) -> None:
    if not cases:
        raise FixtureError(EXIT_EMPTY_SET, "vaka kümesi boş")
    counts: dict[str, int] = {}
    for c in cases:
        counts[c["band"]] = counts.get(c["band"], 0) + 1
    for b in required_bands():
        if counts.get(b, 0) < 2:
            raise FixtureError(EXIT_EMPTY_BAND, f"bant {b} için {counts.get(b, 0)} vaka (< 2)")
    neg = sum(1 for c in cases if c.get("negative"))
    if neg < 6:
        raise FixtureError(EXIT_EMPTY_BAND, f"negatif vaka {neg} < 6")
