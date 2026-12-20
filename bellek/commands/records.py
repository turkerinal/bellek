"""Kayıt oluşturma, konu, durum ve unutma komutları."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import context as ctx
from .. import index, schema, session, textnorm, vault
from ..locking import LockBusy


def _do_write(root: Path, drafts: list[vault.Draft], args, results: list | None = None) -> int:
    now = ctx.utcnow()
    try:
        res = vault.write_retry(root, drafts, now=now, turn_id=f"cli-{now}", session=getattr(args, "session", "") or "")
    except LockBusy:
        print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
        return ctx.EXIT_LOCK
    if results is not None:
        results.extend(res)
    code = 0
    for r in res:
        if r.status == "rejected":
            code = ctx.EXIT_REJECTED
    written = [r.id for r in res if r.status == "written"]
    if written:
        ctx._autocommit(root, now, f"bellek: {args.cmd} {', '.join(written[:5])}" + (f" (+{len(written) - 5})" if len(written) > 5 else ""))
    ctx._out(args, [r.__dict__ for r in res], "\n".join(
        f"{r.status}: {r.id or '-'}" + (f" ({r.reason})" if r.reason else "") +
        (f" · geçersiz kıldı: {', '.join(r.superseded)}" if r.superseded else "") + _similar_note(r) for r in res))
    return code


def _similar_note(r) -> str:
    """Yazılan kayda yakın aktif kayıt uyarısı (S-66). Kayıt yazıldı; karar ajanın."""
    if not getattr(r, "similar", None):
        return ""
    lines = [f"\n  ⚠ benzer aktif kayıt var: {s['id']} (benzerlik {s['jaccard']:.2f}) — {s['text'][:90]}" for s in r.similar]
    return "".join(lines) + ("\n  aynı olgunun güncellemesiyse aynı --entity/--attribute ile yaz ya da `bellek dispute`/`archive` ile eskiyi kapat; "
                             "farklı olguysa bir şey yapma.")


def cmd_init(args) -> int:
    from .. import vcs
    if args.path and args.vault:
        p_path = Path(args.path).expanduser().resolve()
        p_vault = Path(args.vault).expanduser().resolve()
        if p_path != p_vault:
            print("bellek: init için yol ve --vault farklı olamaz", file=sys.stderr)
            return 2
        root = p_path
    else:
        root = Path(args.path or args.vault or ".").expanduser().resolve()
    pre = ctx._guard_pre(root)
    pol = root / "policy.json"
    before = pol.read_bytes() if pol.is_file() else None
    vault.init_vault(root)  # eksik varsayılan korumaları politikaya ekler (vault.ensure_policy)
    index.rebuild(root, ctx.utcnow())
    if vcs.is_repo(root) and pol.is_file() and pol.read_bytes() != before:
        ctx._engine_commit(root, ctx.utcnow(), "bellek: init (politika tamamlandı)", pre, (vcs.POLICY_FILE,))
    if args.default:
        cfg = ctx._config_file()
        data = ctx._read_config()  # diğer anahtarlar (projects…) korunur
        if data.get("vault") and Path(data["vault"]).expanduser().resolve() != root:
            data.pop("projects", None)  # eski vault'a ait proje klasörü yeni vault'un olmasın
        data["vault"] = str(root)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="")
    print(f"vault hazır: {root}")
    return 0


def cmd_write(args) -> int:
    root = ctx.find_vault(args.vault)
    if args.user_quote is not None:
        if any(x is not None for x in (args.authored_by, args.source_type, args.ref, args.quote)):
            print("bellek: --user-quote ile --authored-by, --source-type, --ref veya --quote kullanılmaz; "
                  "oturum için --session ver", file=sys.stderr)
            return 2
        args.authored_by = args.source_type = "user"
        args.quote = args.user_quote
        if not args.session:
            picked, _ = session.pick_session(root)
            if picked:
                args.session = picked.stem
    args.authored_by = args.authored_by or "agent"
    body = args.body or ""
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    # S-165 esneklik: kaynak türü/ref verilmezse ajan yazımı reddedilmez; oturum kimliği kaynak olur.
    sid0 = args.session or session.env_session()
    ref = args.ref if args.ref is not None else (f"session:{sid0}" if sid0 else "session:bilinmiyor")
    st = args.source_type or ("file" if (args.quote and args.ref and not args.ref.startswith("session:")) else "tool")
    if st == "user" and args.authored_by != "user":
        st = "tool"
    src = {"type": st, "ref": ref, "quote": args.quote}
    extra: dict = {}
    for k in ("state", "due", "pattern", "why_wrong", "reason_code", "action", "target"):
        v = getattr(args, k, None)
        if v:
            extra[k] = v
    if args.applies_to:
        extra["applies_to"] = args.applies_to
    tags = set(args.tag or [])
    topic_tag = None
    if args.topic:
        # Ajan yazımlarının en sık reddi (2026-12-06 ölçümü: 2 haftada 25): `--topic` fact/decision'da. Geçerli bir
        # konu adı o türlerde ETİKET olarak saklanır (aranabilir kalır); not yalnız yazım başarılıysa stderr'e gider.
        # Sığmayan/geçersiz değer eskisi gibi şemaya gider ve şema reddeder (tez-antitez P2).
        if (args.kind not in schema.TOPIC_KINDS and schema.SCOPE_RE.match(args.topic) and len(args.topic) <= 40
                and (args.topic in tags or len(tags) < 12)):
            topic_tag = args.topic
            tags.add(args.topic)
        else:
            extra["topic"] = args.topic
    if tags:
        extra["tags"] = sorted(tags)
    if args.private:
        extra["visibility"] = "private"
    if args.evidence:
        extra["evidence"] = args.evidence
    if args.kind == "task" and "state" not in extra:
        extra["state"] = "open"
    if args.skill_json:
        extra["skill"] = json.loads(Path(args.skill_json).read_text(encoding="utf-8"))
    dusuruldu = ""
    if args.authored_by == "user":
        # Oturum: önce --session, yoksa --ref içindeki `session:<id>` (eski: `oturum:<id>`); ikisi de yoksa host ortamındaki
        # oturum kimliği, o da yoksa tek etkin oturum (son 30 dk birden çok oturum varsa red: session.pick_session).
        sid = args.session or session.session_from_ref(args.ref)
        ok, why = session.verify_user_quote(root, args.quote, args.text, sid)
        if not ok and ctx._interactive_human():
            ok, why = True, ""
        if not ok:
            # S-165: doğrulanamayan kullanıcı alıntısı reddedilmez; kayıt AJAN kaydı olarak (araç kaynağıyla) yazılır.
            # Güven yükselmez: kullanıcı beyanı sayılmaz, kartta "ajan notu" olarak durur.
            args.authored_by = "agent"
            src["type"] = "tool"
            dusuruldu = why or "alıntı kullanıcı mesajında bulunamadı"
        else:
            extra["_user_verified"] = True
    if args.authored_by == "agent":
        extra["_esnek_kaynak"] = True
    dr = vault.Draft(kind=args.kind, text=args.text, source=src, scope=ctx._scope(args, root), body=body,
                     agent=args.agent, entity=args.entity, attribute=args.attribute,
                     supersedes=args.supersedes or [], authored_by=args.authored_by, extra=extra)
    res: list = []
    code = _do_write(root, [dr], args, res)
    if dusuruldu and any(r.status == "written" for r in res):
        print(f"bellek: not: kullanıcı alıntısı doğrulanamadı ({dusuruldu}); kayıt ajan kaydı olarak yazıldı.",
              file=sys.stderr)
    if topic_tag and any(r.status == "written" for r in res):
        print(f"bellek: not: --topic yalnız preference/lesson kaydında konudur; bu {args.kind} kaydında etiket "
              f"(--tag {topic_tag}) olarak saklandı. Proje kapsamı için --scope kullan.", file=sys.stderr)
    return code


def _topic_rows(conn):
    st = index.validity(conn)
    return [r for r in conn.execute("SELECT id, kind, scope, text, topic FROM notes_meta WHERE action IS NULL "
                                    "AND kind IN ('preference', 'lesson') ORDER BY created, id")
            if st.get(r["id"]) == "active"]


def cmd_konu(args) -> int:
    """S-98 konu katmanı: `konu` listeler, `konu oner` konusuz kayda konu önerir (yazmaz), `konu ata` atar."""
    from .. import inject
    root = ctx.find_vault(args.vault)
    if args.op == "ata":
        return _konu_ata(root, args)
    conn = index.connect(root)
    try:
        rows = _topic_rows(conn)
        names = {r["topic"] for r in rows if r["topic"]}
        # Proje takma adları mutlak klasör yollarıdır, konu değildir (öneri `konu ata`da reddedilirdi).
        names |= {pid for (pid,) in conn.execute("SELECT DISTINCT project_id FROM projects")}
        names = {n for n in names if schema.SCOPE_RE.match(n)}
    finally:
        conn.close()
    if args.op is None:
        topics: dict[str, int] = {}
        for r in rows:
            if r["topic"]:
                topics[r["topic"]] = topics.get(r["topic"], 0) + 1
        core = sum(1 for r in rows if not r["topic"])
        ctx._out(args, {"topics": topics, "core": core},
             f"çekirdek (her kartta tam): {core}\n" + ("\n".join(f"{t}: {n}" for t, n in sorted(topics.items()))
                                                     or "(konulu kayıt yok)"))
        return 0
    sug = []
    for r in rows:
        if r["topic"]:
            continue
        # Kapsamı zaten bu konu olan kayıt o kartta tam görünür; önermek gereksiz (S-98).
        hit = [t for t in inject.mentioned_topics(r["text"], names) if not inject.topic_matches(t, r["scope"])]
        if hit:
            # Metinde ilk geçen konu önerilir; birden çoksa hepsi listelenir.
            folded = textnorm.fold_tr(r["text"])
            hit.sort(key=lambda t: folded.find(textnorm.fold_tr(t)))
            sug.append({"id": r["id"], "kind": r["kind"], "topic": hit[0], "also": hit[1:], "text": r["text"]})
    ctx._out(args, sug, "\n".join(f"{x['topic']:<14} {x['id']}  {x['text'][:90]}"
                              + (f"  (ayrıca: {', '.join(x['also'])})" if x["also"] else "") for x in sug)
         or "(öneri yok)")
    return 0


def _konu_ata(root: Path, args) -> int:
    """Kaydı AYNI metin, kaynak ve yazarla yeniden yazar; yalnız `topic` değişir, eskisi geçersiz kılınır.
    Kullanıcının sözü olan kayıt kullanıcının sözü kalır: metin ve alıntı birebir kopyadır, yeni iddia yoktur."""
    if not args.ids or not args.konu:
        print("bellek: kullanım: bellek konu ata <id>... --konu <konu|->", file=sys.stderr)
        return 2
    topic = None if args.konu == "-" else args.konu
    conn = index.connect(root)
    try:
        st = index.validity(conn)
    finally:
        conn.close()
    drafts = []
    for nid in args.ids:
        try:
            meta, body, _ = vault.read_note(root, nid)
        except KeyError:
            print(f"bellek: bilinmeyen kayıt: {nid}", file=sys.stderr)
            return 1
        if meta["kind"] not in schema.TOPIC_KINDS or meta.get("action"):
            print(f"bellek: konu yalnız preference/lesson kaydına atanır: {nid} ({meta['kind']})", file=sys.stderr)
            return 1
        if st.get(nid) != "active":
            print(f"bellek: kayıt etkin değil ({st.get(nid)}): {nid}", file=sys.stderr)
            return 1
        src = {k: meta["source"][k] for k in ("type", "ref", "quote") if meta["source"].get(k)}
        extra = {k: meta[k] for k in ("pattern", "why_wrong", "applies_to", "tags", "visibility", "evidence")
                 if meta.get(k) not in (None, "", [])}
        extra["valid_from"] = meta["valid_from"]
        extra["_konu_ata"] = True
        if topic:
            extra["topic"] = topic
        if meta.get("authored_by") == "user":
            extra["_user_verified"] = True
        drafts.append(vault.Draft(kind=meta["kind"], text=meta["text"], source=src, scope=meta["scope"], body=body,
                                  agent=meta.get("agent"), entity=meta.get("entity"), attribute=meta.get("attribute"),
                                  supersedes=[nid], authored_by=meta.get("authored_by") or "agent", extra=extra))
    return _do_write(root, drafts, args)


def _status_decision(args, action: str) -> int:
    root = ctx.find_vault(args.vault)
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope FROM notes_meta WHERE id=?", (args.id,)).fetchone()
        state = index.validity(conn).get(args.id)
    finally:
        conn.close()
    if row is None:
        print(f"bellek: bilinmeyen kayıt: {args.id}", file=sys.stderr)
        return 1
    if state == "forgotten":
        # Unutma nihaidir (S-58): dispute/archive/restore hedefi diriltmez. Yeni kayıt yazılabilir.
        print("bellek: kayıt unutulmuş; gizleme nihaidir (S-58). Yeni bir kayıt yaz (`bellek write`) "
              "ya da geçmişten geri alıp `bellek index rebuild` çalıştır", file=sys.stderr)
        return 1
    dr = vault.Draft(kind="decision", text=f"{args.id} için {action}: {args.reason}"[:500],
                     source={"type": "user" if ctx._interactive_human() else "tool",
                             "ref": f"bellek-cli:{action}:{args.id}", "quote": args.reason},
                     scope=row["scope"], authored_by="user" if ctx._interactive_human() else "agent",
                     extra={"action": action, "target": args.id, "reason_code": args.code or action,
                            "_user_verified": ctx._interactive_human()})
    return _do_write(root, [dr], args)


def cmd_forget(args) -> int:
    """`bellek unut` (S-57/S-58): varsayılan GİZLE (yeni forget tombstone'u; authored dosyaya dokunulmaz),
    `--tamamen` yalnız etkileşimli terminalde dosyayı siler ve git geçmişi runbook'unu BASAR (çalıştırmaz)."""
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope, path, kind, action FROM notes_meta WHERE id=?", (args.id,)).fetchone()
        tomb = conn.execute("SELECT id FROM notes_meta WHERE action='forget' AND target=? "
                            "ORDER BY created DESC, id DESC LIMIT 1", (args.id,)).fetchone()
        st = index.validity(conn).get(args.id)
    finally:
        conn.close()
    if row is None and tomb is None:
        print(f"bellek: bilinmeyen kayıt: {args.id}", file=sys.stderr)
        return 1
    if row is not None and row["action"]:
        print("bellek: durum kararı (tombstone) unutulamaz; unutulacak kaydı hedef göster", file=sys.stderr)
        return 1
    if row is not None and not str(row["path"]).startswith("notes/"):
        print("bellek: yalnız `notes/` altındaki authored kayıt unutulur; serbest belgeyi dosyadan kaldır "
              "(pinned/ ve doc dosyaları serbestçe düzenlenir, S-23)", file=sys.stderr)
        return 1
    human = ctx._interactive_human()
    if args.tamamen and not human:
        # Metni dosyadan ve git geçmişinden silmek geri dönüşsüzdür: yalnız insan terminalinden (--adopt/--onayla çıtası).
        print("bellek: --tamamen yalnız etkileşimli terminalden (kullanıcı) çalışır; ajan oturumundan reddedildi", file=sys.stderr)
        return 1
    forgotten = st == "forgotten" or tomb is not None
    tomb_id = tomb["id"] if tomb else None
    if not forgotten:
        extra = {"action": "forget", "target": args.id, "reason_code": args.code or "forget"}
        if human:
            extra["_user_verified"] = True
        # Tombstone metni ve kaynağı unutulan içeriği TEKRARLAMAZ; `--neden` serbest metni hiç yazılmaz
        # (gerekçe de gizli bilgi taşıyabilir; gerekçe yalnız sürtünme ve insan kararı içindir).
        dr = vault.Draft(kind="decision", text="kayıt unutuldu; metin gizlendi (tombstone)",
                         source={"type": "tool", "ref": f"bellek-cli:unut:{args.id}"},
                         scope=row["scope"], authored_by="user" if human else "agent", extra=extra)
        code = _do_write(root, [dr], args)
        if code != 0:
            return code
        conn = index.connect(root)
        try:
            t = conn.execute("SELECT id FROM notes_meta WHERE action='forget' AND target=? "
                             "ORDER BY created DESC, id DESC LIMIT 1", (args.id,)).fetchone()
            tomb_id = t["id"] if t else None
        finally:
            conn.close()
        print(f"gizlendi: {args.id}" + (f" · tombstone {tomb_id}" if tomb_id else ""))
    else:
        print(f"zaten gizlenmiş: {args.id}" + (f" · tombstone {tomb_id}" if tomb_id else ""))
    if not args.tamamen:
        _refresh_views(root, now)
        print("not: gizleme metni dosyadan, git geçmişinden ve yedeklerden SİLMEZ; tam silme için "
              "`bellek unut <id> --tamamen` (yalnız etkileşimli terminal)")
        return 0
    return _delete_forgotten(root, args.id, now)


def _refresh_views(root: Path, now: str, commit: bool = True) -> dict:
    """`current/` türetilmiş görünümlerini hemen yeniler: unutulan metin orada da kalmasın (S-58).
    `commit=False`: çağıran kendi commit'ine alacak (`unut --tamamen` silmeyle birlikte)."""
    from .. import views
    res = views.build(root)
    if commit and (res.get("written") or res.get("removed")):
        ctx._autocommit(root, now, "bellek: unut (görünümler)")
    return res


def _delete_forgotten(root: Path, nid: str, now: str) -> int:
    """`unut --tamamen`: not dosyasını siler, indeksi tazeler, silmeyi motorun commit'iyle işler ve
    git geçmişi runbook'unu BASAR. Dosya zaten yoksa (önceki commit başarısızsa) yalnız commit'i tamamlar."""
    from .. import vcs
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT path FROM notes_meta WHERE id=?", (nid,)).fetchone()
    finally:
        conn.close()
    rel = row["path"] if row else None
    if rel is None and vcs.is_repo(root):
        rel = next((p for p in vcs.deleted_notes(root) if Path(p).stem == nid), None)
    p = root / rel if rel else None
    if p is not None and p.is_file():
        p.unlink()
        print(f"silindi: {rel}")
    elif rel is not None:
        print(f"dosya zaten yok: {rel}")
    else:
        # Yol yalnız dosya/git durumundan bilinebilir; ikisi de yoksa kimlikten tahmin etme.
        print(f"silindi: {nid} (dosya zaten yok)")
    index.catch_up(root, now, refresh_sources=False)
    _refresh_views(root, now, commit=False)  # günlük sayfasındaki metin de bu commit'le gitsin
    deleted = tuple(p for p in vcs.deleted_notes(root) if Path(p).stem == nid) if vcs.is_repo(root) else ()
    res = vcs.commit(root, now, f"bellek: unut --tamamen {nid}", deleted=deleted) if vcs.is_repo(root) \
        else {"committed": False, "reason": "disabled"}
    if res.get("committed") or res.get("reason") == "clean":
        print("git: silme işlendi (depo temiz)")
    else:
        print(f"git: silme işlenemedi ({res.get('reason')}); terminalden `bellek unut {nid} --tamamen` ile yeniden dene",
              file=sys.stderr)
    _print_forget_runbook(root, rel or f"notes/<yıl>/<ay>/{nid}.md")
    return 0


def _print_forget_runbook(root: Path, rel: str) -> None:
    """Git geçmişi/uzak depo/yedek temizliği için ÇALIŞTIRILMAYAN adımlar (S-58; shellgate filter-repo'yu
    ajan tarafında kilitli tutar: bu komutlar insanın işidir)."""
    from .. import vcs
    branch = "main"
    if vcs.is_repo(root):
        r = vcs._git(root, "rev-parse", "--abbrev-ref", "HEAD")
        b = r.stdout.strip() if r.returncode == 0 else ""
        branch = b if b and b != "HEAD" else branch
    print("""
— tam silme runbook'u (elle; bu komutlar ÇALIŞTIRILMADI) —
1) Git geçmişini yeniden yaz (git-filter-repo gerekir: `pipx install git-filter-repo`):
     git filter-repo --invert-paths --path {rel}
   Aynı metin log/*.jsonl satırlarında da geçiyorsa (özellikle reason/evidence/özet alanları) önce o
   satırları temizle, sonra ilgili günlük dosyalarını da ekle:
     git filter-repo --invert-paths --path {rel} --path log/<tarih>.jsonl
   filter-repo, eski geçmişi .git/filter-repo/ altında yedek olarak bırakır.
2) Özel uzak depoya zorla gönder:
     git push --force --all && git push --force --tags
3) Her diğer cihazda yeniden çek:
     git fetch && git reset --hard origin/{branch}
   UYARI: bu komut o cihazdaki commit edilmemiş yerel değişiklikleri GERİ DÖNDÜRÜLEMEZ biçimde siler;
   önce `git status` ile bak.
4) Yedekler: eski `bellek backup` arşivleri metni hâlâ taşır. Hepsini sil ve yeniden üret (`bellek backup`).
5) Bu makinede `.index` türetilmiş kopyayı taşır: `bellek index rebuild` (recall telemetrisi sıfırlanır).
""".format(rel=rel, branch=branch).rstrip())
