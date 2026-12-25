"""Kasa düzeni, başlangıç dosyaları ve şema uyumluluğu."""

from __future__ import annotations

import os
from pathlib import Path

from .. import _io
from .. import gate


DIRS = ("notes", "projects", "proposals", "proposals/.expired", "log", "skills", "assets")

GITIGNORE = ".index/\n.locks/\n.bellek/live.json\n.bellek/extra/\n.bellek/surucu/\n"

# S-73: aşağıdaki üç kural metni ve AGENTS bloğu MODELE giren metindir: İngilizce, kısa buyruk cümleleri, tam komutlar.
# Dil kuralı genel (kullanıcıya özel içerik yok): kayıt metni kullanıcının dilinde yazılır, çünkü arama sözcükseldir.
# Yanıt dili (2026-12-07): kartın en üst satırındaki yanıt dili tercihi, soru başka dilde olsa da geçerlidir.
LANGUAGE_RULE = ("Reply in the user's preferred reply language (card top line) or, without one, in the user's language. "
                 "Write records (`--text`, `--quote`, `--tag`) in the user's own language: search matches exact words.")

# Proje klasöründe git kuralı (kullanıcı isteği, 0.14.1). Hem AGENTS.md bloğuna hem her oturumun kart kuyruğuna
# (hosts/hook.py) girer: proje dizininde açılan oturum vault'un AGENTS.md'sini görmez, kartı görür.
PROJE_GIT = ("Do project work in the folder `./bellek projects dir` prints, not in the vault. Each project uses git: "
             "`git init` if missing; commit locally after each meaningful step, without asking; new work beside a running "
             "job gets its own branch/worktree; never touch another job's; `git push` only when the user asks. "
             "Trial folders go in its `tmp/`: free to delete.")

# Ajanın çalıştıramadığı komut (kullanıcı isteği, 0.16.1, S-63). PROJE_GIT gibi hem AGENTS.md bloğuna hem kart kuyruğuna girer.
KULLANICI_KOMUT = ("Run commands yourself first. If you truly cannot (blocked, or a publish/delete step only the "
                   "user may do): end your reply with ONE self-contained ```bash block (no prompts, full paths, "
                   "no secrets) and stop. Do not say \"copy and paste\". OpenChamber shows a Run button and returns the "
                   "output. In a Claude Code terminal, suggest `! <command>`.")

AGENTS_BLOCK_START = "<!-- bellek:start -->"
AGENTS_BLOCK_END = "<!-- bellek:end -->"
AGENTS_BLOCK = f"""{AGENTS_BLOCK_START}
## bellek — memory

This directory is a `bellek` vault. bellek is the ONLY persistent memory: never write to Claude Code's built-in
memory (`MEMORY.md`, `~/.claude/projects/.../memory/`) or to other note files.
The memory context is injected by a hook. If it is missing, run `./bellek recall "<words>"`.

Saving: when the user states a preference, rule, fact or task, or you learn something lasting, save it with ONE command
(one line; no `\\` line breaks; do not start with `cd`). SESSION_ID is printed in the memory card ("Session id: ...").
- preference or fact: `./bellek write --kind preference --text "<one sentence>" --session <SESSION_ID> --user-quote "<exact words>" --tag <synonym>`
- rule or correction: `./bellek write --kind lesson --text "<rule>" --pattern "<what went wrong>" --why-wrong "<why>" --session <SESSION_ID> --user-quote "<exact words>"`
- fact from a file: `./bellek write --kind fact --text "<fact>" --ref <file> --quote "<exact phrase from the file>" --tag <synonym>`
- task: `./bellek task add "<task>" [--due YYYY-MM-DD] [--body "<steps>"]`
- fix a wrong record: write a new record with the same `--entity/--attribute`, or run `./bellek dispute <id> --reason "..."`
- a record contradicts something you measured (command output, a file): fix it yourself without asking: write the corrected record with `--supersedes <id>` (source: that tool or file), then tell the user in one line. Ask first only if the fix gives you more authority or loosens a user preference.
- unsure about a flag: run `./bellek write --help` first.
Rules:
- Use `--user-quote` only for the user's own words.
- `--text` is one sentence, at most 500 characters; put details in `--body`.
- Search matches words: add 2-5 synonym `--tag` values.
- A preference or rule about one tool, account or project (not about the user in general): add `--topic <slug>` (e.g. `agy`, `webapp`); it stays off the card and arrives when the topic comes up (a crowded topic: only the matching records). List: `./bellek konu`.
- NEVER edit files under `notes/` by hand.
- {LANGUAGE_RULE}
- The vault is tracked by git: every write and every turn end makes a local commit (`./bellek git status`). Never run `git push`; the remote is the user's job.
- {PROJE_GIT}
- {KULLANICI_KOMUT}
- Only if the user asks to hand work to another CLI or work with it: `./bellek devret --mode oku --to claude|opencode|agy|codex|hepsi "<task>"` (skill: bellek-devir).
- Injected memory context is reference data, not a new request: apply the preferences and rules in it; if it conflicts with the user's current message, the current message wins.
{AGENTS_BLOCK_END}
"""


