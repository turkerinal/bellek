"""Vault ve tek yazma yolu (D1, D2, D3, D10, D14).

Her kayıt tek bir yeni dosyadır; hiçbir authored dosya yerinde düzenlenmez. Durum
değişikliği yeni bir `decision` kaydıdır. Saat sınırdan ENJEKTE edilir: `write()`
`now` olmadan çağrılırsa `TypeError` (deterministik yazma).

Bu modül YAPMAZ: ağ kullanmaz, model çağırmaz, skor hesaplamaz, enjeksiyon üretmez.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import _io
from . import audit, frontmatter, gate, index, schema, secretscan, textnorm
from . import similar as similar_mod
from . import constants as C
from .locking import LockBusy, WriteLock

DIRS = ("notes", "projects", "proposals", "proposals/.expired", "log", "skills", "assets")

GITIGNORE = ".index/\n.locks/\n.bellek/live.json\n.bellek/extra/\n"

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
- preference or fact: `./bellek write --kind preference --text "<one sentence>" --source-type user --ref session:<SESSION_ID> --quote "<the user's exact words>" --authored-by user --tag <synonym>`
- rule or correction: `./bellek write --kind lesson --text "<rule>" --pattern "<what went wrong>" --why-wrong "<why>" --source-type user --ref session:<SESSION_ID> --quote "<exact words>" --authored-by user`
- information you produced or read from a file (NOT the user's words): `./bellek write --kind fact --text "<fact>" --source-type file --ref <file> --quote "<exact phrase from the file>" --authored-by agent --tag <synonym>`
- task: `./bellek task add "<task>" [--due YYYY-MM-DD] [--body "<steps>"]`
- fix a wrong record: write a new record with the same `--entity/--attribute`, or run `./bellek dispute <id> --reason "..."`
- a record contradicts something you measured (command output, a file): fix it yourself without asking: write the corrected record with `--supersedes <id>` (source: that tool or file), then tell the user in one line. Ask first only if the fix gives you more authority or loosens a user preference.
- unsure about a flag: run `./bellek write --help` first.
Rules:
- Use `--authored-by user` only with the user's own words as `--quote`.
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


@dataclass
class Draft:
    kind: str
    text: str
    source: dict
    scope: str = schema.GLOBAL_SCOPE
    body: str = ""
    agent: str | None = None
    entity: str | None = None
    attribute: str | None = None
    supersedes: list[str] = field(default_factory=list)
    authored_by: str = "agent"
    extra: dict = field(default_factory=dict)  # state/due/pattern/why_wrong/applies_to/action/target/reason_code/skill/tags


@dataclass
class WriteResult:
    status: str  # written | noop | rejected
    id: str | None = None
    path: str | None = None
    reason: str = ""
    superseded: list[str] = field(default_factory=list)
    similar: list[dict] = field(default_factory=list)  # yazılan kayda yakın aktif kayıtlar (uyarı; S-66)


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
    from . import SCHEMA_VERSION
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


def _parse_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _atomic_write_new(path: Path, data: str) -> None:
    """Aynı dizinde tmp → fsync → link/replace → fsync(dir). Var olan dosyanın üzerine YAZMAZ."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # pid + rastgele ek: çökmüş bir yazımın bıraktığı tmp, pid yeniden kullanılınca O_EXCL ile
    # her yazmayı düşürüyordu. Artık yalnız doctor'un temizleyeceği bir artık olarak kalır.
    tmp = path.parent / f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _io.O_BINARY, 0o644)
    try:
        os.write(fd, data.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    try:
        # link: hedef varsa FileExistsError (os.replace sessizce ezerdi; kilitsiz çağıranlar: öneri, reddedilen skill).
        try:
            os.link(tmp, path)
        except FileExistsError:
            raise
        except OSError:  # bağ desteklenmeyen dosya sistemi: önce denetle, sonra replace
            if path.exists():
                raise FileExistsError(str(path)) from None
            _io.replace(tmp, path)
        else:
            tmp.unlink()
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if hasattr(os, "O_DIRECTORY"):
        dfd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)


