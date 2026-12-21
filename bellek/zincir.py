"""Süpersede zincirleri (S-138): ölçüm, okuma sırasında sona çözme ve kenar birleştirme planı.

Kayıtlar değişmezdir (D13/D14): eski halka dosyası hiçbir zaman yeniden yazılmaz ya da silinmez. Zincir
"kısaltma" bu yüzden yalnız EKLEMEYLE olur: zincirin başı (en yeni halka) aynı içerikle yeniden yazılır ve
yeni kayıt zincirin BÜTÜN eski halkalarını doğrudan geçersiz kılar (tek tarihçe kenarı). Tarihçe olduğu gibi
kalır (`bellek show <eski-id>` hâlâ açılır, `recall --as-of` eskisini bulur); denetim gevşemez:

- Eşik (`chain_depth_warn`) değişmez; döngü ayrı işaretlenir ve ayrıca bildirilir, birleştirilemez.
- Birleştirilmiş baş, zincirin geri kalanını doğrudan kapsadığı için derinliği 2 sayılır (kendisi + tek
  tarihçe kenarı). Ondan sonra eklenen her elle halka yeniden sayılır: zincir tekrar uzarsa uyarı geri gelir.
- Birleştirme bir kayıttır (yazan, zaman, kaynak); S-165'ten beri gece turu eşik üstü zincirleri kendiliğinden birleştirir
  varsayılan kuru çalıştırmadır; yalnız `--uygula` yazar.

Derinlik yalnız elle kurulan (`--supersedes`) ya da anahtarı farklı kayıtları bağlayan halkaları sayar;
aynı scope+agent+entity+attribute otomatik süpersede bir durumun zaman çizgisidir (doctor kuralı 6).
"""

from __future__ import annotations

import sqlite3

from . import constants as C
from . import index, schema

CYCLE = 1 << 30  # döngü işareti: gerçek uzunlukla karışmaz (99+ halkalı zincir de ölçülür)

# Baş yeniden yazılırken taşınan alanlar (çekirdek alanlar Draft'ın kendi alanlarıdır; durum kararları taşınmaz).
_CORE = {"kind", "scope", "agent", "entity", "attribute", "text", "source", "action", "target", "reason_code"}
RESTATE_FIELDS = tuple(k for k in schema.SEMANTIC_FIELDS if k not in _CORE)


def graph(conn: sqlite3.Connection) -> dict[str, list[str]]:
    """Yeni → eski kenarları (src → [dst]); aynı anahtarlı otomatik zaman çizgisi kenarları dışarıda."""
    keys = {r["id"]: (r["scope"], r["agent"] or "", r["entity"], r["attribute"]) for r in conn.execute(
        "SELECT id, scope, agent, entity, attribute FROM notes_meta WHERE entity IS NOT NULL AND attribute IS NOT NULL")}
    back: dict[str, list[str]] = {}
    for r in conn.execute("SELECT src, dst FROM supersedes ORDER BY src, dst"):
        if r["src"] in keys and keys.get(r["src"]) == keys.get(r["dst"]):
            continue
        back.setdefault(r["src"], []).append(r["dst"])
    return back


def collapsed(back: dict[str, list[str]], node: str) -> bool:
    """Baş, zincirin geri kalanını DOĞRUDAN kapsıyor mu (tek tarihçe kenarı)? Her doğrudan hedefin hedefleri
    de başın doğrudan hedefiyse kapanış doğrudan hedef kümesine eşittir. Döngüde baş kendi kapanışındadır ama
    kendi doğrudan hedefi değildir: döngü birleştirilmiş sayılamaz."""
    direct = set(back.get(node, ()))
    if not direct or node in direct:
        return False
    return all(set(back.get(t, ())) <= direct for t in direct)


