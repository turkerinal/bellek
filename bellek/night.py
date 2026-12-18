"""Gece turu: deterministik öneri üretimi + kapılı uygulama (G1, 11 §14).

- Yalnız `proposals/` yazar; `notes/`'a öneri yazmaz. Kapıdan geçen öneri, yine
  `vault.write()` üzerinden bir `decision` kaydı olarak uygulanır (tek yazma yolu).
- Öneri ömrü 7 gün (`merge` 30); süresi dolan `.expired/`'a taşınır, silinmez.
- Daemon yok: SessionStart kancası `maybe_run` çağırır; aralık dolmadıysa no-op.

Bu modül YAPMAZ: model çağırmaz, eski kaydı düzenlemez, çelişkiyi sessizce çözmez.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit, frontmatter, gate, index, similar, vault
from . import constants as C

AUTO_ACTIONS = ("archive_duplicate",)   # geri alınabilir (restore), kapı otomatik uygular
HUMAN_ACTIONS = ("merge",)              # içerik birleşir; insan onayı ister
ACTIONS = AUTO_ACTIONS + HUMAN_ACTIONS
DIKKAT_REL = ".index/dikkat.json"       # S-106: oturum kartı için türetilmiş denetim sayımları (git dışı)


def _ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _fmt(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


def last_run(root: Path, since: str | None = None) -> str | None:
    """Son gece turunun zamanı; `since` verilirse yalnız o günden itibaren adlandırılmış günlükler okunur."""
    last = None
    for row in audit.iter_log(root, since=since):
        if row.get("op") == "night":
            last = row.get("ts")
    return last


def maybe_run(root: Path, now: str) -> dict | None:
    # Çok cihazlı kasa (P3): yinelenme taraması tekil iştir, uyduda oturum başında çalışmaz (doctor ve
    # `bellek night` nedenini söyler). Yönetici seçilmemişse bugünkü gibi.
    from . import tekil
    if not tekil.karar(root, "night", now)["izin"]:
        return None
    # Aralıktan eski bir tur kararı değiştirmez ("çalıştır"): yalnız pencereye düşen günlerin günlüğü okunur.
    # Önceden her SessionStart bütün günlüğü baştan okuyordu (20 MB'ta ~150 ms, büyüdükçe doğrusal).
    lr = last_run(root, since=_fmt(_ts(now) - timedelta(seconds=C.get("night_min_interval_seconds"))))
    if lr and (_ts(now) - _ts(lr)).total_seconds() < C.get("night_min_interval_seconds"):
        return None
    return run(root, now)


def list_proposals(root: Path, include_expired: bool = False) -> list[tuple[dict, Path]]:
    d = Path(root) / "proposals"
    out = []
    globs = [d.glob("*.md")] + ([(d / ".expired").glob("*.md")] if include_expired else [])
    for g in globs:
        for p in sorted(g):
            # Bozuk/yarım tek dosya bütün gece turunu düşürmesin: atlanır, stderr'e bildirilir (saat enjekte edildiği
            # için burada sayaç yazılmaz).
            try:
                meta, _ = frontmatter.parse(p.read_text(encoding="utf-8"))
            except (frontmatter.FrontmatterError, OSError, UnicodeDecodeError):
                print(f"bellek: öneri dosyası okunamadı, atlandı: {p.name}", file=sys.stderr)
                continue
            out.append((meta, p))
    return out


def _decided(root: Path) -> set[str]:
    conn = index.connect(root)
    try:
        return {r["target"] for r in conn.execute("SELECT target FROM notes_meta WHERE action IN ('approve','reject')")}
    finally:
        conn.close()


def _validity(root: Path) -> dict:
    conn = index.connect(root)
    try:
        return index.validity(conn)
    finally:
        conn.close()


def _moot(meta: dict, state: dict) -> bool:
    """Kayıt çifti önerisinde (merge / archive_duplicate) kanıt kayıtlarından biri artık aktif değilse (elle
    arşivlendi, düzeltildi, unutuldu) öneri anlamsızdır: hiçbir kaydı değiştirmeden `.expired/`'a taşınır."""
    if meta.get("action") not in ("merge", "archive_duplicate"):
        return False
    ids = [ev.get("id") for ev in meta.get("evidence") or [] if isinstance(ev, dict) and ev.get("id")]
    return any(i in state and state[i] != "active" for i in ids)


