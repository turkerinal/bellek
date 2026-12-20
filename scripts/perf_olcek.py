"""Yalıtılmış sentetik kasalarda arama ve istem bağlamı maliyeti. Gerçek kasayı açmaz."""

from __future__ import annotations

import argparse
import json
import math
import multiprocessing
import os
import platform
import statistics
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from bellek import __version__, index, inject, recall, vault  # noqa: E402

NOW = "2026-12-20T12:00:00Z"
SIZES = (100, 1000, 10000, 100000)
TOPICS = ("katalog", "çizelge", "istatistik", "güzergâh", "rezervasyon",
          "bilgilendirme", "tahsilat", "sepet", "bildirim", "kargo")
ACTIONS = ("yedekleme", "güncelleme", "denetleme", "aktarım", "geri yükleme",
           "dışa aktarma", "yenileme", "doğrulama", "sıkıştırma", "sıralama")


def draft(i: int) -> vault.Draft:
    topic, action = TOPICS[i % 10], ACTIONS[i // 10 % 10]
    task = i % 4 == 0
    return vault.Draft(
        kind="task" if task else "episode",
        text=f"Dosya deneme{i:06d} için {topic} {action} işlemi" + (" bekliyor." if task else " tamamlandı."),
        source={"type": "tool", "ref": f"scale:{i}"},
        extra={"state": "open"} if task else {},
    )


def populate(root: Path, size: int) -> None:
    vault.init_vault(root)
    for start in range(0, size, 500):
        drafts = [draft(i) for i in range(start, min(start + 500, size))]
        rows = vault.write(root, drafts, now=NOW, turn_id=f"scale-{start}")
        if len(rows) != len(drafts) or any(row.status != "written" for row in rows):
            raise RuntimeError(f"Yazılamayan kayıt, grup {start}")
    conn = index.connect(root)
    try:
        n = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind IN ('task','episode')").fetchone()[0]
        if n != size:
            raise RuntimeError(f"İndekste {size} yerine {n} kayıt var")
    finally:
        conn.close()


def query(i: int, size: int) -> str:
    n = (i * 7919 + i // 4 * 101 + 17) % size
    return (f"deneme{n:06d}", f"{TOPICS[n % 10]} {ACTIONS[n // 10 % 10]}",
            f"deneme{n:06d} {TOPICS[n % 10]}", f"bulunmayan{n:06d}")[i % 4]


def peak_mib() -> float | None:
    if sys.platform == "linux":
        # ru_maxrss başlatan sürecin exec öncesi belleğini de içerebilir.
        for line in Path("/proc/self/status").read_text(encoding="utf-8").splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024, 2)
    if sys.platform == "darwin":
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024**2, 2)
    return None


def measure(root: Path, size: int, samples: int, mode: str) -> tuple[dict, list[str]]:
    """Her boyut ve yol ayrı süreçte. İndeks hazırlanması ve token sayımı süre/RSS dışında."""
    os.environ.update(BELLEK_VEKTOR="0", BELLEK_EXTRA="0", BELLEK_GUNCELLEME="0")
    durations, cpu, outputs = [], [], []
    for i in range(-4, samples):
        q = query(i, size)
        start = time.perf_counter_ns()
        c0 = time.process_time_ns()
        if mode == "prompt":
            text, _ = inject.prompt_context(root, q, "global", now=NOW, session=f"scale-{i}", turn_id="1")
        elif mode == "explicit":
            result = recall.search(root, q, scope="global", now=NOW, mode=mode, log=False, vector=False)
            text = "\n".join(hit.render() for hit in result.hits)
        else:
            raise ValueError(mode)
        elapsed = time.perf_counter_ns() - start
        cpu_ns = time.process_time_ns() - c0
        if i >= 0:
            durations.append(elapsed / 1e6)
            cpu.append(cpu_ns / 1e6)
            outputs.append(text)
    return {
        "p50_ms": round(statistics.median(durations), 3),
        "p95_ms": round(sorted(durations)[math.ceil(samples * .95) - 1], 3),
        "cpu_ms_mean": round(statistics.mean(cpu), 3),
        "peak_rss_mib": peak_mib(),
        "chars_mean": round(statistics.mean(map(len, outputs)), 2),
        "nonempty": sum(bool(t) for t in outputs),
    }, outputs


def benchmark(size: int, samples: int, encoder=None) -> dict:
    if size < 1 or samples < 4 or samples % 4:
        raise ValueError("Kayıt sayısı pozitif, örnek sayısı 4'ün pozitif katı olmalı")
    with tempfile.TemporaryDirectory(prefix="bellek-scale-") as folder:
        root = Path(folder)
        populate(root, size)
        results = {}
        for mode in ("explicit", "prompt"):
            with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as pool:
                row, outputs = pool.submit(measure, root, size, samples, mode).result()
            if encoder is not None:
                row["tokens_mean"] = round(statistics.mean(len(encoder.encode_ordinary(t)) for t in outputs), 2)
            results[mode] = row
        return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", type=int, nargs="+", default=SIZES)
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--tokens", action="store_true", help="tiktoken ile cl100k_base, ilk kullanımda sözlük indirilebilir")
    args = parser.parse_args()
    encoder = None
    if args.tokens:
        import tiktoken
        encoder = tiktoken.get_encoding("cl100k_base")
    rows = {}
    for size in args.sizes:
        print(f"{size} kayıt", file=sys.stderr, flush=True)
        rows[size] = benchmark(size, args.samples, encoder)
    print(json.dumps({"version": __version__, "python": platform.python_version(), "system": platform.system(),
                      "samples": args.samples, "warmup": 4, "vector": False,
                      "encoding": encoder.name if encoder else None, "sizes": rows}, indent=2))


if __name__ == "__main__":
    main()
