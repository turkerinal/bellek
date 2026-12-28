"""Atılabilir SQLite indeksi (K2, D13).

`.index/index.db` yalnız `notes/` ve `projects/`'ten (notun kökü için `log/`'dan) türetilir. Silinip yeniden
kurulduğunda aynı id kümesini, aynı geçerliliği ve aynı sıralamayı üretmelidir.
`injections` ve `recall_log` telemetridir: yeniden kurmada taşınır (yankı reddi, N0 ölçümü); `.index`
silinirse kaybolur, bu bir hafıza kaybı değildir.

Bu modül YAPMAZ: authored dosyaya yazmaz, skor hesaplamaz (recall.py), karar vermez.
"""

from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import shutil
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import bakim, frontmatter, schema, textnorm
from .locking import WaitLock
from .core.provenance import (
    NO_LOG as NO_LOG, PROVENANCE_OPS as PROVENANCE_OPS, _hash_or_none, _log_rows, _prov_key, _prov_row,
    provenance_problem, record_provenance as record_provenance, sync_provenance,
)
from .core.sources import (
    _load_source as _load_source, _norm_ws as _norm_ws, quote_hint as quote_hint,
    resolve_file_ref as resolve_file_ref, source_elsewhere as source_elsewhere, source_status,
)


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notes_meta(
  id TEXT PRIMARY KEY, path TEXT NOT NULL, kind TEXT NOT NULL, scope TEXT NOT NULL,
  agent TEXT, entity TEXT, attribute TEXT, task_state TEXT, due TEXT,
  status TEXT NOT NULL, authored_by TEXT, action TEXT, target TEXT, reason_code TEXT,
  source_type TEXT NOT NULL, source_ref TEXT NOT NULL, source_quote TEXT, source_hash TEXT NOT NULL,
  source_status TEXT NOT NULL, created TEXT NOT NULL, valid_from TEXT NOT NULL,
  content_hash TEXT NOT NULL, text TEXT NOT NULL, body TEXT NOT NULL,
  skill_name TEXT, applies_to TEXT, pattern TEXT, why_wrong TEXT, indexed_at TEXT NOT NULL,
  visibility TEXT NOT NULL DEFAULT 'internal', pinned INTEGER NOT NULL DEFAULT 0, doc_sig TEXT,
  owner TEXT, evidence TEXT, norm_hash TEXT, topic TEXT, tags TEXT
);
CREATE INDEX IF NOT EXISTS ix_meta_key ON notes_meta(scope, entity, attribute);
CREATE INDEX IF NOT EXISTS ix_meta_hash ON notes_meta(content_hash);
CREATE INDEX IF NOT EXISTS ix_meta_target ON notes_meta(target);
CREATE INDEX IF NOT EXISTS ix_meta_action ON notes_meta(id) WHERE action IS NOT NULL;
CREATE TABLE IF NOT EXISTS supersedes(src TEXT NOT NULL, dst TEXT NOT NULL, PRIMARY KEY(src, dst));
CREATE INDEX IF NOT EXISTS ix_sup_dst ON supersedes(dst);
CREATE TABLE IF NOT EXISTS terms(id TEXT NOT NULL, term TEXT NOT NULL, tf INTEGER NOT NULL, PRIMARY KEY(id, term));
CREATE INDEX IF NOT EXISTS ix_terms_term_id ON terms(term, id);
DROP INDEX IF EXISTS ix_terms_term;
CREATE TABLE IF NOT EXISTS projects(project_id TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY(project_id, alias));
CREATE TABLE IF NOT EXISTS index_errors(path TEXT PRIMARY KEY, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS injections(ts TEXT NOT NULL, session TEXT NOT NULL, turn_id TEXT NOT NULL,
  note_id TEXT NOT NULL, chars INTEGER NOT NULL, text_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_inj_hash ON injections(text_hash);
CREATE INDEX IF NOT EXISTS ix_inj_session ON injections(session);
CREATE TABLE IF NOT EXISTS recall_log(ts TEXT, session TEXT, query TEXT, candidates INTEGER, returned INTEGER,
  omitted_budget INTEGER, omitted_threshold INTEGER, top_score REAL, duration_ms REAL, reason TEXT,
  query_hash TEXT, terms TEXT, scope TEXT, mode TEXT, hit_ids TEXT, hit_sources TEXT);
CREATE TABLE IF NOT EXISTS provenance(path TEXT PRIMARY KEY, id TEXT, file_sha256 TEXT, content_hash TEXT, src TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_prov_src ON provenance(src);
CREATE TABLE IF NOT EXISTS log_cursor(file TEXT PRIMARY KEY, offset INTEGER NOT NULL, prefix_sha256 TEXT);
CREATE TABLE IF NOT EXISTS unverified(path TEXT PRIMARY KEY, id TEXT, reason TEXT NOT NULL, sig TEXT, prov TEXT);
CREATE TABLE IF NOT EXISTS future_schema(path TEXT PRIMARY KEY, id TEXT, schema INTEGER NOT NULL);
"""

# 4: Unicode tokenizer (Latin dışı yazı) + recall_log.reason. Terimler değiştiği için eski indeks atılır.
# 5: köken denetimi (provenance/unverified): eski indekste log karşılığı olmayan not bulunabilir; atılır.
# 6: kalıcı recall telemetrisi (N0: sorgu özeti + terimler, ham metin yalnız onayla) + future_schema (M22).
# 7: log_cursor.prefix_sha256 — birleşim (union) sonrası imleç kayarsa dosya baştan okunur (S-59).
# 9: notes_meta.topic (S-98 konu katmanı).
# 10: hece yazılarının (Hint, Tay, Khmer...) işaretleri korunur, Tay/Lao/Myanmar/Khmer ikililere bölünür: terimler değişti.
# 11: terim üretiminin parmak izi sürüme girer (textnorm.terim_parmak_izi): ek tablosu ya da tokenizer değişince
#     indeks kendiliğinden yeniden kurulur (0.75.0 tabloyu değiştirip sürümü 10'da bırakmıştı).
# 12: notes_meta.tags (`cihaz:<ad>` gibi etiket kuralları için; satır sonuyla ayrılır).
# 13: recall_log.hit_sources (S-190): `hit_ids` ile aynı sırada lexical / vector / both. NULL: kaynağı bilinmiyor (eski satır).
# S-196: arama dizinleri (`ix_terms_term_id`, `ix_meta_action`) sürümü artırmaz: SCHEMA her açılışta çalışır, eski
#     indekste yerinde kurulur; satırlar değişmez.
INDEX_VERSION = "13." + textnorm.terim_parmak_izi()
RECALL_LOG_COLS = ("ts", "session", "query", "candidates", "returned", "omitted_budget", "omitted_threshold",
                   "top_score", "duration_ms", "reason", "query_hash", "terms", "scope", "mode", "hit_ids", "hit_sources")
# "Bir `rebuild` tamamlandı" işareti (meta anahtarı). 0.7.0'a kadar adı `built_at` idi ve o motorların
# `is_built`'i indeks SÜRÜMÜNE bakmıyordu: başka sürümün kurduğu indeksi "kurulmuş" sayıp `connect`'te atıyor,
# BOŞ indekse karşı yazıyordu (anahtar sahibi bulunamadığından yeni kayıt eskisini geçersiz kılmıyor, çelişki
# doğuyordu). `bellek update`'te sürüm kaydını ESKİ motor yazar; işaretin adı değiştiği için eski motor bu
# motorun indeksini kurulmamış görür ve yazmadan önce baştan kurar (aynısı `rollback` sonrası için geçerli).
BUILT_KEY = "built"


def _read_injections(p: Path) -> list:
    """Yankı reddinin (D10) dayandığı telemetri; indeks atılırken korunur."""
    if not p.exists():
        return []
    try:
        old = sqlite3.connect(p)
        try:
            return old.execute("SELECT ts, session, turn_id, note_id, chars, text_hash FROM injections").fetchall()
        finally:
            old.close()
    except sqlite3.DatabaseError as e:
        warn(f"eski indeksten enjeksiyon geçmişi okunamadı ({e}); yankı penceresi boş başlar")
        return []


def query_hash(query: str) -> str:
    """Sorgunun kimliği: aynı sorgu aynı özeti verir (tekrar sayımı), metin geri üretilemez."""
    return "sha256:" + hashlib.sha256(" ".join(query.split()).encode("utf-8")).hexdigest()


def safe_terms(query: str) -> str:
    """Telemetriye giden terimler. Sorguda gizli bilgi deseni varsa terim de saklanmaz (anahtar terime
    dönüşüp diskte kalırdı); yalnız özet ve karar kalır."""
    from . import secretscan
    if secretscan.scan(query):
        return ""
    return " ".join(dict.fromkeys(textnorm.terms(query)))


def _read_recall_log(p: Path, keep_text: bool) -> list:
    """N0: recall telemetrisi (N1 boş-oran otopsisi ve M1 holdout adaylarının tek kaynağı) yeniden kurmada
    KORUNUR. Eski biçimden (yalnız ham `query`) gelen satır özet + terime çevrilir; ham metin yalnız
    kullanıcı onayıyla (policy.json `telemetry.recall_query_text`) kalır."""
    if not p.exists():
        return []
    try:
        old = sqlite3.connect(p)
        try:
            have = [r[1] for r in old.execute("PRAGMA table_info(recall_log)")]
            if not have:
                return []
            cols = [c for c in RECALL_LOG_COLS if c in have]
            rows = old.execute(f"SELECT {','.join(cols)} FROM recall_log ORDER BY rowid").fetchall()
        finally:
            old.close()
    except sqlite3.DatabaseError as e:
        warn(f"eski indeksten recall telemetrisi okunamadı ({e}); telemetri boş başlar")
        return []
    out = []
    for r in rows:
        d = dict(zip(cols, r))
        q = d.get("query") or ""
        if q and not d.get("query_hash"):
            d["query_hash"] = query_hash(q)
        if q and d.get("terms") is None:
            d["terms"] = safe_terms(q)
        if not keep_text:
            d["query"] = ""
        out.append(tuple(d.get(c) for c in RECALL_LOG_COLS))
    return out


def recall_text_allowed(vault: Path) -> bool:
    """Ham sorgu metni yalnız kullanıcı `policy.json`'da açıkça izin verdiyse saklanır (korumalı dosya:
    ajan bu izni kendine veremez). Okunamayan politika = izin yok."""
    from . import gate
    try:
        pol = gate.load_policy_file(vault) or {}
    except (OSError, ValueError):
        return False
    tel = pol.get("telemetry")
    return isinstance(tel, dict) and tel.get("recall_query_text") is True


def _drop_db(p: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        q = Path(str(p) + suffix)
        if q.exists():
            q.unlink()


def db_path(vault: Path) -> Path:
    return Path(vault) / ".index" / "index.db"


# Aynı süreçte iç içe alınan yeniden kurma kilidi (flock dosya tanıtıcısı başınadır: ikinci tanıtıcı
# aynı süreçte kendini bekler, kilitlenirdi). Anahtar: indeks yolu.
_REBUILD_HELD: set[str] = set()


@contextlib.contextmanager
def rebuild_lock(vault: Path):
    """İndeksi silip kuran her yol bu kilitle sıraya girer. Önceden kanca (`index.exists` yoksa) ve
    yazar (kurulum işareti yoksa) kilitsiz `rebuild` yapıyor, biri ötekinin açık veritabanını siliyordu:
    kanca `database is locked` ile fail-open'a düşüyor, yazarın indeks satırı silinmiş dosyaya gidiyordu."""
    key = str(db_path(vault))
    if key in _REBUILD_HELD:
        yield
        return
    with WaitLock(Path(vault) / ".locks" / "index.lock"):
        _REBUILD_HELD.add(key)
        try:
            yield
        finally:
            _REBUILD_HELD.discard(key)


def _busy(e: sqlite3.OperationalError) -> bool:
    m = str(e).lower()
    return "locked" in m or "busy" in m


def _open(p: Path) -> sqlite3.Connection:
    """`PRAGMA journal_mode=WAL` yeni veritabanında başka bağlantı açıkken meşgul işleyiciyi beklemeden
    SQLITE_BUSY verebilir; sınırlı yeniden deneme ile açılır (toplam ~5 sn), sonra hata yükselir."""
    deadline = time.monotonic() + 5.0
    delay = 0.01
    while True:
        conn = sqlite3.connect(p, timeout=5.0)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(SCHEMA)
            return conn
        except sqlite3.OperationalError as e:
            conn.close()
            if not _busy(e) or time.monotonic() >= deadline:
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.2)
        except BaseException:
            conn.close()
            raise


def _create_private(p: Path) -> None:
    """Veritabanı dosyası yoksa 0600 boş dosya olarak oluşturulur (boş dosya geçerli boş SQLite'tır). SQLite
    `-wal`/`-shm` dosyalarına ana dosyanın iznini verir; dizin `.index` 0700. Var olan dosyaya dokunulmaz."""
    bakim.mkdir_private(p.parent)
    try:
        os.close(bakim.open_private(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL))
    except FileExistsError:
        pass


def connect(vault: Path) -> sqlite3.Connection:
    p = db_path(vault)
    _create_private(p)
    conn = _open(p)
    try:
        row = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
    except sqlite3.DatabaseError:
        conn.close()
        raise
    if row is None:
        conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('version', ?)", (INDEX_VERSION,))
        conn.commit()
    elif row["value"] != INDEX_VERSION:
        # İndeks türevdir: eski sürüm atılır, notlardan yeniden kurulur (veri kaybı yok).
        # Enjeksiyon geçmişi taşınır: yoksa sürüm yükseltmesi yankı korumasını 24 saat kapatırdı.
        conn.close()
        with rebuild_lock(vault):
            conn = _open(p)
            row = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
            if row is not None and row["value"] == INDEX_VERSION:
                return conn  # kilidi beklerken başka süreç yükseltti
            old = row["value"] if row is not None else "?"
            conn.close()
            warn(f"indeks sürümü {old} → {INDEX_VERSION}: yeniden kuruluyor")
            # Yalnız atıp boş bağlantı dönmek yetmez: çağıranların çoğu (recall, yazımın anahtar sorgusu)
            # dönen indeksi dolu varsayar. Burada baştan kurulur (enjeksiyon geçmişini `_rebuild` taşır).
            _rebuild(vault, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            conn = _open(p)
    return conn


def is_built(vault: Path) -> bool:
    """İndeks dosyası var, BU motorun sürümünde VE bir `rebuild` tamamlanmış (`BUILT_KEY`). Yalnız dosyanın
    varlığı yetmez: yarışan bir kurulumun yeni açtığı boş veritabanı da "var"dır. Başka sürümün indeksi
    kurulmuş sayılmaz: `ensure` onu baştan kurar (yoksa ardından gelen `connect` atar, sorgu boş indekse giderdi)."""
    if not exists(vault):
        return False
    try:
        conn = _open(db_path(vault))
    except sqlite3.DatabaseError:
        return False
    try:
        ver = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
        if ver is None or ver["value"] != INDEX_VERSION:
            return False
        return conn.execute("SELECT 1 FROM meta WHERE key=?", (BUILT_KEY,)).fetchone() is not None
    except sqlite3.DatabaseError:
        return False
    finally:
        conn.close()


def ensure(vault: Path, now: str) -> dict | None:
    """İndeks kurulmamışsa TEK süreç kurar; bekleyenler kilit açılınca yeniden bakar ve kurmaz."""
    if is_built(vault):
        return None
    with rebuild_lock(vault):
        if is_built(vault):
            return None
        return rebuild(vault, now)


def exists(vault: Path) -> bool:
    return db_path(vault).exists()


def _decode(data: bytes) -> str:
    # `read_text` ile aynı satır sonu çevirisi: ayrıştırma davranışı değişmez; özet ham bayttan alınır.
    return data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")


def _drop_path(conn: sqlite3.Connection, rel: str) -> None:
    for (nid,) in conn.execute("SELECT id FROM notes_meta WHERE path=? AND kind != 'doc'", (rel,)).fetchall():
        for t in ("notes_meta", "terms"):
            conn.execute(f"DELETE FROM {t} WHERE id=?", (nid,))
        conn.execute("DELETE FROM supersedes WHERE src=?", (nid,))


# ---------------------------------------------------------------- indeksleme

def rel_posix(path: Path, base: Path) -> str:
    """`path.relative_to(base).as_posix()` ile aynı sonuç, dize öneki ile. Python 3.12+ `relative_to` her çağrıda
    `base in path.parents` dizisini kurar: 5000 notlu kasada `doctor`un yarı süresi buydu. Önek tutmazsa (ör. `..`,
    farklı yazım) eski yola düşülür; hata davranışı da aynıdır."""
    s, b = str(path), str(base)
    pre = b if b.endswith(os.sep) else b + os.sep
    if s.startswith(pre) and len(s) > len(pre):
        r = s[len(pre):]
        return r.replace(os.sep, "/") if os.sep != "/" else r
    return Path(path).relative_to(base).as_posix()


def _disk_rels(vault: Path, paths: list[Path]) -> dict[str, Path]:
    """`{pth.resolve().relative_to(vault.resolve()).as_posix(): pth}` ile aynı eşleme. Her not için `resolve()`
    (yol bileşeni başına lstat) yerine kök ve `notes/` bir kez çözülür; bir dosya ya da `notes/` altındaki bir
    ara dizin sembolik bağsa o yol eskisi gibi tek tek çözülür."""
    kok = Path(vault).resolve()
    nd = Path(vault) / "notes"
    nd_res = nd.resolve()
    bag_dizin: dict[str, bool] = {}

    def _dizin_bag(rel_dir: str) -> bool:
        if rel_dir not in bag_dizin:
            parca = rel_dir.split("/")
            bag_dizin[rel_dir] = any((nd.joinpath(*parca[:i + 1])).is_symlink() for i in range(len(parca)))
        return bag_dizin[rel_dir]

    out: dict[str, Path] = {}
    for pth in paths:
        if kirik_bag(pth):
            continue  # hedefi yok: silinmiş not gibi; doctor bildirir
        r = rel_posix(pth, nd)
        d = r.rpartition("/")[0]
        if pth.is_symlink() or (d and _dizin_bag(d)):
            out[rel_posix(pth.resolve(), kok)] = pth
        else:
            out[rel_posix(nd_res.joinpath(*r.split("/")), kok)] = pth
    return out


def _gizli_parca(rel: str) -> bool:
    return rel.startswith(".") or "/." in rel


def kirik_bag(p: Path) -> bool:
    """Hedefi olmayan (ya da kendine dönen) simgesel bağ. Erişilemeyen hedef kırık sayılmaz."""
    if not p.is_symlink():
        return False
    try:
        p.stat()
    except OSError as e:
        return e.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)
    return False


def note_paths(vault: Path) -> list[Path]:
    d = Path(vault) / "notes"
    if not d.is_dir():
        return []
    return sorted(p for p in d.rglob("*.md") if not _gizli_parca(rel_posix(p, d)))


def _index_terms(meta: dict, body: str) -> list[str]:
    parts = [meta.get("text", ""), "" if body.strip() == meta.get("text", "").strip() else body, (meta.get("source") or {}).get("quote") or "",
             meta.get("entity") or "", meta.get("attribute") or "", meta.get("pattern") or "",
             " ".join(meta.get("tags") or [])]
    sk = meta.get("skill") or {}
    if isinstance(sk, dict):
        parts += [sk.get("name") or "", sk.get("description") or "", sk.get("when_to_use") or ""]
    return textnorm.terms("\n".join(parts))


def index_note(conn: sqlite3.Connection, vault: Path, path: Path, now: str) -> str | None:
    """Tek notu indeksler; geçersizse `index_errors`'a, kökü doğrulanamazsa `unverified`'a yazar ve
    None döner. Köken `provenance` tablosundan okunur: çağıran önce `sync_provenance` yapar."""
    try:
        rel = Path(path).resolve().relative_to(Path(vault).resolve()).as_posix()
    except ValueError:
        return None
    try:
        data = Path(path).read_bytes()
        sig = _sig(Path(path))
        meta, body = frontmatter.parse(_decode(data))
        if schema.is_future(meta):
            # M22: yeni şemalı not bu motorca yorumlanmaz; hata ya da tahrifat da sayılmaz (`rollback` sonrası
            # olağan durum). İndeksten düşer, `future_schema`'da görünür; motor güncellenince geri gelir.
            _drop_path(conn, rel)
            conn.execute("DELETE FROM index_errors WHERE path=?", (rel,))
            conn.execute("DELETE FROM unverified WHERE path=?", (rel,))
            conn.execute("INSERT OR REPLACE INTO future_schema(path, id, schema) VALUES(?,?,?)",
                         (rel, meta.get("id"), schema.note_schema(meta)))
            return None
        conn.execute("DELETE FROM future_schema WHERE path=?", (rel,))
        schema.validate(meta, body)
    except (frontmatter.FrontmatterError, schema.ValidationError, UnicodeDecodeError, OSError) as e:
        # S-74 (C-2): geçersiz hâle düzenlenen not eski geçerli satırıyla sunulmaz (köken uyuşmazlığındaki gibi
        # fail-closed): yalnız bu yoldaki satır düşer, hata `index_errors`'ta görünür.
        _drop_path(conn, rel)
        conn.execute("INSERT OR REPLACE INTO index_errors(path, error) VALUES(?, ?)", (rel, str(e)))
        return None
    conn.execute("DELETE FROM index_errors WHERE path=?", (rel,))
    prov = _prov_row(conn, rel)
    problem = provenance_problem(prov, data, meta, body)
    if problem:
        _drop_path(conn, rel)  # yalnız bu yoldaki satır: aynı id'li meşru kayda dokunulmaz
        conn.execute("INSERT OR REPLACE INTO unverified(path, id, reason, sig, prov) VALUES(?,?,?,?,?)",
                     (rel, meta.get("id"), problem, sig, _prov_key(prov)))
        return None
    conn.execute("DELETE FROM unverified WHERE path=?", (rel,))
    nid = meta["id"]
    src = meta["source"]
    terms = _index_terms(meta, body)
    tf: dict[str, int] = {}
    for t in terms:
        tf[t] = tf.get(t, 0) + 1
    sk = meta.get("skill") if isinstance(meta.get("skill"), dict) else None
    conn.execute("DELETE FROM terms WHERE id=?", (nid,))
    conn.execute("DELETE FROM supersedes WHERE src=?", (nid,))
    _upsert(conn, {
        "id": nid, "path": rel, "kind": meta["kind"], "scope": meta["scope"], "agent": meta.get("agent"),
        "entity": meta.get("entity"), "attribute": meta.get("attribute"), "task_state": meta.get("state"),
        "due": meta.get("due"), "status": meta["status"], "authored_by": meta.get("authored_by"),
        "action": meta.get("action"), "target": meta.get("target"), "reason_code": meta.get("reason_code"),
        "source_type": src["type"], "source_ref": src["ref"], "source_quote": src.get("quote"), "source_hash": src["hash"],
        "source_status": source_status(vault, src, remap=True), "created": meta["created"], "valid_from": meta["valid_from"],
        "content_hash": schema.content_hash(meta, body), "text": meta["text"], "body": body,
        "skill_name": sk.get("name") if sk else None, "applies_to": ",".join(meta.get("applies_to") or []),
        "pattern": meta.get("pattern"), "why_wrong": meta.get("why_wrong"), "indexed_at": now,
        "visibility": meta.get("visibility", "internal"), "pinned": 0, "doc_sig": sig,
        "owner": meta.get("owner"), "evidence": ",".join(meta.get("evidence") or []) or None,
        "norm_hash": textnorm.norm_text_hash(meta["text"]), "topic": meta.get("topic"),
        "tags": "\n".join(t for t in (meta.get("tags") or []) if isinstance(t, str)) or None})
    conn.executemany("INSERT INTO terms(id, term, tf) VALUES(?,?,?)", sorted((nid, t, n) for t, n in tf.items()))
    conn.executemany("INSERT OR IGNORE INTO supersedes(src, dst) VALUES(?,?)", [(nid, d) for d in meta.get("supersedes", [])])
    return nid


def _upsert(conn: sqlite3.Connection, row: dict) -> None:
    cols = ",".join(row)
    conn.execute(f"INSERT OR REPLACE INTO notes_meta({cols}) VALUES({','.join('?' * len(row))})", tuple(row.values()))


# ---------------------------------------------------------------- serbest belgeler (doc)
# Vault'taki yönetilmeyen Markdown (Obsidian notları, kimlik/profil dosyaları, eski vault
# companion dosyaları) "doc" olarak indekslenir: aranabilir, insan ve ajan serbestçe
# düzenler (authored hafıza DEĞİLDİR, D14 kapsamı dışında). Değişince yeniden indekslenir.
RESERVED_TOP = {"notes", "projects", "proposals", "log", "skills", "assets", "current", "node_modules"}
RESERVED_FILES = {"AGENTS.md", "CLAUDE.md", "GEMINI.md"}
PIN_DIR = "pinned"
DOC_MAX_CHARS = 200_000


DOC_SUFFIXES = (".md", ".pdf")


def doc_paths(vault: Path) -> list[Path]:
    root = Path(vault)
    out = []
    # S-74: gizli dizinler (.git, .index…) ve ayrılmış üst dizinler (notes, log, node_modules…) hiç gezilmez.
    for dirpath, dirnames, filenames in os.walk(root):
        top = Path(dirpath) == root
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and not (top and d in RESERVED_TOP)]
        for fn in filenames:
            if fn.startswith(".") or Path(fn).suffix.lower() not in DOC_SUFFIXES:
                continue
            p = Path(dirpath) / fn
            if top and fn in RESERVED_FILES:
                continue
            if p.is_file():
                out.append(p)
    return sorted(out)


