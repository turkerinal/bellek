"""EMA Lightning (Türkçe TTS) için OpenAI uyumlu yerel sunucu: POST /v1/audio/speech (S-84, S-104).

`bellek ses kur` bu dosyayı ses sanal ortamının yanına kopyalar ve ORADAKİ Python ile çalıştırır
(torch/ema_lightning yalnız o ortamdadır; bellek çekirdeği bunları içe aktarmaz). Yalnız 127.0.0.1 dinler.
İstek: {"input": metin, "speed": 0.25-4, "response_format": "mp3"|"wav"}; model ve ses alanları yok sayılır
(tek ses). OpenChamber "Özel (OpenAI uyumlu)" sağlayıcısı bu biçimi gönderir.

Bellek (S-104): torch + model ~0,35 GB RAM tutar. Bu yüzden sunucu süreci hafif kalır; sesi ayrı bir
`--worker` süreci üretir. Model ilk ses isteğinde yüklenir (çalışan süreç açar); son istekten sonra
`--idle-minutes` (varsayılan 120 dk) boyunca istek gelmezse çalışan süreç kapatılır ve RAM geri verilir.
Sonraki ilk istek çalışanı yeniden açar, yanıtlar ve iki saatlik süre baştan başlar. Sağlık/model uçları
modeli YÜKLEMEZ.
"""
from __future__ import annotations

import argparse
import gc
import io
import json
import os
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL_ID = "ema-lightning"
VOICE = "ema"
MAX_CHARS = 5000
MAX_BODY = 64 * 1024
IDLE_SECONDS = 120 * 60  # son kullanımdan sonra model çalışanının yaşama süresi
IDLE_TICK = 60           # boşta denetiminin uyanma aralığı (sn)
WORKER_CMD = None        # testler sahte bir çalışan komutu verir; None = bu dosya --worker

_worker = None
_lock = threading.RLock()  # çalışan yaşamı + sentez: model, istek sürerken kapatılmaz
_last_used = 0.0
_idle_s = IDLE_SECONDS
_idle_stop = threading.Event()


class WorkerError(RuntimeError):
    """Çalışan isteği işlerken hata bildirdi (çalışan ayakta; istek 500 döner)."""


class WorkerGone(Exception):
    """Çalışanla bağlantı koptu (çöktü/kapandı); bir kez yeniden açılıp istek yinelenir."""


def clamp_speed(value) -> float:
    try:
        return min(4.0, max(0.25, float(value)))
    except (TypeError, ValueError):
        return 1.0


def pick_format(value) -> str:
    return "mp3" if str(value or "mp3").lower() == "mp3" else "wav"


def encode(audio, rate: int, fmt: str) -> tuple[bytes, str]:
    import soundfile as sf
    buf = io.BytesIO()
    if fmt == "mp3":
        sf.write(buf, audio, rate, format="MP3")
        return buf.getvalue(), "audio/mpeg"
    sf.write(buf, audio, rate, format="WAV", subtype="PCM_16")
    return buf.getvalue(), "audio/wav"


