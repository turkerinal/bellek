"""Kısa kimlik (S-88): kartta `- [@k3fa] ` biçiminde tekil, deterministik kısa etiket.

Şema: `@` + kimliğin SHA-1 özetinin küçük harfli base32'si (a-z, 2-7; 32 karakter) ÖNEKİ. Etiket uzunluğu kayıt
başına en az `MIN_LEN`'dir ve indeksteki BÜTÜN kimliklerin (her tür, arşiv/supersede/itirazlı dahil; ayrıca
`target` alanlarının gösterdiği kimlikler) özetleri arasında o önekle başlayan başka özet kalmayana kadar uzatılır.
Çakışmasızlık böylece kurulduğu anda kanıtlıdır: etiket üretimi ile çözüm aynı küme ve aynı özet işlevini kullanır.

Tam kimlik biçimleri (`YYYY-MM-DD-slug`, `doc:...`) `@` ile başlamaz: kısa etiket hiçbir tam kimlikle karışmaz,
eski tam kimlikler değişmeden çalışır. Sonradan eklenen bir kayıt eski bir etiketi belirsiz yapabilir: çözüm o
zaman TAHMİN ETMEZ, `AmbiguousId` ile adayları (kendi tekil etiketleriyle) listeler.

Bu modül YAPMAZ: yazmaz, kayıt metni basmaz; private kaydın kimliğini (slug metinden türer) adaylarda göstermez.
"""

from __future__ import annotations

import base64
import hashlib
import re

PREFIX = "@"
MIN_LEN = 4
_DIGEST_LEN = 32
SHORT_RE = re.compile(r"^@[a-z2-7]{%d,%d}\Z" % (MIN_LEN, _DIGEST_LEN))


class AmbiguousId(LookupError):
    def __init__(self, short: str, candidates: list[str]):
        self.short = short
        self.candidates = candidates
        super().__init__(f"belirsiz kısa kimlik {short}: {len(candidates)} aday — {', '.join(candidates)}")


def digest(nid: str) -> str:
    return base64.b32encode(hashlib.sha1(nid.encode("utf-8")).digest()).decode("ascii").lower().rstrip("=")


def is_short(s) -> bool:
    return isinstance(s, str) and SHORT_RE.match(s) is not None


def universe(conn) -> list[str]:
    rows = conn.execute("SELECT id FROM notes_meta UNION SELECT target FROM notes_meta "
                        "WHERE target IS NOT NULL AND target != ''").fetchall()
    return sorted({r[0] for r in rows if r[0]})


def _lcp(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def labels(ids, univ) -> dict[str, str]:
    """Her kimliğe kümede tekil en kısa etiket (≥ MIN_LEN). Gösterilen kimlik kümede yoksa kümeye katılır.
    Özetin tamamı başka kimlikle aynıysa (SHA-1 çakışması) etiket verilmez: o kimlik tam basılır."""
    univ = set(univ) | set(ids)
    by_digest = sorted((digest(i), i) for i in univ)
    pos = {i: k for k, (_, i) in enumerate(by_digest)}
    out = {}
    for nid in ids:
        k = pos[nid]
        d = by_digest[k][0]
        near = max([_lcp(d, by_digest[j][0]) for j in (k - 1, k + 1) if 0 <= j < len(by_digest)] or [0])
        if near >= _DIGEST_LEN:
            continue
        out[nid] = PREFIX + d[: max(MIN_LEN, near + 1)]
    return out


def matches(label: str, nid: str) -> bool:
    """Etiket bu kimliğin kısa biçimi mi (ya da kimliğin kendisi mi)?"""
    return label == nid or (is_short(label) and digest(nid).startswith(label[1:]))


def resolve(conn, s: str) -> str:
    """Kısa etiketi tam kimliğe çevirir; kısa değilse dokunmadan döndürür (geriye uyum).
    Eşleşme yoksa KeyError, birden çoksa AmbiguousId. Asla tahmin etmez."""
    if not is_short(s):
        return s
    h = s[1:]
    found = [i for i in universe(conn) if digest(i).startswith(h)]
    if not found:
        raise KeyError(s)
    if len(found) == 1:
        return found[0]
    univ = universe(conn)
    lab = labels(found, univ)
    priv = {r[0] for r in conn.execute(
        f"SELECT id FROM notes_meta WHERE visibility='private' AND id IN ({','.join('?' * len(found))})", found)}
    cands = [f"{lab.get(i, '@?')} (private)" if i in priv else f"{lab.get(i, i)} = {i}" for i in found]
    raise AmbiguousId(s, sorted(cands))
