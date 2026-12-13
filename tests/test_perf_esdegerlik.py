"""Hız iyileştirmelerinin sonucu değiştirmediğini sabitler (büyük kasa ölçümü, scripts/perf_buyuk_kasa.py).

- `textnorm._fold_tr_hesap` ASCII hızlı yolu, hızlı yolsuz başvuru uygulamasıyla birebir aynı çıktıyı verir.
- `similar._kume` önbelleği `textnorm.term_set` ile aynı kümeyi döndürür.
"""

import json
import random
import unicodedata
import unittest
from pathlib import Path

from bellek import similar, textnorm

FIX = Path(__file__).resolve().parent / "fixtures"


def _fold_basvuru(text: str) -> str:
    t = text
    for _ in range(3):
        t = t.translate(textnorm._TR_MAP).casefold()
        t = unicodedata.normalize("NFKD", t)
        t = "".join(ch for ch in t if ch in textnorm._ABUGIDA_ISARET or not unicodedata.combining(ch))
        if t.casefold() == t and t.translate(textnorm._TR_MAP) == t:
            break
    return unicodedata.normalize("NFC", t)


def _ornekler() -> list[str]:
    out = [textnorm._PARMAK_IZI_ORNEK, "", "ASCII ONLY", "İstanbul IŞIK ılık", "𝐒𝐞𝐫𝐯𝐞𝐫 ℂ ﬁ Straße",
           "café naïve Ångström", "東京都 서울특별시 ภาษาไทย हिन्दी العربية Ελληνικά", "ⅫⅣ ① ＡＢＣ", "Ⓢⓔⓡ"]
    for name in ("tr_corpus.json", "tr_cases.json"):
        d = json.loads((FIX / name).read_text(encoding="utf-8"))
        for n in d.get("notes", []) + d.get("cases", []):
            for k in ("text", "body", "query", "body_insert"):
                if isinstance(n.get(k), str):
                    out.append(n[k])
    rnd = random.Random(7)
    havuz = [chr(c) for c in list(range(0x20, 0x250)) + list(range(0x1d400, 0x1d4ff)) + list(range(0x2100, 0x2190))
             + list(range(0xff01, 0xff5e)) + list(range(0x0900, 0x097f))]
    for _ in range(3000):
        out.append("".join(rnd.choice(havuz) for _ in range(rnd.randint(1, 24))))
    return out


class FoldHizliYol(unittest.TestCase):
    def test_basvuru_ile_ayni(self):
        for t in _ornekler():
            self.assertEqual(textnorm._fold_tr_hesap(t), _fold_basvuru(t), repr(t))


class KumeOnbellek(unittest.TestCase):
    def test_term_set_ile_ayni(self):
        for t in _ornekler()[:800]:
            self.assertEqual(set(similar._kume(t)), textnorm.term_set(t), repr(t))
