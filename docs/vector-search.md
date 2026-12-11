# Vector search (`bellek vektor`)

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

Lexical search misses a question asked with different words ("evcil hayvanımızın ismi" ↔ "kedimizin adı"). `bellek setup`
installs local CPU vector search by default (`--no-vektor` to skip; fails open to lexical search if offline), and you
can also manage it directly:

```bash
./bellek vektor kur        # ~25 s: separate virtual env (~232 MB) + model (~219 MB) ≈ 451 MB (0.44 GB) disk, CPU (default in `setup`)
./bellek vektor kur --gpu  # optional manual choice for NVIDIA GPU (CUDA 13); ~2.8 GB disk. Back to CPU: run `kur` again
./bellek vektor durum      # server, device (CPU/CUDA), record count, RAM
./bellek vektor kaldir     # removes everything; the engine falls back to lexical search
```

- **Model:** [embeddinggemma-300m](https://huggingface.co/onnx-community/embeddinggemma-300m-ONNX) q4 (ONNX), under Google's
  [Gemma license](https://ai.google.dev/gemma/terms). bellek does not distribute the model; you download it at install time.
- **Why CPU is always the default (GPU is NOT proposed at install):** GPU is only worth proposing at install if the gain
  is large. Measured on a 265-record vault (RTX 3050 Laptop, 12 cores, S-83):

  | | CPU (default) | GPU (`--gpu`, manual) |
  |---|---|---|
  | Query latency (p50 / p95) | 16 / 28 ms | 13 / 14 ms |
  | CPU time per query | 72 ms (4 cores) | 11 ms (1 core) |
  | Re-embedding all records from scratch | 19 s | 4.7 s |
  | Retrieval quality (blind holdout v3) | baseline | same (±1 case; cosine ≥ 0.9995) |
  | RAM | ~0.6 GB | ~1.06 GB + 350 MB VRAM |
  | Disk (virtual env + model) | ~0.44 GB (~451 MB: 232 MB venv + 219 MB model) | ~2.8 GB |

  A 3 ms query improvement and identical retrieval quality do not justify +0.46 GB RAM, +350 MB VRAM and ~2.4 GB extra
  disk for everyone, so `setup` never probes for a GPU or proposes one. If you want GPU acceleration manually, run
  `./bellek vektor kur --gpu`. If CUDA can't be opened (driver update, no card), the server falls back to CPU by itself;
  `durum` reports it.
- **Resources & idle shutdown:** the server starts at session start and shuts down after 120 min idle (uses no CPU when
  idle). A vault in a temporary directory (`/tmp`, `/var/tmp`, `/dev/shm`, `$TMPDIR`) is a test or trial vault: vector
  search is off there unless `BELLEK_VEKTOR=1`, and its server stops after 5 min idle.
- **Privacy:** the model is downloaded only at install time; the server doesn't go to the network and talks only over a
  user-private unix socket (Windows: TCP bound only to `127.0.0.1`, with a random per-start token in a `0600` endpoint
  file; requests without it are refused). Windows needs the Microsoft Visual C++ runtime (`vektor kur --vcredist`
  installs the official package). Vectors are derived data (`.index/vektor.db`), not written to the vault.
- **Effect (blind holdout v3):** hook recall@5 0.58 → 0.75; `bellek recall` 0.70 → 0.87.
- If the server is absent or late, search continues with the lexical result. To turn it off (and keep `setup` offline),
  set `BELLEK_VEKTOR=0`.

## Should I use the GPU?

CPU stays the default. After setup, a one-time background check inspects the machine and, if an NVIDIA GPU is present while
vector search runs on CPU, asks the agent once on a session card to run `./bellek sistem` (`--json` available; `--yeniden`
re-probes and re-arms the notice; `./bellek prefs --sistem-kontrol off` disables it) and judge whether switching is worthwhile.

Reference trade-off (S-83, 265-record vault, RTX 3050 Laptop, 12 cores):

- **Gain:** query latency `16→13 ms` (p50; p95 `28→14 ms`), CPU time per query `72→11 ms` (4 cores busy on CPU vs 1 core
  on GPU), full re-embed from scratch `19→4.7 s`, retrieval quality equal (`±1` case on blind holdout v3; cosine ≥ `0.9995`).
- **Cost:** RAM `0.6→1.06 GB`, `+350 MB VRAM`, disk `0.23→2.6 GB` venv (`~0.44→2.8 GB` total with the `~0.21 GB` model).

Factors to weigh from `./bellek sistem` before recommending GPU:

- **VRAM free vs other GPU work:** leave clear headroom if the user runs local LLMs, games, video work or rendering on the GPU.
- **RAM headroom:** GPU mode holds ~0.46 GB more system RAM while the server stays warm (up to 120 min idle).
- **Disk free:** ~2.4 GB extra virtual-env disk space for CUDA/cuDNN wheels (`0.23→2.6 GB` venv).
- **Laptop / battery:** on a laptop whose discrete GPU can normally sleep, keeping a model resident costs battery power; on a
  desktop session where the dGPU never sleeps anyway, measured idle power was unchanged (`6.17→6.18 W`).
- **Vault size:** full re-embed time scales with active records (`19→4.7 s` at 265 records; larger vaults benefit more).
- **CPU load:** how heavily the machine's CPU is already used (CPU mode uses 4 cores briefly per query vs 11 ms CPU time on GPU).

**CPU stays the default.** Recommend GPU only if the trade-off genuinely fits the user's machine and workload, and always
**ask the user first** before running `./bellek vektor kur --gpu`. Never switch to GPU on your own.