def _doc_meta(raw: str) -> tuple[dict, str]:
    if raw.lstrip("\ufeff").startswith("---"):
        try:
            return frontmatter.parse(raw)
        except frontmatter.FrontmatterError:
            lines = raw.lstrip("\ufeff").split("\n")
            end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
            if end:
                meta = {}
                for ln in lines[1:end]:
                    if ":" in ln and not ln.startswith((" ", "-", "#")):
                        k, v = ln.split(":", 1)
                        meta[k.strip()] = v.strip().strip('"\'')
                return meta, "\n".join(lines[end + 1:])
    return {}, raw


def pdf_text(p: Path) -> str:
    """PDF metni yerel `pdftotext` (poppler) ile çıkarılır; ağ yok. Araç yoksa açık hata
    (index_errors'a düşer, doctor gösterir) — sessizce boş metin değil (A1)."""
    import shutil
    import subprocess
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext yok (poppler-utils kurun); PDF indekslenmedi")
    try:
        r = subprocess.run([exe, "-layout", "-q", "-enc", "UTF-8", str(p), "-"], capture_output=True, timeout=60)
    except subprocess.TimeoutExpired:
        # S-74: zaman aşımı bütün `catch_up`'ı düşürmesin; `index_doc` bunu `index_errors`'a yazar.
        raise RuntimeError("pdftotext zaman aşımı (60 sn)") from None
    if r.returncode != 0:
        raise RuntimeError(f"pdftotext başarısız ({r.returncode})")
    text = r.stdout.decode("utf-8", errors="replace")
    title = next((ln.strip() for ln in text.splitlines() if ln.strip()), p.stem)
    return f"# {title[:120]}\n\n{text}"


