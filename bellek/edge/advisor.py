"""İsteğe bağlı danışman: `bellek advise`.

OpenAI uyumlu bir `/chat/completions` uç noktasına bir öneriyi ya da iddiayı, dayandığı
birebir alıntılarla birlikte gönderir ve TAVSİYE döndürür. **Hiçbir koşulda yazmaz,
onaylamaz, süpersede etmez** — çıktısı yalnız gösterilir; karar insanda ya da deterministik kapıda.

Varsayılan KAPALI. Yapılandırma `~/.config/bellek/advisor.json`:
  {"base_url": "https://.../v1", "model": "...", "api_key_env": "ORTAM_DEĞİŞKENİ_ADI"}
Anahtar dosyaya yazılmaz; yalnız ortam değişkeninden okunur. Gönderilen içerik `<private>`
ayıklanmış ve `visibility=private` kayıtları içermez.
"""

from __future__ import annotations

import http.client
import json
import os
import urllib.request
from pathlib import Path

from .. import llm, textnorm

_OPENER = urllib.request.build_opener(llm.NoRedirect)

SYSTEM = ("Sen bir hafıza denetçisisin. Sana bir iddia ve dayandığı birebir alıntılar verilir. "
          "Yalnız şu JSON'u döndür: {\"verdict\": \"supported|unsupported|unclear\", \"reason\": \"tek cümle\"}. "
          "Alıntıda olmayanı varsayma.")


def config_path() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bellek" / "advisor.json"


def load_config() -> dict | None:
    p = config_path()
    if not p.exists():
        return None
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except ValueError as e:
        raise ValueError(f"advisor.json geçerli JSON değil: {e}") from None
    if not isinstance(cfg, dict):
        raise ValueError("advisor.json bir JSON nesnesi olmalı")
    for k in ("base_url", "model", "api_key_env"):
        if not isinstance(cfg.get(k), str) or not cfg[k]:
            raise ValueError(f"advisor.json: {k} eksik")
    return cfg


def advise(claim: str, quotes: list[str], cfg: dict | None = None, timeout: float = 30.0) -> dict:
    cfg = cfg or load_config()
    if not cfg:
        return {"status": "disabled", "hint": f"{config_path()} yok; danışman kapalı"}
    key = os.environ.get(cfg["api_key_env"], "")
    if not key:
        return {"status": "disabled", "hint": f"ortam değişkeni {cfg['api_key_env']} boş"}
    claim, _ = textnorm.strip_private(claim)
    quotes = [textnorm.strip_private(q)[0] for q in quotes][:8]
    body = {"model": cfg["model"], "temperature": 0,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": json.dumps({"claim": claim, "quotes": quotes}, ensure_ascii=False)}]}
    if not llm.base_guvenli(cfg["base_url"]):  # G-06: anahtar düz metin ya da başka şemaya gitmez
        return {"status": "error", "error": "base_url https:// olmalı (düz http:// yalnız 127.0.0.1/localhost için)"}
    req = urllib.request.Request(cfg["base_url"].rstrip("/") + "/chat/completions", data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"})
    try:
        with _OPENER.open(req, timeout=timeout) as r:  # yönlendirme takip edilmez (Authorization sızmasın)
            data = json.loads(r.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]
    except (OSError, ValueError, KeyError, IndexError, TypeError, AttributeError, http.client.HTTPException) as e:
        return {"status": "error", "error": f"{type(e).__name__}: {e}"}
    if not isinstance(text, str):  # içerik null (ret/araç çağrısı) ya da metin değil
        return {"status": "unparsed", "raw": str(text)[:500]}
    try:
        verdict = json.loads(text[text.find("{"): text.rfind("}") + 1])
    except ValueError:
        return {"status": "unparsed", "raw": text[:500]}
    if verdict.get("verdict") not in ("supported", "unsupported", "unclear"):
        return {"status": "unparsed", "raw": text[:500]}
    return {"status": "advice", "advisory_only": True, **verdict}
