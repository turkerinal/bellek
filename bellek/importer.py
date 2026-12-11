"""Markdown yardımcı vault'undan içe aktarma — kaynak vault'a YAZMAZ (salt-okunur).

Her içe aktarılan kayıt `source.type=file` taşır: ref = eski dosyanın mutlak yolu,
quote = o dosyadan birebir satır. Böylece eski vault yerinde kaldıkça kaynak `fresh`,
satır değişince `stale`, dosya silinince `missing` olur (D4) ve köken kaybolmaz.
`--dry-run` hiçbir şey yazmaz, yalnız ne yapılacağını listeler.
"""

from __future__ import annotations

import re
from pathlib import Path

from . import frontmatter, vault
from .companion import COMPANION as STARTERS
from . import constants as C

SKIP_DIRS = {".git", ".obsidian", ".claude", ".codex", ".opencode", ".kiro", ".omp", ".agents", "daily",
             "node_modules", "__pycache__", "Arşiv", "Arsiv"}
BULLET = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.*\S)\s*$")
CARD = re.compile(r"^##\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2})\s*·\s*(.*?)\s*·\s*(\S+)\s*$")


def _companion_dir(root: Path) -> Path | None:
    cands = [p for p in root.iterdir() if p.is_dir() and (p / "Core.md").exists()]
    return cands[0] if len(cands) == 1 else None


def _one_claim(text: str) -> str:
    text = " ".join(text.split())
    lim = C.get("text_max_chars")
    if len(text) <= lim:
        return text
    m = re.match(r"(.{20,%d}?[.!?])\s" % (lim - 1), text)
    return m.group(1) if m else text[: lim - 1] + "…"


def _src(path: Path, quote: str) -> dict:
    return {"type": "file", "ref": str(path.resolve()), "quote": quote.strip()}


def _section_bullets(text: str, heading_rx: str | None = None) -> list[str]:
    out, active = [], heading_rx is None
    for line in text.splitlines():
        if line.startswith("#"):
            if heading_rx is not None:
                active = re.search(heading_rx, line, re.IGNORECASE) is not None
            continue
        if active:
            m = BULLET.match(line)
            if m and len(m.group(1)) >= 3:
                out.append(m.group(1))
    return out


def collect(old: Path) -> list[vault.Draft]:
    old = Path(old).resolve()
    drafts: list[vault.Draft] = []
    comp = _companion_dir(old)
    if comp:
        core = comp / "Core.md"
        for b in dict.fromkeys(_section_bullets(core.read_text(encoding="utf-8"))):
            drafts.append(vault.Draft("preference", _one_claim(b), _src(core, b), authored_by="import"))
        rules = comp / "Kurallar.md"
        if rules.exists():
            for b in _section_bullets(rules.read_text(encoding="utf-8")):
                drafts.append(vault.Draft("lesson", _one_claim(b), _src(rules, b), authored_by="import",
                                          extra={"pattern": _one_claim(b), "why_wrong": "kullanıcı düzeltmesi (içe aktarıldı)"}))
        threads = comp / "Threads.md"
        if threads.exists():
            for b in _section_bullets(threads.read_text(encoding="utf-8"), r"active|open|aktif|açık"):
                drafts.append(vault.Draft("task", _one_claim(b), _src(threads, b), authored_by="import", extra={"state": "open"}))
        last = comp / "Last-Session.md"
        if last.exists():
            drafts += _cards(last)
        journal = comp / "Journal.md"
        if journal.exists():
            drafts += _sections(journal, "episode")
    for sub, kind in (("notes", None), ("knowledge", "fact")):
        d = old / sub
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*.md")):
            if any(part in SKIP_DIRS or part.startswith(".") for part in p.relative_to(old).parts):
                continue
            dr = _note(p, kind)
            if dr:
                drafts.append(dr)
    rc = old / "receipts"
    if rc.is_dir():
        for p in sorted(rc.glob("*.md")):
            dr = _note(p, "episode")
            if dr:
                drafts.append(dr)
    return drafts


def _cards(path: Path) -> list[vault.Draft]:
    out, cur, head = [], [], None
    lines = path.read_text(encoding="utf-8").splitlines()
    for line in lines + ["## 0000-00-00 00:00 · son · x"]:
        m = CARD.match(line)
        if m or (line.startswith("## ") and head):
            if head and cur:
                body = "\n".join(cur).strip()
                first = next((l.strip(" -*") for l in cur if l.strip(" -*")), head)
                out.append(vault.Draft("episode", _one_claim(f"{head}: {first}"), _src(path, first),
                                       body=f"## {head}\n\n{body}", authored_by="import"))
            head, cur = (line[3:].strip() if line.startswith("## ") else None), []
        elif head:
            cur.append(line)
    return out


