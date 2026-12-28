"""Görev ve proje komutları."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import context as ctx
from .. import index, projects, schema, textnorm, vault
from .records import _do_write


def _task_cihaz_tag(args) -> tuple[str | None, int | None]:
    """P4: `--cihaz <ad>` → `cihaz:<ad>` etiketi; geçersiz ad çıkış 2."""
    from .. import kisisel
    if not getattr(args, "cihaz", None):
        return None, None
    try:
        return kisisel.cihaz_etiketi(args.cihaz), None
    except ValueError as e:
        print(f"bellek: --cihaz: {e}", file=sys.stderr)
        return None, 2


def cmd_task(args) -> int:
    from .. import kisisel  # P4; ortak içe aktarma satırına dokunulmaz (paketler aynı satırı düzenlemesin)
    root = ctx.find_vault(args.vault)
    cihaz_tag, rc = _task_cihaz_tag(args)
    if rc is not None:
        return rc
    if args.op == "add":
        extra = {"state": args.state or "open"}
        for k in ("due", "owner"):
            if getattr(args, k):
                extra[k] = getattr(args, k)
        if args.strict:
            extra["contract"] = "strict"
        if cihaz_tag:
            extra["tags"] = [cihaz_tag]
        # Adımlar gövdeye yazma anında girer: sonradan notu elle düzenlemek D14 (yazımdan sonra değişti) hatası verir.
        body = args.body or ""
        if args.body_file:
            body = Path(args.body_file).read_text(encoding="utf-8")
        dr = vault.Draft(kind="task", text=args.text, scope=ctx._scope(args, root), body=body,
                         source={"type": "tool", "ref": f"bellek-cli:task:{ctx.utcnow()}"}, extra=extra)
        return _do_write(root, [dr], args)
    if args.op in ("done", "set"):
        conn = index.connect(root)
        try:
            st = index.validity(conn).get(args.id)
        finally:
            conn.close()
        if st == "forgotten":
            print("bellek: kayıt unutulmuş; durum değişikliği gizlemeyi geri alamaz (S-58)", file=sys.stderr)
            return 1
        meta, body, _ = vault.read_note(root, args.id)
        if meta["kind"] != "task":
            print("bellek: kayıt task değil", file=sys.stderr)
            return 1
        state = "done" if args.op == "done" else args.state
        if state not in schema.TASK_STATES:
            print(f"bellek: --state {'|'.join(schema.TASK_STATES)}", file=sys.stderr)
            return 2
        extra = {k: meta[k] for k in ("due", "owner", "contract", "visibility", "evidence") if meta.get(k)}
        # P4: cihaza bırakılan iş durum değişince de o cihazda kalır; `--cihaz` hedefi değiştirir.
        old_tags = [t for t in (meta.get("tags") or []) if isinstance(t, str)]
        other_tags = [t for t in old_tags if not t.startswith(kisisel.CIHAZ_ONEK)]
        cihaz_tags = [cihaz_tag] if cihaz_tag else [t for t in old_tags if t.startswith(kisisel.CIHAZ_ONEK)]
        merged_tags = other_tags + cihaz_tags
        if merged_tags:
            extra["tags"] = merged_tags
        if args.owner:
            extra["owner"] = args.owner
        if args.due:
            extra["due"] = args.due
        extra["state"] = state
        if args.evidence:
            extra["evidence"] = args.evidence
        dr = vault.Draft(kind="task", text=meta["text"], scope=meta["scope"], body=body,
                         entity=meta.get("entity"), attribute=meta.get("attribute"),
                         source={"type": "tool", "ref": f"bellek-cli:task-{state}:{args.id}"},
                         supersedes=[args.id], agent=meta.get("agent"), extra=extra)
        return _do_write(root, [dr], args)
    # P4: özel kayıt kapalı cihazda (çok cihazlı mod) private ve kişisel iş listelenmez; `--cihaz` hedefe göre süzer.
    ozel_sql = kisisel.ozel_disi_sql() if kisisel.cihaz_baglami(root).ozel_kapali else ""
    want = cihaz_tag[len(kisisel.CIHAZ_ONEK):] if cihaz_tag else None
    conn = index.connect(root)
    try:
        st = index.validity(conn)
        rows = [r for r in conn.execute("SELECT id, text, due, task_state, scope, owner, visibility, entity, tags "
                                        f"FROM notes_meta WHERE kind='task' {ozel_sql}ORDER BY due, id")
                if st.get(r["id"]) == "active" and (args.all or r["task_state"] not in schema.TASK_CLOSED)
                and (want is None or want in kisisel.cihazlar(kisisel.etiketler(r)))]
    finally:
        conn.close()

    def _cihaz_of(r) -> list[str]:
        return kisisel.cihazlar(kisisel.etiketler(r))

    out_rows = []
    for r in rows:
        d = {k: r[k] for k in ("id", "text", "due", "task_state", "scope", "owner")}
        if _cihaz_of(r):
            d["cihaz"] = _cihaz_of(r)
        out_rows.append(d)
    ctx._out(args, out_rows, "\n".join(
        f"[{r['task_state']}] {r['id']} {r['text']}" + (f" · vade {r['due']}" if r["due"] else "")
        + (f" · {r['owner']}" if r["owner"] else "")
        + (f" · cihaz {', '.join(r['cihaz'])}" if r.get("cihaz") else "")
        for r in map(textnorm.one_line_row, out_rows)) or "(açık iş yok)")
    return 0


def cmd_projects(args) -> int:
    root = ctx.find_vault(args.vault)
    if args.op == "add":
        try:
            p = projects.add(root, args.id, args.path or [os.getcwd()], args.title or "", ctx.utcnow())
        except ValueError as e:
            print(f"reddedildi: {e}", file=sys.stderr)
            return 3 if str(e).startswith("secret_detected") else 2
        print(f"yazıldı: {p.relative_to(root).as_posix()}")
        return 0
    if args.op == "dir":
        print(ctx.projects_dir(root))
        return 0
    if args.op == "which":
        print(projects.resolve_scope(root, args.path[0] if args.path else os.getcwd()))
        return 0
    ctx._out(args, projects.list_projects(root), "\n".join(f"{k}: {', '.join(v) or '-'}" for k, v in projects.list_projects(root).items()) or "(proje yok)")
    return 0
