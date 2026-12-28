"""Salt okunur ders ve karar denetimleri (`bellek ders denetle`, `bellek karar denetle`).

1) `ders_denetle` (ders ↔ kanıt bağı):
   Her ETKİN `lesson` kaydını tam olarak bir sınıfa ayırır:
   - `kanitli`: `source_type=file` kaynağı hâlâ var, eşleme dosyasında (`MAP_REL`) geçerli kanıt yolu var ya da
     metin/gövde/desen (`text`/`body`/`pattern`) var olan bir test/kural dosyasını anıyor.
   - `kapsam_disi`: yalnızca isteğe bağlı eşleme dosyasında (`.bellek/ders-esleme.json`) boş olmayan `gerekce`
     ile açıkça işaretlenmiş davranışsal/tercih dersi (gerekçesiz girdi kapsam dışı sayılmaz).
   - `kanit_kayip`: bildirilmiş kanıt (dosya kaynağı, `evidence` alanı ya da eşleme yolu) artık diskte yok.
   - `kanitsiz`: geri kalan her etkin ders.
   Eşleme dosyasındaki eksik yol, bilinmeyen/etkin olmayan kimlik ya da geçersiz şema `bozuk_esleme` olarak
   raporlanır. Temel çizgi `.index/ders-baseline.json` türetilmiş durumunda saklanır (`notes/` altına asla
   yazılmaz, D13/D14).

2) `karar_denetle` (bayat karar referans denetimi):
   Her ETKİN `decision` (durum eylemi olmayan) kaydından mekanik olarak denetlenebilen somut referansları
   çıkarır (`bellek <alt-komut>`, ters tırnaklı dosya yolları, ters tırnaklı `--bayrak`lar, `S-NN` tasarım
   kayıtları ve `bellek X.Y.Z` / `vX.Y.Z` sürüm anmaları) ve güncel argparse ayrıştırıcısı, motor/vault
   dosya ağacı ile motor deposundaki `docs/DECISIONS.md` / `CHANGELOG.md` dosyalarına karşı denetler:
   - `guncel`: tüm denetlenebilir referanslar geçerli (aynı cümlede kaldırma belirteci taşıyan kaldırılmış
     komut/yol/bayrak/S-NN referansları `kaldırıldığı yazılı` notuyla geçerli sayılır).
   - `suphe`: en az bir referans artık yok, bilinmiyor ya da sonraki bir tasarım kaydında kaldırılmış/değişmiş
     (her biri nedeni ile listelenir).
   - `denetlenemez`: denetlenebilir somut referans yok (düz metin yargılanmaz).

Bu modül YAPMAZ: ağa çıkmaz (D2), host modülü içe aktarmaz (D11), `notes/` altına asla yazmaz (D14),
düz metni anlamsal olarak yargılamaz.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sqlite3
from pathlib import Path

from . import bakim, index, projects, textnorm

MAP_REL = ".bellek/ders-esleme.json"
BASELINE_REL = ".index/ders-baseline.json"

DERS_DURUMLAR = ("kanit_kayip", "kanitsiz", "kanitli", "kapsam_disi")
KARAR_DURUMLAR = ("suphe", "guncel", "denetlenemez")

# Metin/gövde/desen içinde kanıt sayılabilecek kural dosyası adları (küçük harf).
_RULE_FILENAMES = frozenset({
    "policy.json", "agents.md", "claude.md", "gemini.md",
    "hooks.json", "settings.json", "settings.local.json",
})

# Ters tırnak içindeki somut dosya yolu uzantıları (`index.validity`, `v0.41.0` gibi ifadeleri dışlar).
_FILE_EXTS = frozenset({
    ".py", ".md", ".json", ".jsonl", ".js", ".ts", ".mjs", ".cjs",
    ".sh", ".bash", ".toml", ".yaml", ".yml", ".txt", ".cfg", ".ini",
    ".sql", ".db", ".html", ".css", ".xml", ".csv", ".tsv",
    ".service", ".socket", ".rules", ".yar", ".yara", ".rs", ".go", ".c", ".h",
})

# Metin/gövde/desen içinden aday dosya yolu çıkarmak için düzenli ifadeler.
_URL_RE = re.compile(r"https?://\S+|file://\S+", re.I)
_SLASH_PATH_RE = re.compile(
    r"(?<![:/\w])(?:\./)?(?:[A-Za-z0-9_.-]+/)+[A-Za-z0-9_.-]+\.[A-Za-z0-9]{1,10}(?::\d+(?:-\d+)?)?"
)
_BARE_FILE_RE = re.compile(
    r"(?<![:/\w.-])[A-Za-z0-9_][A-Za-z0-9_.-]*\.(?:py|json|md|toml|yaml|yml|sh|js|ts|cjs|mjs|txt|cfg|ini)(?::\d+(?:-\d+)?)?",
    re.I,
)
_LINE_SUFFIX_RE = re.compile(r"^(.*?):(\d+)(?:-\d+)?$")
_FENCED_RE = re.compile(r"```[^\n]*\n(.*?)```", re.S)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")

# `bellek <alt-komut>` çağrı öneki (kod bloğu ya da ters tırnak içinde).
_CMD_PREFIX_RE = re.compile(
    r"^(?:python3?\s+(?:\S*[/\\])?bin/bellek|"
    r"(?:\./|bin/|~/bellek(?:-vault)?/|[^\s'\"]*[/\\])?bellek)"
    r"(?=\s|$)"
)
# Düz metinde (ters tırnak dışında) açık başlatıcı önekli ya da `bellek <komut>` çağrısı.
_EXPLICIT_LAUNCH_RE = re.compile(
    r"(?:^|(?<=[\s(\[\"'`]))(?:\./|bin/|~/bellek(?:-vault)?/)bellek\s+([a-z][a-z0-9-]*)([^\n`.;,)]*)"
)
_BARE_BELLEK_CMD_RE = re.compile(
    r"(?:^|(?<=[\s(\[\"'`]))bellek\s+([a-z][a-z0-9-]*)([^\n`.;,)]*)"
)
_FLAG_RE = re.compile(r"^--[A-Za-z0-9][A-Za-z0-9_-]*$")
_CMD_WORD_RE = re.compile(r"^[a-z][a-z0-9-]*$")
_OP_WORD_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_SPLIT_SHELL_RE = re.compile(r"\s*(?:&&|\|\||;|\|)\s*")

# Harici CLI adları: düz metinde hemen önünde bunlar varsa tekil `--bayrak` bellek bayrağı sayılmaz.
_EXT_TOOLS = frozenset({
    "git", "agy", "claude", "opencode", "codex", "pacman", "gh", "curl", "wget",
    "python", "python3", "pytest", "pip", "pipx", "systemctl", "sudo", "rm", "tar", "find", "ssh",
})

# Kaldırma / değiştirme belirteçleri (Türkçe ve İngilizce, tek sabit).
# Sonraki S-MM tasarım kaydında bir S-NN'nin kaldırıldığını/değiştiğini saptamak ve karar metninde
# kaldırıldığı açıkça yazılı komut/yol/bayrak/S-NN referanslarını ayırt etmek için ortak kullanılır.
KALDIRMA_ISARETLERI = (
    "kaldırıldı",
    "kaldırılır",
    "kaldırılmış",
    "kaldırılmıştır",
    "kaldırıldığı",
    "geri alındı",
    "geri alınır",
    "iptal",
    "yerine",
    "vazgeçildi",
    "silindi",
    "ile aşıldı",
    "removed",
    "reverted",
    "replaced",
    "dropped",
    "superseded",
    "deleted",
)
_REMOVAL_MARKER_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(textnorm.fold_tr(m)) for m in KALDIRMA_ISARETLERI) + r")\b"
)

# `docs/DECISIONS.md` tasarım kaydı başlıkları ve metin içi `S-NN` / sürüm referansları.
_DECISION_HDR_RE = re.compile(r"^\*\*S-(\d+)((?:(?!\*\*|\n\n).)*)\*\*", re.M | re.S)
_ADDENDUM_TAIL_RE = re.compile(
    r"^[ \t]+(eki(?:[ \t]+\d+)?|ek(?:[ \t]+\d+)?|sonucu|addendum(?:[ \t]+\d+)?)(?!\w)",
    re.I,
)
_S_REF_RE = re.compile(
    r"(?<![\w-])S-(\d+)(?:[ \t]+((?i:eki(?:[ \t]+\d+)?|ek(?:[ \t]+\d+)?|sonucu|addendum(?:[ \t]+\d+)?)))?(?![\w-])"
)
_S_NUM_RE = re.compile(r"(?<![\w-])S-(\d+)(?![\w-])")
_CHANGELOG_VER_RE = re.compile(r"^##[ \t]+v?(\d+\.\d+\.\d+)(?![.\w-])", re.M)
_BELLEK_VER_RE = re.compile(r"(?<![\w-])bellek[ \t]+`?v?(\d+\.\d+\.\d+)(?!(?:\.\d|[\w-]))", re.I)

# Cümle bölme yardımcıları (kısaltma ve `S-NN.` / numaralı önek sonrasında bölünmez).
_ABBREV_BEFORE_DOT_RE = re.compile(
    r"(?:(?<![\w-])(?:orn|bkz|vb|vs|dr|sn|e\.g|i\.e)|(?<![\w-])s-\d+|(?:^|[\s(\[])\d+)$"
)
_SENT_BREAK_RE = re.compile(
    r"\n[ \t]*\n+"
    r"|\n(?=[ \t]*(?:[-*•][ \t]+|#+[ \t]+))"
    r"|([.!?][\"'”’)\]*]*)(?:[ \t]+|(?=\n))"
)


# ---------------------------------------------------------------- ortak yardımcılar

def engine_root(vault: Path) -> Path:
    """Motor kaynak deposunun kökü. Kaynak depodan çalışıyorsa doğrudan o kök;
    gömülü motordan (`.bellek/motor/`) çalışıyorsa `SOURCE` dosyasındaki dizin (varsa)."""
    pkg_root = Path(__file__).resolve().parents[1]
    vault_res = Path(vault).resolve()
    embed = (vault_res / ".bellek" / "motor").resolve()
    try:
        in_embed = pkg_root == embed or embed in pkg_root.parents
    except OSError:
        in_embed = False
    if in_embed:
        src = pkg_root / "SOURCE"
        if src.is_file():
            try:
                cand = Path(src.read_text(encoding="utf-8").strip()).expanduser()
                if cand.is_dir():
                    return cand.resolve()
            except OSError:
                pass
    return pkg_root


def _open_ro(p: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{Path(p).resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _strip_loc(raw: str) -> str:
    """`file:` öneki, `:satır[-satır]` ve `#çapa` eklerini temizler."""
    s = raw.strip()
    if s.startswith("file:"):
        s = s[5:]
    s = s.split("#", 1)[0]
    m = _LINE_SUFFIX_RE.match(s)
    if m and not Path(s).exists():
        s = m.group(1)
    return s.strip()


def _project_dirs(root: Path, scopes: list[str]) -> list[Path]:
    """Kapsama bağlı kayıtlı proje dizinleri (varsa). İndekse dokunmaz."""
    if not scopes:
        return []
    reg = projects.registry(root)
    out: list[Path] = []
    seen: set[Path] = set()
    for sc in scopes:
        if not sc or sc == "global":
            continue
        ent = reg.get(sc)
        if not ent:
            continue
        for alias in ent.get("aliases") or []:
            p = Path(alias).expanduser()
            if p.is_dir():
                rp = p.resolve()
                if rp not in seen:
                    seen.add(rp)
                    out.append(rp)
    return out


def _search_roots(vault: Path, repo: Path, scopes: list[str] | None = None) -> list[Path]:
    roots: list[Path] = []
    seen: set[Path] = set()
    for p in [vault, *(_project_dirs(vault, scopes or [])), repo]:
        try:
            rp = Path(p).resolve()
        except OSError:
            continue
        if rp not in seen:
            seen.add(rp)
            roots.append(rp)
    return roots


def _resolve_existing_file(raw_path: str, roots: list[Path], allow_absolute: bool = True) -> Path | None:
    """Verilen yol köklerden birinde (veya izinliyse mutlak yolda) var olan bir dosyaya çözülürse döner."""
    cleaned = _strip_loc(raw_path)
    if not cleaned:
        return None
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    p = Path(cleaned).expanduser()
    if p.is_absolute():
        if not allow_absolute:
            return None
        try:
            return p if p.is_file() else None
        except OSError:
            return None
    if ".." in p.parts:
        return None
    for base in roots:
        cand = base / p
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def _is_vault_note(path: Path | None, root: Path) -> bool:
    """Yol vault'un `notes/` ağacındaysa True: hafıza notu bir dersin kanıtı sayılmaz (döngüsel kanıt)."""
    if path is None:
        return False
    try:
        path.resolve().relative_to((root / "notes").resolve())
        return True
    except (ValueError, OSError):
        return False