def _sig(p: Path) -> str:
    st = p.stat()
    return f"{st.st_mtime_ns}:{st.st_size}"


def _drop_doc(conn: sqlite3.Connection, nid: str) -> None:
    conn.execute("DELETE FROM notes_meta WHERE id=?", (nid,))
    conn.execute("DELETE FROM terms WHERE id=?", (nid,))


def index_doc(conn: sqlite3.Connection, vault: Path, path: Path, now: str) -> str | None:
    root = Path(vault).resolve()
    try:
        rel = Path(path).resolve().relative_to(root).as_posix()
    except ValueError:
        return None
    nid = "doc:" + rel
    try:
        if Path(path).suffix.lower() == ".pdf":
            raw = pdf_text(Path(path))[:DOC_MAX_CHARS]
        else:
            raw = Path(path).read_text(encoding="utf-8", errors="replace")[:DOC_MAX_CHARS]
    except (OSError, RuntimeError) as e:
        _drop_doc(conn, nid)  # S-74: okunamayan belgenin eski içeriği aranır kalmasın
        conn.execute("INSERT OR REPLACE INTO index_errors(path, error) VALUES(?, ?)", (rel, str(e)))
        return None
    meta, body = _doc_meta(raw)
    if meta.get("generated") in (True, "true"):
        _drop_doc(conn, nid)  # S-74: sonradan `generated` olan belgenin eski satırı kalmasın
        return None
    title = str(meta.get("title") or "")
    if not title:
        head = next((ln.lstrip("# ").strip() for ln in body.splitlines() if ln.startswith("#")), "")
        title = head or Path(rel).stem
    scope = str(meta.get("scope") or meta.get("project") or "global")
    if not schema.SCOPE_RE.match(scope):
        scope = "global"
    vis = str(meta.get("visibility") or "internal")
    if vis not in schema.VISIBILITY:
        vis = "internal"
    pinned = 1 if (rel.split("/")[0] == PIN_DIR or str(meta.get("pin", "")).lower() in ("true", "1", "yes")) else 0
    terms = textnorm.terms(title + "\n" + body + "\n" + " ".join(str(x) for x in (meta.get("tags") or []) if isinstance(meta.get("tags"), list)))
    tf: dict[str, int] = {}
    for t in terms:
        tf[t] = tf.get(t, 0) + 1
    mtime = datetime.fromtimestamp(Path(path).stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute("DELETE FROM terms WHERE id=?", (nid,))
    _upsert(conn, {
        "id": nid, "path": rel, "kind": "doc", "scope": scope, "status": "active", "source_type": "file",
        "source_ref": rel, "source_quote": None, "source_hash": "sha256:" + textnorm.sha256_text(raw),
        "source_status": "fresh", "created": mtime, "valid_from": mtime,
        "content_hash": "sha256:" + textnorm.sha256_text(raw), "text": title[:500], "body": body,
        "indexed_at": now, "visibility": vis, "pinned": pinned, "doc_sig": _sig(Path(path)),
        "task_state": None, "authored_by": "user"})
    conn.executemany("INSERT INTO terms(id, term, tf) VALUES(?,?,?)", sorted((nid, t, n) for t, n in tf.items()))
    conn.execute("DELETE FROM index_errors WHERE path=?", (rel,))
    return nid


def sync_docs(conn: sqlite3.Connection, vault: Path, now: str) -> dict:
    known = {r["path"]: (r["id"], r["doc_sig"]) for r in conn.execute("SELECT path, id, doc_sig FROM notes_meta WHERE kind='doc'")}
    root = Path(vault).resolve()
    seen, added, changed = set(), 0, 0
    for p in doc_paths(vault):
        try:
            rel = p.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        seen.add(rel)
        if rel not in known:
            added += 1 if index_doc(conn, vault, p, now) else 0
        elif known[rel][1] != _sig(p):
            changed += 1 if index_doc(conn, vault, p, now) else 0
    removed = 0
    for rel, (nid, _) in known.items():
        if rel not in seen:
            conn.execute("DELETE FROM notes_meta WHERE id=?", (nid,))
            conn.execute("DELETE FROM terms WHERE id=?", (nid,))
            removed += 1
    return {"docs_added": added, "docs_changed": changed, "docs_removed": removed}


def index_projects(conn: sqlite3.Connection, vault: Path) -> None:
    conn.execute("DELETE FROM projects")
    d = Path(vault) / "projects"
    if not d.is_dir():
        return
    for p in sorted(d.glob("*.md")):
        try:
            meta, _ = frontmatter.parse(p.read_text(encoding="utf-8"))
        except (frontmatter.FrontmatterError, OSError, UnicodeDecodeError) as e:
            conn.execute("INSERT OR REPLACE INTO index_errors(path, error) VALUES(?, ?)", (f"projects/{p.name}", str(e)))
            continue
        pid = meta.get("project_id")
        if not isinstance(pid, str) or not schema.SCOPE_RE.match(pid):
            conn.execute("INSERT OR REPLACE INTO index_errors(path, error) VALUES(?, ?)", (f"projects/{p.name}", "project_id geçersiz"))
            continue
        aliases = meta.get("aliases") or []
        conn.execute("INSERT OR IGNORE INTO projects VALUES(?, ?)", (pid, pid))
        for a in aliases:
            if isinstance(a, str) and a:
                conn.execute("INSERT OR IGNORE INTO projects VALUES(?, ?)", (pid, a))


def rebuild(vault: Path, now: str) -> dict:
    """Notlardan yeniden kurar. `injections` telemetrisi KORUNUR: yankı reddi (D10)
    yeniden kurmadan sonra da son 24 saatin enjeksiyonlarını görmelidir. `recall_log` da korunur (N0)."""
    with rebuild_lock(vault):
        return _rebuild(vault, now)


def bozuk_hatasi(e: BaseException) -> bool:
    """İndeks dosyası bozuk mu (çöp ya da kesik)? Kilit, izin, dolu disk `OperationalError`dır ve bozukluk sayılmaz:
    sqlite3 yalnız SQLITE_CORRUPT ve SQLITE_NOTADB'yi düz `DatabaseError` olarak yükseltir."""
    return type(e) is sqlite3.DatabaseError


def _bozuk(p: Path) -> bool:
    conn = sqlite3.connect(p, timeout=5.0)
    try:
        return conn.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok"
    except sqlite3.DatabaseError as e:
        if not bozuk_hatasi(e):
            raise
        return True
    finally:
        conn.close()


def onar(vault: Path, now: str) -> dict | None:
    """Bozuk indeksi notlardan yeniden kurar; sağlamsa (başka süreç kurmuşsa) dokunmaz ve None döner. Kurma
    başarısız olursa eldeki dosyalar geri konur ve hata yükselir."""
    p = db_path(vault)
    with rebuild_lock(vault):
        if p.exists() and not _bozuk(p):
            return None
        yedek = [(q, Path(f"{q}.onarim")) for q in (p, Path(f"{p}-wal")) if q.exists()]
        try:
            for q, y in yedek:
                shutil.copy2(q, y)
            try:
                return _rebuild(vault, now)
            except BaseException:
                for s in ("-wal", "-shm"):
                    Path(f"{p}{s}").unlink(missing_ok=True)
                for q, y in yedek:
                    os.replace(y, q)
                raise
        finally:
            for _, y in yedek:
                y.unlink(missing_ok=True)


def _rebuild(vault: Path, now: str) -> dict:
    p = db_path(vault)
    keep = _read_injections(p)
    keep_recall = _read_recall_log(p, recall_text_allowed(vault))
    _drop_db(p)
    conn = connect(vault)
    try:
        sync_provenance(conn, vault)
        n_ok = n_none = 0
        for path in note_paths(vault):
            if kirik_bag(path):
                n_none += 1
            elif index_note(conn, vault, path, now):
                n_ok += 1
            else:
                n_none += 1
        enforce_forgotten(conn)
        n_unv = _count_unverified(conn)
        n_fut = conn.execute("SELECT COUNT(*) FROM future_schema").fetchone()[0]
        index_projects(conn, vault)
        docs = sync_docs(conn, vault, now)
        conn.executemany("INSERT INTO injections VALUES(?,?,?,?,?,?)", keep)
        conn.executemany(f"INSERT INTO recall_log({','.join(RECALL_LOG_COLS)}) VALUES({','.join('?' * len(RECALL_LOG_COLS))})",
                         keep_recall)
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (BUILT_KEY, now))
        conn.commit()
        return {"indexed": n_ok, "errors": n_none - n_unv - n_fut, "unverified": n_unv, "future_schema": n_fut,
                "docs": docs["docs_added"]}
    finally:
        conn.close()


