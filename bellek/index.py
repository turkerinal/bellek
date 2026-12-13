"""Atılabilir SQLite indeksi (K2, D13).

`.index/index.db` yalnız `notes/` ve `projects/`'ten (notun kökü için `log/`'dan) türetilir. Silinip yeniden
kurulduğunda aynı id kümesini, aynı geçerliliği ve aynı sıralamayı üretmelidir.
`injections` ve `recall_log` telemetridir: yeniden kurmada taşınır (yankı reddi, N0 ölçümü); `.index`
silinirse kaybolur, bu bir hafıza kaybı değildir.

Bu modül YAPMAZ: authored dosyaya yazmaz, skor hesaplamaz (recall.py), karar vermez.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import bakim, frontmatter, schema, textnorm
from . import constants as C
from .locking import WaitLock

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
CREATE TABLE IF NOT EXISTS supersedes(src TEXT NOT NULL, dst TEXT NOT NULL, PRIMARY KEY(src, dst));
CREATE INDEX IF NOT EXISTS ix_sup_dst ON supersedes(dst);
CREATE TABLE IF NOT EXISTS terms(id TEXT NOT NULL, term TEXT NOT NULL, tf INTEGER NOT NULL, PRIMARY KEY(id, term));
CREATE INDEX IF NOT EXISTS ix_terms_term ON terms(term);
CREATE TABLE IF NOT EXISTS projects(project_id TEXT NOT NULL, alias TEXT NOT NULL, PRIMARY KEY(project_id, alias));
CREATE TABLE IF NOT EXISTS index_errors(path TEXT PRIMARY KEY, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS injections(ts TEXT NOT NULL, session TEXT NOT NULL, turn_id TEXT NOT NULL,
  note_id TEXT NOT NULL, chars INTEGER NOT NULL, text_hash TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_inj_hash ON injections(text_hash);
CREATE INDEX IF NOT EXISTS ix_inj_session ON injections(session);
CREATE TABLE IF NOT EXISTS recall_log(ts TEXT, session TEXT, query TEXT, candidates INTEGER, returned INTEGER,
  omitted_budget INTEGER, omitted_threshold INTEGER, top_score REAL, duration_ms REAL, reason TEXT,
  query_hash TEXT, terms TEXT, scope TEXT, mode TEXT, hit_ids TEXT);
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
# 12: notes_meta.tags (kişisel katman: `yillik:AA-GG` etiketi kartta yaklaşan tarihi verir; satır sonuyla ayrılır).
INDEX_VERSION = "12." + textnorm.terim_parmak_izi()
RECALL_LOG_COLS = ("ts", "session", "query", "candidates", "returned", "omitted_budget", "omitted_threshold",
                   "top_score", "duration_ms", "reason", "query_hash", "terms", "scope", "mode", "hit_ids")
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
    row = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()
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


# ---------------------------------------------------------------- kaynak durumu

_LINE_SUFFIX = re.compile(r"^(.*?):(\d+)(?:-\d+)?$")


# Başka makinenin ev dizini öneki (Linux home, Silverblue /var/home, root, macOS Users, Windows Users, WSL'den Windows
# diski /mnt/c/Users); kalan yol bu makinenin evine eklenir.
_FOREIGN_HOME = re.compile(r"^(?:(?:/var)?/home/[^/]+|/root|(?:/mnt/[A-Za-z])?/Users/[^/]+|"
                           r"[A-Za-z]:[\\/]Users[\\/][^\\/]+)[\\/](.+)$")


def _remap_home(p: Path) -> Path:
    """Denetim 2026-12-11: vault başka makinede (ya da başka kullanıcı adıyla) açılınca kayıtların mutlak kaynak yolu
    (eski makinedeki ev dizini altında bir proje dosyası) yok sayılıyor, kayıtların çoğu `missing` olup aramada 0,4 çarpanı yiyordu. Yol bulunamazsa
    ev dizini öneki bu makinenin ev dizinine çevrilip bir kez daha bakılır. Kayıt YENİDEN YAZILMAZ; yalnız türetilmiş
    durum (indeks, doktor) bu eşlemeyi kullanır, yazım doğrulaması kullanmaz."""
    m = _FOREIGN_HOME.match(str(p))
    if not m:
        return p
    cand = Path.home() / m.group(1).replace("\\", "/")
    return cand if cand != p and cand.exists() else p


def source_elsewhere(ref: str) -> bool:
    """`missing` kaynak bu makinede hiç bulunmayan bir dizin ağacında mı (başka cihazın dosyası).

    Kasa cihazlar arasında eşitlenir; laptopta yazılan kaydın kaynağı (`~/projeler/x/a.py`) bulut ya da ikinci
    cihazda hiç yoktur. Orada bunu "kaynak çürüdü" saymak doctor'un bayat oranını %98'e çıkarıyor ve gece bakımına
    yanlış aday veriyordu. Ölçüt: mutlak yolun (ve başka makine ev dizini eşlemesinin) var olan en yakın atası
    yalnız kök, ev dizini ya da ev dizinlerinin üstü. Proje klasörü bu makinede duruyor ama dosya silinmişse
    yine `missing` sayılır. Kasa içi (göreli) yol hiçbir zaman başka cihazın değildir."""
    raw = ref[5:] if ref.startswith("file:") else ref
    m = _LINE_SUFFIX.match(raw)
    if m and not Path(raw).exists():
        raw = m.group(1)
    p = Path(raw).expanduser()
    if not p.is_absolute():
        return False
    try:
        home = Path.home()
    except (OSError, RuntimeError):
        return False
    trivial = {Path(p.anchor), home, home.parent}
    cands = [p]
    fm = _FOREIGN_HOME.match(str(p))
    if fm:
        foreign = Path(str(p)[:fm.start(1)].rstrip("/\\"))  # yazan makinenin ev dizini (`/home/<ad>`)
        trivial |= {foreign, foreign.parent}
        cands.append(home / fm.group(1).replace("\\", "/"))
    for c in cands:
        try:
            near = next((a for a in c.parents if a.exists()), Path(c.anchor))
        except OSError:
            return False
        if near not in trivial:
            return False
    return True


_ESKI_KASA_CACHE: dict = {}


def _eski_kasa() -> Path | None:
    """Yapılandırmadaki taşıma öncesi kasa yolu (`vault_eski`, S-129); dosya değişmedikçe önbellekten."""
    from .projects import _config_file, _read_config
    f = _config_file()
    try:
        key = (str(f), f.stat().st_mtime_ns)
    except OSError:
        return None
    if _ESKI_KASA_CACHE.get("key") != key:
        v = _read_config().get("vault_eski")
        _ESKI_KASA_CACHE.update(key=key, val=Path(v).expanduser() if isinstance(v, str) and v else None)
    return _ESKI_KASA_CACHE.get("val")


def _remap_eski_kasa(vault: Path, p: Path) -> Path:
    """Kasa taşındıysa (S-129) kayıtlardaki eski kasa içi mutlak yol yeni kasaya çevrilir. Eski klasör yedek olarak
    durduğu için yol orada da bulunur; yine de güncel olan yeni kasadır. Kayıt YENİDEN YAZILMAZ."""
    ek = _eski_kasa()
    if ek is None:
        return p
    try:
        rel = p.relative_to(ek)
    except ValueError:
        return p
    cand = Path(vault) / rel
    return cand if cand.exists() else p


def resolve_file_ref(vault: Path, ref: str, *, remap: bool = False) -> Path:
    ref = ref[5:] if ref.startswith("file:") else ref
    m = _LINE_SUFFIX.match(ref)
    if m and not Path(ref).exists():
        ref = m.group(1)
    p = Path(ref).expanduser()
    if not p.is_absolute():
        p = Path(vault) / p
    if remap:
        q = _remap_eski_kasa(vault, p)
        if q is not p:
            return q
    if remap and not p.exists():
        q = _remap_home(Path(ref))
        return q if q.exists() else p
    return p


class _SrcFile:
    """Bir kaynak dosyasının tek okumalık görünümü: `catch_up` aynı dosyaya bağlı yüzlerce kaydı dosyayı
    bir kez okuyarak değerlendirir (S-74). `missing`: yok/okunamıyor · `big`: `source_max_bytes` üstünde."""
    __slots__ = ("missing", "big", "text", "_norm")

    def __init__(self, missing=False, big=False, text=""):
        self.missing, self.big, self.text, self._norm = missing, big, text, None

    def norm(self) -> str:
        if self._norm is None:
            self._norm = _norm_ws(self.text)
        return self._norm


def _load_source(p: Path, cap: int, truncate: bool) -> _SrcFile:
    """Dosyayı en çok `cap` bayt okur. `truncate` yanlışsa ve dosya capten büyükse OKUNMAZ (`big`)."""
    try:
        if not p.is_file():
            return _SrcFile(missing=True)
        big = p.stat().st_size > cap
        if big and not truncate:
            return _SrcFile(big=True)
        with open(p, "rb") as f:
            raw = f.read(cap) if big else f.read()
    except OSError:
        return _SrcFile(missing=True)
    return _SrcFile(text=raw.decode("utf-8", errors="replace"))


def source_status(vault: Path, src: dict, cache: dict | None = None, refresh: bool = False,
                  remap: bool = False) -> str | None:
    """fresh: alıntı kaynakta duruyor · stale: dosya var, alıntı yok · missing: dosya yok.

    Durum TÜRETİLİR (D4): dosyaya yazılmaz, her indekslemede yeniden hesaplanır.

    S-74 sınırları: `source_max_bytes`'tan büyük dosya yenilemede (`refresh=True`) OKUNMAZ ve None döner
    (çağıran kayıtlı durumu korur); yeni kayıtta (`refresh=False`) yalnız ilk `source_max_bytes` bayt okunur.
    `cache` (çözülmüş yol → dosya) verilirse aynı dosya bir kez okunur. Alıntı ham metinde olduğu gibi
    geçiyorsa boşluk normalleştirmesi atlanır (hızlı yol).
    """
    if src.get("type") != "file":
        return "fresh"
    p = resolve_file_ref(vault, src.get("ref", ""), remap=remap)
    key = str(p)
    f = cache.get(key) if cache is not None else None
    if f is None:
        f = _load_source(p, C.get("source_max_bytes"), truncate=not refresh)
        if cache is not None:
            cache[key] = f
    if f.missing:
        return "missing"
    if f.big:
        return None
    quote = (src.get("quote") or "").strip()
    if not quote:
        return "stale"
    return "fresh" if quote in f.text or _norm_ws(quote) in f.norm() else "stale"


def _norm_ws(s: str) -> str:
    return " ".join(s.split())


_HINT_MIN = 12  # bu uzunluktan kısa ortak başlangıç bilgi taşımaz ("the ", "- ")
_HINT_FOLD_MAX = 2_000_000  # katlama/markdown denetimi yalnız bu boyuta kadar (yazma kilidi altında çalışır)
_MD_CHARS = re.compile(r"[*`]")


def quote_hint(vault: Path, src: dict, cache: dict | None = None) -> str:
    """`source.quote_not_found` için ipucu. YALNIZ meta bilgi döner: dosyanın metni hiçbir zaman ipucuna girmez
    (2026-12-06 tez-antitez P3: dosya metni göstermek `--ref` ile keyfi dosya okuma kâhini ve dosyayı okumadan
    alıntı uydurma yolu olurdu). Gösterilen parça ajanın KENDİ alıntısındandır. Doğrulama kuralı gevşemez."""
    p = resolve_file_ref(vault, src.get("ref", ""))
    cap = C.get("source_max_bytes")
    try:
        size = p.stat().st_size
    except OSError:
        return ""
    f = cache.get(str(p)) if cache is not None else None
    if f is None:
        f = _load_source(p, cap, truncate=True)
    quote = _norm_ws((src.get("quote") or "").strip())
    if f.missing or not quote:
        return ""
    text = f.norm()
    if quote in text:
        return ""  # dosya arada değişti (TOCTOU): söylenecek ipucu yok
    hints = []
    if size > cap:
        hints.append(f"only the first {cap} bytes of the file are checked; quote a passage from that part")
    lo, hi = 0, len(quote)
    while lo < hi:  # alıntının dosyada geçen en uzun başlangıcı (ikili arama)
        mid = (lo + hi + 1) // 2
        if quote[:mid] in text:
            lo = mid
        else:
            hi = mid - 1
    if lo >= _HINT_MIN:
        hints.append(f"the first {lo} of {len(quote)} characters of your quote occur in the file; "
                     f"your quote diverges at: {quote[lo:lo + 20]!r}")
    if len(text) <= _HINT_FOLD_MAX:
        # Katlanınca/ayıklanınca boşalan alıntı ("***", yalnız birleşik işaret) her metinde "bulunur": en az 3 karakter.
        fq, mq = textnorm.fold_tr(quote), _MD_CHARS.sub("", quote)
        if len(fq.strip()) >= 3 and fq in textnorm.fold_tr(text):
            hints.append("the passage exists with different letter case, Turkish i/I or accents: copy it exactly")
        elif len(mq.strip()) >= 3 and mq in _MD_CHARS.sub("", text):
            hints.append("the passage exists with different markdown formatting (* or `): copy it verbatim as "
                         "written in the file")
    if not hints:
        hints.append(f"no {_HINT_MIN}-character start of your quote occurs in the file: re-read the file "
                     "(or check --ref) and copy one sentence verbatim")
    return "; ".join(hints)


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
        if size == off:
            continue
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
        r = rel_posix(pth, nd)
        d = r.rpartition("/")[0]
        if pth.is_symlink() or (d and _dizin_bag(d)):
            out[rel_posix(pth.resolve(), kok)] = pth
        else:
            out[rel_posix(nd_res.joinpath(*r.split("/")), kok)] = pth
    return out


def _gizli_parca(rel: str) -> bool:
    return rel.startswith(".") or "/." in rel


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
    rel = Path(path).resolve().relative_to(Path(vault).resolve()).as_posix()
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
    rel = Path(path).resolve().relative_to(root).as_posix()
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
        rel = p.resolve().relative_to(root).as_posix()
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
            if index_note(conn, vault, path, now):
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
        "owner=NULL, entity=NULL, attribute=NULL, applies_to=NULL, skill_name=NULL WHERE id=?", [(n,) for n in forget])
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
