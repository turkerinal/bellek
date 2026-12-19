"""Status için geçmiş sayaçları ve paylaşılabilir anlık özet."""
from __future__ import annotations

import math
from pathlib import Path

from . import constants, hatarapor, uyari


def sayaclar(rows: list) -> tuple[dict, dict]:
    totals, rejected = {}, {}
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get("name"), str):
            continue
        name = row["name"]
        raw = row.get("value", 1)
        if isinstance(raw, bool):
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(value):
            continue
        if name in ("stale_oran", "proposals_open"):
            if "value" not in row or value < 0:
                continue
            if name == "stale_oran" and value <= 1:
                totals[name] = value
            if name == "proposals_open" and value.is_integer():
                totals[name] = int(value)
            continue
        totals[name] = totals.get(name, 0) + value
        if name == "write_rejected":
            code = str(uyari._etiket(row).get("code") or "?")
            rejected[code] = rejected.get(code, 0) + int(value)
    return totals, rejected


def _senkron(sy: dict) -> str:
    if sy.get("kritik") or (sy.get("gizlilik") or {}).get("private") is False:
        return "kritik"
    if sy.get("hata"):
        return "okunamadı"
    if sy.get("uyarilar"):
        return "uyarı"
    if not sy.get("otomatik"):
        return "kapalı"
    if not sy.get("son"):
        return "bekliyor"
    return "tamam" if sy["son"].get("ok") else "hata"


def ozet(root: Path, now: str, rows: list, totals: dict, sy: dict) -> tuple[dict, dict]:
    olaylar = uyari.ozet(root, now, rows=rows)
    ic = sum(1 for r in hatarapor.liste(root) if r.get("durum") == "acik" and r.get("id"))
    olaylar["iç hata"] = {"acik": ic, "eski": 0, "cozulen": 0}
    sayi = {k: sum(o[k] for o in olaylar.values()) for k in ("acik", "eski", "cozulen")}
    oran = totals.get("stale_oran")
    senkron = _senkron(sy)
    durum = "yeşil"
    if sayi["acik"] or senkron == "kritik":
        durum = "kırmızı"
    elif senkron in ("uyarı", "okunamadı", "hata") or (oran is not None and oran > constants.get("stale_ratio_warn")):
        durum = "sarı"
    panel = {"durum": durum, **sayi, "oneriler": totals.get("proposals_open"), "bayat_oran": oran, "senkron": senkron}
    return panel, olaylar
