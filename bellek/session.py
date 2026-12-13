"""Oturum durumu: `.index/sessions/<sid>.json` — ATILABİLİR (D13).

Kancanın gördüğü olaylar: yakalanan kullanıcı mesajları (alıntı doğrulaması için),
düzenlenen dosyalar, Stop kapısının bir kez çalışıp çalışmadığı. Kaybı hafıza kaybı
değildir; yalnız Stop kapısı ve user-alıntı doğrulaması o oturum için zayıflar.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path

from . import _io, bakim, textnorm

NOLOCK = "_nolock"  # kilit alınamadan yüklenmiş durum: kaydedilmez

MAX_PROMPTS = 200
MAX_PROMPT_CHARS = 20000


def session_key(raw_session_id: str) -> str:
    return hashlib.sha256((raw_session_id or "anon").encode("utf-8")).hexdigest()[:12]


def _path(root: Path, key: str) -> Path:
    return _dir(root) / f"{key}.json"


def _dir(root: Path) -> Path:
    return Path(root) / ".index" / "sessions"


def locked(root: Path, key: str, timeout: float | None = None):
    """Oturum başına BEKLEYEN süreçler arası kilit: yükle-değiştir-kaydet tek parça olur.
    Paralel araç çağrıları paralel PostToolUse üretir; kilitsiz son yazan kazanıyor ve
    düzenleme kaybediliyordu. Yalnız aynı oturumun kancaları birbirini bekler. `timeout` dolarsa
    `locking.LockTimeout` (kanca kilitsiz, durumu kaydetmeden sürer)."""
    from .locking import WaitLock
    bakim.mkdir_private(_dir(root), levels=2)
    return WaitLock(_dir(root) / f"{key}.lock", timeout=timeout)


def load(root: Path, key: str) -> dict:
    p = _path(root, key)
    fresh = {"key": key, "prompts": [], "edits": [], "stop_blocked": False, "started": None, "host": None}
    if not p.exists():
        return fresh
    # Durum atılabilir (D13). Bozuk dosya istisna yükseltirse o oturumun BÜTÜN kanca olayları
    # fail-open'a düşer ve hiç bağlam gelmez; bunun yerine temiz başlanır, çağıran sayar.
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {**fresh, "_corrupt": True}
    if not isinstance(st, dict) or st.get("key") != key:
        return {**fresh, "_corrupt": True}
    return st


def save(root: Path, st: dict) -> None:
    """Kilit alınamadan yüklenen durum (`_nolock`) KAYDEDİLMEZ: kilidi tutan süreçle son yazan kazanır
    yarışı düzenleme/istem kaybettirirdi. Dosya 0600 (yakalanan istemler düz metin)."""
    if st.get(NOLOCK):
        return
    p = _path(root, st["key"])
    bakim.mkdir_private(p.parent, levels=2)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(st, ensure_ascii=False, sort_keys=True))
        _io.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


# ---------------------------------------------------------------- saklama süresi
# Durum dosyaları kullanıcı istemlerini düz metin taşır ve önceden hiç silinmiyordu. `session_retention_days`
# günden eski (mtime: her kayıtta yenilenir) dosyalar gece turunda ve `doctor --fix-safe`'te silinir; her kanca
# çağrısında dizin taranmaz. Etkin oturum silinmez: oturumun kilidi tek denemeyle alınamıyorsa atlanır; alınınca
# yaş yeniden okunur. Kilit dosyası da kilit tutulurken silinir; bekleyen süreç `WaitLock` düğüm denetimiyle
# yeni dosyada yeniden dener (yarış yok). Silinen oturuma `--session` ile alıntı doğrulaması artık geçmez.

def old_sessions(root: Path, cutoff: float) -> list[str]:
    """mtime'ı `cutoff`'tan (epoch sn) eski oturum anahtarları (motorun adlandırması: 12 hex)."""
    d = _dir(root)
    age: dict[str, dict[str, float]] = {}
    try:
        entries = list(d.iterdir()) if d.is_dir() else []
    except OSError:
        return []
    for f in entries:
        stem, _, suf = f.name.partition(".")
        if suf not in ("json", "lock") or not _HEX12.fullmatch(stem) or f.is_symlink():
            continue
        try:
            age.setdefault(stem, {})[suf] = f.stat().st_mtime
        except OSError:
            continue
    # Yaş durum dosyasından okunur (her kayıtta yenilenir); durumu olmayan yetim kilit kendi mtime'ından.
    return sorted(k for k, m in age.items() if m.get("json", m.get("lock", cutoff)) < cutoff)


# Windows açık dosyayı silmez: kilit dosyası ancak kilit bırakıldıktan sonra silinebilir.
_OPEN_FILES_UNDELETABLE = os.name == "nt"


def prune(root: Path, cutoff: float) -> list[str]:
    """Eski oturumların durum ve kilit dosyalarını, eski yarım tmp'leri siler; silinen anahtarlar."""
    from .locking import LockTimeout
    gone = []
    for key in old_sessions(root, cutoff):
        lock_path = None
        try:
            with locked(root, key, timeout=0) as lk:
                p = _path(root, key)
                try:
                    if p.exists() and p.stat().st_mtime >= cutoff:
                        continue  # kilidi beklerken oturum yeniden etkinleşti
                    p.unlink(missing_ok=True)
                    if _OPEN_FILES_UNDELETABLE:
                        lock_path = lk.path  # durum silindi: oturum gitti; kilit dosyası bırakınca
                    else:
                        lk.path.unlink(missing_ok=True)
                except OSError:
                    continue
                gone.append(key)
        except (LockTimeout, OSError):
            continue  # etkin oturum (kanca şu an çalışıyor) ya da dizin okunamıyor
        if lock_path is not None:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass  # bu arada başka süreç açtı: boş kilit dosyası zararsız, sonraki temizlikte
    for f in _stale_tmps(root, cutoff):
        f.unlink(missing_ok=True)
    return gone