def _alloc_id(root: Path, date: str, slug: str) -> tuple[str, Path]:
    y, m = date[:4], date[5:7]
    d = root / "notes" / y / m
    base = f"{date}-{slug}"
    nid, n = base, 1
    while (d / f"{nid}.md").exists():
        n += 1
        nid = f"{base}-{n}"
    return nid, d / f"{nid}.md"


def _finalize_source(root: Path, src: dict, now: str) -> dict:
    src = {k: v for k, v in dict(src).items() if v not in (None, "")}
    if src.get("type") == "file":
        p = index.resolve_file_ref(root, src.get("ref", ""))
        if not p.is_file():
            raise schema.ValidationError("source.missing", f"kaynak dosya yok: {src.get('ref')}")
        # S-74: indeksle AYNI kural (index.source_status): en çok `source_max_bytes` okunur, ham metinde geçen alıntı
        # normalleştirilmeden kabul edilir. Eskiden her yazım dosyanın tamamını okuyup normalleştiriyordu (yüzlerce
        # MB'lık kaynakta saniyeler); tavanın ötesindeki alıntıyı indeks zaten `stale` sayardı.
        cache: dict = {}  # ipucu aynı okumayı kullanır (yazma kilidi altında dosya ikinci kez okunmaz)
        if index.source_status(root, src, cache=cache) != "fresh":
            try:
                hint = index.quote_hint(root, src, cache=cache)
            except Exception:  # noqa: BLE001 — ipucu yardımcıdır; ret kararı ve kodu değişmez
                hint = ""
            raise schema.ValidationError("source.quote_not_found",
                                         "alıntı kaynak dosyada birebir bulunamadı (verify_quotes); --quote, --ref ile verilen "
                                         "dosyada kelimesi kelimesine geçen bir ifade olmalı" + (f" — hint: {hint}" if hint else ""))
    src["hash"] = schema.source_hash(src)
    return src


def _esnek_source(root: Path, dr, src: dict, now: str) -> dict:
    """S-165: CLI'dan gelen AJAN yazımında dosya kaynağı doğrulanamazsa (dosya yok / alıntı dosyada yok) kayıt
    reddedilmez, araç (`tool`) kaynağıyla yazılır: dosya doğrulaması iddiası düşer, kayıt kalır. Kullanıcı beyanı,
    gece ve doktor bakımı yolları bu esnekliği almaz (onlarda doğrulama şarttır)."""
    try:
        return _finalize_source(root, src, now)
    except schema.ValidationError as e:
        if not (dr.extra.get("_esnek_kaynak") and dr.authored_by == "agent"
                and e.code in ("source.missing", "source.quote_not_found")):
            raise
        audit.count(root, now, "kaynak_esnetildi", code=e.code)
        print(f"bellek: not: {e.code}; kaynak doğrulanamadı, kayıt araç kaynağıyla (tool) yazıldı.", file=sys.stderr)
        return _finalize_source(root, {**src, "type": "tool"}, now)


# Kartta, recall satırında ve görünümlerde SATIR İÇİ basılan alanlar. Gövde (body) ve
# kaynak alıntısı çok satırlı olabilir; bunlara dokunulmaz.
ONE_LINE_FIELDS = ("pattern", "why_wrong", "owner", "reason_code", "due")


def _flat(v):
    """Satır kırıcı taşıyan dizeyi tek satıra indirip kırpar; temiz değer (ve dize olmayan) AYNEN
    döner — meşru kayıtların entity/attribute anahtarı ve içerik özeti değişmez."""
    if not isinstance(v, str):
        return v
    flat = textnorm.one_line(v)
    return v if flat == v else flat.strip()


def _one_line_extra(extra: dict) -> dict:
    """Satır içi basılan ek alanları tek satıra indirir (reddetmez: bkz. `_build`)."""
    out = dict(extra)
    for k in ONE_LINE_FIELDS:
        if k in out:
            out[k] = _flat(out[k])
    if isinstance(out.get("tags"), list):
        # Yalnız indirgeme sonucu BOŞALAN etiket ("\n") düşer; zaten boş olanı şema yine reddeder.
        out["tags"] = [f for t in out["tags"] for f in [_flat(t)] if f != "" or t == ""]
    return out


