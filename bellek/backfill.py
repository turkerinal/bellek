"""Sohbet geçmişinden içe aktarma: Claude Code oturum kayıtları (`~/.claude/projects/*/*.jsonl`).

Her oturum için DETERMİNİSTİK bir `episode` üretir (model yok, özetleme yok): ilk kullanıcı
mesajının başı, mesaj sayısı, düzenlenen dosyalar, zaman aralığı. Ham transkript hafızaya
kopyalanmaz. `<private>` blokları ve gizli bilgi desenleri yazma yolunda zaten elenir/reddedilir.
Aynı oturum ikinci kez içe aktarılırsa içerik özeti aynı olduğundan no-op'tur.

Bu modül YAPMAZ: transkripti değiştirmez, ağ kullanmaz, model çağırmaz.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import textnorm, vault

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
SYNTHETIC = ("<task-notification>", "<agent-message", "<system-reminder", "<command-", "<local-command", "Caveat:")


def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def summarize_session(path: Path) -> dict | None:
    prompts, edits, first_ts, last_ts, sid, cwd = [], [], None, None, None, None
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            d = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(d, dict):
            continue
        ts = d.get("timestamp")
        if ts:
            first_ts = first_ts or ts
            last_ts = ts
        sid = sid or d.get("sessionId")
        cwd = cwd or d.get("cwd")
        msg = d.get("message")
        if not isinstance(msg, dict):
            msg = {}
        if d.get("type") == "user" and not d.get("isMeta") and msg.get("role") == "user":
            t = _text_of(msg.get("content")).strip()
            if t and not t.startswith(SYNTHETIC):
                prompts.append(t)
        if d.get("type") == "assistant" and isinstance(msg.get("content"), list):
            for c in msg["content"]:
                if isinstance(c, dict) and c.get("type") == "tool_use" and c.get("name") in EDIT_TOOLS:
                    fp = (c.get("input") or {}).get("file_path") or (c.get("input") or {}).get("notebook_path")
                    if fp and fp not in edits:
                        edits.append(fp)
    if not prompts or not sid:
        return None
    return {"session": sid, "first": first_ts, "last": last_ts, "cwd": cwd, "prompts": prompts, "edits": edits}


def draft_for(summary: dict, scope: str = "global") -> vault.Draft:
    """Tek oturum özetinden TEK episode taslağı."""
    first, _ = textnorm.strip_private(" ".join(summary["prompts"][0].split()))
    head = first[:160] + ("…" if len(first) > 160 else "")
    text = f"Claude Code oturumu {summary['session'][:8]} ({(summary['first'] or '')[:10]}): {head}"[:500]
    body = (f"{text}\n\n## Özet (deterministik)\n- kullanıcı mesajı: {len(summary['prompts'])}\n"
            f"- düzenlenen dosya: {len(summary['edits'])}\n- zaman: {summary['first'] or '-'} → {summary['last'] or '-'}\n"
            f"- çalışma dizini: {summary['cwd'] or '-'}\n" + ("\n## Dosyalar\n" + "\n".join(f"- {e}" for e in summary["edits"][:50]) if summary["edits"] else ""))
    return vault.Draft(kind="episode", text=text, body=body, scope=scope, authored_by="import",
                       source={"type": "tool", "ref": f"claude-transcript:{summary['session']}"},
                       extra={"tags": ["sohbet-gecmisi"]})


def run(root: Path, transcripts: Path, *, now: str, dry_run: bool = False, scope_of=None) -> dict:
    files = sorted(Path(transcripts).expanduser().glob("*.jsonl"))
    sums = [s for s in (summarize_session(f) for f in files) if s]
    drafts = [draft_for(s, scope_of(s["cwd"]) if scope_of else "global") for s in sums]
    if dry_run:
        return {"dry_run": True, "sessions": len(sums), "items": [d.text for d in drafts]}
    res = vault.write_retry(root, drafts, now=now, turn_id=f"backfill-{now}") if drafts else []
    out = {"sessions": len(sums), "written": 0, "noop": 0, "rejected": []}
    for d, r in zip(drafts, res):
        if r.status == "rejected":
            out["rejected"].append({"text": d.text[:80], "reason": r.reason})
        else:
            out[r.status] += 1
    return out
