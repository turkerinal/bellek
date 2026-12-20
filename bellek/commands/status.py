"""Durum, istatistik, yedekleme ve geri yükleme sınaması."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import sync
from . import context as ctx
from .. import _io, audit, gate, index
from .sync import _senkron_lines


def cmd_status(args) -> int:
    from .. import pano
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    rows = audit.read_counters(root)
    totals, rej_by = pano.sayaclar(rows)
    sy = sync.senkron_durum(root, now)
    panel, olaylar = pano.ozet(root, now, rows, totals, sy)
    conn = index.connect(root)
    try:
        rl = conn.execute("SELECT COUNT(*) n, AVG(duration_ms) avg, SUM(returned=0) empty FROM recall_log").fetchone()
        inj = conn.execute("SELECT COUNT(*) n, SUM(chars) chars FROM injections").fetchone()
        empty_by = {r[0] or "?": r[1] for r in conn.execute(
            "SELECT reason, COUNT(*) FROM recall_log WHERE returned=0 GROUP BY reason ORDER BY reason")}
    finally:
        conn.close()
    d = {"counters": totals, "recall": {**dict(rl), "empty_by_reason": empty_by}, "injections": dict(inj), "policy_sha256": gate.policy_sha256(root),
         "write_rejected_by_code": rej_by, "senkron": sy, "pano": panel}
    renk = {"yeşil": "YEŞİL", "sarı": "SARI", "kırmızı": "KIRMIZI"}[panel["durum"]]
    oran = panel["bayat_oran"]
    bayat = "—" if oran is None else f"%{oran * 100:.1f}"
    oneriler = panel["oneriler"] if panel["oneriler"] is not None else "—"
    txt = (f"{renk} pano · açık {panel['acik']} · çözülen {panel['cozulen']} · eski {panel['eski']}\n"
           f"Öneriler {oneriler} · bayat kaynak {bayat} · senkron {panel['senkron']}")
    if args.detay:
        lines = ["Arızalar"]
        for ad, o in olaylar.items():
            lines.append(f"  {ad} · açık {o['acik']} · çözülen {o['cozulen']} · eski {o['eski']}")
        lines.append("Geçmiş istatistikleri")
        for k, v in sorted(totals.items()):
            if k in ("stale_oran", "proposals_open"):
                continue
            line = f"  {k}: {v:g}"
            if k == "write_rejected" and rej_by:
                codes = sorted(rej_by.items(), key=lambda x: (-x[1], x[0]))
                line += " (" + ", ".join(f"{c} {n}" for c, n in codes) + ")"
            lines.append(line)
        lines.append(f"  recall: {rl['n']} sorgu, ort {rl['avg'] or 0:.1f} ms, boş {rl['empty'] or 0}"
                     + (f" ({', '.join(f'{k} {v}' for k, v in empty_by.items())})" if empty_by else ""))
        lines.append(f"  enjeksiyon: {inj['n']} öğe, {inj['chars'] or 0} karakter")
        lines.extend(_senkron_lines(sy))
        txt += "\n" + "\n".join(lines)
    ctx._out(args, d, txt)
    return 0


def cmd_backup(args) -> int:
    from .. import backup
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    dest = Path(args.out or (root.parent / f"{root.name}-yedek-{now[:10]}.tar.gz"))
    ctx._out(args, backup.create(root, dest, now))
    return 0


def cmd_canary(args) -> int:
    import tempfile
    from .. import backup
    root = ctx.find_vault(args.vault) if (args.vault or os.environ.get("BELLEK_VAULT")) else None
    now = ctx.utcnow()
    if args.self_test:
        return _canary_self_test(Path(args.archive), now)
    tmp = None if args.target else Path(tempfile.mkdtemp(prefix="bellek-kanarya-"))
    target = Path(args.target) if args.target else tmp / "v"
    try:
        res = backup.canary(Path(args.archive), target, now, log_vault=root)
    finally:
        if tmp is not None:  # kendi açtığımız geçici açım temizlenir (--target verilen kullanıcıya aittir)
            _io.rmtree(tmp, ignore_errors=True)
    ctx._out(args, res, f"{res['verdict'].upper()} (exit {res['exit_code']}) · spot {res['spot_ok']}/8 geçti, {res.get('spot_na', 0)} uygulanamaz" +
         (f" · {res.get('error')}" if res.get("error") else ""))
    return res["exit_code"]


def _canary_self_test(archive: Path, now: str) -> int:
    """Kanarya kendi kırmızısını üretebiliyor mu? Üç bozulma senaryosu, üçü de kırmızı olmalı."""
    import tarfile
    import tempfile
    from .. import backup
    d = Path(tempfile.mkdtemp(prefix="bellek-selftest-"))
    try:
        src = d / "src"
        with tarfile.open(archive, "r:gz") as t:
            t.extractall(src, filter="data")
        mf = json.loads((src / "MANIFEST.json").read_text(encoding="utf-8"))
        first = next((r for r in sorted(mf["files"]) if r.startswith("notes/")), None)
        if first is None:
            print("bellek: self-test için arşivde notes/ dosyası yok", file=sys.stderr)
            return 1
        results = {}
        # 1. tek bayt çevir
        p = src / first
        b = bytearray(p.read_bytes())
        b[-2] = ord("X") if b[-2] != ord("X") else ord("Y")
        p.write_bytes(bytes(b))
        bad = d / "flip.tar.gz"
        with tarfile.open(bad, "w:gz") as t:
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    t.add(f, arcname=f.relative_to(src).as_posix())
        results["byte_flip"] = backup.canary(bad, d / "t1", now)["exit_code"]
        # 2. manifestteki bir dosyayı sil
        p.unlink()
        miss = d / "missing.tar.gz"
        with tarfile.open(miss, "w:gz") as t:
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    t.add(f, arcname=f.relative_to(src).as_posix())
        results["missing_file"] = backup.canary(miss, d / "t2", now)["exit_code"]
        # 3. dolu hedef
        full = d / "t3"
        full.mkdir()
        (full / "x").write_text("dolu", encoding="utf-8", newline="")
        results["full_target"] = backup.canary(archive, full, now)["exit_code"]
        ok = all(v != 0 for v in results.values()) and results["missing_file"] == 10 and (full / "x").read_text(encoding="utf-8") == "dolu"
        print(json.dumps({"self_test": "green" if ok else "red", "exit_codes": results}, ensure_ascii=False))
        return 0 if ok else 1
    finally:
        _io.rmtree(d, ignore_errors=True)


def cmd_istatistik(args) -> int:
    from .. import istatistik
    root = ctx.find_vault(args.vault)
    d = istatistik.ozet(root, None if args.hepsi else args.gun, args.donem)
    ctx._out(args, d, istatistik.metin(d))
    return 0