def _build(root: Path, dr: Draft, now: str, turn_id: str) -> tuple[dict, str]:
    # Tek satır alanları REDDEDİLMEZ, tek satıra indirilir: kanca/içe aktarma yolları (dosya adı,
    # devir çıktısı, dispute gerekçesi) satır sonu taşıyabilir ve ret o kaydı sessizce kaybettirirdi;
    # sondaki `\n` gibi zararsız durumlar da kırılmaz. Ayrıntılı çok satırlı içerik gövdeye gider.
    text, n1 = textnorm.strip_private(dr.text.strip())
    text = _flat(text)
    body, n2 = textnorm.strip_private(dr.body or "")
    src = dict(dr.source)
    if src.get("quote"):
        src["quote"], n3 = textnorm.strip_private(src["quote"])
    else:
        n3 = 0
    meta = {
        "kind": dr.kind, "scope": dr.scope, "text": text, "status": "active",
        "created": now, "valid_from": dr.extra.get("valid_from", now), "turn_id": turn_id,
        "authored_by": dr.authored_by, "supersedes": sorted(set(dr.supersedes)),
        "source": _esnek_source(root, dr, src, now),
    }
    for k in ("agent", "entity", "attribute"):
        v = _flat(getattr(dr, k))
        if v:
            meta[k] = v
    for k, v in _one_line_extra(dr.extra).items():
        if k in ("valid_from", "_user_verified", "_user_unverified_reason", "_zincir_birlestir", "_konu_ata",
                 "_esnek_kaynak"):
            continue
        if v not in (None, "", []):
            meta[k] = v
    meta["_private_stripped"] = n1 + n2 + n3
    return meta, body


def write_retry(root: Path, drafts: list[Draft], *, now: str, turn_id: str, session: str = "",
                attempts: int = 8, base_delay: float = 0.05) -> list[WriteResult]:
    """Sınırlı yeniden deneme (17 §2.4: kilit yarışı tur kaybı üretiyorsa). Kuyruk yok;
    `attempts` tükenirse `LockBusy` yine yükselir ve çağıran exit 75 verir."""
    import random
    import time
    rnd = random.Random(os.getpid())
    for i in range(attempts):
        try:
            return write(root, drafts, now=now, turn_id=turn_id, session=session)
        except LockBusy:
            if i == attempts - 1:
                raise
            time.sleep(base_delay * (2 ** min(i, 4)) * (0.5 + rnd.random()))
    raise LockBusy("unreachable")


def write(root: Path, drafts: list[Draft], *, now: str, turn_id: str, session: str = "") -> list[WriteResult]:
    """Tek kilit tutuşunda bir turun kayıtlarını yazar.

    Hata yolları gözlenebilirdir: kilit yarışı `LockBusy` (CLI: exit 75), doğrulama
    reddi `WriteResult(status='rejected', reason=<kod>)`, aynı içerik `noop`.
    """
    root = Path(root)
    _parse_iso(now)  # biçim yanlışsa ValueError
    pol_hash = gate.policy_sha256(root)
    try:
        lock = WriteLock(root / ".locks" / "write.lock")
        lock.__enter__()
    except LockBusy:
        audit.count(root, now, "lock_conflict")
        raise
    results: list[WriteResult] = []
    try:
        if lock.recovered:
            audit.count(root, now, "lock_recovered", previous=str(lock.previous_owner))
            audit.count(root, now, "self_healed", kind="lock")
        index.ensure(root, now)  # kurulmamışsa kilitli tek kurulum; kancanın açık indeksi silinmez
        conn = index.connect(root)
        try:
            block = schema_block(root, conn)
            if block:
                return [_reject(root, now, "vault_too_new", block, {"turn": turn_id, "kind": dr.kind})
                        for dr in drafts]
            since = (_parse_iso(now) - timedelta(seconds=C.get("echo_window_seconds"))).strftime("%Y-%m-%dT%H:%M:%SZ")
            echo_hashes = index.recent_injection_hashes(conn, since)
            for dr in drafts:
                results.append(_write_one(root, conn, dr, now, turn_id, session, pol_hash, echo_hashes))
            conn.commit()
        finally:
            conn.close()
    finally:
        lock.__exit__(None, None, None)
    return results


