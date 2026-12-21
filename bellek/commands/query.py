"""Arama, gösterim, oturum kartı ve indeks komutları."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import context as ctx
from .. import index, inject, recall, schema, vault
from ..locking import LockBusy


def cmd_recap(args) -> int:
    from .. import views
    root = ctx.find_vault(args.vault)
    items = views.recap(root, ctx.utcnow(), days=args.days)
    ctx._out(args, items, "\n".join(f"{i['created'][:16].replace('T', ' ')} · {i['kind']}"
                                 + (f"[{i['task_state']}]" if i["task_state"] else "") + f" · {i['text']}"
                                 + ("" if i["state"] == "active" else f" ({i['state']})") for i in items) or "(kayıt yok)")
    return 0


def cmd_prefs(args) -> int:
    from .. import views
    from ..locking import WriteLock
    root = ctx.find_vault(args.vault)
    if args.mode or args.short_ids or args.dikkat or args.reply_language is not None:
        try:
            with WriteLock(root / ".locks" / "write.lock"):
                d = views.save_prefs(
                    root,
                    args.mode,
                    None if not args.short_ids else args.short_ids == "on",
                    None if not args.dikkat else args.dikkat == "on",
                    args.reply_language,
                )
        except ValueError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return 2
        except LockBusy:
            print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
            return ctx.EXIT_LOCK
    else:
        d = views.load_prefs(root)
    ctx._out(args, d)
    return 0


def cmd_recall(args) -> int:
    root = ctx.find_vault(args.vault)
    index.catch_up(root, ctx.utcnow(), refresh_sources=False)
    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip()) if args.kinds else None
    bad = [k for k in kinds or () if k not in schema.KINDS]
    if bad:
        print(f"bellek: geçersiz --kinds: {', '.join(bad)} ({'|'.join(schema.KINDS)})", file=sys.stderr)
        return 2
    res = recall.search(root, args.query, scope=ctx._scope(args, root), now=ctx.utcnow(), agent=args.agent, isolate=args.isolate,
                        kinds=kinds, limit=args.limit, as_of=args.as_of, explain=args.explain,
                        mode="strict" if args.strict else "explicit", include_private=args.include_private,
                        vector=False if args.no_vector else None)
    if args.json:
        ctx._out(args, res.as_dict())
        return 0
    if res.vector_fallback:
        print(f"bellek: {res.vector_warning}. Bu sorguda yalnızca sözcüksel arama kullanıldı.", file=sys.stderr)
    if not res.hits and not args.explain:
        hints = {
            "no_terms": "Aramak için bir kelime yazın.",
            "no_candidates": "Eşleşen kayıt bulunamadı. Başka bir kelime deneyin.",
            "below_threshold": "Yakın bir eşleşme bulunamadı. Konuyu biraz daha açık yazın.",
            "budget": ("Kayıtları görmek için --limit değerini en az 1 yapın."
                       if args.limit is not None and args.limit <= 0 else "Eşleşen kayıtlar çıktı sınırına sığmadı."),
        }
        print(hints.get(res.reason, "Eşleşen kayıt bulunamadı."))
        return 0
    labels = {}
    if res.hits and not args.explain and inject.short_ids_enabled(root):
        from .. import kisaid
        conn = index.connect(root)
        try:
            labels = kisaid.labels([h.id for h in res.hits if h.kind != "doc"], kisaid.universe(conn))
        finally:
            conn.close()
    txt = "\n".join(h.render(labels.get(h.id)) for h in res.hits) or f"(boş: {res.reason})"
    txt += f"\n\naday {res.candidates} · dönen {res.returned} · bütçe dışı {res.omitted_budget} · eşik altı {res.omitted_threshold}"
    if args.explain:
        txt += f" · vektör {res.vector_status}"
        txt += "\n" + json.dumps([h.explain | {"id": h.id} for h in res.hits], ensure_ascii=False, indent=2)
    print(txt)
    return 0


def _show_payload(root: Path, nid: str, *, detail: bool = False) -> tuple[dict, str]:
    """Tek kaydın `show` çıktısı (json nesnesi, metin). Unutulan kaydın metni/gövdesi/alıntısı GÖSTERİLMEZ.
    Kayıt yoksa KeyError (vault.read_note). Tek ve çoklu `show` bunu kullanır (S-89)."""
    conn = index.connect(root)
    try:
        st = index.validity(conn).get(nid)
        row = conn.execute("SELECT source_status, source_type, path FROM notes_meta WHERE id=?", (nid,)).fetchone()
        # Tamamen silinmiş (S-58) kaydın notes_meta satırı yoktur: unutma tombstone'undan tanınır.
        tomb = conn.execute("SELECT 1 FROM notes_meta WHERE action='forget' AND target=? LIMIT 1", (nid,)).fetchone()
        if st == "forgotten" or (row is None and tomb is not None):
            # Unutulan kaydın metni, gövdesi ve kaynak alıntısı GÖSTERİLMEZ; yalnız kimlik ve karar geçmişi.
            decisions = [dict(r) for r in conn.execute(
                "SELECT id, action, reason_code, created FROM notes_meta WHERE target=? ORDER BY created, id", (nid,))]
            derived = {"state": "forgotten", "path": row["path"] if row else None, "decisions": decisions}
            text = f"{nid}: unutulmuş — metin gösterilmez (`bellek unut` ile gizlendi)"
            if detail:
                text += f"\n— türetilmiş —\n{json.dumps(derived, ensure_ascii=False, indent=2)}"
            return {"id": nid, "forgotten": True, "derived": derived}, text
        by = [r["src"] for r in conn.execute("SELECT src FROM supersedes WHERE dst=?", (nid,))]
        decisions = [dict(r) for r in conn.execute("SELECT id, action, reason_code, created FROM notes_meta WHERE target=? ORDER BY created, id", (nid,))]
    finally:
        conn.close()
    meta, body, p = vault.read_note(root, nid)
    rel = p.relative_to(root).as_posix()
    derived = {"state": st, "source_status": row["source_status"], "confidence": recall.confidence(row["source_type"], row["source_status"]),
               "superseded_by": by, "decisions": decisions, "path": rel}
    if by:
        # S-138: okuma sırasında sona çözme — uzun zincirde doğrudan halefin de geçersiz kılınmış olabileceği
        # için zincirin ucundaki (kimsenin geçersiz kılmadığı) kayıt(lar) ayrıca gösterilir.
        from .. import zincir
        conn = index.connect(root)
        try:
            derived["latest"] = zincir.latest(conn, nid)
        finally:
            conn.close()
    obj = {"meta": meta, "body": body, "derived": derived}
    if detail:
        return obj, (f"{rel}\n{json.dumps(meta, ensure_ascii=False, indent=2)}\n\n{body}\n\n"
                     f"— türetilmiş —\n{json.dumps(derived, ensure_ascii=False, indent=2)}")
    from ..views import show_text
    return obj, show_text(meta, body, derived)


def _resolve_one(root: Path, q: str) -> str:
    """Kısa kimliği çözer (tam kimliğe dokunmaz). Belirsizse kisaid.AmbiguousId, yoksa KeyError; tahmin yok."""
    from .. import kisaid
    if not kisaid.is_short(q):
        return q
    conn = index.connect(root)
    try:
        return kisaid.resolve(conn, q)
    finally:
        conn.close()


def cmd_show(args) -> int:
    from .. import constants as C
    from .. import kisaid
    root = ctx.find_vault(args.vault)
    ids = list(args.id) if isinstance(args.id, list) else [args.id]
    if len(ids) == 1:
        try:
            nid = _resolve_one(root, ids[0])
        except kisaid.AmbiguousId as e:
            print(f"bellek: {e}; daha uzun kısa kimlik ya da tam kimlik ver", file=sys.stderr)
            return 1
        except KeyError as e:
            if not kisaid.is_short(ids[0]):
                raise
            print(f"bellek: bilinmeyen kısa kimlik: {e.args[0]}", file=sys.stderr)
            return 1
        obj, text = _show_payload(root, nid, detail=args.detay)
        ctx._out(args, obj, text)
        return 0
    limit = C.get("show_max_ids")
    if len(ids) > limit:
        print(f"bellek: show tek çağrıda en çok {limit} kimlik alır ({len(ids)} verildi); hiçbiri gösterilmedi — "
              f"kimlikleri {limit}'arlı gruplara böl", file=sys.stderr)
        return 2
    cap = C.get("show_multi_max_chars")
    results, seen, used, failed, skipped = [], set(), 0, 0, []
    for q in ids:
        try:
            nid = _resolve_one(root, q)
        except kisaid.AmbiguousId as e:
            results.append({"query": q, "error": "ambiguous", "message": f"{e}; daha uzun kısa kimlik ya da tam kimlik ver"})
            failed += 1
            continue
        except KeyError:
            results.append({"query": q, "error": "not_found",
                            "message": f"bilinmeyen kısa kimlik: {q}" if kisaid.is_short(q) else f"bulunamadı: {q}"})
            failed += 1
            continue
        if nid in seen:
            continue  # yinelenen kimlik (tam ya da kısa biçimiyle) bir kez gösterilir
        seen.add(nid)
        try:
            obj, text = _show_payload(root, nid, detail=args.detay)
        except KeyError:
            results.append({"query": q, "error": "not_found", "message": f"bulunamadı: {q}"})
            failed += 1
            continue
        size = len(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)) if args.json else len(text)
        if used and used + size > cap:
            # Kayıt yarıda kesilmez: tavanı aşan kayıt bütün atlanır ve adıyla listelenir.
            results.append({"query": q, "id": nid, "skipped": "output_cap"})
            skipped.append(q)
            continue
        used += size
        results.append({"query": q, "id": nid, "result": obj, "_text": text})
    shown = sum(1 for r in results if "result" in r)
    if args.json:
        print(json.dumps([{k: v for k, v in r.items() if k != "_text"} for r in results],
                         ensure_ascii=False, indent=2, sort_keys=True))
    else:
        n = len(results)
        blocks = []
        for i, r in enumerate(results, 1):
            name = r["query"] if r.get("id") in (None, r["query"]) else f"{r['query']} → {r['id']}"
            if "result" in r:
                blocks.append(f"=== [{i}/{n}] {name} ===\n{r['_text']}")
            elif "skipped" in r:
                blocks.append(f"=== [{i}/{n}] {name} === ATLANDI: çıktı tavanı {cap} karakter; tek başına `bellek show {r['query']}`")
            else:
                blocks.append(f"=== [{i}/{n}] {name} === HATA: {r['message']}")
        blocks.append(f"— özet: gösterilen {shown}, hata {failed}, atlanan {len(skipped)} —")
        print("\n\n".join(blocks))
    if failed:
        print(f"bellek: show: {failed} kimlik getirilemedi", file=sys.stderr)
        return 1
    return 0


def _card_ozet(args, root: Path) -> int:
    """S-154: karttaki birleşik kurallar ve asılları; `--ozet-sil <id>` asıl satırlara döner ve yeniden birleştirmez."""
    from .. import kartozet
    from ..locking import WriteLock
    if args.ozet_sil:
        try:
            nid = _resolve_one(root, args.ozet_sil)
        except (KeyError, ValueError) as e:
            print(f"bellek card: kayıt çözülemedi: {e}", file=sys.stderr)
            return 1
        try:
            with WriteLock(root / ".locks" / "write.lock"):
                ids = kartozet.sil(root, nid)
        except LockBusy:
            print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
            return ctx.EXIT_LOCK
        if not ids:
            print(f"bellek card: bu kaydı içeren özet yok: {args.ozet_sil}", file=sys.stderr)
            return 1
        ctx._out(args, {"silinen": ids}, "özet kaldırıldı; asıl kurallar karta döndü: " + ", ".join(ids))
        return 0
    rows = []
    conn = index.connect(root)
    try:
        for g in kartozet.yukle(root)["gruplar"]:
            asil = []
            for u in g["uyeler"]:
                r = conn.execute("SELECT text, content_hash FROM notes_meta WHERE id=?", (u["id"],)).fetchone()
                asil.append({"id": u["id"], "text": r["text"] if r else None, "guncel": bool(r) and r["content_hash"] == u["hash"]})
            rows.append({"metin": g["metin"], "ts": g.get("ts"), "uyeler": asil})
    finally:
        conn.close()
    ctx._out(args, rows, "\n\n".join(f"ÖZET: {g['metin']}\n" + "\n".join(
        f"  asıl [{u['id']}]{'' if u['guncel'] else ' (değişti: özet kullanılmıyor)'} {u['text'] or '-'}" for u in g["uyeler"])
        for g in rows) or "(özet yok)")
    return 0


def cmd_card(args) -> int:
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    index.catch_up(root, now)
    if args.ozet or args.ozet_sil:
        return _card_ozet(args, root)
    short = None if not args.short_ids else args.short_ids == "on"
    scope = ctx._scope(args, root)
    card = inject.build_card(root, scope, agent=args.agent, short_ids=short, now=now, record_omitted=not args.breakdown)
    if args.breakdown:
        # S-88: karakter dökümü; kayıt metni basılmaz. Kuyruk karta dahil değildir, ayrıca gösterilir.
        from .. import constants as C
        from ..hosts import hook as _hook
        b = inject.breakdown(card)
        b["short_ids"] = inject.short_ids_enabled(root) if short is None else short
        b["tail_max_chars"] = inject.max_tail_chars(root)
        b["tail_vault_root_chars"] = max(len(inject.card_tail(root, "x" * 12, scope, str(root), h)) for h in _hook.HOSTS)
        b["hook_output_max_chars"] = C.get("hook_output_max_chars")
        ctx._out(args, b, inject.render_breakdown(b, {
            "kısa kimlik": "açık" if b["short_ids"] else "kapalı",
            "kuyruk (en uzun / vault kökü)": f"{b['tail_max_chars']} / {b['tail_vault_root_chars']}",
            "kanca tavanı": b["hook_output_max_chars"]}))
        return 0
    ctx._out(args, {"text": card.text, "returned": card.returned, "omitted": card.omitted_budget, "sections": card.sections}, card.text)
    return 0


def cmd_index(args) -> int:
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    if args.op == "rebuild":
        ctx._out(args, index.rebuild(root, now))
    elif args.op == "catch-up":
        ctx._out(args, index.catch_up(root, now))
    else:
        conn = index.connect(root)
        try:
            n = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind != 'doc'").fetchone()[0]
            built = conn.execute("SELECT value FROM meta WHERE key=?", (index.BUILT_KEY,)).fetchone()
            last = conn.execute("SELECT MAX(indexed_at) FROM notes_meta").fetchone()[0]
        finally:
            conn.close()
        ctx._out(args, {"notes": n, "built_at": built[0] if built else None, "last_indexed": last, "disk": len(index.note_paths(root))})
    return 0