def catch_up(vault: Path, now: str, refresh_sources: bool = True) -> dict:
    """Yeni notları ekler, kaybolanları düşürür, kaynak durumlarını tazeler. Bilinen not imzası
    (mtime:boyut) değişmişse, karantinadaki not imzası ya da kökü değişmişse yeniden doğrulanır."""
    conn = connect(vault)
    try:
        sync_provenance(conn, vault)
        known = {r["path"]: (r["id"], r["doc_sig"]) for r in conn.execute("SELECT path, id, doc_sig FROM notes_meta WHERE kind != 'doc'")}
        errs = {r["path"] for r in conn.execute("SELECT path FROM index_errors")}
        quarantined = {r["path"]: (r["sig"], r["prov"]) for r in conn.execute("SELECT path, sig, prov FROM unverified")}
        on_disk = _disk_rels(vault, note_paths(vault))
        added = 0
        for rel, pth in on_disk.items():
            if not _needs_index(conn, rel, pth, known, quarantined):
                continue
            if index_note(conn, vault, pth, now) and rel not in known:
                added += 1
        removed = 0
        for rel in known:
            if rel not in on_disk:
                _drop_path(conn, rel)
                removed += 1
        for rel in errs - set(on_disk):
            conn.execute("DELETE FROM index_errors WHERE path=?", (rel,))
        for rel in set(quarantined) - set(on_disk):
            conn.execute("DELETE FROM unverified WHERE path=?", (rel,))
        for (rel,) in conn.execute("SELECT path FROM future_schema").fetchall():
            if rel not in on_disk:
                conn.execute("DELETE FROM future_schema WHERE path=?", (rel,))
        enforce_forgotten(conn)
        changed = 0
        if refresh_sources:
            cache: dict = {}  # S-74: aynı dosyaya bağlı kayıtlar dosyayı bir kez okutur
            for r in conn.execute("SELECT id, source_type, source_ref, source_quote, source_status FROM notes_meta WHERE source_type='file' AND kind != 'doc'").fetchall():
                st = source_status(vault, {"type": "file", "ref": r["source_ref"], "quote": r["source_quote"]}, cache, refresh=True,
                                   remap=True)
                if st is not None and st != r["source_status"]:
                    conn.execute("UPDATE notes_meta SET source_status=? WHERE id=?", (st, r["id"]))
                    changed += 1
        index_projects(conn, vault)
        docs = sync_docs(conn, vault, now)
        conn.commit()
        return {"added": added, "removed": removed, "source_changed": changed,
                "unverified": _count_unverified(conn), **docs}
    finally:
        conn.close()