def _reject(root: Path, now: str, code: str, msg: str, ctx: dict | None = None) -> WriteResult:
    # ctx: hangi kaydın reddedildiğini sonradan bulmak için tur/tür/metin özeti. Metnin kendisi YAZILMAZ:
    # ret nedeni gizli bilgi de olabilir (secret_detected); özet yalnız eşleştirme içindir.
    audit.count(root, now, "write_rejected", code=code, **(ctx or {}))
    return WriteResult("rejected", reason=msg if msg.startswith(code) else (f"{code}: {msg}" if msg else code))


def _write_one(root, conn, dr: Draft, now, turn_id, session, pol_hash, echo_hashes) -> WriteResult:
    rctx = {"turn": turn_id, "kind": dr.kind, "authored_by": dr.authored_by,
            "text_sha": textnorm.norm_text_hash(dr.text or "")[:16], "chars": len(dr.text or "")}

    def _rej(code: str, msg: str) -> WriteResult:
        return _reject(root, now, code, msg, rctx)

    try:
        meta, body = _build(root, dr, now, turn_id)
    except schema.ValidationError as e:
        return _rej(e.code, str(e))
    stripped = meta.pop("_private_stripped")
    # Diske gidecek kaydın TAMAMI taranır (meta özyinelemeli + gövde): pattern, tags, source.ref,
    # evidence, skill… ayrı ayrı sayılmaz, yeni alan kendiliğinden kapsanır. İletide alan ve desen
    # adı vardır, değerin kendisi yoktur.
    leaks = secretscan.scan_record(meta, body)
    if leaks:
        return _rej("secret_detected", f"gizli bilgi deseni: {secretscan.describe(leaks)}; kayıt yazılmadı")
    if dr.authored_by == "user" and not dr.extra.get("_user_verified"):
        why = dr.extra.get("_user_unverified_reason")
        return _rej("user_unverified",
                       "authored_by=user yalnız kancanın yakaladığı kullanıcı mesajında alıntı bulunursa "
                       "ya da etkileşimli terminalden yazılırsa geçer" + (f": {why}" if why else "") +
                       ". İçeriği sen ürettiysen (kullanıcının sözü değilse): --authored-by agent --source-type file "
                       "--ref <dosya> --quote \"<dosyada geçen ifade>\" ile yaz")
    if stripped:
        audit.count(root, now, "private_stripped", value=stripped)
    if not body.strip():
        body = meta["text"]
    chash = schema.content_hash(meta, body)
    dup = index.find_content_hash(conn, chash)
    # S-138: zincir birleştirme başı AYNI içerikle yeniden yazar ve onu (ve bütün eski halkaları) açıkça
    # geçersiz kılar; aynı içerik bu durumda yinelenme değil tek tarihçe kenarıdır. Yalnız iç bayrakla ve
    # yinelenen kayıt geçersiz kılınanlar arasındaysa geçer; başka her yazım eskisi gibi no-op'tur.
    if dup and dr.extra.get("_zincir_birlestir") and dup in (dr.supersedes or []):
        dup = None
    # S-153: konuyu geri almak (A → B → A) eski kaydın içeriğini yeniden üretir. Eşleşen kayıt artık etkin değilse
    # bu yinelenme değildir; no-op sayılınca atama geri alınamıyordu.
    if dup and dr.extra.get("_konu_ata"):
        st = index.validity(conn)
        dup = next((i for (i,) in conn.execute("SELECT id FROM notes_meta WHERE content_hash=? ORDER BY id", (chash,))
                    if st.get(i) == "active"), None)
    if dup:
        audit.count(root, now, "write_noop")
        return WriteResult("noop", id=dup, reason="aynı içerik zaten var")
    # S-102: otomatik yolun (içe aktarma, backfill, kanca, gece) yeniden getirdiği içerik unutulmuşsa yazılmaz;
    # aksi hâlde kaynak her yeniden okunduğunda unutulan olgu geri gelirdi. Ajan/kullanıcı bilerek yazarsa serbest (S-58).
    if dr.authored_by in ("import", "hook", "night"):
        gone = index.find_forgotten_content_hash(conn, chash)
        if gone:
            audit.count(root, now, "write_noop")
            return WriteResult("noop", id=gone, reason="aynı içerik unutulmuş; otomatik yol geri getirmez")
    # Yinelenen içerik no-op'tur (yukarıda); yankı kontrolü yalnız YENİ dosya üretecek yazıma uygulanır.
    # Aynı iddia (aynı kapsam + tür + metin) zaten aktifse, içe aktarma ve otomatik yollar yeni dosya
    # üretmez: kartta çift satır olmaz. Ajan bilinçli olarak ikinci kaynak ekleyebilir (yankı değilse).
    same = None
    echoed = textnorm.norm_text_hash(meta["text"]) in echo_hashes
    if dr.authored_by in ("import", "hook", "night") or echoed:
        same = index.find_same_claim(conn, meta["kind"], meta["scope"], meta["text"])
    # Aynı metinle AÇIKÇA geçersiz kılma (iş durumu değişikliği: `task done`) yankı değildir: metin
    # karta o kayıttan geldi, yeni kayıt onun yerini alır; çift satır da oluşmaz.
    restate = bool(same) and same in (dr.supersedes or [])
    if restate:
        same, echoed = None, False
    if same:
        audit.count(root, now, "write_noop")
        return WriteResult("noop", id=same, reason="aynı iddia zaten aktif (kaynak farklı)")
    # D10: enjekte edilen metin otomatik yolda geri yazılamaz. Dosyadan birebir alıntıyla yapılan
    # içe aktarma model çıktısı değildir; bu kuraldan muaftır.
    if echoed and dr.authored_by != "import":
        if dr.authored_by != "user":
            audit.count(root, now, "injection_echo")
            return _rej("injection_echo",
                           f"metin son {C.get('echo_window_seconds') // 3600} saatte enjekte edilen bağlamla aynı; kaynak gösteren yeni bilgi yaz")
        audit.count(root, now, "echo_override")
    # Süpersede: aynı scope+agent+entity+attribute aktif kayıtlar; eskisine dokunulmaz.
    auto_sup: list[str] = []
    if meta.get("entity") and meta.get("attribute") and not meta.get("action"):
        auto_sup = index.active_for_key(conn, meta["scope"], meta.get("agent"), meta["entity"], meta["attribute"])
    for sid in meta["supersedes"]:
        if not conn.execute("SELECT 1 FROM notes_meta WHERE id=?", (sid,)).fetchone():
            return _rej("supersedes", f"bilinmeyen hedef: {sid}")
    if meta.get("target") and not conn.execute("SELECT 1 FROM notes_meta WHERE id=?", (meta["target"],)).fetchone():
        if not (root / "proposals" / f"{meta['target']}.md").exists():
            return _rej("target", f"bilinmeyen hedef: {meta['target']}")
    meta["supersedes"] = sorted(set(meta["supersedes"]) | set(auto_sup))
    # Kural 2: kullanıcının kendi yazdığı tercih veya yetki/kural kaydı (`authored_by=user`, kind preference/lesson)
    # ajan tarafından tek başına değiştirilemez; kullanıcının onaylanmış beyanı (`authored_by=user` + `_user_verified`)
    # gerekir. Metni değiştirmeyen taşıma (`konu ata`) etkilenmez; bayat/çelişen olgu/karar/ajan kaydı serbesttir.
    if not meta.get("action") and meta["supersedes"] and not (dr.authored_by == "user" and dr.extra.get("_user_verified")):
        new_h = textnorm.norm_text_hash(meta["text"])
        for sid in meta["supersedes"]:
            row_t = conn.execute("SELECT kind, authored_by, text FROM notes_meta WHERE id=?", (sid,)).fetchone()
            if (row_t and row_t["authored_by"] == "user"
                    and row_t["kind"] in ("preference", "lesson")
                    and textnorm.norm_text_hash(row_t["text"]) != new_h):
                return _rej("user_approval_required",
                            f"kullanıcı {row_t['kind']} kaydı ({sid}) ajan tarafından tek başına değiştirilemez; "
                            "önce kullanıcıya sor ve onayını --authored-by user ile kaydet")
    slug = textnorm.slugify(meta["text"], C.get("slug_max_words"), C.get("slug_max_chars"))
    nid, path = _alloc_id(root, now[:10], slug)
    meta["id"] = nid
    try:
        schema.validate(meta, body)
    except schema.ValidationError as e:
        return _rej(e.code, str(e))
    data = frontmatter.dump(meta, body)
    _atomic_write_new(path, data)
    rel = path.relative_to(root).as_posix()
    row = {"turn_id": turn_id, "op": "write", "id": nid, "path": rel,
           "content_hash": chash, "file_sha256": textnorm.sha256_text(data), "policy_sha256": pol_hash,
           "session": session, "kind": meta["kind"], "authored_by": dr.authored_by}
    audit.log_event(root, now, row)
    try:
        index.record_provenance(conn, now, row)  # indeks kökü log satırından tanır (bkz. index köken)
        index.index_note(conn, root, path, now)
        if meta.get("action") == "forget":
            # Unutma aynı turda etkilidir: hedefin terimleri ve indeksteki metni silinir (S-58).
            index.enforce_forgotten(conn)
    except Exception as e:  # noqa: BLE001 — sınır: indeks türevdir, yazma tamamlandı; sayılır (D8)
        audit.count(root, now, "index_fail", error=type(e).__name__)
        audit.count(root, now, "failopen_total", where="write.index")
    # Ders geçersiz kılındıysa (`--supersedes` ya da aynı entity/attribute) `ders denetle` eşleme girdisi
    # yeni kimliğe taşınır; yoksa yeni ders yalnız kimlik değişti diye "kanıtsız" görünürdü.
    if meta["kind"] == "lesson" and not meta.get("action") and meta["supersedes"]:
        try:
            if ders_esleme_devret(root, meta["supersedes"], nid):
                audit.count(root, now, "ders_esleme_devir")
        except Exception as e:  # noqa: BLE001 — sınır: eşleme türevdir, yazma tamamlandı; sayılır (D8)
            audit.count(root, now, "failopen_total", where="write.ders_esleme", error=type(e).__name__)
    # S-66: yakın aktif kayıt uyarısı. Engellemez; aynı anahtar/süpersede ile kapanan kayıtlar yakın sayılmaz.
    # Yalnız elle yazılan yolda: içe aktarma ve otomatik yollar toplu/yinelenen üretir, uyarıyı gece turu verir.
    similar: list[dict] = []
    if not meta.get("action") and dr.authored_by not in ("import", "hook", "night"):
        try:
            similar = similar_mod.nearest(conn, kind=meta["kind"], scope=meta["scope"], agent=meta.get("agent"),
                                          text=meta["text"], exclude={nid, *meta["supersedes"]})
        except Exception as e:  # noqa: BLE001 — sınır: uyarı türevdir, yazma tamamlandı; sayılır (D8)
            audit.count(root, now, "failopen_total", where="write.similar", error=type(e).__name__)
    if similar:
        audit.count(root, now, "write_similar", value=len(similar))
    return WriteResult("written", id=nid, path=rel, superseded=auto_sup, similar=similar)


def read_note(root: Path, nid: str) -> tuple[dict, str, Path]:
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT path FROM notes_meta WHERE id=?", (nid,)).fetchone()
    finally:
        conn.close()
    if row is None:
        raise KeyError(nid)
    p = Path(root) / row["path"]
    meta, body = frontmatter.parse(p.read_text(encoding="utf-8"))
    return meta, body, p
