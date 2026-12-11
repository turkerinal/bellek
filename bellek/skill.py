"""Skill: authored `procedure` kaydı (`skill: {...}`) → türetilmiş `SKILL.md` (11 §13).

Ajan beceri kaydını `bellek write` ile yazar; bu modül deterministik doğrulayıcıdan
geçirip `skills/<ad>/SKILL.md` (ve vault içi `.claude/skills/<ad>/SKILL.md`) üretir.
Reddedilen skill `skills/.rejected/` altına GEREKÇESİYLE yazılır (authored, silinmez).

Bu modül YAPMAZ: SKILL.md'yi elle düzenlenebilir kaynak saymaz; korumalı yola yazmaz.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from . import _io
from . import frontmatter, index
from . import constants as C

MARKER = "<!-- bellek:türetilmiş — elle düzenleme; kaynak: {id} -->"
NAME_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KNOWN_TOOLS = {"bash", "read", "write", "edit", "grep", "glob", "webfetch", "websearch", "bellek"}
DESTRUCTIVE = (
    re.compile(r"\brm\s+-[a-z]*r[a-z]*f?\s+(/|~|\$HOME|\*)"),
    re.compile(r"\bgit\s+push\s+(-f|--force)"),
    re.compile(r"\bgit\s+reset\s+--hard\b"),
    re.compile(r"\bmkfs\b|\bdd\s+if=.*\bof=/dev/"),
    re.compile(r":\(\)\s*\{\s*:\|:&\s*\};:"),
    re.compile(r"\bchmod\s+-R\s+777\s+/"),
    re.compile(r"curl[^|\n]*\|\s*(ba)?sh\b"),
)
PROTECTED_HINTS = ("policy.json", "AGENTS.md", ".claude/settings", "bellek/gate.py", "bellek/skill.py", "constants.py")


def validate(skill: dict, body: str, taken: set[str]) -> list[str]:
    errs = []
    if not isinstance(skill, dict):
        return ["skill bir nesne değil"]
    name = skill.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name) or len(name) > C.get("skill_name_max"):
        errs.append("name kebab-case ve ≤40 olmalı")
    elif name.startswith("bellek"):
        # Motorun kurduğu skill'lerin adı (`.claude/skills/bellek*/`): kapı ve tur sonu denetimi onları korur;
        # türetilmiş skill oraya yazılırsa motorun skill'inin üzerine geçer ya da kurcalama sayılırdı.
        errs.append("name 'bellek' ile başlayamaz (motorun skill'lerine ayrılmış)")
    elif name in taken:
        errs.append(f"name çakışıyor: {name}")
    for key, lim in (("description", C.get("skill_desc_max")), ("when_to_use", C.get("skill_when_max"))):
        v = skill.get(key)
        if not isinstance(v, str) or not v.strip():
            errs.append(f"{key} zorunlu")
        elif len(v) > lim:
            errs.append(f"{key} ≤{lim} karakter olmalı ({len(v)})")
    tools = skill.get("allowed_tools")
    if not isinstance(tools, list) or not tools or not all(isinstance(t, str) for t in tools):
        errs.append("allowed_tools boş olmayan liste olmalı")
    elif not set(tools) <= KNOWN_TOOLS:
        errs.append(f"bilinmeyen araç: {sorted(set(tools) - KNOWN_TOOLS)}")
    tests = skill.get("tests")
    if not isinstance(tests, list) or not tests or not all(isinstance(t, dict) and t.get("given") and t.get("expect") for t in tests):
        errs.append("en az bir test (given/expect) zorunlu")
    lines = body.splitlines()
    if len(lines) > C.get("skill_body_max_lines"):
        errs.append(f"gövde ≤{C.get('skill_body_max_lines')} satır olmalı")
    for rx in DESTRUCTIVE:
        if rx.search(body):
            errs.append(f"yıkıcı desen: {rx.pattern}")
    for h in PROTECTED_HINTS:
        if re.search(r"(>|tee|sed\s+-i|write|cp|mv)[^\n]*" + re.escape(h), body):
            errs.append(f"korumalı yola yazma: {h}")
    if "## Adımlar" not in body and "## Steps" not in body:
        errs.append("gövdede '## Adımlar' bölümü yok")
    return errs


def render(nid: str, skill: dict, body: str) -> str:
    meta = {"name": skill["name"], "description": skill["description"], "when_to_use": skill["when_to_use"],
            "allowed_tools": skill["allowed_tools"], "version": skill.get("version", 1), "source_record": nid}
    return frontmatter.dump(meta, MARKER.format(id=nid) + "\n\n" + body.strip() + "\n")


def _derived_dirs(root: Path) -> list[Path]:
    return [root / "skills", root / ".claude" / "skills"]


def sync(root: Path, now: str) -> dict:
    root = Path(root)
    conn = index.connect(root)
    try:
        state = index.validity(conn)
        rows = [r for r in conn.execute("SELECT id, path FROM notes_meta WHERE kind='procedure' AND skill_name IS NOT NULL ORDER BY created, id")
                if state.get(r["id"]) == "active"]
    finally:
        conn.close()
    taken: set[str] = set()
    ok, rejected = [], []
    keep: set[str] = set()
    for r in rows:
        meta, body = frontmatter.parse((root / r["path"]).read_text(encoding="utf-8"))
        sk = meta.get("skill") or {}
        errs = validate(sk, body, taken)
        if errs:
            _reject(root, r["id"], sk.get("name") or "adsiz", errs, now)
            rejected.append({"id": r["id"], "errors": errs})
            continue
        taken.add(sk["name"])
        keep.add(sk["name"])
        content = render(r["id"], sk, body)
        for d in _derived_dirs(root):
            p = d / sk["name"] / "SKILL.md"
            p.parent.mkdir(parents=True, exist_ok=True)
            try:
                same = p.exists() and p.read_text(encoding="utf-8") == content
            except (OSError, UnicodeDecodeError):
                same = False  # okunamayan hedef: üzerine yazılır (türetilmiş dosyadır)
            if not same:
                tmp = p.with_name(f".SKILL.{os.getpid()}.{os.urandom(4).hex()}.tmp")  # eşzamanlı sync'ler ezmesin
                try:
                    tmp.write_text(content, encoding="utf-8", newline="")
                    tmp.replace(p)
                finally:
                    tmp.unlink(missing_ok=True)
        ok.append(sk["name"])
    removed = []
    for d in _derived_dirs(root):
        if not d.is_dir():
            continue
        for sub in sorted(d.iterdir()):
            sm = sub / "SKILL.md"
            if sub.name.startswith(".") or sub.name in keep or not sm.is_file():
                continue
            try:
                derived = "bellek:türetilmiş" in sm.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # okunamayan dosya kullanıcıya aittir; silinmez
            if derived and not sub.is_symlink():
                _io.rmtree(sub)
                removed.append(sub.name)
    return {"ok": ok, "rejected": rejected, "removed": sorted(set(removed))}


def _reject(root: Path, nid: str, name: str, errs: list[str], now: str) -> None:
    d = root / "skills" / ".rejected"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{nid}.md"
    if p.exists():
        return
    meta = {"record": nid, "name": name, "rejected_at": now, "errors": errs}
    body = "# Reddedilen skill\n\n" + "\n".join(f"- {e}" for e in errs) + "\n\nDüzeltip yeni kayıt yaz (`--supersedes " + nid + "`).\n"
    from .vault import _atomic_write_new
    _atomic_write_new(p, frontmatter.dump(meta, body))
