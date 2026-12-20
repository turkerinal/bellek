"""Sorgu terimlerinin sözlükte genişletilmesi."""

from __future__ import annotations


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