def _is_test_or_rule_path(rel: str) -> bool:
    """Metin/gövde/desen içinde anılan yol bir test veya kural/kapı dosyası mı?"""
    norm = _strip_loc(rel).lstrip("./")
    if not norm:
        return False
    parts = [p.lower() for p in Path(norm).parts]
    if not parts or parts[0] == "notes":
        return False
    name = parts[-1]
    stem = Path(name).stem.lower()
    if any(d in ("tests", "test", "fixtures") for d in parts[:-1]):
        return True
    if name.startswith("test_") or stem.endswith("_test") or ".test." in name or ".spec." in name:
        return True
    if name in _RULE_FILENAMES or name == "skill.md":
        return True
    if any(d in ("rules", "policies", "skills") for d in parts[:-1]):
        return True
    folded = textnorm.fold_tr(name).lower()
    if "kural" in folded or "rule" in name or "policy" in name:
        return True
    if stem in ("gate", "shellgate", "hook") or stem.endswith("_gate"):
        return True
    return False


def _extract_prose_paths(text: str) -> list[str]:
    """Metin/gövde/desen içinden olası dosya yollarını çıkarır (URL'ler atlanır, sıra korunur)."""
    if not text:
        return []
    scrubbed = _URL_RE.sub(" ", text)
    seen: set[str] = set()
    out: list[str] = []
    for rx in (_SLASH_PATH_RE, _BARE_FILE_RE):
        for m in rx.finditer(scrubbed):
            cand = _strip_loc(m.group(0)).lstrip("./")
            if not cand or cand in seen:
                continue
            seen.add(cand)
            out.append(cand)
    return out