def _read_exact(stream, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = stream.read(n - len(buf))
        if not chunk:
            raise EOFError("çalışan kapandı")
        buf += chunk
    return buf


def _worker_command() -> list[str]:
    if WORKER_CMD:
        return list(WORKER_CMD)
    return [sys.executable, "-I", os.path.abspath(__file__), "--worker"]


def worker_alive() -> bool:
    return _worker is not None and _worker.poll() is None


def ensure_worker():
    """Model çalışanını (yeniden) açar; zaten açıksa aynı süreci döndürür."""
    global _worker, _last_used
    with _lock:
        if worker_alive():
            return _worker
        if _worker is not None:  # ölmüş süreci topla
            _worker = None
        t0 = time.time()
        _worker = subprocess.Popen(_worker_command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        _last_used = time.time()
        print(f"[bellek-ses] model çalışanı açıldı (pid {_worker.pid}, {time.time() - t0:.2f} sn)", flush=True)
        return _worker


def stop_worker(reason: str = "boşta kaldığı için ") -> bool:
    """Model çalışanını kapatır, RAM'i geri verir; açık değilse False. Sentez sürerken çağrılırsa bitmesini bekler."""
    global _worker
    with _lock:
        p, _worker = _worker, None
        if p is None:
            return False
        try:
            if p.stdin:
                p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
        for stream in (p.stdout,):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        gc.collect()
        _trim_heap()
        print(f"[bellek-ses] model çalışanı (pid {p.pid}) kapatıldı: {reason}RAM'e geri verildi", flush=True)
        return True


def _trim_heap() -> None:
    """glibc boşalan arena'ları tutabilir; işletim sistemine geri ver."""
    try:
        import ctypes
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass


def _worker_call(p, payload: dict) -> tuple[bytes, str, float]:
    """Çalışana tek istek gönderir: 4 bayt uzunluk + JSON; yanıt 4 bayt başlık + JSON başlık + 4 bayt + gövde."""
    try:
        raw = json.dumps(payload).encode()
        p.stdin.write(struct.pack(">I", len(raw)) + raw)
        p.stdin.flush()
        size = struct.unpack(">I", _read_exact(p.stdout, 4))[0]
        hdr = json.loads(_read_exact(p.stdout, size))
        if not isinstance(hdr, dict):
            raise WorkerGone("bozuk yanıt başlığı")
        n = struct.unpack(">I", _read_exact(p.stdout, 4))[0]
        body = _read_exact(p.stdout, n)  # hata yanıtında gövde boştur; çerçeve her durumda tüketilir
        if hdr.get("ok") is not True:
            raise WorkerError(str(hdr.get("error") or "çalışan bilinmeyen hata bildirdi"))
        return body, str(hdr.get("ctype") or "audio/mpeg"), float(hdr.get("duration") or 0.0)
    except (OSError, EOFError, ValueError, struct.error) as e:
        raise WorkerGone(repr(e)) from e


def synthesize(text: str, speed: float, fmt: str) -> tuple[bytes, str, float]:
    """Sesi üretir; çalışan koptuysa bir kez yeniden açar (ilk istek modeli burada yükler)."""
    global _last_used
    payload = {"input": text, "speed": speed, "response_format": fmt}
    for attempt in (1, 2):
        p = ensure_worker()
        try:
            result = _worker_call(p, payload)
            _last_used = time.time()  # iki saatlik boşta süresi son kullanımdan başlar
            return result
        except WorkerGone as e:
            stop_worker("çöktüğü için ")
            if attempt == 2:
                raise RuntimeError(f"ses çalışanı yanıt vermedi: {e}") from e
    raise RuntimeError("ulaşılamaz")  # pragma: no cover


def maybe_unload(now: float | None = None, idle_s: int | None = None) -> bool:
    """Son kullanımdan bu yana `idle_s` geçtiyse model çalışanını kapatır (saat verilebilir; test içindir)."""
    now = time.time() if now is None else now
    idle_s = _idle_s if idle_s is None else idle_s
    with _lock:
        if not worker_alive() or _last_used <= 0 or now - _last_used < idle_s:
            return False
        return stop_worker(f"{int(idle_s // 60)} dk boşta kaldığı için ")


def status(now: float | None = None) -> dict:
    """Sağlık yanıtı; modeli yüklemez. `idle_minutes_left` model yüklüyken kalan süredir."""
    now = time.time() if now is None else now
    with _lock:
        loaded = worker_alive()
        d = {"ok": True, "model": MODEL_ID, "loaded": loaded, "idle_minutes": int(_idle_s // 60)}
        if loaded and _last_used > 0:
            d["idle_minutes_left"] = max(0, round((_idle_s - (now - _last_used)) / 60))
        return d


def _idle_wait(idle_s: int, now: float) -> float:
    """Bir sonraki boşta denetimine kadar beklenecek süre: model yüklüyse tam son kullanım + süre anı hedeflenir."""
    if worker_alive() and _last_used > 0:
        return max(1.0, min(float(IDLE_TICK), float(idle_s), _last_used + idle_s - now))
    return float(min(IDLE_TICK, max(1, idle_s)))


def _idle_loop(idle_s: int) -> None:
    while True:
        with _lock:
            wait = _idle_wait(idle_s, time.time())
        if _idle_stop.wait(wait):
            return
        try:
            maybe_unload(idle_s=idle_s)  # süresi dolmuşsa kapatır
            if _worker is not None and _worker.poll() is not None:
                stop_worker("çöktüğü için ")  # artık süreci topla
        except Exception as e:  # noqa: BLE001 — denetim işi sunucuyu düşürmesin
            print("[bellek-ses] boşta denetimi hatası:", repr(e), flush=True)


def start_idle_watch(idle_s: int = IDLE_SECONDS) -> threading.Thread:
    """Arka planda boşta kapanma denetimini başlatır (daemon; süreç bitince kendiliğinden durur)."""
    global _idle_s
    _idle_s = int(idle_s)
    _idle_stop.clear()
    t = threading.Thread(target=_idle_loop, args=(_idle_s,), name="bellek-ses-bosta", daemon=True)
    t.start()
    return t


def stop_idle_watch() -> None:
    _idle_stop.set()


def worker_main() -> None:
    """Model çalışanı: stdin'den istek okur, üretilen sesi stdout'a yazar (yalnız ana süreç açar)."""
    from ema_lightning import EMA
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    tts = EMA()
    print(f"[bellek-ses] çalışan hazır (pid {os.getpid()})", file=sys.stderr, flush=True)
    while True:
        try:
            size = struct.unpack(">I", _read_exact(inp, 4))[0]
            req = json.loads(_read_exact(inp, size) or b"{}")
        except (EOFError, OSError):
            return  # ana süreç kapandı: çık
        try:
            speech = tts.say(str(req.get("input", "")), speed=clamp_speed(req.get("speed", 1.0)))
            body, ctype = encode(speech.audio, speech.sample_rate, pick_format(req.get("response_format")))
            hdr = {"ok": True, "ctype": ctype, "n": len(body), "duration": round(speech.duration, 2)}
        except Exception as e:  # noqa: BLE001 — çalışan ayakta kalsın, hatayı ana sürece bildir
            body = b""
            hdr = {"ok": False, "error": str(e)}
        raw = json.dumps(hdr).encode()
        try:
            out.write(struct.pack(">I", len(raw)) + raw + struct.pack(">I", len(body)) + body)
            out.flush()
        except OSError:
            return


class Handler(BaseHTTPRequestHandler):
    server_version = "bellek-ses/1"

    def _json(self, code: int, obj) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = self.path.split("?")[0].rstrip("/")
        if path in ("/v1/models", "/models"):
            return self._json(200, {"object": "list", "data": [{"id": MODEL_ID, "object": "model", "owned_by": "local"}]})
        if path in ("/v1/audio/voices", "/audio/voices", "/v1/voices"):
            return self._json(200, {"voices": [{"id": VOICE, "name": VOICE}]})
        if path in ("", "/health"):
            return self._json(200, status())
        self._json(404, {"error": {"message": "bulunamadı"}})

    def do_POST(self) -> None:
        if self.path.split("?")[0].rstrip("/") not in ("/v1/audio/speech", "/audio/speech"):
            return self._json(404, {"error": {"message": "bulunamadı"}})
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > MAX_BODY:
                return self._json(413, {"error": {"message": "istek çok büyük"}})
            req = json.loads(self.rfile.read(n) or b"{}")
            text = str(req.get("input", "")).strip()[:MAX_CHARS]
            if not text:
                return self._json(400, {"error": {"message": "input boş"}})
            t0 = time.time()
            with _lock:
                body, ctype, duration = synthesize(text, clamp_speed(req.get("speed", 1.0)), pick_format(req.get("response_format")))
            print(f"[bellek-ses] {len(text)} karakter, {duration:.1f} sn ses, {time.time() - t0:.2f} sn", flush=True)
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except Exception as e:  # noqa: BLE001 — istemciye hata gövdesi dön, sunucu ayakta kalsın
            print("[bellek-ses] hata:", repr(e), flush=True)
            self._json(500, {"error": {"message": str(e)}})

    def log_message(self, *a) -> None:
        pass


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8890)
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--idle-minutes", type=int, default=IDLE_SECONDS // 60,
                    help="son istekten sonra modelin RAM'de kalma süresi; 0 = hiç kapatma")
    args = ap.parse_args()
    if args.worker:
        worker_main()
        return
    if args.idle_minutes > 0:
        start_idle_watch(args.idle_minutes * 60)
    print(f"[bellek-ses] hazır: http://127.0.0.1:{args.port}/v1 "
          f"(model ilk istekte yüklenir; {args.idle_minutes} dk boşta kalınca RAM'den atılır)", flush=True)
    try:
        ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
    finally:
        stop_worker("sunucu kapandığı için ")


if __name__ == "__main__":
    main()
