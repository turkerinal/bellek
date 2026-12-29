"""models.dev'in herkese açık model listesi (S-208). Ağ modülü çekirdekte ve kancada yasaktır (D2); bu tek GET kenardadır,
yalnız ayrık model taramasında haftada en çok bir kez koşar. İstek kullanıcıyla ya da cihazla ilgili hiçbir şey taşımaz."""

from __future__ import annotations

import json
import urllib.request

URL = "https://models.dev/api.json"
TAVAN = 64 << 20


def indir() -> dict:
    req = urllib.request.Request(URL, headers={"User-Agent": "bellek", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        ham = r.read(TAVAN + 1)
    if len(ham) > TAVAN:
        raise ValueError("fiyat listesi beklenenden büyük")
    return json.loads(ham)