def _load_notes(root: Path, conn: sqlite3.Connection | None, state: dict[str, str] | None,
                want_cols: tuple[str, ...]) -> tuple[dict[str, dict], dict[str, str], list[str]]:
    """Salt okunur kayıt + geçerlilik yükleyicisi. `conn` verilirse yeni bağlantı açılmaz."""
    notes: list[str] = []
    own_conn = conn is None
    if own_conn:
        db = index.db_path(root)
        if not db.exists():
            if index.note_paths(root):
                notes.append("indeks yok (.index/index.db); önce `bellek index rebuild` çalıştır")
            return {}, {}, notes
        try:
            conn = _open_ro(db)
        except sqlite3.DatabaseError as e:
            notes.append(f"indeks açılamadı: {e}")
            return {}, {}, notes
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "notes_meta" not in tables:
            notes.append("notes_meta tablosu yok")
            return {}, {}, notes
        have = _cols(conn, "notes_meta")
        if not {"id", "kind"} <= have:
            notes.append("notes_meta eski şemada")
            return {}, {}, notes
        cols = [c for c in want_cols if c in have]
        rows: dict[str, dict] = {}
        for r in conn.execute(f"SELECT {','.join(cols)} FROM notes_meta WHERE kind != 'doc'"):
            d = dict(r)
            for c in want_cols:
                d.setdefault(c, None)
            rows[d["id"]] = d
        if state is None:
            try:
                state = index.validity(conn)
            except sqlite3.DatabaseError as e:
                notes.append(f"geçerlilik hesaplanamadı: {e}")
                return {}, {}, notes
        return rows, state, notes
    except sqlite3.DatabaseError as e:
        notes.append(f"indeks okunamadı: {e}")
        return {}, {}, notes
    finally:
        if own_conn and conn is not None:
            conn.close()


# ---------------------------------------------------------------- 1) ders denetle

def _read_map(root: Path) -> tuple[dict | None, bool, list[dict]]:
    """İsteğe bağlı `.bellek/ders-esleme.json` dosyasını okur. Yoksa (None, False, [])."""
    p = Path(root) / MAP_REL
    if not p.exists():
        return None, False, []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return None, True, [{"id": None, "neden": f"eşleme dosyası okunamadı ({type(e).__name__}: {e})"}]
    if not isinstance(raw, dict):
        return None, True, [{"id": None, "neden": "eşleme dosyası bir JSON nesnesi olmalı"}]
    return raw, True, []


def _haleflar(root: Path, conn: sqlite3.Connection | None) -> dict[str, list[str]]:
    """`supersedes` tablosundan hedef → onu geçersiz kılan kayıtlar haritası (salt okunur)."""
    own = conn is None
    if own:
        db = index.db_path(root)
        if not db.exists():
            return {}
        try:
            conn = _open_ro(db)
        except sqlite3.DatabaseError:
            return {}
    try:
        out: dict[str, list[str]] = {}
        for r in conn.execute("SELECT src, dst FROM supersedes ORDER BY src"):
            out.setdefault(r[1], []).append(r[0])
        return out
    except sqlite3.DatabaseError:
        return {}
    finally:
        if own and conn is not None:
            conn.close()


def _etkin_halefler(k: str, haleflar: dict[str, list[str]], active: dict, st: dict[str, str]) -> list[str]:
    """Geçersiz kılınmış `k` dersinin zincir boyunca ulaşılan ETKİN ders halefleri (itirazlı halef atlanır)."""
    out: list[str] = []
    seen = {k}
    kuyruk = [k]
    while kuyruk:
        cur = kuyruk.pop(0)
        for s in haleflar.get(cur, []):
            if s in seen:
                continue
            seen.add(s)
            if s in active:
                out.append(s)
            elif st.get(s) == "superseded":
                kuyruk.append(s)
    return sorted(out)


def read_baseline(root: Path) -> tuple[int | None, str | None]:
    """Türetilmiş temel çizgi dosyasını (`.index/ders-baseline.json`) okur.
    Döner: (toplam | None, uyarı_notu | None)."""
    p = Path(root) / BASELINE_REL
    if not p.exists():
        return None, None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return None, f"temel çizgi okunamadı ({BASELINE_REL}): {type(e).__name__}"
    if not isinstance(data, dict):
        return None, f"temel çizgi bozuk ({BASELINE_REL}): JSON nesnesi değil"
    total = data.get("toplam")
    if isinstance(total, bool) or not isinstance(total, int) or total < 0:
        return None, f"temel çizgi bozuk ({BASELINE_REL}): geçersiz toplam değeri"
    return total, None


def write_baseline(root: Path, kanitsiz: int, kanit_kayip: int, now: str) -> Path:
    """Mevcut kanıtsız+kanıt_kayıp sayısını türetilmiş duruma atomik yazar (`notes/` dışındadır)."""
    p = Path(root) / BASELINE_REL
    bakim.mkdir_private(p.parent)
    payload = {
        "guncellendi": now,
        "kanit_kayip": int(kanit_kayip),
        "kanitsiz": int(kanitsiz),
        "toplam": int(kanitsiz) + int(kanit_kayip),
    }
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)
    return p