def depths(back: dict[str, list[str]]) -> dict[str, int]:
    """Her düğümün geriye (eskiye) doğru en uzun zincir uzunluğu (düğüm sayısı). Bellekli, yinelemesiz DFS:
    uzun zincirde RecursionError, elmas DAG'da üstel süre yok. Döngü kolunda CYCLE. Birleştirilmiş düğüm 2."""
    memo: dict[str, int] = {}
    nodes = set(back) | {d for v in back.values() for d in v}
    for root_id in sorted(nodes):
        if root_id in memo:
            continue
        stack = [(root_id, iter(back.get(root_id, ())))]
        onpath = {root_id}
        best = {root_id: 0}
        while stack:
            node, it = stack[-1]
            for s in it:
                if s in onpath:
                    best[node] = max(best[node], CYCLE)
                    continue
                if s in memo:
                    best[node] = max(best[node], memo[s])
                    continue
                onpath.add(s)
                best[s] = 0
                stack.append((s, iter(back.get(s, ()))))
                break
            else:
                stack.pop()
                onpath.discard(node)
                b = best.pop(node)
                memo[node] = 1 + b if b < CYCLE else CYCLE
                if b < CYCLE and collapsed(back, node):
                    memo[node] = 2
                if stack:
                    par = stack[-1][0]
                    best[par] = max(best[par], memo[node])
    return memo


def closure(back: dict[str, list[str]], node: str) -> list[str]:
    """Başın geride bıraktığı bütün halkalar (kendisi hariç), sıralı."""
    seen: set[str] = set()
    todo = list(back.get(node, ()))
    while todo:
        x = todo.pop()
        if x in seen or x == node:
            continue
        seen.add(x)
        todo.extend(back.get(x, ()))
    return sorted(seen)


def chains(conn: sqlite3.Connection, threshold: int | None = None) -> dict:
    """Ölçüm (salt okunur): eşik ve üstü zincir başları, birleştirilmiş başlar ve döngü düğümleri."""
    th = C.get("chain_depth_warn") if threshold is None else threshold
    back = graph(conn)
    dep = depths(back)
    st = index.validity(conn)
    meta = {r["id"]: r for r in conn.execute("SELECT id, kind, created FROM notes_meta")}
    superseded = {d for v in back.values() for d in v}
    heads = sorted(n for n in back if n not in superseded)
    deep = []
    merged = []
    for h in heads:
        row = meta.get(h)
        item = {"id": h, "length": dep.get(h, 1), "state": st.get(h), "kind": row["kind"] if row else None,
                "members": len(closure(back, h))}
        if item["members"] >= 2 and collapsed(back, h):  # tek halkalı zincir zaten kısadır, sayılmaz
            merged.append(item)
        if item["length"] >= th and item["length"] < CYCLE:
            deep.append(item)
    deep.sort(key=lambda x: (-x["length"], x["id"]))
    cyc = sorted(n for n, d in dep.items() if d >= CYCLE and n in back)
    dist: dict[int, int] = {}
    for h in heads:
        if dep.get(h, 1) < CYCLE:
            dist[dep.get(h, 1)] = dist.get(dep.get(h, 1), 0) + 1
    return {"threshold": th, "heads": len(heads), "deep": deep, "collapsed": merged, "cycle": cyc,
            "length_dist": dict(sorted(dist.items())), "edges": sum(len(v) for v in back.values())}


def latest(conn: sqlite3.Connection, nid: str, *, states: dict[str, str] | None = None) -> list[dict]:
    """Okuma sırasında sona çözme: kaydı geçersiz kılan halkaları (bütün kenarlar, otomatik dahil) izleyip
    kendisini kimsenin geçersiz kılmadığı uç kayıtları döndürür. Kayıt hiç geçersiz kılınmamışsa boş.
    Döngüde kalan uç yoksa döngüdeki düğümler döner (sessizce kaybolmaz)."""
    fwd: dict[str, list[str]] = {}
    for r in conn.execute("SELECT src, dst FROM supersedes"):
        fwd.setdefault(r["dst"], []).append(r["src"])
    if nid not in fwd:
        return []
    seen = {nid}
    todo = list(fwd[nid])
    ends: set[str] = set()
    while todo:
        x = todo.pop()
        if x in seen:
            continue
        seen.add(x)
        nxt = [y for y in fwd.get(x, ()) if y != x]
        if nxt:
            todo.extend(nxt)
        else:
            ends.add(x)
    if not ends:
        ends = seen - {nid}
    if states is None:
        states = index.validity(conn)
    return [{"id": e, "state": states.get(e)} for e in sorted(ends)]


