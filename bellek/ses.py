"""İsteğe bağlı Türkçe seslendirme (EMA Lightning) — kurulum yardımcıları (S-84). Yalnız standart kütüphane.

Sunucu (`edge/ses_sunucu.py`) ayrı sanal ortamda çalışır; bellek çekirdeği torch içe aktarmaz. Ayar cihaz düzeyindedir
(vault'ta değil): `~/.config/bellek/ses.json`. Sistem Python'una ve köke paket kurulmaz; servis `systemd --user`'dır.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

PORT = 8890
SERVICE = "ema-tts.service"
MODEL = "ema-lightning"
VOICE = "ema"
TORCH_INDEX = "https://download.pytorch.org/whl/cpu"  # CPU derlemesi: ~0,2 GB indirme, GPU'ya ihtiyaç yok
# normalizer-tr: EMA'nın metin normalleştiricisi (ema-lightning yalnız >=0.6 ister). 0.9.0 sıra sayılarını kendisi
# okur; `bellek ses kur` yeniden çalışınca eski kurulum da yükselir (S-123 telaffuz katmanı).
PIP_PACKAGES = ("ema-lightning", "normalizer-tr>=0.9.0", "soundfile")


def _xdg(var: str, default: str) -> Path:
    v = os.environ.get(var, "")
    return Path(v) if v and os.path.isabs(v) else Path.home() / default


def config_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "ses.json"


def data_dir() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share") / "bellek" / "ses"


def unit_path() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "systemd" / "user" / SERVICE


def load_config() -> dict | None:
    try:
        cfg = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return cfg if isinstance(cfg, dict) and cfg.get("enabled") is True else None


def install_steps(vpy: str) -> list[list[str]]:
    pip = [vpy, "-m", "pip", "--disable-pip-version-check", "install", "-q"]
    return [pip + ["torch", "--index-url", TORCH_INDEX], pip + list(PIP_PACKAGES)]


def _systemd_unit_arg(s: str) -> str:
    s = s.replace("%", "%%")
    if not any(c in s for c in ' \t"\'\\'):
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def unit_text(vpy: str, server: str, port: int, *, hata_bildir: bool = False) -> str:
    on_fail = "OnFailure=hata-bildir@%n.service\n" if hata_bildir else ""
    return ("[Unit]\nDescription=EMA Lightning Türkçe TTS (bellek ses, OpenAI uyumlu, yalnız 127.0.0.1)\n"
            f"{on_fail}\n"
            f"[Service]\nExecStart={_systemd_unit_arg(vpy)} -I {_systemd_unit_arg(server)} --port {int(port)}\n"
            "Restart=on-failure\nNice=5\n\n"
            "[Install]\nWantedBy=default.target\n")


def openchamber_fields(port: int) -> dict:
    """OpenChamber → Ayarlar → Ses → Özel (OpenAI uyumlu) alanları (oynatma ayarı arayüzün yerel deposundadır)."""
    return {"Sağlayıcı": "Özel (OpenAI uyumlu)", "Sunucu URL": f"http://127.0.0.1:{int(port)}/v1",
            "TTS modeli": MODEL, "Ses": VOICE}
