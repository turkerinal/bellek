"""Sorgu terimlerini genişletme, konu ve ölçü birimi ayırma."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .. import constants as C
from .. import textnorm, yakinanlam


_IN_CHUNK = 500  # tek IN listesindeki en çok parametre (SQLite < 3.32 varsayılan sınırı 999)


def _chunks(items: list, n: int = _IN_CHUNK):
    for i in range(0, len(items), n):
        yield items[i:i + n]


# Bu kadar terimden çoğunda sözlük bir kez okunur (terim başına 2 sorgu yerine). S-196: 64'tü; 5.000 kayıtta sözlüğü
# okumak ≈50 ms, terim başına sorgu 780 terimde ≈10 ms.
_GENISLET_TOPLU_ESIK = 512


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


# Birim adları ancak sayı yanında eşdeğer sayılır. Dönüşüm yapılmaz.
_UNIT_GROUPS = tuple(
    frozenset(textnorm.terms(line))
    for line in (
        "kilogram kilogramlık kilo kiloluk kg kilograms",
        "kilometre kilometrelik kilometer kilometers km",
        "metre metrelik meter meters",
        "dakika dakikalık minute minutes",
        "saat saatlik hour hours",
        "koltuk koltuklu kişilik seat seats",
    )
)


def unit_alternatives(terms: set[str], units: set[str]) -> dict[str, frozenset[str]]:
    """Soru birimlerinin başka yazımları. Aynı terim iki ayrı kanıt olamaz."""
    if not units:
        return {}
    out = {}
    for group in _UNIT_GROUPS:
        wanted = group & units & terms
        if len(wanted) == 1:
            out[next(iter(wanted))] = group - terms
    return out


@dataclass
class Expansion:
    terms: list[str]
    all_terms: list[str]
    alternatives: dict[str, list[tuple[str, ...]]]
    phrase: tuple[tuple[str, ...], ...]
    units: set[str]
    unit_alts: dict[str, frozenset[str]]
    cekim: dict[str, list[tuple[str, ...]]]  # yalnız --explain ayrımı için; eşleşme `alternatives`ten yapılır

    def matches(self, vocab: set[str], numeric: set[str], weights: dict[str, float]) -> dict[str, tuple[str, ...]]:
        """Her terim için en güçlü alternatifi seç. Birim karşılıkları sayı yanında olmalı."""
        if self.phrase:
            # İlk sözcük kayıtta zaten olabilir ("yazı tipi" / "yazı karakteri").
            # Karşılığı eksik olan terime bağla. Bütün terimler varsa doğrudan eşleşme önceliklidir.
            missing = next((t for t in self.terms if t not in vocab), None)
            if missing is None:
                return {}
            choices = [a for a in self.phrase if all(x in vocab for x in a)]
            if not choices:
                return {}
            return {missing: max(choices, key=lambda a: (max(weights[x] for x in a), a))}
        found = {}
        for term, alternatives in self.alternatives.items():
            if term in vocab:
                continue
            choices = [a for a in alternatives if all(x in vocab for x in a)]
            if term in self.unit_alts:
                choices = [a for a in choices if a[0] not in self.unit_alts[term] or a[0] in numeric]
            if choices:
                found[term] = max(choices, key=lambda a: (max(weights[x] for x in a), a))
        return found


def _ortak_onek(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def cekim_alternatifleri(conn, terms: list[str]) -> dict[str, list[tuple[str, ...]]]:
    """Aynı sözcüğün kayıtlardaki başka çekimleri, dil tablosu olmadan: uzun ortak baş (S-206).

    Ek budayıcı Türkçedir; "replication"/"replicated", "Rechnung"/"Rechnungen", "договор"/"договоры" ayrı terim
    kalıyordu. Ortak baş en az `cekim_onek_min` harf ve uzun sözcüğün en az `cekim_onek_orani` kadarı olmalı. Rakam
    taşıyan terim (sürüm, kimlik) çekim almaz. Uzun mesajda terim zaten çoktur; orada çalışmaz."""
    en_az, oran = C.get("cekim_onek_min"), C.get("cekim_onek_orani")
    if len(terms) > C.get("cekim_terim_ust"):
        return {}
    out = {}
    for t in terms:
        if len(t) < en_az or not t.isalpha():
            continue
        bas = t[:en_az]
        found = []
        for (v,) in conn.execute("SELECT DISTINCT term FROM terms WHERE term >= ? AND term < ?", (bas, bas + "\uffff")):
            if v not in terms and v.isalpha() and _ortak_onek(t, v) >= oran * max(len(t), len(v)):
                found.append((v,))
        if found:
            out[t] = found
    return out


def expand_query(conn, query: str, terms: list[str]) -> Expansion:
    """Önek tahmini bir sözlük ifadesini veya açıkça istenen birimi değiştirmesin."""
    units = requested_units(query)
    unit_alts = unit_alternatives(set(terms), units)
    phrase = yakinanlam.tam_ifade(query, terms)
    if not phrase:
        expanded = _expand_unknown(conn, terms)
        terms = list(dict.fromkeys(t if t in unit_alts else alt for t, alt in zip(terms, expanded, strict=True)))
    alts = {terms[0]: list(phrase)} if phrase else yakinanlam.alternatifler(terms)
    cekim = {} if phrase else cekim_alternatifleri(conn, terms)
    for term, forms in cekim.items():
        alts.setdefault(term, []).extend(forms)
    for term, forms in unit_alts.items():
        alts.setdefault(term, []).extend((f,) for f in sorted(forms))
        units.update(forms)
    extra = (x for members in alts.values() for member in members for x in member)
    return Expansion(terms, list(dict.fromkeys([*terms, *extra])), alts, phrase, units, unit_alts, cekim)