def plan(conn: sqlite3.Connection, head: str) -> dict:
    """`zincir birlestir` planı (salt okunur). Hata varsa {"error": ...}."""
    st = index.validity(conn)
    row = conn.execute("SELECT id, kind, action FROM notes_meta WHERE id=?", (head,)).fetchone()
    if row is None:
        return {"error": f"bilinmeyen kayıt: {head}"}
    if row["action"]:
        return {"error": f"durum kararı zincir başı olamaz: {head}"}
    if st.get(head) != "active":
        return {"error": f"kayıt etkin değil ({st.get(head)}): {head} — birleştirme yalnız etkin başa yapılır"}
    back = graph(conn)
    superseded = {d for v in back.values() for d in v}
    if head in superseded:
        ends = [e["id"] for e in latest(conn, head, states=st)]
        return {"error": f"{head} zincirin başı değil; baş: {', '.join(ends) or '?'}"}
    dep = depths(back).get(head, 1)
    if dep >= CYCLE:
        return {"error": f"{head} bir süpersede döngüsüne bağlı; döngü elle incelenmeli (birleştirme döngüyü gizlemez)"}
    members = closure(back, head)
    if not members:
        if conn.execute("SELECT 1 FROM supersedes WHERE src = ? LIMIT 1", (head,)).fetchone():
            return {"error": f"{head} yalnız aynı entity/attribute anahtarlı kayıtları geçersiz kılıyor: bu bir "
                             "durumun zaman çizgisidir, birleştirilecek elle zincir yok"}
        return {"error": f"{head} hiçbir kaydı geçersiz kılmıyor; zincir yok"}
    if collapsed(back, head):
        return {"error": f"{head} zaten tek tarihçe kenarıyla birleşik (uzunluk {dep})", "already": True}
    return {"head": head, "kind": row["kind"], "length": dep, "after": 2, "members": members,
            "supersedes": sorted({head, *members})}


def draft(root, head: str, pl: dict):
    """Planın yazım taslağı: baş AYNI metin, kaynak ve yazarla yeniden yazılır, bütün eski halkaları doğrudan
    geçersiz kılar. Hiçbir eski kayıt dosyası değişmez ya da silinmez."""
    from . import vault
    meta, body, _ = vault.read_note(root, head)
    src = {k: meta["source"][k] for k in ("type", "ref", "quote") if meta["source"].get(k)}
    extra = {k: meta[k] for k in RESTATE_FIELDS if meta.get(k) not in (None, "", [])}
    extra["valid_from"] = meta["valid_from"]
    extra["_zincir_birlestir"] = True
    if meta.get("authored_by") == "user":
        extra["_user_verified"] = True  # metin ve alıntı birebir kopyadır, yeni iddia yoktur (S-98 `konu ata` gibi)
    return vault.Draft(kind=meta["kind"], text=meta["text"], source=src, scope=meta["scope"], body=body,
                       agent=meta.get("agent"), entity=meta.get("entity"), attribute=meta.get("attribute"),
                       supersedes=pl["supersedes"], authored_by=meta.get("authored_by") or "agent", extra=extra)


def birlestir_otomatik(root, now: str) -> list[str]:
    """S-165: eşik ve üstü bütün zincirleri gece turunda tek tarihçe kenarına indirir (anlam aynen korunur: baş
    birebir yeniden yazılır). Döngü ve hatalı plan atlanır. Birleştirilen başların listesi döner."""
    from . import vault
    conn = index.connect(root)
    try:
        plans = [(d["id"], plan(conn, d["id"])) for d in chains(conn)["deep"]]
    finally:
        conn.close()
    done = []
    for head, pl in plans:
        if "error" in pl:
            continue
        res = vault.write(root, [draft(root, head, pl)], now=now, turn_id=f"night-zincir-{now}", session="")
        if all(r.status in ("written", "noop") for r in res):
            done.append(head)
    return done
