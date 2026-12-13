"""bellek Hermes eklentisi (`<vault>/.hermes/plugins/bellek/__init__.py`).

Hermes `register(ctx)` çağırır; `pre_llm_call` ilk turda oturum kartını, sonraki turlarda
mesajla ilgili kayıtları `{"context": ...}` olarak döndürür; `on_session_finalize`
SessionEnd'i tetikler. Kanca ayrı süreçtir (Hermes'in sürecine motor import edilmez);
her hata bağlamsız tura düşer ve Python tarafında sayılır. Vault: BELLEK_VAULT ya da
bu dosyanın konumu (`<vault>/.hermes/plugins/bellek/`).
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

VAULT = Path(os.environ.get("BELLEK_VAULT") or Path(__file__).resolve().parents[3])
LAUNCHER = VAULT / ".bellek" / "motor" / "bin" / "bellek"
TIMEOUT = 6


def _silenced() -> bool:
    return os.environ.get("BELLEK_KANCA") == "0"


def _run(payload: dict) -> str:
    if _silenced():
        return ""
    try:
        r = subprocess.run([os.environ.get("BELLEK_PYTHON") or sys.executable, str(LAUNCHER), "hook", "--host", "hermes",
                            "--vault", str(VAULT)], input=json.dumps(payload, ensure_ascii=False), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=TIMEOUT)
        out = json.loads(r.stdout or "{}")
        if not isinstance(out, dict):
            return ""
        ctx = (out.get("hookSpecificOutput") or {}).get("additionalContext")
        return ctx if isinstance(ctx, str) else ""  # bozuk çıktı Hermes turunu düşürmesin (join TypeError)
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return ""


def make_hooks():
    seen: set[str] = set()
    lock = threading.Lock()

    def before(**kw):
        if _silenced():
            return None
        sid = kw.get("session_id")
        if not isinstance(sid, str) or not sid:
            return None
        with lock:
            first = bool(kw.get("is_first_turn")) or sid not in seen
            seen.add(sid)
        prompt = kw.get("user_message") if isinstance(kw.get("user_message"), str) else ""
        parts = []
        if first:
            parts.append(_run({"hook_event_name": "SessionStart", "session_id": sid, "cwd": str(VAULT)}))
        parts.append(_run({"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": prompt, "cwd": str(VAULT)}))
        text = "\n\n".join(p for p in parts if p)
        return {"context": text} if text else None

    def finalize(**kw):
        if _silenced():
            return None
        sid = kw.get("session_id")
        if isinstance(sid, str) and sid:
            with lock:
                seen.discard(sid)
            _run({"hook_event_name": "SessionEnd", "session_id": sid, "cwd": str(VAULT)})
        return None

    return {"pre_llm_call": before, "on_session_finalize": finalize}


def register(ctx):
    if _silenced() or not LAUNCHER.is_file():
        return  # vault yoksa ya da BELLEK_KANCA=0 iken Hermes tamamen kullanılabilir kalır
    for name, fn in make_hooks().items():
        ctx.register_hook(name, fn)
