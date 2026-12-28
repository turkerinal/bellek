"""Önerileri listeleme, onaylama ve reddetme."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import audit, index, night, vault
from .records import _do_write


def cmd_proposals(args) -> int:
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    if args.op == "list":
        items = [{"id": m["id"], "action": m["action"], "targets": m.get("targets"), "expires_at": m.get("expires_at"),
                  "rationale": m.get("rationale"), "ozet": _proposal_lines(p)}
                 for m, p in night.list_proposals(root, include_expired=args.all)]
        ctx._out(args, items, "\n".join(f"{i['id']} [{i['action']}] {i['targets']} · {i['rationale']}" for i in items) or "(öneri yok)")
        return 0
    found = [(m, p) for m, p in night.list_proposals(root, include_expired=args.op == "revive") if m["id"] == args.id]
    if not found:
        print(f"bellek: öneri yok: {args.id}", file=sys.stderr)
        return 1
    meta, p = found[0]
    if args.op == "show":
        raw = p.read_text(encoding="utf-8")
        if args.detay or args.json:
            print(raw)  # önceki ham Markdown sözleşmesi
        else:
            from .. import frontmatter
            _, body = frontmatter.parse(raw)
            # Kanıt kimlikleri kalsın; bütünlük özetleri yalnız ayrıntıda.
            info = {k: v for k, v in meta.items() if k != "evidence"}
            info["evidence"] = [ev["id"] for ev in meta.get("evidence") or [] if isinstance(ev, dict) and "id" in ev]
            print(json.dumps(info, ensure_ascii=False), body.strip(), sep="\n")
        return 0
    if args.op == "revive":
        if p.parent.name != ".expired":
            print("bellek: öneri zaten açık", file=sys.stderr)
            return 1
        os.replace(p, root / "proposals" / p.name)
        print(f"açıldı: {args.id} (süresi dolmuşsa kapı yine reddeder; gece yeniden önerir)")
        return 0
    kanal = getattr(args, "kanal", None)
    if kanal:
        # Etkileşimsiz insan kanalı (Telegram düğmesi): yalnız ajan ortamı DIŞINDA kabul edilir; ajan kabuğundan
        # bu çağrıyı kabuk kapısı (shellgate.proposal_decision) ayrıca RET eder. Kimlik, kararı veren Telegram
        # kullanıcısıdır (bot yalnız eşleşmiş sahibin düğmesini iletir).
        kimlik = str(getattr(args, "kimlik", "") or "")
        if ctx._agent_env() or ctx._agent_ancestor():
            print("bellek: öneri kanalı ajan oturumundan kullanılamaz", file=sys.stderr)
            audit.count(root, now, "gate_blocked", reason="proposal_channel_agent")
            return 1
        if not kimlik.isdigit():
            print("bellek: --kanal telegram için sayısal --kimlik gerekir", file=sys.stderr)
            return 2
        ref = f"telegram:{kimlik}:proposal:{args.id}"
    elif ctx._interactive_human():
        ref = f"bellek-cli:proposal:{args.id}"
    elif ctx._opencode_user_shell():
        # OpenChamber Run düğmesi / OpenCode `!komut`: kullanıcının tıkladığı etkileşimsiz insan kanalı.
        kanal, ref = "run", f"opencode-run:proposal:{args.id}"
    else:
        # S-144: ajan ister, kararı kullanıcı verir (pencere ya da Telegram, tek dokunuş). Ajan kendine onay veremez.
        fiil = "ONAYLANSIN" if args.op == "approve" else "REDDEDİLSİN"
        metin = (f"Ajan şu bellek önerisinin {fiil} mı diye soruyor:\n\n{meta['id']} [{meta['action']}] "
                 f"{meta.get('targets')}\n{meta.get('rationale') or ''}\n" + "\n".join(_proposal_lines(p))
                 + "\n\nOnaylıyor musunuz?")
        ozet = p.read_bytes()
        if not ctx._insan_onayi(root, now, "bellek — öneri kararı", metin, {"tur": "oneri", "oneri": meta["id"]},
                            "öneri onayı/reddi yalnız kullanıcı tarafından yapılır: etkileşimli terminal, OpenChamber Run "
                            "düğmesi ya da Telegram", "proposal_non_interactive"):
            return 1
        if not p.is_file() or p.read_bytes() != ozet:
            print("bellek: öneri onay beklenirken değişti; karar uygulanmadı", file=sys.stderr)
            return 1
        now = ctx.utcnow()
        kanal, ref = "iste", f"bellek-onay:proposal:{args.id}"
    action = "approve" if args.op == "approve" else "reject"
    already = False
    if action == "approve":
        ok, why = night.gate_check(root, meta, now)
        if not ok and why.startswith("target_inactive:"):
            # Hedeflerin hepsi zaten arşivliyse onayın etkisi önceden uygulanmıştır (ör. kullanıcı elle arşivledi):
            # yeniden arşivlenmez, karar yazılır ve öneri kapanır. Biri bile aktifse ya da başka gerekçe: RET.
            conn = index.connect(root)
            try:
                st = index.validity(conn)
            finally:
                conn.close()
            already = bool(meta.get("targets")) and all(st.get(t) == "archived" for t in meta["targets"])
        if not ok and not already:
            print(f"bellek: kapı reddetti: {why}", file=sys.stderr)
            return 1
    dr = vault.Draft(kind="decision", text=f"öneri {args.id}: {action}" + (f" — {args.reason}" if args.reason else ""),
                     source={"type": "user", "ref": ref, "quote": args.reason or action},
                     authored_by="user", extra={"action": action, "target": args.id, "reason_code": args.reason or action,
                                                "_user_verified": True})
    code = _do_write(root, [dr], args)
    if code == 0 and already:
        print(f"öneri {args.id}: hedef zaten arşivli; onay kaydedildi, öneri kapatıldı")
    if code == 0 and action == "approve" and not already:
        applied = night.apply(root, meta, now, authored_by="user")
        bad = [r for r in applied if r.status not in ("written", "noop")]
        if bad:  # onay kararı yazıldı ama arşivleme reddedildi: öneri açık kalır, sessiz başarı yok
            print("bellek: onay yazıldı ama uygulanamadı: " + "; ".join(r.reason for r in bad), file=sys.stderr)
            return ctx.EXIT_REJECTED
    if code == 0:
        (root / "proposals" / ".expired").mkdir(parents=True, exist_ok=True)  # boş klasör git'te yok
        os.replace(p, root / "proposals" / ".expired" / p.name)
        if kanal:
            audit.count(root, now, "proposal_decided", reason=f"{kanal}_{action}")
        ctx._autocommit(root, now, f"bellek: öneri {args.id} {action}" + (f" ({kanal})" if kanal else ""))
    return code


def _proposal_lines(p: Path) -> list[str]:
    """Öneri gövdesindeki madde satırları (`- eski: …`, `- yeni: …`): Telegram listesi için kısa özet."""
    from .. import frontmatter
    try:
        _, body = frontmatter.parse(p.read_text(encoding="utf-8"))
    except (frontmatter.FrontmatterError, OSError, UnicodeDecodeError):
        return []
    return [ln[2:].strip() for ln in body.splitlines() if ln.startswith("- ")][:6]
