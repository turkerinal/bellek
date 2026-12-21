"""Sorgu terimlerini genişletme, konu ve ölçü birimi ayırma."""

from __future__ import annotations

import re

from .. import textnorm


_IN_CHUNK = 500  # tek IN listesindeki en çok parametre (SQLite < 3.32 varsayılan sınırı 999)


def _chunks(items: list, n: int = _IN_CHUNK):
    for i in range(0, len(items), n):
        yield items[i:i + n]


_GENISLET_TOPLU_ESIK = 64  # bu kadar terimden çoğunda sözlük bir kez okunur (terim başına 2 sorgu yerine)


def _expand_unknown(conn, terms: list[str]) -> list[str]:
    """Sözlükte hiç geçmeyen terim için önek genişletmesi (kök budayıcının kaçırdığı biçimler).
    Çok terimde (dev istem: on binlerce) sözlük tek sorguyla okunur ve önek aralığı ikili aramayla bulunur;
    seçim kuralı tekil yolla aynıdır: aralıktaki en sık terim, eşitlikte alfabetik ilk."""
    if len(terms) <= _GENISLET_TOPLU_ESIK:
        return _expand_unknown_tekil(conn, terms)
    import bisect
    rows = conn.execute("SELECT term, COUNT(*) c FROM terms GROUP BY term").fetchall()
    # Python str sırası = kod noktası sırası = SQLite BINARY (UTF-8 bayt) sırası; aralık sınırı tekil yolla aynı.
    vocab = sorted((r[0], r[1]) for r in rows)
    keys = [k for k, _ in vocab]
    known = set(keys)
    cache: dict[str, str] = {}
    out = []
    for t in terms:
        if t in known or len(t) < 4:
            out.append(t)
            continue
        if t not in cache:
            lo = bisect.bisect_left(keys, t)
            hi = bisect.bisect_left(keys, t + "￿", lo)
            best = None
            for k, c in vocab[lo:hi]:  # alfabetik sırada: ilk en büyük sayı = eşitlikte alfabetik ilk
                if best is None or c > best[1]:
                    best = (k, c)
            cache[t] = best[0] if best else t
        out.append(cache[t])
    return out


def _expand_unknown_tekil(conn, terms: list[str]) -> list[str]:
    """Terim başına sorgu (az terimde sözlüğü okumaktan ucuz)."""
    out = []
    for t in terms:
        if conn.execute("SELECT 1 FROM terms WHERE term=? LIMIT 1", (t,)).fetchone() or len(t) < 4:
            out.append(t)
            continue
        row = conn.execute("SELECT term, COUNT(*) c FROM terms WHERE term >= ? AND term < ? GROUP BY term ORDER BY c DESC, term LIMIT 1",
                           (t, t + "￿")).fetchone()
        out.append(row["term"] if row else t)
    return out


_SUBJECT = re.compile(r"^([^\s:]+)(?::|\s+i[çc]in)\s+", re.IGNORECASE)


def query_parts(query: str) -> tuple[set[str], set[str]]:
    """Konu etiketini aranan içerikten ayır. Yalnız baştaki tek sözcüklü etiketler
    ve sondaki ayrı, iç içe geçmemiş parantezler desteklenir. En az iki ayrı
    içerik terimi yoksa normal arama kuralları geçerlidir.
    """
    text = query.strip().rstrip("?.!").rstrip()
    if text.endswith(")") and text.count("(") == text.count(")") == 1:
        body, _, label = text[:-1].partition("(")
        if not body or not body[-1].isspace():
            return set(), set()
    elif match := _SUBJECT.match(text):
        label, body = match.group(1), text[match.end():]
    else:
        return set(), set()
    subject = textnorm.term_set(label)
    topic = textnorm.term_set(body) - subject
    if len(topic) < 2 or not subject:
        return set(), set()
    return subject, topic


_QUANTITY = re.compile(r"\b(?:kac|how\s+many)\s+([^\W\d_]+)\b")
_MEASURE = re.compile(r"\b\d+\s+([^\W\d_]+)\b")


def requested_units(query: str) -> set[str]:
    """Sayısal soruda istenen birim ve Türkçe ölçü sıfatı (saat → saatlik)."""
    units = set()
    for word in _QUANTITY.findall(textnorm.fold_tr(query)):
        units.update(textnorm.stem(word + suffix) for suffix in ("", "lik", "luk"))
    return units


def matched_units(title: str, units: set[str]) -> set[str]:
    """Yalnızca sayının hemen yanındaki birim kanıttır."""
    if not units:
        return set()
    return units.intersection(textnorm.stem(w) for w in _MEASURE.findall(textnorm.fold_tr(title)))