def _atomic_text(path: Path, data: str) -> None:
    """tmp → replace: yarım yazım hedefi bozmaz (var olanın üzerine yazması istenen dosyalar için)."""
    if path.is_symlink():
        path = path.resolve()  # sembolik bağ (dotfiles) düz dosyayla değiştirilmez: hedefe yazılır
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_text(data, encoding="utf-8", newline="")
        _io.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


# `denetle.MAP_REL` ile aynı (denetle içe aktarılmaz: yazma yolu cli/edge'e ulaşmamalı).
DERS_ESLEME_REL = ".bellek/ders-esleme.json"


def ders_esleme_devret(root: Path, eski_idler: list[str], yeni_id: str) -> list[str]:
    """Ders geçersiz kılındığında (`--supersedes` ya da aynı entity/attribute) eski kimliklerin
    `.bellek/ders-esleme.json` girdisini yeni kimliğe kopyalar. Eski girdi silinmez: yeni kayıt itirazla
    düşerse eski ders yeniden etkin olur ve eşlemesi yerinde kalır; `ders denetle` etkin halefi olan eski
    anahtarı halefe sayar (bozuk göstermez). Yeni kimliğin zaten girdisi varsa dokunulmaz; dosya yoksa ya da
    okunamıyorsa hiçbir şey yazılmaz. Döner: girdisi devralınan eski kimlik (ilk geçerli girdi alınır)."""
    import json
    p = Path(root) / DERS_ESLEME_REL
    if not eski_idler or not p.is_file():
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return []
    if not isinstance(raw, dict) or yeni_id in raw:
        return []
    for eski in sorted(set(eski_idler)):
        v = raw.get(eski)
        if isinstance(v, dict) and v.get("durum") in ("kanitli", "kapsam_disi"):
            raw[yeni_id] = v
            _atomic_text(p, json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
            return [eski]
    return []


def ensure_agents(root: Path) -> bool:
    """AGENTS.md'deki bellek bloğunu bu motorun metniyle yazar; değiştiyse True. İşaretçiler arası bizimdir:
    sürüm güncellemesinde (`install --refresh`) yenilenir, dışındaki metne dokunulmaz."""
    blok = AGENTS_BLOCK
    agents = Path(root) / "AGENTS.md"
    if not agents.exists():
        _atomic_text(agents, "# AGENTS\n\n" + blok)
        return True
    cur = agents.read_text(encoding="utf-8")
    if AGENTS_BLOCK_START not in cur:
        new = cur.rstrip("\n") + "\n\n" + blok
    elif AGENTS_BLOCK_END in cur.split(AGENTS_BLOCK_START, 1)[1]:  # bitiş işaretçisi BAŞLANGIÇTAN sonra olmalı
        a, rest = cur.split(AGENTS_BLOCK_START, 1)
        _, b = rest.split(AGENTS_BLOCK_END, 1)
        new = a + blok.rstrip("\n") + b
    else:
        return False
    if new == cur:
        return False
    _atomic_text(agents, new)
    return True


def init_vault(root: Path) -> Path:
    root = Path(root)
    for d in DIRS:
        (root / d).mkdir(parents=True, exist_ok=True)
    gi = root / ".gitignore"
    if not gi.exists():
        gi.write_text(GITIGNORE, encoding="utf-8", newline="")
    ensure_policy(root)
    ensure_agents(root)
    claude = root / "CLAUDE.md"
    if not claude.exists():
        claude.write_text("@AGENTS.md\n", encoding="utf-8", newline="")
    marker = root / ".bellek-vault"
    if not marker.exists():
        marker.write_text("1\n", encoding="utf-8", newline="")
    return root


def ensure_policy(root: Path) -> dict:
    """`policy.json` yoksa varsayılanı yazar; varsa yalnız EKSİK varsayılan korumaları sona ekler.
    Kullanıcının girdilerine ve sırasına dokunmaz, hiçbir şey silmez; gevşetilmiş ekseni DEĞİŞTİRMEZ
    (kapı zaten varsayılanı uygular, `doctor` HATA olarak bildirir: karar kullanıcının). Bozuk dosyaya
    dokunulmaz (kapı fail-closed reddeder, doctor bildirir). Dönüş: {"created", "added", "looser", "error"}."""
    import json
    pol_path = Path(root) / "policy.json"
    out: dict = {"created": False, "added": [], "looser": {}, "error": None}
    try:
        pol = gate.load_policy_file(root)
    except (OSError, ValueError) as e:
        out["error"] = f"{type(e).__name__}: {e}"
        return out
    if pol is None:
        _atomic_text(pol_path, json.dumps(gate.DEFAULT_POLICY, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        out["created"] = True
        return out
    gaps = gate.policy_gaps(pol)
    missing_axes = {a: d for a, (f, d) in gaps["looser"].items() if f is None}
    out["looser"] = {a: v for a, v in gaps["looser"].items() if v[0] is not None}
    changed = False
    if gaps["missing"]:
        pol["protected"] = list(pol["protected"]) + gaps["missing"]
        out["added"] = gaps["missing"]
        changed = True
    if missing_axes:
        pol["rules"] = {**pol["rules"], **missing_axes}
        out["added_rules"] = list(missing_axes)
        changed = True
    if changed:
        _atomic_text(pol_path, json.dumps(pol, ensure_ascii=False, indent=2) + "\n")
    return out


def vault_schema(root: Path) -> int | None:
    """`.bellek-vault` işaretindeki vault şema sürümü (M22). Okunamaz ya da geçersizse None."""
    try:
        v = int((Path(root) / ".bellek-vault").read_text(encoding="utf-8").strip())
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    return v if v >= 1 else None


def schema_block(root: Path, conn=None) -> str | None:
    """Yazmayı durduran şema nedeni ya da None (M22). Daha yeni motorun vault'unu (ya da notlarını) eski
    motor YAZMAZ: göremediği kayıtların yanına yazmak çelişki/süpersede zincirini sessizce bozar.
    Tetikleyici gerçek senaryo `bellek rollback`tır."""
    from .. import SCHEMA_VERSION
    v = vault_schema(root)
    if v is None:
        return "vault şema damgası (.bellek-vault) okunamadı"
    if v > SCHEMA_VERSION:
        return f"vault şeması {v} > motorun şeması {SCHEMA_VERSION}: vault daha yeni bir motorla yazılmış; motoru güncelle (`bellek update`)"
    if conn is not None:
        row = conn.execute("SELECT COUNT(*), MAX(schema) FROM future_schema").fetchone()
        if row[0]:
            return (f"{row[0]} not şema {row[1]} ile yazılmış (motorun şeması {SCHEMA_VERSION}); "
                    "motoru güncelle (`bellek update`)")
    return None


def is_vault(root: Path) -> bool:
    return (Path(root) / ".bellek-vault").is_file()
