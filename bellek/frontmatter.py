"""Frontmatter: `---` çitleri arasında JSON.

JSON, YAML 1.2'nin alt kümesidir: Obsidian ve YAML okuyucuları dosyayı açar, biz ise
stdlib `json` ile ayrıştırırız (bağımlılık yok, belirsiz YAML tipi yok). Çıktı
`sort_keys` + sabit girinti ile deterministiktir: aynı kayıt → aynı bayt.
"""

from __future__ import annotations

import json


def _sabiti_reddet(adi: str):
    # NaN/Infinity geçerli JSON değildir (YAML/Obsidian okuyucuları açamaz).
    raise ValueError(f"geçersiz JSON sabiti: {adi}")

FENCE = "---"


class FrontmatterError(ValueError):
    pass


def dump(meta: dict, body: str) -> str:
    head = json.dumps(meta, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
    body = body.rstrip("\n")
    return f"{FENCE}\n{head}\n{FENCE}\n\n{body}\n" if body else f"{FENCE}\n{head}\n{FENCE}\n"


def parse(text: str) -> tuple[dict, str]:
    if text[:1] == "\ufeff":
        text = text[1:]
    lines = text.split("\n")
    if not lines or lines[0].strip() != FENCE:
        raise FrontmatterError("frontmatter yok (ilk satır '---' değil)")
    for i in range(1, len(lines)):
        if lines[i].strip() == FENCE:
            raw = "\n".join(lines[1:i])
            body = "\n".join(lines[i + 1:]).lstrip("\n")
            break
    else:
        raise FrontmatterError("frontmatter kapanmamış")
    try:
        meta = json.loads(raw, parse_constant=_sabiti_reddet) if raw.strip() else {}
    except ValueError as e:  # JSONDecodeError de ValueError'dır
        raise FrontmatterError(f"frontmatter JSON değil: {e}") from None
    if not isinstance(meta, dict):
        raise FrontmatterError("frontmatter bir nesne değil")
    return meta, body
