"""Kullanım raporu (S-87): hangi kayıt bağlama kaç kez girdi, hangi etkin kural hiç girmedi.

Kaynak yalnız indeksin telemetri tablolarıdır: `injections` (kanca kartı ve istem bağlamı) ve `recall_log.hit_ids`
(kanca geri çağırması `strict`, elle `recall` ve uç sunucu `explicit`). Rapor SALT OKUMADIR: indeks `mode=ro`
ile açılır; şema kurulmaz, sürüm yükseltilmez, yeniden kurulmaz, `notes/` ve `log/` okunmaz. Tek ek okuma
`.index/sessions/<anahtar>.json` dosyalarının yalnız `host` alanıdır (oturumun istem metinleri okunmaz/basılmaz).

Sayım birimi "görünme"dir: bir kaydın bir turda bağlama girmesi. `record_injection` kesilmiş satırın görünen
biçimleri için aynı (oturum, tur, kayıt) üçlüsüne ek satır yazar (S-65, yankı reddi); bu satırlar ayrı görünme
sayılmaz, karakter payı üçlünün en uzun satırıdır (= modelin gördüğü kart satırı). Sıkıştırmada oturum adına
`:compacted` eklenir (`inject.forget_session`); kök oturum anahtarı aynı oturum sayılır.

Kart / istem ayrımı türetilir: istem bağlamı (`prompt_context`) aynı `ts` ve oturumla bir `strict` recall_log
satırı yazar ve hit_ids enjekte edilen kimlikleri taşır. Bu satırla eşleşen görünme "istem", gerisi "kart"tır.

Bu modül YAPMAZ: yazmaz, kayıt metni basmaz (yalnız kimlik; `private` kayıtta hiçbir zaman), skor hesaplamaz.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import index

RULE_KINDS = ("preference", "lesson", "decision", "procedure")
DEFAULT_DAYS = 14
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"


def _since(now: str, days: int) -> str:
    t = datetime.strptime(now, TS_FMT).replace(tzinfo=timezone.utc)
    return (t - timedelta(days=days)).strftime(TS_FMT)


def _open_ro(p: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{Path(p).resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _cols(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def _base(session: str) -> str:
    return (session or "").split(":", 1)[0]


def _hosts(vault: Path, keys: set[str]) -> dict[str, str]:
    """Oturum anahtarı → host. Yalnız `host` alanı alınır; dosya yoksa/bozuksa bilinmiyor."""
    out = {}
    d = Path(vault) / ".index" / "sessions"
    for k in sorted(keys):
        if not k or "/" in k or k.startswith("."):
            continue
        try:
            h = json.loads((d / f"{k}.json").read_text(encoding="utf-8")).get("host")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(h, str) and h:
            out[k] = h
    return out


def report(vault: Path, now: str, days: int = DEFAULT_DAYS) -> dict:
    vault = Path(vault)
    if days < 1:
        raise ValueError("--days en az 1 olmalı")
    since = _since(now, days)
    d: dict = {"now": now, "days": days, "since": since, "index": "ok", "notes": [],
               "telemetri": {"kaynak": ".index/index.db: injections + recall_log",
                             "yeniden_kurma": "taşınır (index._rebuild: _read_injections/_read_recall_log)",
                             "silinirse": ".index silinirse telemetri kaybolur (hafıza kaybı değildir)",
                             "recall_log_tavan": None}}
    try:
        from . import constants as C
        d["telemetri"]["recall_log_tavan"] = C.get("recall_log_max_rows")
    except Exception:  # noqa: BLE001 — rapor için yan bilgi
        pass
    p = index.db_path(vault)
    if not p.exists():
        d["index"] = "missing"
        d["notes"].append("indeks yok (.index/index.db); telemetri yok — kanca ilk oturumda indeksi kurar")
        return _empty(d)
    try:
        conn = _open_ro(p)
    except sqlite3.DatabaseError as e:
        d["index"] = "unreadable"
        d["notes"].append(f"indeks açılamadı: {e}")
        return _empty(d)
    try:
        return _report(conn, vault, now, since, d)
    except sqlite3.DatabaseError as e:
        d["index"] = "unreadable"
        d["notes"].append(f"indeks okunamadı: {e}")
        return _empty(d)
    finally:
        conn.close()


def _empty(d: dict) -> dict:
    d.setdefault("totals", {"injection_rows": 0, "gorunme": 0, "kart": 0, "istem": 0, "chars": 0,
                            "recall_rows": 0, "recall_hits": 0, "records_seen": 0, "unknown_ids": 0})
    d.setdefault("data_start", {"injections": None, "recall_log": None})
    d.setdefault("by_kind", [])
    d.setdefault("records", [])
    d.setdefault("never_seen", [])
    d.setdefault("never_seen_total", None)
    d.setdefault("hosts", {})
    d.setdefault("index_version", None)
    return d


def _report(conn: sqlite3.Connection, vault: Path, now: str, since: str, d: dict) -> dict:
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    ver = conn.execute("SELECT value FROM meta WHERE key='version'").fetchone() if "meta" in tables else None
    d["index_version"] = ver[0] if ver else None
    if d["index_version"] != index.INDEX_VERSION:
        d["notes"].append(f"indeks sürümü {d['index_version'] or '?'} (motor {index.INDEX_VERSION}); rapor "
                          "yalnız mevcut sütunlarla çalıştı, indeks yükseltilmedi")

    # ------------------------------------------------ kayıt bilgisi
    meta: dict[str, dict] = {}
    state: dict[str, str] = {}
    rules_ok = False  # geçerlilik hesaplandı mı (boş indekste de True: liste boştur, bilinmez değil)
    mcols = _cols(conn, "notes_meta") if "notes_meta" in tables else set()
    if {"id", "kind"} <= mcols:
        want = [c for c in ("id", "kind", "scope", "visibility", "created", "action") if c in mcols]
        for r in conn.execute(f"SELECT {','.join(want)} FROM notes_meta"):
            meta[r["id"]] = dict(r)
        try:
            state = index.validity(conn)
            rules_ok = True
        except sqlite3.DatabaseError as e:
            d["notes"].append(f"geçerlilik hesaplanamadı ({e}); 'hiç görünmeyen' listesi üretilmedi")
            state = {}
    else:
        d["notes"].append("notes_meta yok ya da eski: tür ve geçerlilik bilinmiyor")

    # ------------------------------------------------ recall_log
    strict_hits: set[tuple[str, str, str]] = set()  # (ts, kök oturum, id): istem bağlamı eşleşmesi
    recall_by: dict[str, dict[str, int]] = {}
    rl_rows = 0
    rl_start = None
    rcols = _cols(conn, "recall_log") if "recall_log" in tables else set()
    if not rcols:
        d["notes"].append("recall_log tablosu yok (eski şema): geri çağırma sayıları 0")
    elif "hit_ids" not in rcols or "ts" not in rcols:
        d["notes"].append("recall_log.hit_ids yok (eski şema): geri çağırma sayıları 0")
    else:
        mode_sel = "mode" if "mode" in rcols else "'' AS mode"
        sess_sel = "session" if "session" in rcols else "'' AS session"
        rl_start = conn.execute("SELECT MIN(ts) FROM recall_log").fetchone()[0]
        for r in conn.execute(f"SELECT ts, {sess_sel}, {mode_sel}, hit_ids FROM recall_log WHERE ts >= ? AND ts <= ? "
                              "ORDER BY rowid", (since, now)):
            rl_rows += 1
            mode = r["mode"] or "?"
            for nid in dict.fromkeys(x for x in (r["hit_ids"] or "").split(",") if x):
                recall_by.setdefault(nid, {})
                recall_by[nid][mode] = recall_by[nid].get(mode, 0) + 1
                if mode == "strict":
                    strict_hits.add((r["ts"], _base(r["session"]), nid))

    # ------------------------------------------------ injections
    groups: dict[tuple[str, str, str], dict] = {}
    inj_rows = 0
    inj_start = None
    icols = _cols(conn, "injections") if "injections" in tables else set()
    if not {"ts", "session", "turn_id", "note_id", "chars"} <= icols:
        d["notes"].append("injections tablosu yok (eski şema): kart/istem görünmeleri 0")
    else:
        inj_start = conn.execute("SELECT MIN(ts) FROM injections").fetchone()[0]
        for r in conn.execute("SELECT ts, session, turn_id, note_id, chars FROM injections WHERE ts >= ? AND ts <= ? "
                              "ORDER BY rowid", (since, now)):
            inj_rows += 1
            k = (_base(r["session"]), r["turn_id"], r["note_id"])
            g = groups.get(k)
            if g is None:
                groups[k] = {"ts": r["ts"], "chars": int(r["chars"] or 0)}
            else:
                g["chars"] = max(g["chars"], int(r["chars"] or 0))
                g["ts"] = min(g["ts"], r["ts"])

    # ------------------------------------------------ kayıt başına
    per: dict[str, dict] = {}

    def rec(nid: str) -> dict:
        if nid not in per:
            per[nid] = {"id": nid, "kart": 0, "istem": 0, "chars": 0, "recall": {}, "last": None}
        return per[nid]

    host_of = _hosts(vault, {k[0] for k in groups})
    hosts: dict[str, int] = {}
    for (sess, _turn, nid), g in sorted(groups.items()):
        x = rec(nid)
        x["istem" if (g["ts"], sess, nid) in strict_hits else "kart"] += 1
        x["chars"] += g["chars"]
        x["last"] = max(x["last"] or "", g["ts"])
        h = host_of.get(sess, "bilinmiyor")
        hosts[h] = hosts.get(h, 0) + 1
    for nid, by in recall_by.items():
        rec(nid)["recall"] = dict(sorted(by.items()))

    records = []
    unknown = 0
    for nid in sorted(per):
        x = per[nid]
        m = meta.get(nid)
        x["kind"] = (m or {}).get("kind") or "bilinmeyen"
        x["scope"] = (m or {}).get("scope")
        x["status"] = state.get(nid, "bilinmeyen" if m is None else "?")
        if m is None:
            unknown += 1
        x["gorunme"] = x["kart"] + x["istem"]
        x["recall_hits"] = sum(x["recall"].values())
        x["toplam"] = x["gorunme"] + x["recall_hits"]
        records.append(x)
    records.sort(key=lambda x: (-x["toplam"], -x["gorunme"], x["id"]))

    # ------------------------------------------------ tür başına karakter payı
    kinds: dict[str, dict] = {}
    for x in records:
        k = kinds.setdefault(x["kind"], {"kind": x["kind"], "gorunme": 0, "kart": 0, "istem": 0, "chars": 0, "records": 0})
        k["gorunme"] += x["gorunme"]
        k["kart"] += x["kart"]
        k["istem"] += x["istem"]
        k["chars"] += x["chars"]
        k["records"] += 1 if x["gorunme"] else 0
    total_chars = sum(k["chars"] for k in kinds.values())
    by_kind = sorted((k for k in kinds.values() if k["gorunme"]), key=lambda k: (-k["chars"], k["kind"]))
    for k in by_kind:
        k["pay_yuzde"] = round(100.0 * k["chars"] / total_chars, 1) if total_chars else 0.0

    # ------------------------------------------------ hiç görünmeyen etkin kayıtlar
    never = []
    if rules_ok:
        seen = {x["id"] for x in records if x["toplam"]}
        all_seen_last = _all_time_last(conn, icols, rcols)
        for nid in sorted(meta):
            m = meta[nid]
            if m.get("kind") not in RULE_KINDS or m.get("action") or state.get(nid) != "active":
                continue
            if (m.get("created") or "") > now:  # pencere sonrasında yaratılmış (saat farkı/senkron): kapsam dışı
                continue
            if nid in seen:
                continue
            never.append({"id": nid, "kind": m["kind"], "scope": m.get("scope"), "created": m.get("created"),
                          "visibility": m.get("visibility") or "internal",
                          "pencerede_yeni": (m.get("created") or "") >= since,
                          "son_gorulme": all_seen_last.get(nid)})
        never.sort(key=lambda x: (RULE_KINDS.index(x["kind"]), x["created"] or "", x["id"]))
    d["never_seen"] = never
    d["never_seen_total"] = len(never) if rules_ok else None
    d["never_seen_by_kind"] = {k: sum(1 for x in never if x["kind"] == k) for k in RULE_KINDS} if rules_ok else {}
    d["active_rule_records"] = {k: sum(1 for nid, m in meta.items() if m.get("kind") == k and not m.get("action")
                                       and state.get(nid) == "active" and (m.get("created") or "") <= now)
                                for k in RULE_KINDS} if rules_ok else {}

    for x in records:
        x.pop("last", None)
    d["records"] = records
    d["by_kind"] = by_kind
    d["hosts"] = dict(sorted(hosts.items(), key=lambda kv: (-kv[1], kv[0])))
    d["data_start"] = {"injections": inj_start, "recall_log": rl_start}
    if inj_start and inj_start > since:
        d["notes"].append(f"injections verisi {inj_start} tarihinde başlıyor: pencerenin başı eksik")
    if rl_start and rl_start > since:
        d["notes"].append(f"recall_log verisi {rl_start} tarihinde başlıyor: pencerenin başı eksik")
    d["totals"] = {"injection_rows": inj_rows, "gorunme": sum(x["gorunme"] for x in records),
                   "kart": sum(x["kart"] for x in records), "istem": sum(x["istem"] for x in records),
                   "chars": total_chars, "recall_rows": rl_rows,
                   "recall_hits": sum(x["recall_hits"] for x in records),
                   "records_seen": sum(1 for x in records if x["toplam"]), "unknown_ids": unknown}
    return _empty(d)


def _all_time_last(conn, icols: set, rcols: set) -> dict[str, str]:
    """Pencere dışı dahil son görülme (hiç görünmeyenler için "eskiden görülmüş mü" ayrımı)."""
    last: dict[str, str] = {}
    if {"ts", "note_id"} <= icols:
        for nid, ts in conn.execute("SELECT note_id, MAX(ts) FROM injections GROUP BY note_id"):
            last[nid] = ts
    if {"ts", "hit_ids"} <= rcols:
        for ts, hits in conn.execute("SELECT ts, hit_ids FROM recall_log WHERE hit_ids IS NOT NULL AND hit_ids != ''"):
            for nid in (hits or "").split(","):
                if nid and (nid not in last or ts > last[nid]):
                    last[nid] = ts
    return last


def render(d: dict, limit: int = 20) -> str:
    t = d["totals"]
    out = [f"kullanım raporu · son {d['days']} gün ({d['since']} → {d['now']}) · indeks {d['index']}"]
    for n in d["notes"]:
        out.append(f"  not: {n}")
    if d["index"] != "ok":
        return "\n".join(out)
    out.append(f"  bağlama giriş: {t['gorunme']} görünme (kart {t['kart']}, istem {t['istem']}), {t['chars']} karakter, "
               f"{t['injection_rows']} injections satırı")
    out.append(f"  geri çağırma: {t['recall_rows']} sorgu, {t['recall_hits']} isabet")
    out.append(f"  görülen kayıt: {t['records_seen']}" + (f" (indekste olmayan kimlik: {t['unknown_ids']})" if t["unknown_ids"] else ""))
    if d["hosts"]:
        out.append("  host (görünme): " + ", ".join(f"{h} {n}" for h, n in d["hosts"].items()))
    if d["by_kind"]:
        out.append("tür başına karakter payı:")
        for k in d["by_kind"]:
            out.append(f"  {k['kind']:<11} {k['chars']:>8} kr  %{k['pay_yuzde']:>5}  · {k['gorunme']} görünme, {k['records']} kayıt")
    if d["records"]:
        out.append(f"en çok görünen {min(limit, len(d['records']))}/{len(d['records'])} kayıt (kart/istem/recall):")
        for x in d["records"][:limit]:
            rc = x["recall_hits"]
            out.append(f"  {x['kart']:>4} {x['istem']:>4} {rc:>4}  {x['kind']:<10} {x['id']}"
                       + ("" if x["status"] == "active" else f"  [{x['status']}]"))
    if d["never_seen_total"] is None:
        out.append("hiç görünmeyen etkin kayıt: hesaplanamadı")
    else:
        act = d.get("active_rule_records") or {}
        by = d.get("never_seen_by_kind") or {}
        out.append(f"hiç görünmeyen etkin kayıt: {d['never_seen_total']} ("
                   + ", ".join(f"{k} {by.get(k, 0)}/{act.get(k, 0)}" for k in RULE_KINDS) + ")")
        for x in d["never_seen"][:limit]:
            flag = "yeni" if x["pencerede_yeni"] else ("son " + x["son_gorulme"][:10] if x["son_gorulme"] else "hiç")
            out.append(f"  {x['kind']:<10} {flag:<15} {x['id']}")
        if len(d["never_seen"]) > limit:
            out.append(f"  (+{len(d['never_seen']) - limit} daha; tamamı: --json ya da --limit)")
    out.append("  telemetri yeniden kurmada taşınır; .index silinirse kaybolur. Salt okuma: indeks değiştirilmedi.")
    return "\n".join(out)
