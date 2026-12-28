"""Kasa dışında açılan oturumlar: dört aracın kendi yerel deposundan salt okunur üst bilgi.

bellek kancaları yalnız kasada yüklüdür; başka klasördeki oturum `.index/sessions`a hiç düşmez. İlk mesaj burada
yalnız konu etiketi seçmek ve bellek'in başlattığı işleri elemek için okunur, dönen satıra girmez."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

AZAMI = 60  # araç başına en yeni aday
GECICI = {"tmp", "temp", ".cache", "test", "tests"}
KUYRUK = 262_144
BELLEK_ISI = re.compile(r"\W{0,3}\[bellek (?:handoff|scheduled|review|swarm|web)\b")  # devir, kutu ve zamanlanmış iş; kendi satırları var


def _ev(var: str, *yol: str) -> Path:
    return Path(os.environ.get(var) or Path.home().joinpath(*yol))


def _db(p: Path):
    c = sqlite3.connect(p.absolute().as_uri() + "?mode=ro", uri=True, timeout=1)
    c.row_factory = sqlite3.Row
    return closing(c)


def _sn(iso) -> int:
    """ISO zaman → epoch; agy'nin 0001 yılı ve bozuk değer 0."""
    try:
        t = datetime.fromisoformat(re.sub(r"\.\d+", "", str(iso)).replace("Z", "+00:00")).timestamp()
    except (ValueError, OverflowError, OSError):
        return 0
    return max(0, int(t))


def _uri_yolu(uri) -> str:
    """`file:///a%20b` → `/a b`; yerel dosya adresi değilse boş (çekirdekte urllib yok)."""
    if not isinstance(uri, str) or not uri.startswith("file:///"):
        return ""
    return re.sub(rb"%([0-9A-Fa-f]{2})", lambda m: bytes.fromhex(m[1].decode()), uri[7:].encode()).decode("utf-8", "replace")


def _mtime(*yollar: Path) -> int:
    return max((int(p.stat().st_mtime) for p in yollar if p.is_file()), default=0)


def _kuyruk(p: Path) -> list[dict]:
    with p.open("rb") as f:
        f.seek(max(0, f.seek(0, 2) - KUYRUK))
        ham = f.read()
    return list(_satirlar(ham.split(b"\n")))


def _satirlar(ham):
    for s in ham:
        try:
            o = json.loads(s)
        except ValueError:  # yarım ilk/son satır
            continue
        if isinstance(o, dict):
            yield o


def _metin(icerik) -> str:
    if isinstance(icerik, list):
        icerik = next((x.get("text") for x in icerik if isinstance(x, dict) and x.get("type") == "text"), "")
    return icerik if isinstance(icerik, str) else ""


def _opencode(esik: int):
    with _db(_ev("XDG_DATA_HOME", ".local", "share") / "opencode/opencode.db") as c:
        for r in c.execute("select id, directory, time_created, time_updated, time_busy, time_idle from session_v2 "
                           "where parent_id is null and time_archived is null and time_updated >= ? "
                           "order by time_updated desc limit ?", (esik * 1000, AZAMI)).fetchall():
            m = c.execute("select data from session_message where session_id = ? and type = 'user' order by seq limit 1",
                          (r["id"],)).fetchone()
            ilk = json.loads(m["data"]).get("text") if m else ""
            yield (r["id"], r["directory"], (r["time_busy"] or r["time_created"]) // 1000, r["time_updated"] // 1000,
                   (r["time_idle"] or 0) >= (r["time_busy"] or 0), ilk)


def _claude(esik: int):
    kok = _ev("CLAUDE_CONFIG_DIR", ".claude")
    acik = {}
    for p in (kok / "sessions").glob("*.json"):
        try:
            o = json.loads(p.read_text(encoding="utf-8"))
            acik[o["sessionId"]] = o
        except (OSError, ValueError, KeyError, TypeError):
            continue
    dosyalar = sorted(((_mtime(p), p) for p in (kok / "projects").glob("*/*.jsonl")), reverse=True)
    for son, p in [d for d in dosyalar if d[0] >= esik][:AZAMI]:
        with p.open("rb") as f:
            ilk = next((o for o in _satirlar(f.readline(2_000_000) for _ in range(60)) if o.get("type") == "user"), None)
        # `opencode`: OpenCode'un Claude sağlayıcısı; aynı oturum OpenCode deposunda zaten var.
        if not ilk or ilk.get("isSidechain") or ilk.get("entrypoint") == "opencode":
            continue
        tur = next((o for o in reversed(_kuyruk(p)) if o.get("type") == "user" and o.get("promptSource")), ilk)
        yield (p.stem, ilk.get("cwd"), _sn(tur.get("timestamp")), son, acik.get(p.stem, {}).get("status") != "busy",
               _metin((ilk.get("message") or {}).get("content")))