def _sections(path: Path, kind: str) -> list[vault.Draft]:
    out, head, cur = [], None, []
    for line in path.read_text(encoding="utf-8").splitlines() + ["## \0"]:
        if line.startswith("## "):
            body = [l for l in cur if l.strip()]
            if head and body:
                first = body[0].strip(" -*")
                out.append(vault.Draft(kind, _one_claim(f"{head}: {first}"), _src(path, first),
                                       body="\n".join(cur).strip(), authored_by="import"))
            head, cur = line[3:].strip(), []
        elif head:
            cur.append(line)
    return out


_KIND_MAP = {"preference": "preference", "fact": "fact", "task": "task", "person": "fact", "decision": "decision",
             "receipt": "episode", "lesson": "lesson", "procedure": "procedure"}


def _note(p: Path, force_kind: str | None) -> vault.Draft | None:
    raw = p.read_text(encoding="utf-8", errors="replace")
    meta, body = {}, raw
    if raw.lstrip().startswith("---"):
        try:
            meta, body = frontmatter.parse(raw)
        except frontmatter.FrontmatterError:
            meta, body = {}, raw
    if meta.get("generated") or meta.get("visibility") == "private" or meta.get("kind") in ("index", "receipt-index"):
        return None  # türetilmiş liste/görünüm: bilgi değil
    lines = [l.strip() for l in body.splitlines() if l.strip() and not l.strip().startswith(("---", "<!--"))]
    content = [l for l in lines if not l.startswith("#")]
    if not content:
        return None
    first = content[0].lstrip("-*+ ").strip()
    if len(first) < 3:
        return None
    title = meta.get("title") or (lines[0].lstrip("# ").strip() if lines[0].startswith("#") else "")
    kind = force_kind or _KIND_MAP.get(str(meta.get("kind", "")), "fact")
    text = _one_claim(f"{title}: {first}" if title and title not in first else first)
    extra: dict = {}
    if kind == "task":
        extra["state"] = "done" if str(meta.get("status", "")).lower() in ("done", "cancelled") else "open"
    if kind == "lesson":
        extra.update(pattern=text, why_wrong="içe aktarıldı")
    if kind == "procedure":
        kind = "fact"
    return vault.Draft(kind, text, _src(p, first), body=body.strip(), authored_by="import", extra=extra)


COMPANION_PIN = ("Core.md", "Soul.md", "Kurallar.md", "Last-Session.md", "Threads.md")


def copy_companion(old: Path, new: Path) -> list[str]:
    """Elle düzenlenen companion dosyalarını `pinned/` altına kopyalar (her oturum kartına girer,
    düzenlenebilir belge olarak kalır). Var olan hedefin üzerine yazmaz; Journal sabitlenmez."""
    comp = _companion_dir(Path(old).resolve())
    if not comp:
        return []
    done = []
    for name in COMPANION_PIN + ("Journal.md",):
        src = comp / name
        if not src.is_file():
            continue
        dst = Path(new) / ("pinned" if name in COMPANION_PIN else "companion") / name
        if dst.exists() and dst.read_text(encoding="utf-8") != STARTERS.get(name):
            continue  # kullanıcının dokunduğu dosya korunur
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8", newline="")
        done.append(dst.relative_to(new).as_posix())
    return done


def run(old: Path, new: Path, *, now: str, dry_run: bool = False, companion: bool = False) -> dict:
    drafts = collect(old)
    if dry_run:
        return {"dry_run": True, "count": len(drafts),
                "items": [{"kind": d.kind, "text": d.text, "ref": d.source["ref"]} for d in drafts]}
    vault.init_vault(new)
    res = vault.write_retry(new, drafts, now=now, turn_id=f"import-{now}")
    out = {"written": 0, "noop": 0, "rejected": [], "companion": copy_companion(old, new) if companion else []}
    for d, r in zip(drafts, res):
        if r.status == "rejected":
            out["rejected"].append({"text": d.text[:80], "reason": r.reason})
        else:
            out[r.status] += 1
    return out