def _needs_index(conn: sqlite3.Connection, rel: str, pth: Path, known: dict, quarantined: dict) -> bool:
    """Ucuz ön eleme: stat + (karantinada ise) tek satırlık köken sorgusu; dosya okunmaz."""
    try:
        sig = _sig(pth)
    except OSError:
        return False
    if rel in known:
        return known[rel][1] != sig
    if rel in quarantined:
        return quarantined[rel] != (sig, _prov_key(_prov_row(conn, rel)))
    return True


def _count_unverified(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM unverified").fetchone()[0]


def future_schema(conn: sqlite3.Connection) -> list[dict]:
    """M22: bu motordan yeni şemalı, bu yüzden indekslenmemiş notlar."""
    return [dict(r) for r in conn.execute("SELECT path, id, schema FROM future_schema ORDER BY path")]


def unverified(vault: Path) -> list[dict]:
    """Karantinadaki notlar (indekslenmemiş, karta/recall'a girmeyen): doctor ve benimseme için."""
    conn = connect(vault)
    try:
        return [dict(r) for r in conn.execute("SELECT path, id, reason FROM unverified ORDER BY path")]
    finally:
        conn.close()


def unlogged_paths(vault: Path, rels: list[str]) -> dict[str, str]:
    """Verilen not yollarından kökü doğrulanamayanlar → neden (tur sonu commit'i için). İndeks
    okunamazsa log baştan taranır: indeks arızası commit'e sahte not sokmamalı."""
    if not rels:
        return {}
    try:
        conn = connect(vault)
    except sqlite3.DatabaseError:
        return _unlogged_from_log(vault, rels)
    try:
        sync_provenance(conn, vault)
        conn.commit()
        return {rel: why for rel in rels if (why := _path_problem(vault, rel, _prov_row(conn, rel)))}
    except sqlite3.DatabaseError:
        return _unlogged_from_log(vault, rels)
    finally:
        conn.close()


def _unlogged_from_log(vault: Path, rels: list[str]) -> dict[str, str]:
    want, rows = set(rels), {}
    d = Path(vault) / "log"
    for p in (sorted(d.glob("????-??-??.jsonl")) if d.is_dir() else []):
        for row in _log_rows(p.read_bytes()):
            if row["path"] in want:
                rows[row["path"]] = {"id": row.get("id"), "file_sha256": _hash_or_none(row.get("file_sha256")),
                                     "content_hash": _hash_or_none(row.get("content_hash"))}
    return {rel: why for rel in rels if (why := _path_problem(vault, rel, rows.get(rel)))}


def _path_problem(vault: Path, rel: str, row) -> str | None:
    try:
        data = (Path(vault) / rel).read_bytes()
    except OSError:
        return None  # silinmiş/okunamayan: commit'te zaten görünmez ya da tamper denetimine kalır
    meta = body = None
    if row is not None and not row["file_sha256"]:
        try:
            meta, body = frontmatter.parse(_decode(data))
        except (frontmatter.FrontmatterError, UnicodeDecodeError):
            return "geçersiz frontmatter"
    return provenance_problem(row, data, meta, body)


# ---------------------------------------------------------------- geçerlilik

def validity(conn: sqlite3.Connection, as_of: str | None = None) -> dict[str, str]:
    """Her not için türetilmiş durum: active | superseded | disputed | archived | forgotten | meta.

    Kural (DECISIONS.md S-04): A, onu `supersedes` listesinde taşıyan ve kendisi
    *disputed olmayan* bir kayıt varsa superseded'dır. B'nin de C tarafından geçersiz
    kılınması A'yı diriltmez; B'nin yanlış (disputed) bulunması diriltir.
    Durum kararları (dispute/archive/restore) hedef başına (created, id) sırasıyla
    uygulanır; son karar geçerlidir. `as_of` verilirse o andan sonra yaratılan hiçbir
    kayıt hesaba girmez (zaman yolculuğu sorgusu).

    `forget` (S-57/S-58) NİHAİDİR ve ZAMANSIZDIR: hedef, kendisinden sonra yazılan
    dispute/archive/restore kararlarıyla ve `as_of` geriye alınsa bile diriltilmez.
    Gizlilik kararı tarih sorgusundan üstündür; aksi hâlde `recall --as-of` unutulan
    metni geri getirirdi.
    """
    q = "SELECT id, kind, action, target, created FROM notes_meta"
    args: tuple = ()
    if as_of:
        q += " WHERE created <= ?"
        args = (as_of,)
    rows = conn.execute(q + " ORDER BY created, id", args).fetchall()
    present = {r["id"] for r in rows}
    state: dict[str, str] = {}
    flag: dict[str, str] = {}
    for r in rows:
        if r["action"]:
            state[r["id"]] = "meta"
            tgt = r["target"]
            if r["action"] == "dispute":
                flag[tgt] = "disputed"
            elif r["action"] == "archive":
                flag[tgt] = "archived"
            elif r["action"] == "restore":
                if flag.get(tgt) != "forgotten":  # unutma olağan restore ile geri alınmaz
                    flag.pop(tgt, None)
            elif r["action"] == "forget":
                flag[tgt] = "forgotten"
        else:
            state[r["id"]] = "active"
    sup_rows = conn.execute("SELECT src, dst FROM supersedes").fetchall()
    for r in sup_rows:
        if r["src"] in present and r["dst"] in state and state[r["dst"]] != "meta":
            if flag.get(r["src"]) != "disputed":
                state[r["dst"]] = "superseded"
    for nid, f in flag.items():
        if nid in state and state[nid] != "meta":
            state[nid] = f
    # Nihai ve zamansız damga: karar satırı `as_of` dışında kalsa da hedef gizli kalır. Hedef tamamen
    # silinmişse (S-58 `--tamamen`) notes_meta'da satırı yoktur; o zaman damgalanacak bir şey de yoktur.
    for (tgt,) in conn.execute("SELECT DISTINCT target FROM notes_meta WHERE action='forget'"):
        if tgt in state and state[tgt] != "meta":
            state[tgt] = "forgotten"
    return state


def enforce_forgotten(conn: sqlite3.Connection) -> int:
    """Unutulan kaydın TÜRETİLMİŞ kopyasını indeksten siler (S-58): `terms` satırları ve
    `notes_meta` içindeki metin alanları (text/body/kaynak alıntısı/pattern/why_wrong/evidence/owner/
    entity/attribute/applies_to/skill_name). Okuma yolları ayrıca `validity` ile süzer; bu, indeks
    tabloları başka bir okuyucuda yeniden kullanılırsa metnin sızmasını engelleyen son savunmadır.
    Unutma nihaidir: geri alınırsa (`git revert`) kayıt `bellek index rebuild` ile yeniden indekslenir;
    bu yüzden gövdesi boşaltılmış ama artık unutulmamış satırların imzası silinir (sonraki `catch_up` getirir)."""
    forget = [nid for nid, s in validity(conn).items() if s == "forgotten"]
    if not forget:
        if conn.execute("SELECT 1 FROM notes_meta WHERE kind != 'doc' AND text='' LIMIT 1").fetchone():
            conn.execute("UPDATE notes_meta SET doc_sig=NULL WHERE kind != 'doc' AND text='' "
                         "AND id NOT IN (SELECT target FROM notes_meta WHERE action='forget')")
        return 0
    conn.executemany("DELETE FROM terms WHERE id=?", [(n,) for n in forget])
    conn.executemany(
        "UPDATE notes_meta SET text='', body='', source_quote=NULL, pattern=NULL, why_wrong=NULL, evidence=NULL, "
        "owner=NULL, entity=NULL, attribute=NULL, applies_to=NULL, skill_name=NULL, tags=NULL, topic=NULL WHERE id=?", [(n,) for n in forget])
    # Unutma geri alınmışsa (tombstone geçmişten gelmiyorsa) satır yeniden indekslensin: boş metin
    # yalnız bu temizliğin izidir, authored bir kaydın meşru hâli değildir.
    conn.execute("UPDATE notes_meta SET doc_sig=NULL WHERE kind != 'doc' AND text='' "
                 "AND id NOT IN (SELECT target FROM notes_meta WHERE action='forget')")
    return len(forget)


def find_same_claim(conn: sqlite3.Connection, kind: str, scope: str, text: str) -> str | None:
    """Aynı kapsam + tür + normalize metinle AKTİF bir kayıt (kaynağı farklı olabilir)."""
    st = validity(conn)
    for r in conn.execute("SELECT id FROM notes_meta WHERE kind=? AND scope=? AND norm_hash=? AND action IS NULL ORDER BY id",
                          (kind, scope, textnorm.norm_text_hash(text))):
        if st.get(r["id"]) == "active":
            return r["id"]
    return None


def find_content_hash(conn: sqlite3.Connection, h: str) -> str | None:
    """Aynı içerik özetine sahip, UNUTULMAMIŞ ilk kayıt. Unutulan kayıt yeni yazımı no-op'a
    düşürmemeli: kullanıcı aynı metni bilerek yeniden yazabilir (S-58: yeni kayıt serbest)."""
    rows = conn.execute("SELECT id FROM notes_meta WHERE content_hash=? ORDER BY id", (h,)).fetchall()
    if not rows:
        return None
    st = validity(conn)
    return next((r["id"] for r in rows if st.get(r["id"]) != "forgotten"), None)


def find_forgotten_content_hash(conn: sqlite3.Connection, h: str) -> str | None:
    """Aynı içerik özetine sahip UNUTULMUŞ ilk kayıt (S-102). Satır `unut` (gizle) sonrasında içerik özetini
    korur; `unut --tamamen` satırı sildiği için o kayıt burada bulunmaz (bilinen sınır)."""
    rows = conn.execute("SELECT id FROM notes_meta WHERE content_hash=? ORDER BY id", (h,)).fetchall()
    if not rows:
        return None
    st = validity(conn)
    return next((r["id"] for r in rows if st.get(r["id"]) == "forgotten"), None)


def active_for_key(conn: sqlite3.Connection, scope: str, agent, entity: str, attribute: str) -> list[str]:
    rows = conn.execute(
        "SELECT id FROM notes_meta WHERE scope=? AND entity=? AND attribute=? AND IFNULL(agent,'')=? AND action IS NULL ORDER BY id",
        (scope, entity, attribute, agent or "")).fetchall()
    st = validity(conn)
    # Arşivlenmiş/itiraz edilmiş önceki değer de geçersiz kılınır: yalnız aktifler kapatılırsa A arşiv →
    # B yazılır → A restore edilince anahtarda İKİ aktif çelişen kayıt oluşuyordu (özellik testi buldu).
    # Anahtarın en yeni yazımı kazanır; eskiyi geri getirmek onu yeninin önüne geçirmez.
    return [r["id"] for r in rows if st.get(r["id"]) in ("active", "archived", "disputed")]


def recent_injection_hashes(conn: sqlite3.Connection, since: str) -> set[str]:
    return {r[0] for r in conn.execute("SELECT text_hash FROM injections WHERE ts >= ?", (since,))}


def warn(msg: str) -> None:
    print(f"bellek: {msg}", file=sys.stderr)
