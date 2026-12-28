"""Arayüzden bağımsız soru katmanı: soru aracı olmayan başsız ajan, kullanıcıya soracağını tur sonunda yapılı verir.

Ajan yanıtını bir `bellek-soru` bloğuyla bitirir; devir (`devret`), kutu işi (`kutu`) ve yönlendirici bu tek
ayrıştırıcıyı kullanır. Soru hangi arayüzde gösterilirse gösterilsin yanıtı yalnız kullanıcı verir ve aynı oturuma
(`--devam`) yeni mesaj olarak döner. Blok yalnız veridir: hiçbir komut ya da izin taşımaz.
"""

from __future__ import annotations

import json
import re

SORU_AZAMI = 4
SECENEK_AZAMI = 8
METIN_AZAMI = 500
SECENEK_METIN_AZAMI = 100

# Modele giden yönerge İngilizcedir (S-73); soru ve seçenekler kullanıcının dilinde yazılır.
YONERGE = (
    "If you cannot continue without a decision only the user can make, do not guess and do not answer it yourself: "
    "stop and END your reply with exactly this block (valid JSON, in the user's language, 1-4 questions, 0-8 short "
    "options each):\n"
    "```bellek-soru\n"
    '{"sorular": [{"soru": "…", "secenekler": ["…", "…"], "coklu": false}]}\n'
    "```\n"
    "The user's answer arrives as the next message of this same session."
)

_BLOK = re.compile(r"(?:^|\r?\n)```bellek-soru[ \t]*\r?\n(?P<govde>(?:(?!```bellek-soru).)*?)\r?\n[ \t]*```[ \t]*\s*\Z", re.S)


def dogrula(v) -> list[dict]:
    """Biçimi tutan soru listesi; tek bir öğe bile bozuksa boş liste (yarım soru sorulmaz)."""
    if not isinstance(v, list) or not 0 < len(v) <= SORU_AZAMI:
        return []
    sonuc = []
    for s in v:
        if not isinstance(s, dict):
            return []
        soru, secenekler = s.get("soru"), s.get("secenekler") or []
        if not isinstance(soru, str) or not soru.strip() or len(soru) > METIN_AZAMI:
            return []
        if not isinstance(secenekler, list) or len(secenekler) > SECENEK_AZAMI or not all(
                isinstance(x, str) and x.strip() and len(x) <= SECENEK_METIN_AZAMI for x in secenekler):
            return []
        adlar = list(dict.fromkeys(x.strip() for x in secenekler))
        sonuc.append({"soru": soru.strip(), "secenekler": adlar, "coklu": bool(s.get("coklu")) and bool(adlar)})
    return sonuc


def ayikla(metin: str) -> tuple[str, list[dict]]:
    """(bloksuz metin, sorular). Blok yanıtın SONUNDA değilse ya da bozuksa metin olduğu gibi kalır."""
    metin = metin or ""
    m = _BLOK.search(metin)
    if not m:
        return metin, []
    try:
        v = json.loads(m["govde"])
    except ValueError:
        return metin, []
    sorular = dogrula(v.get("sorular") if isinstance(v, dict) else None)
    if not sorular:
        return metin, []
    return metin[:m.start()].rstrip(), sorular


def metne(sorular: list[dict]) -> str:
    """Düğmesi olmayan yüzeyler için numaralı düz metin."""
    satirlar = ["Sizin kararınız bekleniyor:"]
    for i, s in enumerate(sorular, 1):
        satirlar.append(f"{i}) {s['soru']}" + (" (birden çok seçilebilir)" if s.get("coklu") else ""))
        satirlar += [f"   - {x}" for x in s.get("secenekler") or []]
    return "\n".join(satirlar)
