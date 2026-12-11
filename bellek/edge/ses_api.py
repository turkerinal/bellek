"""Yerel ses sunucusunun sağlık denetimi (yalnız 127.0.0.1). Ağ modülü çekirdekte yasaktır (D2); bu çağrı kenardadır."""
from __future__ import annotations

import json
import urllib.error
import urllib.request


def info(port: int) -> dict | None:
    """Sunucunun /health yanıtı (ok, loaded, idle_minutes…); sunucu kapalıysa None."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/health", timeout=2) as res:
            d = json.loads(res.read())
    except (OSError, ValueError, urllib.error.URLError):
        return None
    return d if isinstance(d, dict) and d.get("ok") is True else None


def health(port: int) -> bool:
    return info(port) is not None