def _codex(esik: int):
    kok = _ev("CODEX_HOME", ".codex")
    dbler = sorted(kok.glob("state_*.sqlite"), key=_mtime)
    if not dbler:
        return
    with _db(dbler[-1]) as c:
        rows = c.execute("select id, cwd, source, created_at, updated_at, rollout_path, first_user_message from threads "
                         "where archived = 0 and updated_at >= ? order by updated_at desc limit ?", (esik, AZAMI)).fetchall()
    for r in rows:
        if str(r["source"]).startswith("{"):  # {"subagent": ...}
            continue
        p = Path(r["rollout_path"])
        olay = next(((o, t) for o in reversed(_kuyruk(p) if p.is_file() else [])
                     if (t := (o.get("payload") or {}).get("type")) in ("task_started", "task_complete", "turn_aborted")), None)
        bitti = bool(olay) and olay[1] != "task_started"
        bas = _sn(olay[0].get("timestamp")) if olay and not bitti else r["created_at"]
        yield r["id"], r["cwd"], bas, max(r["updated_at"], _mtime(p)), bitti, r["first_user_message"]


def _agy(esik: int):
    kok = Path.home() / ".gemini/antigravity-cli"
    with _db(kok / "conversation_summaries.db") as c:
        rows = c.execute("select conversation_id, workspace_uris, status, not_fully_idle, last_modified_time, "
                         "last_user_input_time, preview from conversation_summaries where parent_conversation_id = '' "
                         "and nesting_depth = 0 and (last_modified_time >= ? or last_modified_time < '0002') "
                         "order by last_modified_time < '0002' desc, last_modified_time desc limit ?",
                         (datetime.fromtimestamp(esik, timezone.utc).strftime("%Y-%m-%d %H:%M:%S"), AZAMI)).fetchall()
    for r in rows:
        sid = r["conversation_id"]
        if not re.fullmatch(r"[A-Za-z0-9-]{1,64}", sid):
            continue
        p = kok / "conversations" / f"{sid}.db"
        # İlk tur sürerken özet zamanları boştur (0001): konuşma dosyası ve açılış kilidi kullanılır.
        son = _sn(r["last_modified_time"]) or _mtime(p, p.with_name(p.name + "-wal"))
        bas = _sn(r["last_user_input_time"]) or _mtime(kok / "presence" / f"{sid}.lock") or son
        uri = next(iter(json.loads(r["workspace_uris"] or "[]")), "")
        ilk = r["preview"]
        if not ilk and p.is_file():  # özet boşken bellek işi yalnız ilk adımdan tanınır
            with _db(p) as k:
                a = k.execute("select step_payload from steps order by idx limit 1").fetchone()
            ham = bytes(a[0] or b"")[:4096].decode("utf-8", "ignore") if a else ""
            ilk = next((ham[m.start():] for m in [re.search(r"\[bellek (?:handoff|scheduled|review|swarm|web)\b", ham)] if m), "")
        yield (sid, _uri_yolu(uri), bas, son,
               r["status"] != "CASCADE_RUN_STATUS_RUNNING" and not r["not_fully_idle"], ilk)


OKUYUCULAR = {"opencode": _opencode, "claude": _claude, "codex": _codex, "agy": _agy}


def _icinde(p: Path, kok: Path) -> bool:
    return p == kok or kok in p.parents


def klasor(cwd, root: Path) -> str | None:
    """Listelenecek klasörün son adı. Kasa (kancalar yazar), geçici ve test dizinleri None; ev dizini `~`."""
    if not isinstance(cwd, str) or not cwd:
        return None
    if re.match(r"/[A-Za-z]:", cwd):  # file:///C:/…
        cwd = cwd[1:]
    p, ev = Path(os.path.realpath(cwd)), Path(os.path.realpath(Path.home()))
    if _icinde(p, Path(os.path.realpath(root))):
        return None
    if p == ev:
        return "~"
    evde = _icinde(p, ev)
    if not evde and _icinde(p, Path(os.path.realpath(tempfile.gettempdir()))):
        return None
    parcalar = (p.relative_to(ev) if evde else p).parts
    return None if GECICI & {x.casefold() for x in parcalar} else p.name or None


def tara(root: Path, esik: int):
    """(araç, ham oturum kimliği, klasör adı, tur başı, son etkinlik, bitti, ilk mesaj). Okunamayan depo atlanır."""
    for arac, oku in OKUYUCULAR.items():
        try:
            for sid, cwd, bas, son, bitti, ilk in oku(esik):
                ad, ilk = klasor(cwd, root), ilk if isinstance(ilk, str) else ""
                if ad and son >= esik and not BELLEK_ISI.match(ilk) and "[kaydetme]" not in ilk:
                    yield arac, sid, ad, min(bas or son, son), son, bitti, ilk
        except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error):
            continue  # araç kurulu değil ya da depo biçimi değişmiş