def _stale_tmps(root: Path, cutoff: float) -> list[Path]:
    d = _dir(root)
    out = []
    try:
        for f in (d.glob(".*.json.*.tmp") if d.is_dir() else []):
            if f.stat().st_mtime < cutoff:
                out.append(f)
    except OSError:
        pass
    return out


def add_prompt(st: dict, prompt: str) -> None:
    # Önce özel blok çıkarılır, SONRA kırpılır: sınırı aşan blok kapanış etiketini yitirip düz metin kalırdı.
    clean, _ = textnorm.strip_private(prompt)
    clean = clean[:MAX_PROMPT_CHARS]
    st["prompts"] = (st.get("prompts") or [])[-(MAX_PROMPTS - 1):] + [clean]


def add_edit(st: dict, path: str) -> None:
    edits = st.get("edits") or []
    if path and path not in edits:
        edits.append(path)
    st["edits"] = edits


# Kullanıcı beyanı alıntısı için asgari eşik. Tek kelime ("hava", "evet") neredeyse her oturumda
# geçer ve hiçbir iddiayı kanıtlamaz; iki içerik kelimesi ("hitap üstadım", "mavi severim") gerçek
# kısa tercih cümlelerini kapsar. İçerik kelimesi = textnorm.terms (bağlaç/edat ve tek harf düşer).
MIN_QUOTE_TERMS = 2
MIN_QUOTE_CHARS = 6  # boşluksuz; "ab cd" gibi anlamsız ikilileri eler
_HEX12 = re.compile(r"[0-9a-f]{12}")
_REF_SESSION_RE = re.compile(r"(?:^|[\s,;])(?:oturum|session):([A-Za-z0-9_.:-]+)")


