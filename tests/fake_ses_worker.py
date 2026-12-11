"""Testler için sahte ses çalışanı (S-104): torch/model olmadan çerçeve protokolünü konuşur.

Gerçek çalışan `bellek/edge/ses_sunucu.py --worker`dır; bu dosya protokolü bağımsız uygular ki testler
süreç yönetimini ve çerçeveyi gerçek bir alt süreçle sınasın. `input` "BOZUK" ise hata bildirir.
"""
import json
import struct
import sys


def read_exact(n):
    buf = b""
    while len(buf) < n:
        chunk = sys.stdin.buffer.read(n - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def main():
    inp, out = sys.stdin.buffer, sys.stdout.buffer
    while True:
        raw = read_exact(4)
        if raw is None:
            return
        body = read_exact(struct.unpack(">I", raw)[0])
        if body is None:
            return
        req = json.loads(body or b"{}")
        if str(req.get("input", "")) == "BOZUK":
            hdr = {"ok": False, "error": "bozuk"}
            audio = b""
        else:
            fmt = "mp3" if str(req.get("response_format") or "mp3").lower() == "mp3" else "wav"
            audio = f"AUDIO-{fmt}".encode()
            hdr = {"ok": True, "ctype": "audio/x-test", "n": len(audio), "duration": 1.0}
        raw_hdr = json.dumps(hdr).encode()
        out.write(struct.pack(">I", len(raw_hdr)) + raw_hdr + struct.pack(">I", len(audio)) + audio)
        out.flush()


if __name__ == "__main__":
    main()
