"""Büyük sentetik kasa üretip komut sürelerini ölçer (geliştirme aracı; motor bunu çağırmaz).

Kullanım:
    python3 scripts/perf_buyuk_kasa.py uret HEDEF --n 1000
    python3 scripts/perf_buyuk_kasa.py olc HEDEF [--tekrar 3]

Üretim deterministiktir (sabit tohum, sabit saat): aynı --n her seferinde aynı kasayı kurar. Kayıt karışımı:
%55 olgu, %15 iş (açık/bekleyen/kapalı, vadeli), %10 süpersede zinciri (aynı entity/attribute 3-6 sürüm),
%10 oturum özeti (episode), %5 tercih, %5 ders. Sözcük dağarcığı donmuş Türkçe korpustan gelir.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

NOW = "2026-11-12T12:00:00Z"


def _vocab() -> list[str]:
    d = json.loads((ROOT / "tests" / "fixtures" / "tr_corpus.json").read_text(encoding="utf-8"))
    return d["filler"]["vocab"].split()


def uret(hedef: Path, n: int, seed: int = 4242) -> dict:
    from bellek import index, vault

    rnd = random.Random(seed)
    vocab = _vocab()
    vault.init_vault(hedef)

    def cumle(k):
        return " ".join(rnd.choice(vocab) for _ in range(k))

    sayac = {"fact": 0, "task": 0, "zincir": 0, "episode": 0, "preference": 0, "lesson": 0}
    drafts: list = []
    gun = 0
    i = 0
    while i < n:
        r = rnd.random()
        gun = (i * 37) % 200
        tarih = f"2026-{1 + gun // 28 % 10:02d}-{1 + gun % 28:02d}"
        src = {"type": "tool", "ref": f"perf:{i}"}
        scope = rnd.choice(["global", "global", "proje-a", "proje-b"])
        if r < 0.55:
            drafts.append(vault.Draft(kind="fact", text=f"Olgu {i}: {cumle(10)}.", source=src, scope=scope,
                                      body=cumle(40)))
            sayac["fact"] += 1
            i += 1
        elif r < 0.70:
            st = rnd.choice(["open", "open", "waiting", "blocked", "done", "cancelled"])
            ex = {"state": st}
            if rnd.random() < 0.5:
                ex["due"] = tarih
            drafts.append(vault.Draft(kind="task", text=f"İş {i}: {cumle(7)}", source=src, scope=scope, extra=ex))
            sayac["task"] += 1
            i += 1
        elif r < 0.80:
            k = rnd.randint(3, 6)
            ent, att = f"varlik-{i}", rnd.choice(["surum", "adres", "sahip", "durum"])
            for s in range(k):
                drafts.append(vault.Draft(kind="fact", text=f"{ent} {att} değeri {s}: {cumle(6)}", source=src,
                                          scope=scope, entity=ent, attribute=att))
            sayac["zincir"] += 1
            i += k
        elif r < 0.90:
            drafts.append(vault.Draft(kind="episode", text=f"Oturum {i}: {cumle(12)}", source=src, scope=scope,
                                      body=cumle(80)))
            sayac["episode"] += 1
            i += 1
        elif r < 0.95:
            drafts.append(vault.Draft(kind="preference", text=f"Tercih {i}: {cumle(8)}", source=src, scope=scope))
            sayac["preference"] += 1
            i += 1
        else:
            drafts.append(vault.Draft(kind="lesson", text=f"Ders {i}: {cumle(8)}", source=src, scope=scope,
                                      extra={"pattern": cumle(4), "why_wrong": cumle(6)}))
            sayac["lesson"] += 1
            i += 1
    t0 = time.perf_counter()
    yazilan = 0
    for dr in drafts:  # tek tek: zincirde bir önceki sürüm yazılmış olmalı (otomatik süpersede)
        (res,) = vault.write(hedef, [dr], now=NOW, turn_id="perf")
        yazilan += res.status == "written"
    index.catch_up(hedef, NOW)
    return {"kayit": yazilan, "taslak": len(drafts), "dagilim": sayac, "sure_s": round(time.perf_counter() - t0, 2)}


KOMUTLAR = [
    ("search", ["recall", "Olgu değeri dağarcık"]),
    ("search-strict", ["recall", "--strict", "iş durum varlik"]),
    ("show", ["show", "@ILK"]),
    ("recap", ["recap", "--days", "400"]),
    ("task-list", ["task", "list", "--all"]),
    ("card", ["card"]),
    ("doctor", ["doctor"]),
    ("sync", ["sync"]),
]
KANCALAR = [
    ("kanca-oturum", "SessionStart", {"session_id": "perf-s", "hook_event_name": "SessionStart", "source": "startup"}),
    ("kanca-istem", "UserPromptSubmit", {"session_id": "perf-s", "hook_event_name": "UserPromptSubmit",
                                         "prompt": "varlik surum değeri nedir, açık işler hangileri?"}),
]


def _env() -> dict:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "BELLEK_VEKTOR": "0", "BELLEK_GUNCELLEME": "0",
           "BELLEK_SISTEM": "0", "BELLEK_GECE_ZAMANLAYICI": "0", "BELLEK_GLOBAL": "0",
           "HOME": os.environ.get("HOME", "/tmp"), "PYTHONHASHSEED": "0"}
    return env


def _ilk_id(hedef: Path) -> str:
    notes = sorted((hedef / "notes").rglob("*.md")) if (hedef / "notes").exists() else []
    return notes[0].stem if notes else "yok"


def olc(hedef: Path, tekrar: int = 3, cikti: Path | None = None) -> dict:
    sonuc = {}
    ilk = _ilk_id(hedef)
    for ad, argv in KOMUTLAR:
        argv = [ilk if a == "@ILK" else a for a in argv]
        cmd = [sys.executable, "-m", "bellek", *argv, "--vault", str(hedef)]
        sureler, out = [], b""
        for _ in range(tekrar):
            t0 = time.perf_counter()
            p = subprocess.run(cmd, cwd=str(ROOT), env=_env(), capture_output=True, timeout=600)
            sureler.append(time.perf_counter() - t0)
            out = p.stdout
        sonuc[ad] = {"medyan_s": round(statistics.median(sureler), 3), "rc": p.returncode,
                     "cikti_boyu": len(out)}
        if cikti:
            (cikti / f"{ad}.out").write_bytes(out)
    for ad, olay, yuk in KANCALAR:
        cmd = [sys.executable, "-m", "bellek", "hook", "--host", "claude", "--vault", str(hedef), "--event", olay]
        sureler = []
        for _ in range(tekrar):
            t0 = time.perf_counter()
            p = subprocess.run(cmd, cwd=str(ROOT), env=_env(), input=json.dumps(yuk).encode(), capture_output=True,
                               timeout=600)
            sureler.append(time.perf_counter() - t0)
        sonuc[ad] = {"medyan_s": round(statistics.median(sureler), 3), "rc": p.returncode, "cikti_boyu": len(p.stdout)}
    return sonuc


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="op", required=True)
    u = sub.add_parser("uret")
    u.add_argument("hedef")
    u.add_argument("--n", type=int, default=1000)
    o = sub.add_parser("olc")
    o.add_argument("hedef")
    o.add_argument("--tekrar", type=int, default=3)
    o.add_argument("--cikti")
    a = ap.parse_args()
    if a.op == "uret":
        print(json.dumps(uret(Path(a.hedef), a.n), ensure_ascii=False))
    else:
        c = Path(a.cikti) if a.cikti else None
        if c:
            c.mkdir(parents=True, exist_ok=True)
        print(json.dumps(olc(Path(a.hedef), a.tekrar, c), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