def ders_denetle(root: Path, *, repo_root: Path | None = None,
                 conn: sqlite3.Connection | None = None, state: dict[str, str] | None = None,
                 write_baseline_flag: bool = False, now: str = "") -> dict:
    """Aktif ders kayıtlarını kanıt durumuna göre sınıflandırır (salt okunur; yalnızca
    `write_baseline_flag=True` ise `.index/ders-baseline.json` yazar; `notes/` asla yazılmaz)."""
    root = Path(root)
    repo = Path(repo_root) if repo_root is not None else engine_root(root)
    want = ("id", "kind", "scope", "action", "source_type", "source_ref", "source_status",
            "text", "body", "pattern", "why_wrong", "evidence", "applies_to", "visibility")
    all_notes, st, notlar = _load_notes(root, conn, state, want)

    active_lessons = {
        nid: row for nid, row in all_notes.items()
        if row.get("kind") == "lesson" and not row.get("action") and st.get(nid) == "active"
    }

    esleme, esleme_var, bozuk_esleme = _read_map(root)
    valid_map: dict[str, dict] = {}
    if esleme is not None:
        # Geçersiz kılınmış dersin girdisi etkin halefine geçer (eski vault'lar kendiliğinden iyileşir);
        # halefin kendi girdisi her zaman önceliklidir.
        haleflar: dict[str, list[str]] | None = None
        devralinan: dict[str, tuple[str, object]] = {}
        for k, v in sorted(esleme.items()):
            if k in active_lessons or k not in all_notes or all_notes[k].get("kind") != "lesson":
                continue
            if st.get(k) != "superseded":
                continue
            if haleflar is None:
                haleflar = _haleflar(root, conn)
            for h in _etkin_halefler(k, haleflar, active_lessons, st):
                if h not in esleme and h not in devralinan:
                    devralinan[h] = (k, v)
        devreden = {k for k, _ in devralinan.values()}
        if haleflar:
            # Halefi kendi girdisini taşıyan eski anahtar da zararsızdır (devir sonrası bırakılan kopya).
            for k in esleme:
                if k not in active_lessons and st.get(k) == "superseded" and all_notes.get(k, {}).get("kind") == "lesson":
                    if any(h in esleme for h in _etkin_halefler(k, haleflar, active_lessons, st)):
                        devreden.add(k)
        for h, (k, _v) in sorted(devralinan.items()):
            notlar.append(f"eşleme devralındı: {k} → {h} (geçersiz kılınan dersin girdisi)")
        girdiler = [(k, v, k) for k, v in sorted(esleme.items())] + \
                   [(h, v, k) for h, (k, v) in sorted(devralinan.items())]
        for k, v, kaynak_id in girdiler:
            # Devralınan girdide (`kaynak_id != k`) `k` zaten etkin haleftir.
            if kaynak_id == k and k not in active_lessons:
                if k in devreden:
                    continue
                if k not in all_notes:
                    bozuk_esleme.append({"id": k, "neden": "bilinmeyen kimlik"})
                elif all_notes[k].get("kind") != "lesson":
                    bozuk_esleme.append({"id": k, "neden": f"ders kaydı değil (kind={all_notes[k].get('kind')})"})
                else:
                    bozuk_esleme.append({"id": k, "neden": f"etkin değil (durum={st.get(k, '?')})"})
                continue
            if not isinstance(v, dict):
                bozuk_esleme.append({"id": k, "neden": "eşleme girdisi JSON nesnesi olmalı"})
                continue
            durum = v.get("durum")
            if durum == "kapsam_disi":
                gerekce = v.get("gerekce")
                if not isinstance(gerekce, str) or not gerekce.strip():
                    bozuk_esleme.append({"id": k, "neden": "kapsam_disi için boş olmayan gerekce zorunlu"})
                    continue
                valid_map[k] = {"durum": "kapsam_disi", "gerekce": gerekce.strip()}
            elif durum == "kanitli":
                kanit = v.get("kanit")
                if not isinstance(kanit, list) or not kanit or not all(isinstance(x, str) and x.strip() for x in kanit):
                    bozuk_esleme.append({"id": k, "neden": "kanitli için boş olmayan kanit yol listesi zorunlu"})
                    continue
                valid_map[k] = {"durum": "kanitli", "kanit": [x.strip() for x in kanit]}
            else:
                bozuk_esleme.append({"id": k, "neden": f"geçersiz durum: {durum!r} ('kapsam_disi' veya 'kanitli' olmalı)"})

    dersler: list[dict] = []
    for nid, row in sorted(active_lessons.items()):
        scopes = [row.get("scope") or "global"] + [s for s in (row.get("applies_to") or "").split(",") if s]
        roots = _search_roots(root, repo, scopes)
        mentry = valid_map.get(nid)

        if mentry and mentry["durum"] == "kapsam_disi":
            dersler.append({
                "id": nid,
                "scope": row.get("scope") or "global",
                "durum": "kapsam_disi",
                "kanit": [],
                "eksik": [],
                "gerekce": mentry["gerekce"],
                "kaynak": "esleme",
            })
            continue

        if mentry and mentry["durum"] == "kanitli":
            not_kanit = [x for x in mentry["kanit"]
                         if _is_vault_note(_resolve_existing_file(x, roots, allow_absolute=True), root)]
            if not_kanit:
                bozuk_esleme.append({"id": nid, "neden": "hafıza notu kanıt sayılmaz", "eksik": not_kanit})
                kalan = [x for x in mentry["kanit"] if x not in not_kanit]
                mentry = {"durum": "kanitli", "kanit": kalan} if kalan else None
        if mentry and mentry["durum"] == "kanitli":
            found_map: list[str] = []
            missing_map: list[str] = []
            for pstr in mentry["kanit"]:
                if _resolve_existing_file(pstr, roots, allow_absolute=True) is not None:
                    if pstr not in found_map:
                        found_map.append(pstr)
                else:
                    if pstr not in missing_map:
                        missing_map.append(pstr)
            if missing_map:
                bozuk_esleme.append({"id": nid, "neden": "eşlemedeki kanıt dosyası yok", "eksik": missing_map})
                dersler.append({
                    "id": nid,
                    "scope": row.get("scope") or "global",
                    "durum": "kanit_kayip",
                    "kanit": found_map,
                    "eksik": missing_map,
                    "gerekce": None,
                    "kaynak": "esleme",
                })
            else:
                # Varsa dosya kaynağı da kanıt listesine eklenir (tekrarsız).
                if row.get("source_type") == "file" and row.get("source_ref"):
                    sref = _strip_loc(row["source_ref"])
                    if _resolve_existing_file(row["source_ref"], roots, allow_absolute=True) is not None and sref not in found_map:
                        found_map.append(sref)
                dersler.append({
                    "id": nid,
                    "scope": row.get("scope") or "global",
                    "durum": "kanitli",
                    "kanit": found_map,
                    "eksik": [],
                    "gerekce": None,
                    "kaynak": "esleme",
                })
            continue

        # Eşleme yok (veya geçersiz eşleme → olağan sınıflandırma).
        found: list[str] = []
        missing_declared: list[str] = []
        kaynaklar: list[str] = []

        if row.get("source_type") == "file" and row.get("source_ref"):
            sref = _strip_loc(row["source_ref"])
            rp = _resolve_existing_file(row["source_ref"], roots, allow_absolute=True)
            if _is_vault_note(rp, root):
                pass  # başka bir hafıza notu: kanıt da değil, kayıp da değil
            elif rp is not None:
                if sref not in found:
                    found.append(sref)
                if "ref" not in kaynaklar:
                    kaynaklar.append("ref")
            else:
                if sref not in missing_declared:
                    missing_declared.append(sref)

        for ev in [e.strip() for e in (row.get("evidence") or "").split(",") if e.strip()]:
            if ev.startswith(("http://", "https://")):
                continue
            ev_clean = _strip_loc(ev)
            evp = _resolve_existing_file(ev, roots, allow_absolute=True)
            if _is_vault_note(evp, root):
                continue  # hafıza notu kanıt sayılmaz
            if evp is not None:
                if ev_clean not in found:
                    found.append(ev_clean)
                if "evidence" not in kaynaklar:
                    kaynaklar.append("evidence")
            else:
                if ev_clean not in missing_declared:
                    missing_declared.append(ev_clean)

        blob = "\n".join(x for x in (row.get("text"), row.get("body"), row.get("pattern")) if x)
        for cand in _extract_prose_paths(blob):
            if not _is_test_or_rule_path(cand):
                continue
            if _resolve_existing_file(cand, roots, allow_absolute=False) is not None:
                if cand not in found:
                    found.append(cand)
                if "metin" not in kaynaklar:
                    kaynaklar.append("metin")

        if missing_declared:
            dersler.append({
                "id": nid,
                "scope": row.get("scope") or "global",
                "durum": "kanit_kayip",
                "kanit": found,
                "eksik": missing_declared,
                "gerekce": None,
                "kaynak": "ref",
            })
        elif found:
            dersler.append({
                "id": nid,
                "scope": row.get("scope") or "global",
                "durum": "kanitli",
                "kanit": found,
                "eksik": [],
                "gerekce": None,
                "kaynak": "+".join(kaynaklar),
            })
        else:
            dersler.append({
                "id": nid,
                "scope": row.get("scope") or "global",
                "durum": "kanitsiz",
                "kanit": [],
                "eksik": [],
                "gerekce": None,
                "kaynak": None,
            })

    order = {d: i for i, d in enumerate(DERS_DURUMLAR)}
    dersler.sort(key=lambda x: (order[x["durum"]], x["id"]))
    sayim = {d: sum(1 for x in dersler if x["durum"] == d) for d in DERS_DURUMLAR}
    sorun = sayim["kanitsiz"] + sayim["kanit_kayip"]

    baseline_yazildi = False
    if write_baseline_flag:
        write_baseline(root, sayim["kanitsiz"], sayim["kanit_kayip"], now)
        baseline = sorun
        baseline_yazildi = True
    else:
        baseline, bnot = read_baseline(root)
        if bnot:
            notlar.append(bnot)

    asildi = baseline is not None and sorun > baseline
    return {
        "aktif": len(dersler),
        "sayim": sayim,
        "sorun_sayisi": sorun,
        "baseline": baseline,
        "baseline_asildi": asildi,
        "baseline_yazildi": baseline_yazildi,
        "baseline_yol": BASELINE_REL,
        "esleme_yol": MAP_REL,
        "esleme_var": esleme_var,
        "bozuk_esleme": bozuk_esleme,
        "dersler": dersler,
        "notlar": notlar,
    }


