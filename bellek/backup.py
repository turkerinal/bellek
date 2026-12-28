"""Yedek ve kanarya restore (11 §19): "yedek var" ≠ "yedek çalışıyor".

`create()` vault'un authored içeriğini (indeks ve kilit HARİÇ) bir tar.gz'ye koyar ve
her dosyanın SHA-256'sını içeren `MANIFEST.json` ekler. `canary()` arşivi BOŞ bir
dizine açar, manifesti doğrular, indeksi yeniden kurar, doctor ve 8 spot kontrolü koşar.

Çıkış kodları: 0 yeşil · 10 arşiv/manifest · 11 rebuild · 12 doctor · 14 spot < 8 ·
16 log yazılamadı · 1 beklenmeyen (yığın izi yutulmaz).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import tarfile
import time
from pathlib import Path

from . import audit, doctor, index, inject, recall, vault

EXCLUDE_TOP = {".index", ".locks", ".git"}
# Yedek hafızayı taşır, motor geliştirmesini değil: kaynak depo (.git'iyle), eski/bozuk motor
# kopyaları ve derleme önbelleği dışarıda. `serve-token` bir sırdır, yedeğe girmez (yeniden üretilir).
# `.bellek/motor` KALIR: geri yüklenen vault `./bellek` ile çalışır.
EXCLUDE_PREFIXES = (".bellek/kaynak", ".bellek/motor.prev", ".bellek/motor.bad", ".bellek/surucu", ".bellek/serve-token")
EXCLUDE_PARTS = {"__pycache__", ".git"}


def _excluded(rel: Path) -> bool:
    if rel.parts[0] in EXCLUDE_TOP or EXCLUDE_PARTS.intersection(rel.parts):
        return True
    r = rel.as_posix()
    return any(r == x or r.startswith(x + "/") for x in EXCLUDE_PREFIXES)


class CanaryFail(RuntimeError):
    def __init__(self, code: int, msg: str):
        super().__init__(msg)
        self.code = code


def _files(root: Path, skip: tuple[Path, ...] = ()) -> list[Path]:
    """Yedeklenecek normal dosyalar. Sembolik bağlar atlanır (içeriği arşive girmez, geri yüklemede bağ reddedilir,
    B-6); dışlanan dizinler gezilmez (`.git`, `.index`); `skip`: arşivin kendisi (B-7)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        d = Path(dirpath)
        dirnames[:] = sorted(n for n in dirnames if not _excluded((d / n).relative_to(root)))
        for n in sorted(filenames):
            p = d / n
            if p.is_symlink() or n.endswith(".tmp") or _excluded(p.relative_to(root)) or p.resolve() in skip:
                continue
            if p.is_file():
                out.append(p)
    return sorted(out)


def create(root: Path, dest: Path, now: str) -> dict:
    root = Path(root).resolve()
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    files = _files(root, skip=(dest.resolve(), tmp.resolve()))
    # Her dosya TEK kez okunur: özet ile arşivdeki bayt aynıdır (eşzamanlı ekleme manifesti bozmaz, B-7).
    hashes: dict[str, str] = {}
    try:
        with tarfile.open(tmp, "w:gz") as tar:
            for p in files:
                rel = p.relative_to(root).as_posix()
                try:
                    body = p.read_bytes()
                    ti = tar.gettarinfo(str(p), arcname=rel)
                except FileNotFoundError:
                    continue  # okuma sırasında silindi
                ti.size = len(body)
                tar.addfile(ti, io.BytesIO(body))
                hashes[rel] = hashlib.sha256(body).hexdigest()
            data = json.dumps({"created": now, "files": hashes}, ensure_ascii=False, indent=1,
                              sort_keys=True).encode("utf-8")
            info = tarfile.TarInfo("MANIFEST.json")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)  # hata yarım arşivi bırakmasın
    return {"archive": str(dest), "files": len(hashes)}


def _restore(archive: Path, target: Path) -> dict:
    if target.exists() and any(target.iterdir()):
        raise CanaryFail(10, f"hedef dizin boş değil: {target} (üzerine yazma yok)")
    target.mkdir(parents=True, exist_ok=True)
    try:
        with tarfile.open(archive, "r:gz") as tar:
            tar.extractall(target, filter="data")
    except (tarfile.TarError, OSError, EOFError) as e:
        raise CanaryFail(10, f"arşiv açılamadı: {e}") from None
    mf = target / "MANIFEST.json"
    if not mf.exists():
        raise CanaryFail(10, "MANIFEST.json yok")
    try:
        manifest = json.loads(mf.read_text(encoding="utf-8"))
        files = manifest["files"]
        if not isinstance(files, dict):
            raise TypeError("files sözlük değil")
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise CanaryFail(10, f"MANIFEST.json bozuk: {type(e).__name__}") from None
    mf.unlink()
    target_real = target.resolve()
    for rel, digest in files.items():
        if not isinstance(rel, str) or Path(rel).is_absolute():
            raise CanaryFail(10, f"manifest yolu geçersiz: {rel!r}")
        p = (target / rel).resolve()
        if target_real not in p.parents:
            raise CanaryFail(10, f"manifest yolu hedef dışında: {rel}")
        if not p.is_file():
            raise CanaryFail(10, f"manifestteki dosya yok: {rel}")
        if hashlib.sha256(p.read_bytes()).hexdigest() != digest:
            raise CanaryFail(10, f"hash uyuşmuyor: {rel}")
    extra = {p.relative_to(target).as_posix() for p in _files(target)} - set(files)
    if extra:
        raise CanaryFail(10, f"manifest dışı dosya: {sorted(extra)[:3]}")
    return manifest


