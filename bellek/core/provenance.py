"""Kayıtların yazma günlüğü ile doğrulanması."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path

from .. import schema


# ---------------------------------------------------------------- köken (provenance)
# `notes/` altındaki bir dosya ancak `log/` içinde onu yazan satır varsa ve diskteki baytlar o satırın
# `file_sha256` özetiyle tutuyorsa güvenilir kayıttır. Kapı yalnız dosya araçlarını görür; Bash ile
# bırakılan geçerli frontmatter'lı dosya da önceden indekslenip karta giriyordu. Doğrulanamayan not
# indekslenmez, `unverified` tablosuna düşer (doctor bildirir, `bellek doctor --adopt <id>` benimser).
# Log okuması ARTIMLIDIR: dosya başına bayt imleci (`log_cursor`); yalnız yeni satırlar okunur.

PROVENANCE_OPS = ("write", "import", "adopt")
NO_LOG = "log kaydı yok"  # import: eski sürüm satırı (yalnız yol); adopt: kullanıcı benimsemesi


def _log_rows(chunk: bytes):
    for line in chunk.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            continue  # bozuk satır: iter_log/doctor ayrıca bildirir
        if isinstance(row, dict) and row.get("op") in PROVENANCE_OPS and isinstance(row.get("path"), str):
            yield row


def _hash_or_none(v):
    # LOG_REQUIRED alanı olduğu için özetsiz satırlar "-" taşır: özet yok sayılır.
    return v if isinstance(v, str) and v not in ("", "-") else None


def _put_provenance(conn: sqlite3.Connection, row: dict, src: str) -> None:
    conn.execute("INSERT OR REPLACE INTO provenance(path, id, file_sha256, content_hash, src) VALUES(?,?,?,?,?)",
                 (row["path"], row.get("id"), _hash_or_none(row.get("file_sha256")),
                  _hash_or_none(row.get("content_hash")), src))


def record_provenance(conn: sqlite3.Connection, ts: str, row: dict) -> None:
    """Yazma yolu kendi log satırını hemen işler (imleç sonra aynı satırı yeniden okur; zararsız)."""
    _put_provenance(conn, row, f"{ts[:10]}.jsonl")


def sync_provenance(conn: sqlite3.Connection, vault: Path) -> int:
    """`log/YYYY-MM-DD.jsonl` dosyalarının yalnız imleçten sonraki tam satırlarını okur. Kısalan dosya
    baştan, kaybolan dosyanın satırları düşer (log silinirse not doğrulanmaz: fail-closed).

    S-59: çok cihazlı birleşim (union) günlüğe ARADAN satır sokabilir; bayt imleci o zaman yanlış yeri
    gösterir. İmleçle birlikte öneğin bayt özeti saklanır; önek değişmişse (özet tutmuyorsa) dosya
    baştan okunur. Böylece birleşimden gelen satırlar da köken tablosuna girer, notlar karantinaya düşmez."""
    d = Path(vault) / "log"
    cur = {r["file"]: (r["offset"], r["prefix_sha256"])
           for r in conn.execute("SELECT file, offset, prefix_sha256 FROM log_cursor")}
    files = sorted(d.glob("????-??-??.jsonl")) if d.is_dir() else []
    for gone in set(cur) - {p.name for p in files}:
        conn.execute("DELETE FROM provenance WHERE src=?", (gone,))
        conn.execute("DELETE FROM log_cursor WHERE file=?", (gone,))
    n = 0
    for p in files:
        try:
            size = p.stat().st_size
        except OSError:
            continue
        off, want = cur.get(p.name, (0, None))
        prefix = b""
        reset = size < off
        if not reset and off:
            try:
                with open(p, "rb") as f:
                    prefix = f.read(off)
            except OSError:
                continue
            if want is None or len(prefix) != off or hashlib.sha256(prefix).hexdigest() != want:
                reset = True  # araya satır girmiş (birleşim) ya da eski biçim imleç: baştan oku
        if not reset and size == off:
            continue
        if reset:
            conn.execute("DELETE FROM provenance WHERE src=?", (p.name,))
            off, prefix = 0, b""
        try:
            with open(p, "rb") as f:
                f.seek(off)
                chunk = f.read(size - off)
        except OSError:
            continue
        end = chunk.rfind(b"\n") + 1  # yarım (henüz yazılmakta olan) satır sonraki tura kalır
        if not end:
            if reset:  # imleç artık güvenilmez: satır tamamlanınca dosya baştan okunsun
                conn.execute("DELETE FROM log_cursor WHERE file=?", (p.name,))
            continue
        for row in _log_rows(chunk[:end]):
            _put_provenance(conn, row, p.name)
            n += 1
        new_off = off + end
        digest = hashlib.sha256(prefix + chunk[:end]).hexdigest()
        conn.execute("INSERT OR REPLACE INTO log_cursor(file, offset, prefix_sha256) VALUES(?, ?, ?)",
                     (p.name, new_off, digest))
    return n


def _prov_row(conn: sqlite3.Connection, rel: str):
    return conn.execute("SELECT id, file_sha256, content_hash FROM provenance WHERE path=?", (rel,)).fetchone()


def _prov_key(row) -> str:
    return "" if row is None else f"{row['id'] or ''}|{row['file_sha256'] or ''}|{row['content_hash'] or ''}"


def provenance_problem(row, data: bytes, meta: dict | None, body: str | None) -> str | None:
    """Kök doğrulaması; sorun yoksa None. `file_sha256` taşımayan eski satırda anlamsal içerik özeti,
    ikisini de taşımayan (eski `import`) satırda yalnız yol eşleşmesi aranır (geriye uyum)."""
    if row is None:
        return NO_LOG + " (bellek write dışında bırakılmış)"
    if row["file_sha256"]:  # bayt özeti tutuyorsa id de yazılan id'dir
        if hashlib.sha256(data).hexdigest() != row["file_sha256"]:
            return "dosya özeti log ile uyuşmuyor (yazımdan sonra değişmiş)"
        return None
    if meta is not None and row["id"] and row["id"] != meta.get("id"):
        return f"log'daki id ({row['id']}) dosyadakiyle uyuşmuyor"
    if row["content_hash"] and meta is not None and schema.content_hash(meta, body or "") != row["content_hash"]:
        return "içerik özeti log ile uyuşmuyor (yazımdan sonra değişmiş)"
    return None
