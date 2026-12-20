"""Öneri üretimi, geçerlilik denetimi ve temizlik."""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .. import frontmatter, gate, index, similar, vault
from .. import constants as C


AUTO_ACTIONS = ("archive_duplicate", "archive_conflict")  # geri alınabilir (restore), kapı otomatik uygular
# Eski sürümlerin insan onaylı kademesi. Artık üretilmez (S-177: orta bant LLM denetimine devredildi); eski açık
# öneriler `sweep` ile kendiliğinden kapanır, elle yazılmış bir `merge` önerisi `proposals approve` ile uygulanabilir.
HUMAN_ACTIONS = ("merge",)
LLM_KURAL = 2  # S-177: çelişki artık uygulanır; daha eski kuralla 'hold' önbelleğe alınmış çiftler bir kez yeniden sorulur
ACTIONS = AUTO_ACTIONS + HUMAN_ACTIONS
DIKKAT_REL = ".index/dikkat.json"       # S-106: oturum kartı için türetilmiş denetim sayımları (git dışı)


def _ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _fmt(d: datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:%SZ")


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
    if meta.get("action") not in ("merge", "archive_duplicate", "archive_conflict"):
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
        # S-177: Jaccard-kademesi `merge` önerileri insan onayı bekliyordu; bu çiftleri artık LLM denetimi
        # kendiliğinden çözer, eski açık öneri kayıtlara dokunmadan kapanır.
        legacy_merge = meta.get("action") == "merge" and str(meta.get("id") or "").startswith("dup-review-")
        if (str(meta.get("expires_at") or "") <= now or meta.get("id") in decided or _moot(meta, state)
                or legacy_merge):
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
    """İkinci kademe (S-66): dup_review_jaccard ≤ Jaccard < dup_jaccard. Yalnız `--dry-run` raporu için; bu çiftler
    öneri olarak kullanıcıya gitmez, LLM denetimi (Jaccard ≥ llm_candidate_jaccard) kendiliğinden karar verir (S-177)."""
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
    # S-177: orta bant (dup_review_jaccard ≤ Jaccard < dup_jaccard) artık insan onaylı `merge` önerisi üretmez.
    # Bu çiftler LLM denetiminin aday kümesindedir (llm_candidate_jaccard daha düşük); iki model aynı olgu ya da
    # çelişki derse eski kayıt kendiliğinden, geri alınabilir biçimde arşivlenir; LLM yoksa iki kayıt da kalır.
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


def _scope_of(root: Path, nid: str) -> str:
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope FROM notes_meta WHERE id=?", (nid,)).fetchone()
        return row["scope"] if row else "global"
    finally:
        conn.close()