def render_ders(rep: dict) -> str:
    s = rep["sayim"]
    out = [
        f"ders denetimi · aktif {rep['aktif']} · kanıtlı {s['kanitli']} · kapsam_dışı {s['kapsam_disi']} · "
        f"kanıtsız {s['kanitsiz']} · kanıt_kayıp {s['kanit_kayip']}"
    ]
    for n in rep["notlar"]:
        out.append(f"  not: {n}")
    if rep["dersler"]:
        id_w = min(max((len(x["id"]) for x in rep["dersler"]), default=12), 52)
        out.append(f"  {'durum':<12}  {'kimlik':<{id_w}}  ayrıntı")
        for x in rep["dersler"]:
            if x["durum"] == "kanitli":
                det = ", ".join(x["kanit"])
            elif x["durum"] == "kapsam_disi":
                det = f"gerekçe: {x['gerekce']}"
            elif x["durum"] == "kanit_kayip":
                det = "eksik: " + ", ".join(x["eksik"])
            else:
                det = "—"
            out.append(f"  {x['durum']:<12}  {x['id']:<{id_w}}  {det}")
    else:
        out.append("  (aktif ders kaydı yok)")
    if rep["bozuk_esleme"]:
        out.append(f"bozuk eşleme ({len(rep['bozuk_esleme'])}, {rep['esleme_yol']}):")
        for b in rep["bozuk_esleme"]:
            who = b["id"] or "(dosya)"
            ek = f" — {', '.join(b['eksik'])}" if b.get("eksik") else ""
            out.append(f"  {who}: {b['neden']}{ek}")
    if rep["baseline_yazildi"]:
        out.append(f"temel çizgi kaydedildi ({rep['baseline_yol']}): kanıtsız+kayıp = {rep['sorun_sayisi']}")
    elif rep["baseline"] is None:
        out.append(f"ipucu: temel çizgi yok ({rep['baseline_yol']}); kaydetmek için: bellek ders denetle --baseline-yaz")
    elif rep["baseline_asildi"]:
        out.append(f"temel çizgi aşıldı: kanıtsız+kayıp {rep['sorun_sayisi']} > {rep['baseline']}")
    else:
        out.append(f"temel çizgi: {rep['sorun_sayisi']}/{rep['baseline']} (tamam)")
    return "\n".join(out)


# ---------------------------------------------------------------- 2) karar denetle

def introspect_parser(parser: argparse.ArgumentParser,
                      extra: dict[str, argparse.ArgumentParser] | None = None) -> dict:
    """`cli.build_parser()` içinden alt komutları, sabit `op` seçimlerini ve bayrakları dinamik çıkarır."""
    def _inspect(ap: argparse.ArgumentParser) -> dict:
        flags: set[str] = set()
        ops: set[str] = set()
        subcommands: dict[str, dict] = {}
        first_pos_seen = False
        for act in ap._actions:
            if isinstance(act, argparse._SubParsersAction):
                for name, sp in act.choices.items():
                    subcommands[name] = _inspect(sp)
            elif act.option_strings:
                flags.update(act.option_strings)
            elif not first_pos_seen:
                first_pos_seen = True
                if act.choices is not None:
                    ops.update(str(c) for c in act.choices)
        return {"flags": flags, "ops": ops, "subcommands": subcommands}

    root = _inspect(parser)
    for name, sp in (extra or {}).items():
        if name not in root["subcommands"]:
            root["subcommands"][name] = _inspect(sp)
    return root


def _default_cli_spec() -> dict:
    from . import cli
    return introspect_parser(cli.build_parser(), cli.extra_parsers())


def _safe_split_cmd(s: str) -> list[tuple[str, bool]]:
    """Kabuk benzeri argüman listesi: (metin, tırnaklı_mı). Dengesiz tırnakta ham parça korunur."""
    tokens: list[tuple[str, bool]] = []
    for rp in _raw_shell_tokens(s):
        quoted = rp.startswith(('"', "'"))
        try:
            parts = shlex.split(rp)
            val = parts[0] if parts else ""
        except ValueError:
            val = rp.strip("\"'")
        tokens.append((val, quoted))
    return tokens


def _raw_shell_tokens(s: str) -> list[str]:
    out: list[str] = []
    cur: list[str] = []
    q: str | None = None
    esc = False
    for ch in s:
        if esc:
            cur.append(ch)
            esc = False
            continue
        if q:
            cur.append(ch)
            if ch == "\\" and q == '"':
                esc = True
            elif ch == q:
                q = None
            continue
        if ch in ('"', "'"):
            q = ch
            cur.append(ch)
        elif ch == "\\":
            cur.append(ch)
            esc = True
        elif ch.isspace():
            if cur:
                out.append("".join(cur))
                cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur))
    return out


def _is_placeholder(tok: str) -> bool:
    if not tok:
        return True
    if tok in ("...", "…", "-"):
        return True
    if any(ch in tok for ch in "<>{}…") or "..." in tok:
        return True
    return False


def _clean_token(tok: str) -> str:
    return tok.strip("[](),.;:")


def _is_backtick_file_path(span: str) -> str | None:
    """Ters tırnak içeriği somut ve göreli bir dosya yoluysa temizlenmiş hâlini döner; değilse None."""
    s = span.strip()
    if not s or any(ch.isspace() for ch in s):
        return None
    if s.startswith(("-", "@", "/", "~")) or "://" in s:
        return None
    if any(ch in s for ch in "*?<>{}…=\"'") or "..." in s:
        return None
    # `session:abc`, `doc:pinned/Core.md`, `sha256:abc` gibi şema önekleri dosya yolu değil.
    if ":" in s:
        # Yalnız `:satır` ya da `:satır-satır` son ekine izin ver.
        m = _LINE_SUFFIX_RE.match(s)
        if not m:
            return None
        s = m.group(1)
    s = s.split("#", 1)[0]
    if s.startswith("./"):
        s = s[2:]
    if not s or s.endswith("/"):
        return None
    p = Path(s)
    if ".." in p.parts:
        return None
    # Uzantısız bilinen başlatıcı yolları (örn. `bin/bellek`).
    if len(p.parts) == 2 and p.parts[0] == "bin" and re.fullmatch(r"[a-zA-Z0-9._-]+", p.parts[1]):
        return s
    suf = p.suffix.lower()
    if suf not in _FILE_EXTS:
        return None
    # `.md`, `.pyc`, `.json` gibi salt uzantı ifadeleri zaten `p.suffix == ""` olur; yine de stem denetlenir.
    if not p.stem or p.stem.startswith("."):
        return None
    # `v1.2.3` gibi sürüm dizgileri `_FILE_EXTS` dışı olduğu için elenir.
    return s


