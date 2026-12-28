"""Kayıt şeması ve tek-dosya doğrulaması (ağaç yürümez).

Bu modül YAPMAZ: dosya okumaz/yazmaz, indekse bakmaz, saat okumaz.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date

from . import SCHEMA_VERSION
from . import constants as C

KINDS = ("fact", "preference", "procedure", "decision", "episode", "lesson", "task")
SOURCE_TYPES = ("user", "file", "tool", "url")
DECISION_ACTIONS = ("dispute", "archive", "restore", "approve", "reject", "forget")
TASK_STATES = ("open", "waiting", "blocked", "done", "cancelled")
TASK_CLOSED = ("done", "cancelled")
VISIBILITY = ("public", "internal", "private")
AUTHORED_BY = ("agent", "user", "hook", "night", "import")
# `\Z`: `$` sondaki "\n"yi de kabul ederdi (scope "proje\n" geçiyordu).
SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}\Z")
ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]+\Z")
ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")
GLOBAL_SCOPE = "global"

# D3: "kaynak var" deyip hiçbir şeye işaret etmeyen sabit literaller.
_LITERAL_REFS = frozenset({
    "", "-", "n/a", "na", "none", "null", "unknown", "bilinmiyor", "yok", "todo",
    "memory://agent/remember", "memory://", "agent", "self", "model", "llm", "conversation",
})

# Anlamsal alanlar: content_hash yalnız bunlardan hesaplanır (zaman/tur alanları hariç),
# böylece aynı içeriğin ikinci yazımı no-op olur (Ö1). `supersedes` bilinçli olarak
# dışarıda: otomatik süpersede aynı iddiayı farklı içerik saymamalı.
SEMANTIC_FIELDS = (
    "kind", "scope", "agent", "entity", "attribute", "text", "source",
    "state", "due", "pattern", "why_wrong", "applies_to", "action", "target", "reason_code",
    "skill", "attachments", "tags", "visibility", "owner", "evidence", "contract", "topic",
)
# S-98: konu katmanı yalnız kartta tam basılan türler içindir (tercih ve ders).
TOPIC_KINDS = ("preference", "lesson")


class ValidationError(ValueError):
    def __init__(self, code: str, msg: str):
        super().__init__(f"{code}: {msg}")
        self.code = code


def source_hash(src: dict) -> str:
    payload = (src.get("ref") or "") + "\n" + (src.get("quote") or "")
    return "sha256:" + hashlib.sha256(payload.encode("utf-8")).hexdigest()


def content_hash(meta: dict, body: str) -> str:
    sem = {k: meta.get(k) for k in SEMANTIC_FIELDS if meta.get(k) not in (None, [], "")}
    src = dict(sem.get("source") or {})
    src.pop("verified_at", None)
    if src:
        sem["source"] = src
    blob = json.dumps({"m": sem, "b": body.strip()}, ensure_ascii=False, sort_keys=True)
    return "sha256:" + hashlib.sha256(blob.encode("utf-8")).hexdigest()


def note_schema(meta: dict) -> int:
    """Notun şema sürümü (M22). Alan yoksa 1'dir: bu motor şema 1'i damgalamaz, şemayı yükselten
    motor yazdığı her nota `schema: N` koyar. Geçersiz damga ValidationError."""
    v = meta.get("schema", 1)
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValidationError("schema", f"geçersiz şema damgası: {v!r}")
    return v


def is_future(meta: dict) -> bool:
    """Not bu motorun bildiğinden yeni şemada mı? Okuyucu doğrulamadan ÖNCE sorar: yeni şemanın
    alanlarını bu motor yanlış okuyup "geçersiz" ya da "değiştirilmiş" saymamalı; not karantinaya
    alınır (indekslenmez, silinmez, doctor gösterir)."""
    try:
        return note_schema(meta) > SCHEMA_VERSION
    except ValidationError:
        return False


def _req(cond: bool, code: str, msg: str) -> None:
    if not cond:
        raise ValidationError(code, msg)


def validate(meta: dict, body: str) -> None:
    """Tek kaydı doğrular; ihlalde ValidationError (kod + mesaj). Dönüş değeri yok."""
    sv = note_schema(meta)
    _req(sv <= SCHEMA_VERSION, "schema_too_new", f"not şeması {sv} > motorun şeması {SCHEMA_VERSION}; motoru güncelle")
    kind = meta.get("kind")
    _req(kind in KINDS, "kind", f"geçersiz kind: {kind!r}")
    _req(isinstance(meta.get("id"), str) and ID_RE.match(meta["id"]) is not None, "id", f"geçersiz id: {meta.get('id')!r}")
    scope = meta.get("scope")
    _req(isinstance(scope, str) and SCOPE_RE.match(scope) is not None, "scope", f"geçersiz scope: {scope!r}")
    text = meta.get("text")
    _req(isinstance(text, str) and text.strip() != "", "text", "text boş")
    _req(len(text) <= C.get("text_max_chars"), "text_too_long",
         f"text {len(text)} > {C.get('text_max_chars')} karakter; ayrıntıyı gövdeye (--body) koy")
    _req(len(body) <= C.get("body_max_chars"), "body_too_long", "gövde çok uzun")
    _req(meta.get("status") == "active", "status", "status yalnız yaratılışta 'active' yazılır")
    _req(isinstance(meta.get("created"), str) and ISO_RE.match(meta["created"]) is not None, "created", "created ISO-8601 UTC olmalı")
    _req(isinstance(meta.get("valid_from"), str) and ISO_RE.match(meta["valid_from"]) is not None, "valid_from", "valid_from ISO-8601 UTC olmalı")
    _req(meta.get("authored_by") in AUTHORED_BY, "authored_by", f"geçersiz authored_by: {meta.get('authored_by')!r}")
    _req("confidence" not in meta, "confidence", "confidence türetilir; kayda yazılamaz (model sayı yazamaz)")
    _req("valid_to" not in meta and "superseded_by" not in meta, "derived_field",
         "valid_to/superseded_by türetilir; kayda yazılamaz (D13)")
    for key in ("agent", "entity", "attribute"):
        v = meta.get(key)
        _req(v is None or (isinstance(v, str) and 0 < len(v) <= 80), key, f"geçersiz {key}")
    sup = meta.get("supersedes", [])
    _req(isinstance(sup, list) and all(isinstance(s, str) and ID_RE.match(s) for s in sup), "supersedes", "supersedes id listesi olmalı")
    _req(meta["id"] not in sup, "supersedes", "kayıt kendini geçersiz kılamaz")
    tags = meta.get("tags", [])
    _req(isinstance(tags, list) and len(tags) <= 12 and all(isinstance(t, str) and 0 < len(t) <= 40 for t in tags),
         "tags", "tags ≤12 adet, her biri ≤40 karakter")
    _validate_source(meta.get("source"))
    _req(meta.get("visibility", "internal") in VISIBILITY, "visibility", "visibility: public|internal|private")
    ev = meta.get("evidence", [])
    _req(isinstance(ev, list) and all(isinstance(e, str) and e for e in ev), "evidence", "evidence kaynak listesi")
    if kind == "task":
        _req(meta.get("state") in TASK_STATES, "state", f"task için state: {'|'.join(TASK_STATES)}")
        _req(meta.get("contract") in (None, "strict"), "contract", "contract: strict ya da yok")
        if meta.get("contract") == "strict" and meta.get("state") == "done":
            _req(bool(meta.get("evidence")), "evidence", "strict sözleşmeli görev kanıtsız kapatılamaz (--evidence)")
        due = meta.get("due")
        due_ok = due is None
        if isinstance(due, str) and "\n" not in due:  # `$` gibi sondaki satır sonunu kabul etme
            try:
                date.fromisoformat(due[:10])  # gerçek tarih: 2026-13-45 geçmez
                due_ok = re.match(r"^\d{4}-\d{2}-\d{2}", due) is not None
            except ValueError:
                due_ok = False
        _req(due_ok, "due", "due YYYY-MM-DD")
    else:
        _req("state" not in meta and "owner" not in meta, "state", "state/owner yalnız task için")
    if kind == "lesson":
        _req(isinstance(meta.get("pattern"), str) and meta["pattern"].strip(), "pattern", "lesson için pattern zorunlu")
        _req(isinstance(meta.get("why_wrong"), str) and meta["why_wrong"].strip(), "why_wrong", "lesson için why_wrong zorunlu")
        at = meta.get("applies_to", [])
        _req(isinstance(at, list) and all(isinstance(s, str) and SCOPE_RE.match(s) for s in at), "applies_to", "applies_to scope listesi")
    if kind == "decision" and meta.get("action") is not None:
        _req(meta["action"] in DECISION_ACTIONS, "action", f"geçersiz action: {meta['action']!r}")
        _req(isinstance(meta.get("target"), str) and meta["target"].strip(), "target", "durum kararı hedef ister")
        _req(isinstance(meta.get("reason_code"), str) and meta["reason_code"].strip(), "reason_code",
             "durum kararı reason_code ister (A6: gerekçesiz yargı yok)")
    else:
        _req(meta.get("action") is None, "action", "action yalnız decision kaydında")
        _req("target" not in meta, "target", "target yalnız durum kararında")
    if meta.get("skill") is not None:
        _req(kind == "procedure", "skill", "skill yalnız procedure kaydında")
    if meta.get("topic") is not None:
        _req(kind in TOPIC_KINDS, "topic", "topic yalnız preference/lesson kaydında")
        _req(isinstance(meta["topic"], str) and SCOPE_RE.match(meta["topic"]) is not None, "topic",
             "topic küçük harf, rakam ve tire (ör. agy, webapp, proje-a)")


def _validate_source(src) -> None:
    _req(isinstance(src, dict), "source", "source zorunlu (D3)")
    st = src.get("type")
    _req(st in SOURCE_TYPES, "source.type", f"geçersiz source.type: {st!r}")
    ref = src.get("ref")
    _req(isinstance(ref, str) and ref.strip().lower() not in _LITERAL_REFS, "source.ref",
         f"kaynak boş ya da sabit literal: {ref!r} (D3)")
    quote = src.get("quote")
    _req(quote is None or isinstance(quote, str), "source.quote", "quote metin olmalı")
    _req(src.get("hash") is None or isinstance(src.get("hash"), str), "source.hash", "source.hash metin olmalı")
    _req(src.get("verified_at") is None or isinstance(src.get("verified_at"), str), "source.verified_at",
         "source.verified_at metin olmalı")
    if st in ("user", "file"):
        _req(isinstance(quote, str) and len(quote.strip()) >= 3, "source.quote",
             f"{st} kaynağı birebir alıntı ister (≥3 karakter)")
    _req(src.get("hash") == source_hash(src), "source.hash", "source.hash = sha256(ref + quote) değil")
    if st == "url":
        _req(ref.startswith(("http://", "https://")), "source.ref", "url kaynağı http(s) olmalı")