def session_from_ref(ref: str | None) -> str | None:
    """`--ref session:<id>` (eski biçim `oturum:<id>`) içindeki oturum kimliği (yoksa None)."""
    m = _REF_SESSION_RE.search(ref or "")
    if not m:
        return None
    return m.group(1).rstrip(".:") or None


def resolve_session(root: Path, sid: str) -> Path | None:
    """Kimlik ya kancanın verdiği 12 haneli anahtardır ya da ham host oturum kimliği (anahtara çevrilir).
    Ham değer yola doğrudan girmez: yalnız 12 hex anahtar biçimi olduğu gibi kullanılır."""
    for key in ([sid] if _HEX12.fullmatch(sid) else []) + [session_key(sid)]:
        p = _path(root, key)
        if p.is_file():
            return p
    return None


def _latest_session(root: Path) -> Path | None:
    d = _dir(root)
    files = [p for p in d.glob("*.json") if p.is_file()] if d.is_dir() else []
    return max(files, key=lambda p: p.stat().st_mtime_ns) if files else None


# Host'un komut ortamına koyduğu oturum kimliği (ham değer; kanca aynı ham değerden anahtar türetir).
# OpenCode: OPENCODE_SESSION_ID (eklenti kancaya `sessionID`'yi verir). BELLEK_SESSION: elle/diğer hostlar.
SESSION_ENV_VARS = ("BELLEK_SESSION", "OPENCODE_SESSION_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDE_SESSION_ID")
# Bu pencerede güncellenmiş birden fazla oturum varsa "en son oturum" tahmini yapılmaz (eşzamanlı oturumlar).
CONCURRENT_WINDOW_S = 30 * 60


def env_session() -> str | None:
    """Host ortamından oturum kimliği (yoksa None)."""
    for k in SESSION_ENV_VARS:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    return None


def _recent_sessions(root: Path, now: float | None = None) -> list[Path]:
    import time
    d = _dir(root)
    cutoff = (time.time() if now is None else now) - CONCURRENT_WINDOW_S
    out = []
    for p in (d.glob("*.json") if d.is_dir() else []):
        try:
            if p.is_file() and p.stat().st_mtime >= cutoff:
                out.append(p)
        except OSError:
            continue
    return out


def pick_session(root: Path, session: str | None = None) -> tuple[Path | None, str]:
    """Alıntı doğrulamasının bakacağı oturum dosyası: (yol | None, hata).

    Sıra: açık `session` → host ortamındaki oturum kimliği (dosyası varsa) → en son güncellenen oturum. Son
    adım yalnız son `CONCURRENT_WINDOW_S` saniyede tek oturum güncellendiyse kullanılır: iki oturum eşzamanlı
    çalışırken "en son" başka oturumun mesajlarını kanıt sayabilirdi; o zaman açık `--session` istenir."""
    if session:
        p = resolve_session(root, session)
        return (p, "") if p else (None, f"oturum bulunamadı: {session} (kancanın verdiği oturum anahtarını --session ile ver)")
    env_sid = env_session()
    if env_sid:
        p = resolve_session(root, env_sid)
        if p:
            return p, ""
    recent = _recent_sessions(root)
    if len(recent) > 1:
        return None, (f"son {CONCURRENT_WINDOW_S // 60} dakikada {len(recent)} oturum etkin; hangi oturumun "
                      "kullanıcı mesajına bakılacağı belirsiz. Kartta yazan oturum kimliğini --session <id> "
                      "(ya da --ref session:<id>) ile ver")
    p = _latest_session(root)
    return (p, "") if p else (None, "yakalanmış kullanıcı mesajı yok (oturum kaydı bulunamadı)")


def _norm(text: str) -> str:
    # Türkçe i ailesi tek biçime iner: "İ".casefold() iki kod noktasıdır ("i̇"), "I"→"i" ama "ı"→"ı"; ajanın
    # küçük harfle alıntıladığı "İngilizce"/"Işık" sözü yoksa doğrulanamazdı.
    text = text.replace("İ", "i").replace("ı", "i")
    return " ".join(text.split()).casefold().replace("̇", "")


