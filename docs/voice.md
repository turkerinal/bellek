# Read aloud (optional): EMA Lightning for Turkish

> Back to the [README](../README.md). Türkçesi: aynı adın `.tr.md` dosyası.

OpenChamber can read answers aloud (Settings → Voice). For Turkish, the method bellek recommends is a locally running
[EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) server; if the user asks for a voiceover, the agent
recommends it too (built-in `bellek-ses` skill). No cloud key is needed, and text never leaves the machine.

```bash
./bellek ses kur      # downloads ~0.5 GB (CPU torch + model), separate virtual env, no root; systemd --user service (ema-tts.service)
./bellek ses durum    # is it installed, is it running, the 4 fields to enter in OpenChamber
./bellek ses kaldir   # removes the service, the virtual env and the setting
```

You enter the fields that `kur` prints at the end into OpenChamber → Settings → Voice **by hand** (the playback setting lives in the interface's
browser storage and cannot be written from a file): Provider **Custom (OpenAI compatible)**, Server URL `http://127.0.0.1:8890/v1`,
TTS model `ema-lightning`, Voice `ema`. The server provides the standard `POST /v1/audio/speech` endpoint (mp3/wav, `speed` 0.25–4); other
clients on this machine can use it too. It listens only on `127.0.0.1`.

- **Why this model:** 8.6M parameters, Apache-2.0, a single Turkish voice. Word error rate 1.04% on Freya-TR-Eval (independent
  re-measurement; 0.92% on the model card), naturalness UTMOS 3.30. The equivalent small competitor Antalia-2 Mini (7.6M; WER 1.09%,
  UTMOS 3.18) is slightly faster on CPU, but its measurements come from its owner's own page; no independent measurement was found. A more natural
  voice (Trendyol-TTS, UTMOS 3.82) has 2.38B parameters and runs in real time only on a GPU.
- **Cost (this machine, CPU):** the model runs in a separate worker process and holds ~0.36 GB RAM (main load PyTorch; the
  model file is 34 MB); the always-listening server itself stays at ~25 MB. The worker starts with the first speech request
  and, if no request arrives for 2 hours, is closed so the ~0.36 GB goes back to the system; the next request starts it again,
  answers, and the 2-hour window restarts. The first request after a cold start takes ~3–3.6 s (torch + model load), a warm
  request ~0.3 s for 0.9 s of audio (RTF ~0.07). Nothing uses CPU while idle. `--idle-minutes` changes the window (0 = never
  close). `bellek ses durum` says whether the model is currently in RAM.
- **Limits:** a single voice, no cloning and no emotion, Turkish only (foreign words are read using Turkish spelling rules). Numbers,
  dates and amounts are read through a text normalizer; listen to texts such as banking, health or legal content before publishing them.
  Tell listeners that the generated audio is AI-generated (a responsible-use condition of the model card).
- If there is a manually installed service with the same name (`ema-tts.service`), `kur` overwrites its unit file; `kaldir`
  touches the service only if the unit file installed by bellek is present.
- **Pronunciation fixes:** the server corrects the text before handing it to EMA's text normalizer (normalizer-tr).
  A small built-in lexicon reads `MB`/`KB`/`TB` aloud and says `GPU`/`CPU`/`GitHub`/`Wi-Fi` the English way; dotted
  numbers such as `3. kat`, `12. taksiti`, `2. kez` are read as ordinals only when a noun from a closed list follows
  (`2026. yıl`, `Sonuç 3.` stay unchanged). normalizer-tr 0.9.0 reads these ordinals itself, so the local ordinal
  rule is skipped when 0.9.0 or newer is installed; `bellek ses kur` upgrades an older voice environment. Put your own words in `~/.config/bellek/ses-sozluk.json`:
  `{"kelimeler": {"OpenChamber": "opın çeymbır", "GPU": "GPU"}}`. The file is re-read when it changes, without a
  restart; all-caps abbreviations (`GPU`) match only that spelling, other words match regardless of case; an
  apostrophe suffix is kept (`GPU'yu` → `ci pi yu'yu`); map a word to itself to turn a built-in entry off. A broken
  file never blocks speech; it is only logged.