def sweep(root: Path, now: str) -> int:
    moved = 0
    exp_dir = Path(root) / "proposals" / ".expired"
    exp_dir.mkdir(parents=True, exist_ok=True)
    decided = _decided(root)
    props = list_proposals(root)
    state = _validity(root) if props else {}
    for meta, p in props:
        if str(meta.get("expires_at") or "") <= now or meta.get("id") in decided or _moot(meta, state):
            os.replace(p, exp_dir / p.name)
            moved += 1
    return moved


def find_duplicates(root: Path) -> list[dict]:
    """Aynı scope+kind+agent içinde terim kümesi Jaccard ≥ dup_jaccard olan aktif çiftler."""
    conn = index.connect(root)
    try:
        return similar.pairs(conn, C.get("dup_jaccard"))
    finally:
        conn.close()


def find_review(root: Path) -> list[dict]:
    """İkinci kademe (S-66): dup_review_jaccard ≤ Jaccard < dup_jaccard. Kendiliğinden uygulanmaz."""
    conn = index.connect(root)
    try:
        return similar.pairs(conn, C.get("dup_review_jaccard"), C.get("dup_jaccard"))
    finally:
        conn.close()


def _write_proposal(root: Path, meta: dict, body: str) -> bool:
    p = Path(root) / "proposals" / f"{meta['id']}.md"
    if p.exists() or (Path(root) / "proposals" / ".expired" / p.name).exists():
        return False
    vault._atomic_write_new(p, frontmatter.dump(meta, body))
    return True


def propose(root: Path, now: str) -> list[str]:
    made = []
    ttl = timedelta(days=C.get("proposal_ttl_days"))
    # Kimlikte tarih var: kapı çifti engelliyorsa öneri açık kalır ve her gece bir yenisi birikirdi. Aynı çift için
    # zaten AÇIK bir archive_duplicate varsa yenisi üretilmez.
    open_pairs = {(tuple(m.get("targets") or ()), m.get("keep")) for m, _ in list_proposals(root)
                  if m.get("action") == "archive_duplicate"}
    for pr in find_duplicates(root):
        o, n = pr["older"], pr["newer"]
        if ((o["id"],), n["id"]) in open_pairs:
            continue
        pid = f"{now[:10]}-dup-{o['content_hash'][7:15]}-{n['content_hash'][7:15]}"
        meta = {"id": pid, "action": "archive_duplicate", "targets": [o["id"]], "keep": n["id"],
                "created": now, "expires_at": _fmt(_ts(now) + ttl),
                "evidence": [{"id": o["id"], "content_hash": o["content_hash"]},
                             {"id": n["id"], "content_hash": n["content_hash"]}],
                "rationale": f"terim kümesi Jaccard {pr['jaccard']} ≥ {C.get('dup_jaccard')}; daha yeni kayıt kalır",
                "jaccard": pr["jaccard"]}
        body = f"# Yinelenen kayıt önerisi\n\n- eski: [{o['id']}] {o['text']}\n- yeni: [{n['id']}] {n['text']}\n"
        if _write_proposal(root, meta, body):
            made.append(pid)
    # İkinci kademe: insan onaylı `merge`. Kimlikte tarih yok: aynı çift her gece yeniden önerilmez; reddedilen
    # ya da süresi dolan çift `.expired/` içinde kaldığı sürece tekrar açılmaz (`proposals revive` ile açılır).
    mttl = timedelta(days=C.get("proposal_merge_ttl_days"))
    for pr in find_review(root):
        o, n = pr["older"], pr["newer"]
        pid = f"dup-review-{o['content_hash'][7:15]}-{n['content_hash'][7:15]}"
        meta = {"id": pid, "action": "merge", "targets": [o["id"]], "keep": n["id"],
                "created": now, "expires_at": _fmt(_ts(now) + mttl),
                "evidence": [{"id": o["id"], "content_hash": o["content_hash"]},
                             {"id": n["id"], "content_hash": n["content_hash"]}],
                "rationale": f"terim kümesi Jaccard {pr['jaccard']} ({C.get('dup_review_jaccard')}-{C.get('dup_jaccard')} arası); "
                             "aynı olgu mu, yalnız yakın konu mu? onaylanırsa eski kayıt arşivlenir, yeni kalır",
                "jaccard": pr["jaccard"]}
        body = (f"# Benzer kayıt incelemesi\n\nAynı olguysa eskisini arşivle (approve); yakın konu ama farklı olguysa reddet.\n\n"
                f"- eski: [{o['id']}] {o['text']}\n- yeni: [{n['id']}] {n['text']}\n")
        if _write_proposal(root, meta, body):
            made.append(pid)
    return made


