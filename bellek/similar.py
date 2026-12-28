"""Sözcüksel benzerlik: yazma anı uyarısı ve gece turu için ortak yardımcılar (S-66).

Ölçü terim kümesi Jaccard'ıdır (`textnorm.term_set`). Aynı olguyu başka sözcüklerle yazan kaydı
yakalamaz; kalıp (tek cümle, aynı sözcük sırası) benzerliği artırır ama anlamsal denetim değildir.
Yanlış pozitif maliyeti kademeyle sınırlanır: yüksek eşik (`dup_jaccard`) gece turunda kendiliğinden
arşivler, düşük eşik (`dup_review_jaccard`) yalnız insan onaylı `merge` önerisi ve yazma uyarısı üretir.
"""

from __future__ import annotations

import functools
import sqlite3

from . import index, kisisel, textnorm
from . import constants as C

SKIP_KINDS = ("episode", "task")  # iş ve oturum kayıtları doğası gereği birbirine benzer


@functools.lru_cache(maxsize=1 << 16)
def _kume(text: str) -> frozenset[str]:
    """Kayıt metninin terim kümesi, süreç içi önbellekli. Aynı süreçte art arda yazım (içe aktarma, toplu yazım,
    `serve`) her yazımda bütün aktif kayıtların terimlerini yeniden hesaplıyordu: n kayıt yazmak O(n²) terim
    hesabıydı. Sonuç `textnorm.term_set` ile aynıdır (dondurulmuş küme, kopyalanmaz)."""
    return frozenset(textnorm.terms(text))


def jaccard(a: set[str], b: set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def active_rows(conn: sqlite3.Connection, *, gece_disi: bool = False,
                grup: tuple[str, str, str] | None = None) -> list[sqlite3.Row]:
    """Karşılaştırmaya girebilecek aktif kayıtlar (karar kayıtları, episode ve task hariç).
    `gece_disi`: metni LLM sağlayıcısına gidecek koşu için kişisel ve `private` kayıtlar elenir (0.77.0).
    `grup` = (scope, kind, agent): yalnız o gruptaki kayıtlar, SQL'de süzülür (sıra aynı; yazım başına bütün
    kasayı Python'a taşımamak için)."""
    state = index.validity(conn)
    sql = ("SELECT id, kind, scope, agent, entity, attribute, text, created, content_hash, visibility, tags FROM notes_meta "
           "WHERE action IS NULL AND kind NOT IN ('episode','task','doc')")
    args: tuple = ()
    if grup is not None:
        sql += " AND scope = ? AND kind = ? AND COALESCE(agent, '') = ?"
        args = grup
    return [r for r in conn.execute(sql + " ORDER BY created, id", args)
            if state.get(r["id"]) == "active" and not (gece_disi and kisisel.gece_disi(r))]


def nearest(conn: sqlite3.Connection, *, kind: str, scope: str, agent: str | None, text: str,
            exclude: set[str] | None = None, threshold: float | None = None, limit: int = 3) -> list[dict]:
    """Aynı scope+kind+agent içinde `text`e en yakın aktif kayıtlar (puan azalan). Yeni yazım için."""
    if kind in SKIP_KINDS:
        return []
    thr = C.get("write_similar_jaccard") if threshold is None else threshold
    mine = textnorm.term_set(text)
    if not mine:
        return []
    skip = exclude or set()
    out = []
    grup = (scope, kind, agent or "") if isinstance(scope, str) and isinstance(kind, str) else None
    for r in active_rows(conn, grup=grup):
        if r["id"] in skip or (r["scope"], r["kind"], r["agent"] or "") != (scope, kind, agent or ""):
            continue
        j = jaccard(mine, _kume(r["text"]))
        if j >= thr:
            out.append({"id": r["id"], "jaccard": round(j, 3), "text": r["text"]})
    out.sort(key=lambda d: (-d["jaccard"], d["id"]))
    return out[:limit]


def pairs(conn: sqlite3.Connection, lo: float, hi: float | None = None, *, gece_disi: bool = False) -> list[dict]:
    """Aynı scope+kind+agent içinde lo ≤ Jaccard (< hi) olan aktif çiftler; her kayıt en çok bir çiftte.

    Daha yeni olan kalır (created, sonra id), eskisi öneriye girer.
    """
    groups: dict[tuple, list] = {}
    for r in active_rows(conn, gece_disi=gece_disi):
        groups.setdefault((r["scope"], r["kind"], r["agent"] or ""), []).append(r)
    out, used = [], set()
    for g in groups.values():
        sets = [(r, _kume(r["text"])) for r in g]
        for i in range(len(sets)):
            a, sa = sets[i]
            if a["id"] in used or not sa:
                continue
            best = None
            for j in range(i + 1, len(sets)):
                b, sb = sets[j]
                if b["id"] in used or not sb:
                    continue
                jac = jaccard(sa, sb)
                if jac >= lo and (hi is None or jac < hi) and (best is None or jac > best[0]):
                    best = (jac, b)
            if best:
                out.append({"older": a, "newer": best[1], "jaccard": round(best[0], 4)})
                used.add(a["id"])
                used.add(best[1]["id"])
    return out