def _prompts(p: Path) -> list[str]:
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [pr for pr in (st.get("prompts") or []) if isinstance(pr, str)] if isinstance(st, dict) else []


def quote_in_prompts(root: Path, quote: str, session: str | None = None) -> bool:
    """Alıntı, kancanın yakaladığı bir kullanıcı mesajında birebir var mı?

    Kapsam dardır: `session` verilirse yalnız o oturum; verilmezse host ortamındaki oturum ya da (tek etkin
    oturum varsa) en son güncellenen oturum (`pick_session`). Eskiden BÜTÜN oturumlar taranıyordu: herhangi
    bir günün herhangi bir mesajındaki kelime, bugünkü uydurma iddiaya kanıt sayılıyordu."""
    q = _norm(quote)
    if len(q) < 3:
        return False
    p, _ = pick_session(root, session)
    return bool(p) and any(q in _norm(pr) for pr in _prompts(p))


def _term_match(a: str, b: str) -> bool:
    # Kökleyici hafiftir: "severim"/"sever", "üstadım"/"üstat" aynı köke inmez. Biri ötekinin
    # başıysa (en az 4 harf) aynı kelime sayılır; özet/yeniden ifade yanlış reddedilmesin.
    if a == b:
        return True
    s, l = sorted((a, b), key=len)
    return len(s) >= 4 and l.startswith(s)


# Kayıt metinlerinin çoğu "Kullanıcı ..." diye başlar: bu kelime örtüşmede kanıt sayılmaz,
# yoksa içinde "kullanıcı" geçen her alıntı her metinle örtüşürdü.
_GENERIC_TERMS = ("kullanic", "user")


def _generic(term: str) -> bool:
    return term.startswith(_GENERIC_TERMS)


def quote_overlap(quote: str, text: str) -> tuple[int, int]:
    """(alıntının metinde karşılığı olan içerik kelimesi sayısı, gereken asgari sayı)."""
    qt = {a for a in textnorm.content_terms(quote) if not _generic(a)}
    tt = textnorm.term_set(text)
    hit = sum(1 for a in qt if any(_term_match(a, b) for b in tt))
    # Uzun alıntının tek ortak kelimesi tesadüf olabilir: her 4 içerik kelimesine 1 eşleşme (en az 1).
    return hit, max(1, len(qt) // 4)


def verify_user_quote(root: Path, quote: str | None, text: str, session: str | None = None) -> tuple[bool, str]:
    """authored_by=user doğrulaması: (geçti mi, geçmediyse eksik olan). Sıra: eşik → oturum → örtüşme."""
    quote = quote or ""
    if not quote.strip():
        return False, "--quote yok"
    n_terms = len(textnorm.content_terms(quote))
    if n_terms < MIN_QUOTE_TERMS or len("".join(quote.split())) < MIN_QUOTE_CHARS:
        return False, (f"alıntı çok kısa: en az {MIN_QUOTE_TERMS} içerik kelimesi ve {MIN_QUOTE_CHARS} harf gerekli "
                       f"(bulunan {n_terms} kelime); kullanıcının sözünü daha uzun alıntıla")
    p, err = pick_session(root, session)
    if p is None:
        return False, err
    if session:
        where, hint = f"{session} oturumunun", ""
    else:
        where, hint = "etkin oturumun", "; alıntı başka oturumdaysa --session <anahtar> ver"
    if not quote_in_prompts(root, quote, session):
        return False, f"alıntı {where} kullanıcı mesajlarında birebir geçmiyor{hint}"
    hit, need = quote_overlap(quote, text)
    if hit < need:
        return False, f"alıntı ile kayıt metni örtüşmüyor: ortak içerik kelimesi {hit}, gereken {need}"
    return True, ""