def _parse_bellek_segment(seg: str, spec: dict, valid_cmds_seen: list[tuple[int, str, set[str]]], pos: int) -> list[dict]:
    """Tek bir `bellek ...` komut parçasını ayrıştırıp denetler."""
    m = _CMD_PREFIX_RE.match(seg.strip())
    if not m:
        return []
    rest = seg.strip()[m.end():].strip()
    if not rest:
        return []
    toks = _safe_split_cmd(rest)
    if not toks:
        return []

    refs: list[dict] = []
    first_raw, first_quoted = toks[0]
    if first_quoted:
        return []
    first = _clean_token(first_raw)
    if _is_placeholder(first):
        return []

    # Kök bayrak: `bellek --version`
    if first.startswith("--"):
        if first == "--":
            return []
        flag = first.split("=", 1)[0]
        if _FLAG_RE.match(flag):
            ok = flag in spec["flags"]
            refs.append({
                "tur": "bayrak",
                "deger": f"bellek {flag}",
                "gecerli": ok,
                **({} if ok else {"neden": f"bellek kök komutunda böyle bir bayrak yok: {flag}"}),
            })
        return refs

    if first.startswith("-") or not _CMD_WORD_RE.match(first):
        return []

    subcmd = first
    cmd_info = spec["subcommands"].get(subcmd)
    if cmd_info is None:
        refs.append({
            "tur": "komut",
            "deger": f"bellek {subcmd}",
            "gecerli": False,
            "neden": f"bilinmeyen alt komut: {subcmd}",
        })
        return refs

    active_flags = set(cmd_info["flags"])
    sub_label = f"bellek {subcmd}"
    flag_start = 1

    # İkinci düzey alt komut (`subcommands`) ya da sabit `op` seçimi (`ops`) kontrolü.
    if len(toks) > 1 and (cmd_info["subcommands"] or cmd_info["ops"]):
        t1_raw, t1_quoted = toks[1]
        if not t1_quoted and not t1_raw.startswith(("-", "[", "<", "{", "(")):
            t1 = _clean_token(t1_raw)
            if t1 and not _is_placeholder(t1) and "|" not in t1 and "/" not in t1 and ":" not in t1 and _OP_WORD_RE.match(t1):
                if cmd_info["subcommands"]:
                    nested = cmd_info["subcommands"].get(t1)
                    if nested is not None:
                        sub_label = f"bellek {subcmd} {t1}"
                        active_flags |= nested["flags"]
                        flag_start = 2
                    else:
                        refs.append({
                            "tur": "komut",
                            "deger": f"bellek {subcmd} {t1}",
                            "gecerli": False,
                            "neden": f"{subcmd} komutunda bilinmeyen alt komut: {t1}",
                        })
                        return refs
                elif cmd_info["ops"]:
                    if t1 in cmd_info["ops"]:
                        sub_label = f"bellek {subcmd} {t1}"
                        flag_start = 2
                    else:
                        refs.append({
                            "tur": "komut",
                            "deger": f"bellek {subcmd} {t1}",
                            "gecerli": False,
                            "neden": f"{subcmd} komutunda bilinmeyen işlem: {t1}",
                        })
                        return refs

    valid_cmds_seen.append((pos, sub_label, active_flags))
    refs.append({"tur": "komut", "deger": sub_label, "gecerli": True})

    # Aynı komut parçası içindeki `--bayrak`lar.
    for raw_tok, quoted in toks[flag_start:]:
        if quoted:
            continue
        cleaned = _clean_token(raw_tok)
        if cleaned == "--":
            break
        if not cleaned.startswith("--") or _is_placeholder(cleaned):
            continue
        flag = cleaned.split("=", 1)[0]
        if not _FLAG_RE.match(flag):
            continue
        ok = flag in active_flags
        refs.append({
            "tur": "bayrak",
            "deger": f"{sub_label} {flag}",
            "gecerli": ok,
            **({} if ok else {"neden": f"{sub_label} komutunda böyle bir bayrak yok: {flag}"}),
        })
    return refs


def _prev_word(text: str, pos: int) -> str:
    before = text[:pos].rstrip(" \t`\"'(")
    m = re.search(r"([A-Za-z0-9_.-]+)$", before)
    return m.group(1).lower() if m else ""


def _has_removal_marker(sentence: str) -> bool:
    """Cümlede `KALDIRMA_ISARETLERI` sabitinden en az bir belirteç var mı?"""
    if not sentence:
        return False
    return bool(_REMOVAL_MARKER_RE.search(textnorm.fold_tr(sentence)))


def _code_ranges(text: str) -> list[tuple[int, int]]:
    """Çitli ve satır içi kod aralıklarını döner (cümle bölücü bu aralıkların içine girmez)."""
    fenced = [(m.start(), m.end()) for m in _FENCED_RE.finditer(text)]
    ranges = list(fenced)
    for m in _INLINE_CODE_RE.finditer(text):
        s, e = m.start(), m.end()
        if any(a <= s < b for a, b in fenced):
            continue
        ranges.append((s, e))
    ranges.sort()
    return ranges


def _in_ranges(pos: int, ranges: list[tuple[int, int]]) -> bool:
    for a, b in ranges:
        if pos < a:
            return False
        if a <= pos < b:
            return True
    return False


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """Metni cümle karakter aralıklarına `[(başlangıç, bitiş), ...]` böler."""
    if not text:
        return []
    protected = _code_ranges(text)
    spans: list[tuple[int, int]] = []
    cur = 0
    for m in _SENT_BREAK_RE.finditer(text):
        start = m.start()
        if _in_ranges(start, protected):
            continue
        punct = m.group(1)
        if punct is not None:
            if punct.startswith("."):
                prefix = textnorm.fold_tr(text[max(cur, start - 16):start])
                if _ABBREV_BEFORE_DOT_RE.search(prefix):
                    continue
            cut = start + len(punct)
            if cut > cur:
                spans.append((cur, cut))
            cur = m.end()
        else:
            if start > cur:
                spans.append((cur, start))
            cur = m.end()
    if cur < len(text):
        spans.append((cur, len(text)))
    return spans


def _load_decisions_index(repo: Path) -> dict | None:
    """`docs/DECISIONS.md` tasarım kayıtlarını tek geçişte dizinler (koşu başına bir kez).

    Dosya yoksa ya da okunamazsa `None` döner.
    """
    p = Path(repo) / "docs" / "DECISIONS.md"
    if not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None

    matches = list(_DECISION_HDR_RE.finditer(raw))
    entries: list[dict] = []
    base: dict[int, dict] = {}
    addenda: dict[tuple[int, str], dict] = {}

    for idx, m in enumerate(matches):
        raw_num = m.group(1)
        num = int(raw_num)
        tail = m.group(2)
        am = _ADDENDUM_TAIL_RE.match(tail)
        if am:
            add_raw = " ".join(am.group(1).split())
            add_key = textnorm.fold_tr(add_raw)
            is_addendum = True
            label = f"S-{raw_num} {add_raw}"
        else:
            add_key = ""
            is_addendum = False
            label = f"S-{raw_num}"

        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(raw)
        block = raw[start:end]
        if "\n## " in block:
            block = block.split("\n## ", 1)[0]
        hdr_text = " ".join(f"S-{raw_num}{tail}".split())
        after_hdr = block[m.end() - start:]
        same_para_lead = not re.match(r"^[ \t]*\n[ \t]*\n", after_hdr)
        body_text = after_hdr.strip()

        ent = {
            "idx": idx,
            "num": num,
            "label": label,
            "is_addendum": is_addendum,
            "hdr_text": hdr_text,
            "body_text": body_text,
            "same_para_lead": same_para_lead,
        }
        entries.append(ent)
        if is_addendum:
            addenda.setdefault((num, add_key), ent)
            base.setdefault(num, ent)
        else:
            base[num] = ent

    superseded_by: dict[int, list[tuple[int, str]]] = {}

    def _add_sup(target_num: int, later_idx: int, later_label: str) -> None:
        lst = superseded_by.setdefault(target_num, [])
        if not any(lbl == later_label for _, lbl in lst):
            lst.append((later_idx, later_label))

    for ent in entries:
        idx = ent["idx"]
        num = ent["num"]
        label = ent["label"]
        hdr_text = ent["hdr_text"]
        body_text = ent["body_text"]
        hdr_has_rm = _has_removal_marker(hdr_text)

        # 1) Aynı numaranın kaldırma/değiştirme eki (`S-85 sonucu: alt ajan geri alındı`).
        if ent["is_addendum"] and hdr_has_rm:
            _add_sup(num, idx, label)

        # 2) Başlık ve gövde cümlelerinde aynı cümle içi S-NN + belirteç taraması.
        has_body_s = bool(body_text and _S_NUM_RE.search(body_text))
        body_sents = [body_text[a:b] for a, b in _sentence_spans(body_text)] if has_body_s else []
        for sent in [hdr_text, *body_sents]:
            if not _S_NUM_RE.search(sent) or not _has_removal_marker(sent):
                continue
            for rm in _S_NUM_RE.finditer(sent):
                ref_num = int(rm.group(1))
                if ref_num < num:
                    _add_sup(ref_num, idx, label)
                elif ref_num == num and ent["is_addendum"]:
                    _add_sup(num, idx, label)
                elif ref_num > num:
                    # Kaydın kendi metnine sonradan düşülen geri-not (`*(S-90 ile aşıldı)*`).
                    later = base.get(ref_num)
                    if later is not None:
                        _add_sup(num, later["idx"], later["label"])

        # 3) Başlığı kaldırma/değiştirme bildiren kaydın aynı paragraftaki ilk gövde cümlesi
        #    (`**S-82. Çalışma alanı kapısı tamamen kaldırıldı.** S-81'de ...`).
        if hdr_has_rm and ent["same_para_lead"] and body_sents:
            for rm in _S_NUM_RE.finditer(body_sents[0]):
                ref_num = int(rm.group(1))
                if ref_num < num:
                    _add_sup(ref_num, idx, label)

    return {"base": base, "addenda": addenda, "superseded_by": superseded_by}