def gate_check(root: Path, meta: dict, now: str) -> tuple[bool, str]:
    """Deterministik kapı (11 §14): süre, hedefler aktif, kanıt birebir, izinli eylem, kayıt yolu."""
    if meta.get("action") not in ACTIONS:
        return False, "action_not_allowed"
    if str(meta.get("expires_at") or "") <= now:
        return False, "expired"
    conn = index.connect(root)
    try:
        state = index.validity(conn)
        for ev in meta.get("evidence") or []:
            row = conn.execute("SELECT content_hash, source_status FROM notes_meta WHERE id=?", (ev.get("id"),)).fetchone()
            if row is None:
                return False, f"evidence_missing:{ev.get('id')}"
            if row["content_hash"] != ev.get("content_hash"):
                return False, f"evidence_mismatch:{ev.get('id')}"
            if state.get(ev["id"]) != "active":
                return False, f"target_inactive:{ev['id']}"
            if row["source_status"] == "missing":
                return False, f"source_missing:{ev['id']}"
        if not meta.get("targets"):
            return False, "no_targets"
    finally:
        conn.close()
    dec = gate.decide(root, "policy", {"target": str(Path(root) / "notes")})
    # notes/ korumalıdır; öneri yalnız write() ile uygulanır, dosya aracıyla değil. Kapı
    # bunu doğrular: korumalı olmayan bir politika (yanlış yapılandırma) uygulamayı durdurur.
    if dec.permit:
        return False, "policy_unprotected_notes"
    return True, "ok"


def apply(root: Path, meta: dict, now: str, authored_by: str = "night") -> list[vault.WriteResult]:
    drafts = []
    merged = meta.get("action") == "merge"  # insan onaylı ikinci kademe: kayıt yinelenen değil, birleştirilmiş sayılır
    for tgt in meta["targets"]:
        drafts.append(vault.Draft(
            kind="decision",
            text=f"{tgt} arşivlendi: {meta.get('keep')} ile " + ("birleştirildi" if merged else "yinelenen") + f" (öneri {meta['id']})",
            source={"type": "tool", "ref": f"bellek-night:proposal:{meta['id']}"}, scope=_scope_of(root, tgt),
            authored_by=authored_by,
            # authored_by=user yalnız etkileşimli terminaldeki insan onayından gelir (cmd_proposals); kaynak orada
            # doğrulanmıştır. İşaret yoksa vault.write kaydı user_unverified diye reddeder (önceden onay sessizce boşa gidiyordu).
            extra={"action": "archive", "target": tgt,
                   "reason_code": f"{'merged_into' if merged else 'duplicate_of'}:{meta.get('keep')}",
                   **({"_user_verified": True} if authored_by == "user" else {})}))
    return vault.write_retry(root, drafts, now=now, turn_id=f"night-{now}")


