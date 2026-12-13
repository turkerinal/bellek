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


class YolEsdegerlik(unittest.TestCase):
    """`index.rel_posix` ve `index._disk_rels`, eski `relative_to`/`resolve` ifadeleriyle aynı sonucu verir;
    sembolik bağlı dosya ve ara dizin dahil."""

    def test_disk_rels_ve_note_paths(self):
        import os
        import tempfile
        from bellek import index

        with tempfile.TemporaryDirectory() as td:
            kok = Path(td) / "kasa"
            nd = kok / "notes" / "2026" / "11"
            nd.mkdir(parents=True)
            (nd / "a.md").write_text("x", encoding="utf-8")
            (kok / "notes" / "2026" / ".gizli").mkdir()
            (kok / "notes" / "2026" / ".gizli" / "g.md").write_text("x", encoding="utf-8")
            (kok / "notes" / ".dot.md").write_text("x", encoding="utf-8")
            dis = Path(td) / "dis"
            (dis / "alt").mkdir(parents=True)
            (dis / "alt" / "b.md").write_text("x", encoding="utf-8")
            (kok / "notes" / "baska").mkdir()
            (kok / "notes" / "baska" / "c.md").write_text("x", encoding="utf-8")
            bagli = True
            try:
                os.symlink(nd / "a.md", kok / "notes" / "baska" / "bag.md")
                os.symlink(dis / "alt", kok / "notes" / "dizinbag", target_is_directory=True)
            except (OSError, NotImplementedError):
                bagli = False
            d = kok / "notes"
            eski_paths = sorted(p for p in d.rglob("*.md") if not any(part.startswith(".") for part in p.relative_to(d).parts))
            yeni_paths = index.note_paths(kok)
            self.assertEqual(yeni_paths, eski_paths)
            for p in yeni_paths:
                self.assertEqual(index.rel_posix(p, kok), p.relative_to(kok).as_posix())
            eski = {}
            hata_eski = hata_yeni = None
            try:
                eski = {p.resolve().relative_to(kok.resolve()).as_posix(): p for p in eski_paths}
            except ValueError as e:
                hata_eski = type(e)
            try:
                yeni = index._disk_rels(kok, yeni_paths)
            except ValueError as e:
                hata_yeni = type(e)
                yeni = {}
            self.assertEqual(hata_yeni, hata_eski)
            self.assertEqual(yeni, eski)
            if bagli:
                self.assertIn("notes/2026/11/a.md", yeni)
