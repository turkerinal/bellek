"""Cihaz tercihi ek olmadan da saklanır. Ayar işlemleri motorun kendi ekine gider."""

from __future__ import annotations

import json
import os
from pathlib import Path

EK_YOK_METNI = "OpenChamber ayar eki (bellek.ekler.openchamber) bu kurulumda yok."


def _yukle():
    try:
        from .ekler.openchamber import ayar
    except ModuleNotFoundError as e:
        if e.name in ("bellek.ekler", "bellek.ekler.openchamber"):
            return None
        raise
    return ayar


def ek_var_mi() -> bool:
    return _yukle() is not None


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def durum_yolu(cfg: Path | None = None) -> Path:
    return (cfg or config_dir()) / "bellek" / "openchamber.json"


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def oto_durum(cfg: Path | None = None) -> dict:
    return _load(durum_yolu(cfg))


def _oto_yaz(st: dict, cfg: Path | None = None) -> None:
    p = durum_yolu(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def otomatik_kapali(cfg: Path | None = None) -> bool:
    return os.environ.get("BELLEK_OPENCHAMBER", "").strip() == "0" or oto_durum(cfg).get("otomatik") is False


def tercih_kaydet(otomatik: bool, cfg: Path | None = None) -> None:
    st = oto_durum(cfg)
    st["otomatik"] = otomatik
    if otomatik:
        st.pop("son", None)  # sonraki oturumda hemen dene
    _oto_yaz(st, cfg)


def oto_kur(cfg: Path | None = None, now: str = "", zorla: bool = False, put=None) -> dict:
    ek = _yukle()
    if ek is None:
        return {"ok": True, "ek_yok": True}
    return ek.oto_kur(cfg, now=now, zorla=zorla, put=put)


def oto_metin(res: dict) -> str:
    ek = _yukle()
    return ek.oto_metin(res) if ek else ""


def __getattr__(name: str):
    """Eski bellek.openchamber çağrılarını eki gerektiğinde yükleyerek koru."""
    if not name.startswith("__"):
        ek = _yukle()
        if ek is not None:
            return getattr(ek, name)
    raise AttributeError(name)