def spot_checks(root: Path, now: str) -> list[tuple[str, bool, str]]:
    """Sekiz sabit kontrol (12 §3.2/5): (ad, True|False|None, ayrıntı).

    None = uygulanamaz (vault'ta o türden kayıt yok). Boş küme GEÇTİ sayılmaz (A2) ama
    KALDI da sayılmaz; ayrı sayılır ve raporlanır (DECISIONS.md S-12)."""
    conn = index.connect(root)
    try:
        st = index.validity(conn)
        rows = conn.execute("SELECT id, kind, scope, text, source_status FROM notes_meta WHERE action IS NULL AND kind != 'doc' ORDER BY created DESC, id").fetchall()
        active = [r for r in rows if st.get(r["id"]) == "active"]
        superseded = [r for r in rows if st.get(r["id"]) == "superseded"]
    finally:
        conn.close()
    out = []

    def found(r) -> bool:
        res = recall.search(root, r["text"], scope=r["scope"], now=now, log=False, vector=False)
        return r["id"] in [h.id for h in res.hits]

    for kind, label in (("decision", "son karar"), ("preference", "son tercih"), ("lesson", "bilinen ders")):
        r = next((x for x in active if x["kind"] == kind), None)
        out.append((label, (found(r) if r else None), r["id"] if r else "kayıt yok"))
    scoped = next((x for x in active if x["scope"] != "global"), None)
    if scoped:
        res = recall.search(root, scoped["text"], scope="baska-kapsam-yoklamasi", now=now, log=False, vector=False)
        out.append(("kapsam sızması yok", scoped["id"] not in [h.id for h in res.hits], scoped["id"]))
    else:
        out.append(("kapsam sızması yok", None, "proje kaydı yok"))
    if superseded:
        r = superseded[0]
        res = recall.search(root, r["text"], scope=r["scope"], now=now, log=False, vector=False)
        out.append(("süpersede dönmez", r["id"] not in [h.id for h in res.hits], r["id"]))
    else:
        out.append(("süpersede dönmez", None, "süpersede kaydı yok"))
    stale = next((x for x in active if x["source_status"] != "fresh"), None)
    if stale:
        res = recall.search(root, stale["text"], scope=stale["scope"], now=now, log=False, vector=False)
        hit = next((h for h in res.hits if h.id == stale["id"]), None)
        out.append(("bayat kayıt indirimli", hit is not None and hit.confidence < 1.0, stale["id"]))
    else:
        out.append(("bayat kayıt indirimli", None, "bayat kayıt yok"))
    res = recall.search(root, "zzqxv plmokn qwxzt", scope="global", now=now, log=False, vector=False)
    out.append(("anlamsız sorgu boş", not res.hits, res.reason))
    probe = "Kanarya yankı yoklaması: bu cümle enjekte edildi."
    c2 = index.connect(root)
    try:
        inject.record_injection(c2, now, "canary", "canary", [("canary", probe)], {"canary": probe})
    finally:
        c2.close()
    (wr,) = vault.write(root, [vault.Draft(kind="fact", text=probe, source={"type": "tool", "ref": "canary:echo"})],
                        now=now, turn_id="canary")
    out.append(("enjeksiyon geri yazılmaz", wr.status == "rejected", wr.reason[:40]))
    return out


def canary(archive: Path, target: Path, now: str, log_vault: Path | None = None) -> dict:
    t0 = time.time()
    result = {"ts": now, "backup_id": str(archive), "verdict": "red", "exit_code": 1, "spot_ok": 0}
    try:
        manifest = _restore(Path(archive), Path(target))
        result["restore_seconds"] = round(time.time() - t0, 3)
        t1 = time.time()
        rb = index.rebuild(target, now)
        n_md = len(index.note_paths(target))
        # Kökü doğrulanamayan not rebuild'in arızası değildir (bilinçli olarak indekslenmez); doctor onu
        # HATA olarak bildirir ve kanarya 12 ile kırmızı olur.
        if rb["indexed"] + rb.get("unverified", 0) + rb.get("future_schema", 0) != n_md:
            raise CanaryFail(11, f"rebuild {rb['indexed']} (+{rb.get('unverified', 0)} doğrulanmamış, "
                                 f"+{rb.get('future_schema', 0)} yeni şema) / disk {n_md}")
        result["rebuild_seconds"] = round(time.time() - t1, 3)
        rep = doctor.check(target, now)
        result["doctor_warn"] = rep["warnings"]
        if rep["errors"]:
            raise CanaryFail(12, f"doctor: {rep['errors'][:3]}")
        spots = spot_checks(target, now)
        result["spots"] = [{"check": c, "ok": ok, "detail": d} for c, ok, d in spots]
        result["spot_ok"] = sum(1 for _, ok, _ in spots if ok is True)
        result["spot_na"] = sum(1 for _, ok, _ in spots if ok is None)
        fails = [c for c, ok, _ in spots if ok is False]
        if fails:
            raise CanaryFail(14, f"spot başarısız: {fails}")
        if result["spot_ok"] < 3:  # 2 motor davranışı (boş sorgu, yankı) her zaman + en az 1 veri kontrolü
            raise CanaryFail(14, f"uygulanabilir spot {result['spot_ok']} < 3: kanarya bu vault'ta anlamlı değil")
        result.update(verdict="green", exit_code=0, files=len(manifest["files"]))
    except CanaryFail as e:
        result.update(exit_code=e.code, error=str(e))
    if log_vault:
        try:
            audit._append_line(Path(log_vault) / "log" / "canary.jsonl", result)
        except OSError as e:
            result.update(exit_code=16, verdict="red", error=f"canary.jsonl yazılamadı: {e}")
    return result