def _scope_of(root: Path, nid: str) -> str:
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope FROM notes_meta WHERE id=?", (nid,)).fetchone()
        return row["scope"] if row else "global"
    finally:
        conn.close()


def run(root: Path, now: str, dry_run: bool = False) -> dict:
    index.catch_up(root, now)
    if dry_run:
        return {"dry_run": True, "duplicates": [{"older": p["older"]["id"], "newer": p["newer"]["id"],
                                                 "jaccard": p["jaccard"]} for p in find_duplicates(root)],
                "review": [{"older": p["older"]["id"], "newer": p["newer"]["id"],
                            "jaccard": p["jaccard"]} for p in find_review(root)]}
    expired = sweep(root, now)
    made = propose(root, now)
    applied, blocked = [], []
    for meta, p in list_proposals(root):
        if meta.get("action") not in AUTO_ACTIONS:
            continue
        ok, why = gate_check(root, meta, now)
        if not ok:
            blocked.append({"id": meta["id"], "reason": why})
            continue
        res = apply(root, meta, now)
        if all(r.status in ("written", "noop") for r in res):
            applied.append(meta["id"])
            os.replace(p, Path(root) / "proposals" / ".expired" / p.name)
    from . import skill, zincir
    try:
        zincirler = zincir.birlestir_otomatik(root, now)  # S-165: doctor uyarısı yerine kendiliğinden
    except Exception as e:  # noqa: BLE001 — fail-open: zincir birleştirme arızası gece turunu düşürmez, sayılır
        print(f"bellek: gece zincir birleştirmesi atlandı: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="night:zincir", error=type(e).__name__)
        zincirler = []
    skills = skill.sync(root, now)
    sessions = prune_sessions(root, now)
    open_n = len(list_proposals(root))
    audit.count(root, now, "proposals_open", value=open_n)
    dikkat = _update_dikkat(root, now)
    summary = {"expired": expired, "proposed": made, "applied": applied, "blocked": blocked,
               "skills": skills, "zincir": zincirler, "open": open_n, "sessions_pruned": len(sessions), "dikkat": dikkat}
    audit.log_event(root, now, {"turn_id": f"night-{now}", "op": "night", "id": f"night-{now[:10]}",
                                "path": "proposals/", "content_hash": "-", "policy_sha256": gate.policy_sha256(root),
                                "summary": json.dumps(summary, ensure_ascii=False, sort_keys=True)})
    return summary


def write_dikkat(root: Path, data: dict) -> Path:
    """S-106: ders/karar denetim sayılarını türetilmiş `.index/dikkat.json` dosyasına 0600 ve atomik yazar."""
    from . import bakim
    p = Path(root) / DIKKAT_REL
    bakim.mkdir_private(p.parent)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        tmp.replace(p)
    finally:
        tmp.unlink(missing_ok=True)
    return p


def _update_dikkat(root: Path, now: str) -> dict | None:
    """S-106: gece turunda ders/karar denetim sayılarını hesaplayıp `.index/dikkat.json`a yazar (fail-open)."""
    from . import denetle
    conn = index.connect(root)
    try:
        state = index.validity(conn)
        ders_rep = denetle.ders_denetle(root, conn=conn, state=state)
        karar_rep = denetle.karar_denetle(root, conn=conn, state=state)
    except Exception as e:  # noqa: BLE001 — fail-open: denetim arızası gece turunu düşürmez, sayılır
        print(f"bellek: gece dikkat sayımı atlandı: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="night:dikkat", error=type(e).__name__)
        return None
    finally:
        conn.close()
    data = {
        "ts": now,
        "ders_sorun": int(ders_rep["sorun_sayisi"]),
        "ders_baseline": ders_rep["baseline"],
        "karar_suphe": int(karar_rep["sayim"]["suphe"]),
    }
    try:
        prev = json.loads((Path(root) / DIKKAT_REL).read_text(encoding="utf-8"))
        if isinstance(prev, dict) and prev.get("gece_hata") is True:
            data["gece_hata"] = True
    except (OSError, ValueError):
        pass
    try:
        write_dikkat(root, data)
    except OSError as e:
        print(f"bellek: dikkat durumu yazılamadı: {type(e).__name__}: {e}", file=sys.stderr)
        audit.count(root, now, "failopen_total", where="night:dikkat", error=type(e).__name__)
        return None
    return data


def _verdict_cache(root: Path) -> tuple[Path, dict]:
    p = Path(root) / ".index" / "llm_verdicts.json"  # türev durum: .index/ git dışı, silinirse yeniden değerlendirilir
    try:
        return p, json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return p, {}


def _close_merge_proposals(root: Path, ids: set[str]) -> list[str]:
    """Çifti ilgilendiren açık Jaccard-kademesi `merge` önerileri, LLM kararıyla çözüldüğünde `.expired/`'a taşınır."""
    moved = []
    exp = Path(root) / "proposals" / ".expired"
    exp.mkdir(parents=True, exist_ok=True)
    for meta, p in list_proposals(root):
        if meta.get("action") == "merge" and {e.get("id") for e in meta.get("evidence") or []} <= ids:
            os.replace(p, exp / p.name)
            moved.append(meta["id"])
    return moved


def run_llm(root: Path, now: str, *, cfg=None, dry_run: bool = False, max_pairs: int | None = None) -> dict:
    """LLM gece denetimi (S-67). Aday çiftleri deterministik bulur (Jaccard ≥ llm_candidate_jaccard), her birini
    iki aşamalı karara verir (`llm.judge`); yalnız iki model de 'aynı olgu' derse eski kayıt arşivlenir
    (`authored_by=night`, geri alınabilir, kapı `gate_check` aynen geçerli). Her öteki sonuç (anlaşmazlık, çelişki,
    düşük olasılık, hata) arşivlemez. Karar önbelleğe yazılır: içerik özeti değişmedikçe çift yeniden sorulmaz."""
    from . import llm
    index.catch_up(root, now)
    conn = index.connect(root)
    try:
        # `private` kayıtların metni sağlayıcıya gitmez.
        cands = similar.pairs(conn, C.get("llm_candidate_jaccard"), gece_disi=True)
    finally:
        conn.close()
    cands.sort(key=lambda p: (-p["jaccard"], p["older"]["id"]))
    cpath, cache = _verdict_cache(root)

    def key(p):
        return f"{p['older']['content_hash']}|{p['newer']['content_hash']}"

    todo = [p for p in cands if key(p) not in cache]
    cap = C.get("llm_max_pairs") if max_pairs is None else max_pairs
    summary = {"candidates": len(cands), "cached": len(cands) - len(todo), "asked": 0, "archived": [], "kept": [],
               "held": [], "errors": [], "skipped": ""}
    if dry_run:
        summary["would_ask"] = [{"older": p["older"]["id"], "newer": p["newer"]["id"], "jaccard": p["jaccard"]}
                                for p in todo[:cap]]
        return summary
    if not todo:
        return summary
    try:
        cfg = cfg or llm.load_config()
    except llm.LLMUnavailable as e:
        summary["skipped"] = str(e)
        return summary
    ttl = timedelta(days=C.get("proposal_ttl_days"))
    try:
        for pr in todo[:cap]:
            if cfg.budget_exhausted():
                summary["capped"] = True
                break
            o, n = pr["older"], pr["newer"]
            v = llm.judge(cfg, o["text"], n["text"])
            if v.outcome == "capped":
                summary["capped"] = True
                break
            summary["asked"] += 1
            audit.count(root, now, "llm_judged", outcome=v.outcome, older=o["id"], newer=n["id"],
                        jaccard=pr["jaccard"], **v.detail)
            pair = f"{o['id']} | {n['id']}"
            if v.outcome == "error":
                summary["errors"].append({"pair": pair, "reason": v.reason})  # önbelleğe yazılmaz: sonraki gece yeniden denenir
                continue
            if v.outcome == "keep":
                cache[key(pr)] = {"outcome": "keep", "ts": now, "detail": v.detail}
                summary["kept"].append(pair)
                _close_merge_proposals(root, {o["id"], n["id"]})
                continue
            if v.outcome == "hold":
                cache[key(pr)] = {"outcome": "hold", "ts": now, "detail": v.detail}
                summary["held"].append({"pair": pair, "reason": v.reason})
                continue
            pid = f"{now[:10]}-llm-{o['content_hash'][7:15]}-{n['content_hash'][7:15]}"
            meta = {"id": pid, "action": "archive_duplicate", "targets": [o["id"]], "keep": n["id"],
                    "created": now, "expires_at": _fmt(_ts(now) + ttl),
                    "evidence": [{"id": o["id"], "content_hash": o["content_hash"]},
                                 {"id": n["id"], "content_hash": n["content_hash"]}],
                    "rationale": f"LLM denetimi ({cfg.label()}): {v.reason}; "
                                 f"p(ayni)={v.detail.get('p_ayni')}, Jaccard {pr['jaccard']}; daha yeni kayıt kalır",
                    "jaccard": pr["jaccard"], "llm": v.detail}
            # Kapı/uygulama engeli de önbelleğe yazılır (içerik özeti değişmedikçe her gece iki model çağrısı boşa gitmesin).
            ok, why = gate_check(root, meta, now)
            if not ok:
                cache[key(pr)] = {"outcome": "hold", "ts": now, "detail": v.detail}
                summary["held"].append({"pair": pair, "reason": f"kapı: {why}"})
                continue
            body = f"# LLM yinelenen kayıt kararı\n\n- eski: [{o['id']}] {o['text']}\n- yeni: [{n['id']}] {n['text']}\n"
            if not _write_proposal(root, meta, body):
                cache[key(pr)] = {"outcome": "hold", "ts": now, "detail": v.detail}
                summary["held"].append({"pair": pair, "reason": "öneri kimliği zaten var"})
                continue
            res = apply(root, meta, now)
            p = Path(root) / "proposals" / f"{pid}.md"
            if all(r.status in ("written", "noop") for r in res):
                cache[key(pr)] = {"outcome": "archive", "ts": now, "detail": v.detail}
                summary["archived"].append(pair)
                if p.exists():
                    os.replace(p, Path(root) / "proposals" / ".expired" / p.name)
                _close_merge_proposals(root, {o["id"], n["id"]})
            else:
                cache[key(pr)] = {"outcome": "hold", "ts": now, "detail": v.detail}
                summary["held"].append({"pair": pair, "reason": "uygulama reddedildi: " + "; ".join(r.reason for r in res)})
    finally:
        if cfg.cli:
            summary["llm"] = cfg.chain_report()
        cpath.parent.mkdir(parents=True, exist_ok=True)
        tmp = cpath.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, ensure_ascii=False, sort_keys=True), encoding="utf-8", newline="")
        os.replace(tmp, cpath)
    audit.log_event(root, now, {"turn_id": f"night-llm-{now}", "op": "night_llm", "id": f"night-llm-{now[:10]}",
                                "path": "proposals/", "content_hash": "-", "policy_sha256": gate.policy_sha256(root),
                                "summary": json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in summary.items()},
                                                      ensure_ascii=False, sort_keys=True)})
    return summary


def prune_sessions(root: Path, now: str) -> list[str]:
    """Saklama süresi dolan oturum durumları (session.prune). Gece turunda: en çok ~günde bir, kanca başına
    dizin taraması yok. Saat sınırdan enjekte edilir (`now`); dosya yaşı mtime'dandır."""
    from . import session
    cutoff = (_ts(now) - timedelta(days=C.get("session_retention_days"))).timestamp()
    return session.prune(root, cutoff)
