"""Ortak MCP için TOML ve YAML. Yalnız yeni tablolar eklenir, mevcut metin korunur."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile

try:
    import tomllib
except ImportError:  # Python 3.10
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None


def kok(home: Path | None, ad: str) -> Path:
    if home is None:
        env = os.environ.get(ad.upper() + "_HOME")
        if env and Path(env).is_absolute():
            return Path(env)
    return (home or Path.home()) / ("." + ad)


def _yaml(metin: str) -> dict:
    try:
        return json.loads(metin)
    except ValueError:
        # Hermes'in YAML yapılandırması için isteğe bağlı. Temel motor bağımsızdır.
        try:
            import yaml
        except ImportError:
            raise ValueError("Hermes YAML için PyYAML gerekli") from None
        try:
            return yaml.safe_load(metin)
        except yaml.YAMLError:
            raise ValueError("Hermes YAML okunamadı") from None


def coz(host: str, metin: str) -> dict:
    if host == "codex":
        if tomllib is None:
            raise ValueError("Codex TOML için Python 3.11+ veya tomli gerekli")
        veri = tomllib.loads(metin)
    elif host == "hermes":
        veri = _yaml(metin) if metin.strip() else {}
    else:
        veri = json.loads(metin) if metin.strip() else {}
    if not isinstance(veri, dict):
        raise ValueError("ayar nesne olmalı")
    return veri


def oku(host: str, yol: Path) -> dict | None:
    try:
        return coz(host, yol.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None


def _toml(v) -> str:
    if isinstance(v, dict):
        return "{ " + ", ".join(_toml(k) + " = " + _toml(x) for k, x in v.items()) + " }"
    return json.dumps(v, ensure_ascii=False).replace("\x7f", "\\u007f")


def genislet(host: str, eski: str, yeni: dict) -> str:
    veri = coz(host, eski)
    var = "mcp_servers" in veri
    if not isinstance(veri.get("mcp_servers", {}), dict):
        raise ValueError("mcp_servers geçersiz")
    sunucular = veri.setdefault("mcp_servers", {})
    if yeni.keys() & sunucular.keys():
        raise ValueError("ad zaten var")
    if host == "codex":
        sonuc = eski
        for ad, g in yeni.items():
            sonuc += f"\n[mcp_servers.{_toml(ad)}]\n"
            sonuc += "".join(f"{k} = {_toml(v)}\n" for k, v in g.items())
    elif not eski.strip() or eski.lstrip().startswith("{") and not var:
        sonuc = json.dumps({**veri, "mcp_servers": yeni}, indent=2) + "\n"
    else:
        # YAML bloklarına yalnız yeni satırlar ekle. Karmaşık yerleşimde tahmin yürütme.
        blok = re.search(r"(?m)^mcp_servers:[ \t]*(?:#[^\n]*)?\r?$", eski)
        if blok or not var:
            if not blok:
                eski += "\nmcp_servers:\n"
            pos = blok.end() if blok else len(eski) - 1
            girinti = re.search(r"(?m)^( +)[^ #\s]", eski[pos:]) if blok else None
            bos = girinti[1] if girinti else "  "
            satirlar = "".join("\n" + bos + json.dumps(k) + ": " + json.dumps(v, ensure_ascii=False)
                               for k, v in yeni.items())
            sonuc = eski[:pos] + satirlar + "\n" + eski[pos:]
        else:
            # JSON da geçerli YAML'dır.
            try:
                json.loads(eski)
            except ValueError:
                if not re.search(r"(?m)^mcp_servers:[ \t]*\{\}[ \t]*$", eski):
                    raise ValueError("desteklenmeyen YAML düzeni") from None
                sonuc = re.sub(r"(?m)^mcp_servers:[ \t]*\{\}[ \t]*$",
                               lambda _: "mcp_servers: " + json.dumps(yeni), eski)
            else:
                sonuc = json.dumps({**veri, "mcp_servers": {**sunucular, **yeni}}, indent=2) + "\n"
    sunucular.update(yeni)
    if coz(host, sonuc) != veri:
        raise ValueError("ekleme mevcut ayarları değiştiriyor")
    return sonuc


def kaydet(yol: Path, once: bytes | None, metin: str) -> None:
    """Aynı dizinde atomik değiştir. Okumadan sonra başka yazar varsa geri çekil."""
    hedef = yol.resolve()
    hedef.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=hedef.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(metin.encode("utf-8"))
        if (hedef.read_bytes() if hedef.exists() else None) != once:
            raise ValueError("ayar aynı anda değişti")
        os.replace(tmp, hedef)
    finally:
        Path(tmp).unlink(missing_ok=True)