def _load_changelog_versions(repo: Path) -> set[str] | None:
    """`CHANGELOG.md` sürüm başlıklarını (`## X.Y.Z — tarih`) tek geçişte çıkarır. Dosya yoksa `None`."""
    p = Path(repo) / "CHANGELOG.md"
    if not p.is_file():
        return None
    try:
        raw = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return {m.group(1) for m in _CHANGELOG_VER_RE.finditer(raw)}


def _extract_decision_refs(blob: str, spec: dict, roots: list[Path],
                           decisions_idx: dict | None = None,
                           changelog_versions: set[str] | None = None) -> list[dict]:
    """Bir karar kaydının metin+gövdesinden somut, denetlenebilir referansları çıkarıp doğrular."""
    if not blob:
        return []
    refs: list[dict] = []
    valid_cmds_seen: list[tuple[int, str, set[str]]] = []
    standalone_flags: list[tuple[int, str]] = []

    sent_spans = _sentence_spans(blob)
    sent_removal = [_has_removal_marker(blob[a:b]) for a, b in sent_spans]

    def _in_removal_sentence(pos: int) -> bool:
        for (a, b), has_rm in zip(sent_spans, sent_removal):
            if pos < a:
                return False
            if a <= pos < b:
                return has_rm
        return False

    def _maybe_rescue(ref: dict, pos: int) -> dict:
        if not ref["gecerli"] and _in_removal_sentence(pos):
            return {
                "tur": ref["tur"],
                "deger": ref["deger"],
                "gecerli": True,
                "not": "kaldırıldığı yazılı",
            }
        return ref

    # 1. Çitli kod blokları (``` ... ```) — satır içi ters tırnakla karışmasın diye önce işlenir.
    masked_chars = list(blob)
    for fm in _FENCED_RE.finditer(blob):
        content = fm.group(1)
        base_pos = fm.start()
        for line in content.splitlines():
            for seg in _SPLIT_SHELL_RE.split(line.strip()):
                if _CMD_PREFIX_RE.match(seg.strip()):
                    for r in _parse_bellek_segment(seg, spec, valid_cmds_seen, base_pos):
                        refs.append(_maybe_rescue(r, base_pos))
        for i in range(fm.start(), fm.end()):
            masked_chars[i] = " "
    no_fences = "".join(masked_chars)

    # 2. Satır içi ters tırnaklı parçalar (`...`).
    masked_inline = list(no_fences)
    for im in _INLINE_CODE_RE.finditer(no_fences):
        span = im.group(1).strip()
        pos = im.start()
        if any(_CMD_PREFIX_RE.match(seg.strip()) for seg in _SPLIT_SHELL_RE.split(span)):
            for seg in _SPLIT_SHELL_RE.split(span):
                for r in _parse_bellek_segment(seg, spec, valid_cmds_seen, pos):
                    refs.append(_maybe_rescue(r, pos))
        elif span.startswith("--") and span != "--":
            first_tok = _clean_token(span.split()[0]).split("=", 1)[0]
            if _FLAG_RE.match(first_tok) and not _is_placeholder(first_tok):
                if _prev_word(no_fences, pos) not in _EXT_TOOLS:
                    standalone_flags.append((pos, first_tok))
        else:
            fpath = _is_backtick_file_path(span)
            if fpath is not None:
                ok = _resolve_existing_file(fpath, roots, allow_absolute=False) is not None
                refs.append(_maybe_rescue({
                    "tur": "dosya",
                    "deger": fpath,
                    "gecerli": ok,
                    **({} if ok else {"neden": "dosya bulunamadı"}),
                }, pos))
        for i in range(im.start(), im.end()):
            masked_inline[i] = " "
    plain = "".join(masked_inline)

    # 3. Ters tırnak dışındaki açık `bellek <komut>` kullanımları:
    #    - `./bellek <cmd>`, `bin/bellek <cmd>`, `~/bellek/bellek <cmd>`, `~/bellek-vault/bellek <cmd>` her zaman komut sayılır.
    #    - Yalın `bellek <word>`: bilinen alt komutsa, tireliyse (`calisma-alani`) veya hemen ardından
    #      `--bayrak` geliyorsa komut sayılır; Türkçe/İngilizce düz metin ("bellek projesi", "bellek için") atlanır.
    consumed_spans: list[tuple[int, int]] = []
    for em in _EXPLICIT_LAUNCH_RE.finditer(plain):
        consumed_spans.append((em.start(), em.end()))
        seg = "bellek " + em.group(1) + em.group(2)
        for r in _parse_bellek_segment(seg, spec, valid_cmds_seen, em.start()):
            refs.append(_maybe_rescue(r, em.start()))

    for bm in _BARE_BELLEK_CMD_RE.finditer(plain):
        if any(a <= bm.start() < b for a, b in consumed_spans):
            continue
        word, tail = bm.group(1), bm.group(2)
        known = word in spec["subcommands"]
        hyphen = "-" in word
        has_flag = bool(re.match(r"^\s+--[A-Za-z0-9]", tail))
        if not (known or hyphen or has_flag):
            continue
        # Düz metinde yalın bilinen komuttan sonra gelen sıradan Türkçe sözcüğü (ör. "bellek karar verdi")
        # geçersiz `op` sanma: yalnızca bayrakları veya bilinen geçerli işlemi aktar.
        if known and not has_flag:
            cmd_info = spec["subcommands"][word]
            tail_toks = tail.split()
            if cmd_info["ops"] or cmd_info["subcommands"]:
                # İki sözcüklü komut adı (`karar`, `ders`, `hata`, `yetki`, `ses`…) düz metinde sıradan
                # sözcük olarak geçebilir ("bellek karar verdi"): yalnız bilinen işlem eşleşirse komut say.
                if tail_toks and (tail_toks[0] in cmd_info["ops"] or tail_toks[0] in cmd_info["subcommands"]):
                    seg = f"bellek {word} {tail_toks[0]}"
                else:
                    continue
            else:
                seg = f"bellek {word}"
        else:
            seg = f"bellek {word}{tail}"
        for r in _parse_bellek_segment(seg, spec, valid_cmds_seen, bm.start()):
            refs.append(_maybe_rescue(r, bm.start()))

    # 4. Tekil ters tırnaklı `--bayrak`lar: aynı kararda anılan geçerli `bellek <alt-komut>`(lar)a karşı denetlenir.
    if standalone_flags and valid_cmds_seen:
        all_cmds: list[tuple[str, set[str]]] = []
        seen_lbls: set[str] = set()
        for _, lbl, flgs in valid_cmds_seen:
            if lbl not in seen_lbls:
                seen_lbls.add(lbl)
                all_cmds.append((lbl, flgs))
        for pos, flag in standalone_flags:
            preceding = [(lbl, flgs) for p, lbl, flgs in valid_cmds_seen if p < pos]
            target_lbl, target_flgs = preceding[-1] if preceding else all_cmds[0]
            ordered = [(target_lbl, target_flgs)] + [(l, f) for l, f in all_cmds if l != target_lbl]
            matched_lbl = next((l for l, f in ordered if flag in f), None)
            if matched_lbl is not None:
                refs.append({"tur": "bayrak", "deger": f"{matched_lbl} {flag}", "gecerli": True})
            else:
                refs.append(_maybe_rescue({
                    "tur": "bayrak",
                    "deger": f"{target_lbl} {flag}",
                    "gecerli": False,
                    "neden": f"{target_lbl} komutunda böyle bir bayrak yok: {flag}",
                }, pos))

    # 5. Tasarım kaydı kimlikleri (`S-NN`, `S-96 ek`, `S-85 sonucu`…): motorun `docs/DECISIONS.md` dizinine karşı.
    if decisions_idx is not None:
        base_map = decisions_idx["base"]
        add_map = decisions_idx["addenda"]
        sup_map = decisions_idx["superseded_by"]
        for sm in _S_REF_RE.finditer(no_fences):
            raw_num = sm.group(1)
            num = int(raw_num)
            add_raw = " ".join(sm.group(2).split()) if sm.group(2) else ""
            target = None
            if add_raw:
                target = add_map.get((num, textnorm.fold_tr(add_raw)))
                if target is None:
                    # Örn. "S-10 ek maliyet getirmez": `S-10 ek` başlığı yoksa temel `S-10`'a düş.
                    target = base_map.get(num)
            else:
                target = base_map.get(num)

            if target is None:
                lbl = f"S-{raw_num} {add_raw}" if add_raw else f"S-{raw_num}"
                refs.append({
                    "tur": "tasarim",
                    "deger": lbl,
                    "gecerli": False,
                    "neden": f"{lbl} tasarım kaydı yok",
                })
                continue

            lbl = target["label"]
            later = [
                later_lbl
                for later_idx, later_lbl in sup_map.get(num, ())
                if later_idx > target["idx"]
            ]
            if later:
                if _in_removal_sentence(sm.start()):
                    refs.append({
                        "tur": "tasarim",
                        "deger": lbl,
                        "gecerli": True,
                        "not": "kaldırıldığı yazılı",
                    })
                else:
                    refs.append({
                        "tur": "tasarim",
                        "deger": lbl,
                        "gecerli": False,
                        "neden": f"{lbl} sonradan kaldırıldı/değişti: {', '.join(later)}",
                    })
            else:
                refs.append({
                    "tur": "tasarim",
                    "deger": lbl,
                    "gecerli": True,
                })

    # 6. `bellek X.Y.Z` / `bellek vX.Y.Z` sürüm anmaları: motorun `CHANGELOG.md` başlıklarına karşı.
    if changelog_versions is not None:
        for vm in _BELLEK_VER_RE.finditer(no_fences):
            ver = vm.group(1)
            ok = ver in changelog_versions
            refs.append({
                "tur": "surum",
                "deger": f"bellek {ver}",
                "gecerli": ok,
                **({} if ok else {"neden": f"CHANGELOG.md içinde {ver} sürüm başlığı yok"}),
            })

    # Tekilleştir (ilk görülme sırası korunur; aynı kararda kaldırıldığı yazılıysa geçerli sürüm kazanır).
    dedup: list[dict] = []
    idx_by_key: dict[tuple[str, str], int] = {}
    for r in refs:
        k = (r["tur"], r["deger"])
        prev_i = idx_by_key.get(k)
        if prev_i is None:
            idx_by_key[k] = len(dedup)
            dedup.append(r)
        elif r["gecerli"] and not dedup[prev_i]["gecerli"]:
            dedup[prev_i] = r
    return dedup


def karar_denetle(root: Path, *, repo_root: Path | None = None,
                  parser: argparse.ArgumentParser | None = None,
                  conn: sqlite3.Connection | None = None, state: dict[str, str] | None = None) -> dict:
    """Aktif karar kayıtlarındaki somut komut/dosya/bayrak/S-NN/sürüm referanslarını denetler (salt okunur)."""
    root = Path(root)
    repo = Path(repo_root) if repo_root is not None else engine_root(root)
    want = ("id", "kind", "scope", "action", "text", "body", "visibility")
    all_notes, st, notlar = _load_notes(root, conn, state, want)

    active_decisions = {
        nid: row for nid, row in all_notes.items()
        if row.get("kind") == "decision" and not row.get("action") and st.get(nid) == "active"
    }
    spec = (introspect_parser(parser) if parser is not None else _default_cli_spec()) if active_decisions else None
    decisions_idx = _load_decisions_index(repo) if active_decisions else None
    changelog_versions = _load_changelog_versions(repo) if active_decisions else None

    kararlar: list[dict] = []
    for nid, row in sorted(active_decisions.items()):
        scope = row.get("scope") or "global"
        roots = _search_roots(root, repo, [scope])
        text = row.get("text") or ""
        body = row.get("body") or ""
        blob = text if (not body.strip() or body.strip() == text.strip()) else f"{text}\n\n{body}"
        refs = _extract_decision_refs(blob, spec, roots, decisions_idx, changelog_versions)
        eksik = [{"tur": r["tur"], "deger": r["deger"], "neden": r["neden"]} for r in refs if not r["gecerli"]]
        if not refs:
            durum = "denetlenemez"
        elif eksik:
            durum = "suphe"
        else:
            durum = "guncel"
        kararlar.append({
            "id": nid,
            "scope": scope,
            "durum": durum,
            "referanslar": refs,
            "eksik": eksik,
        })

    order = {d: i for i, d in enumerate(KARAR_DURUMLAR)}
    kararlar.sort(key=lambda x: (order[x["durum"]], x["id"]))
    sayim = {d: sum(1 for x in kararlar if x["durum"] == d) for d in KARAR_DURUMLAR}
    return {
        "aktif": len(kararlar),
        "sayim": sayim,
        "kararlar": kararlar,
        "notlar": notlar,
    }


def render_karar(rep: dict) -> str:
    s = rep["sayim"]
    out = [
        f"karar denetimi · aktif {rep['aktif']} · güncel {s['guncel']} · şüphe {s['suphe']} · denetlenemez {s['denetlenemez']}"
    ]
    for n in rep["notlar"]:
        out.append(f"  not: {n}")
    if rep["kararlar"]:
        id_w = min(max((len(x["id"]) for x in rep["kararlar"]), default=12), 52)
        out.append(f"  {'durum':<12}  {'kimlik':<{id_w}}  ayrıntı")
        for x in rep["kararlar"]:
            if x["durum"] == "suphe":
                det = "; ".join(f"{e['tur']}: {e['deger']} ({e['neden']})" for e in x["eksik"])
            elif x["durum"] == "guncel":
                noted = [r for r in x["referanslar"] if r.get("not")]
                if noted:
                    det = (
                        f"{len(x['referanslar'])} referans geçerli ("
                        + "; ".join(f"{r['deger']}: {r['not']}" for r in noted)
                        + ")"
                    )
                else:
                    det = f"{len(x['referanslar'])} referans geçerli"
            else:
                det = "denetlenebilir referans yok"
            out.append(f"  {x['durum']:<12}  {x['id']:<{id_w}}  {det}")
    else:
        out.append("  (aktif karar kaydı yok)")
    return "\n".join(out)
