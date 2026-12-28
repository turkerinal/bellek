"""Sağlık denetimi: yetim, çelişki, indeks tutarlılığı, kaynak çürümesi, sayaçlar.

Ağaç yürüme YALNIZ burada yapılır (yazma yolunda değil). `--fix-safe` yalnız
türetilmiş/atılabilir şeyleri onarır (indeks yeniden kurma, yetim tmp, eski oturum durumu, fazla host
yedeği, bayat git kilidi) ve hassas dosyaların iznini sıkılaştırır; authored dosyanın İÇERİĞİNE asla
dokunmaz ve kararı insana bırakır (çelişki, yetim not).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import audit, derleme, filescan, frontmatter, gate, index, kisisel, projects, schema, textnorm, vcs
from . import constants as C

# S-72: pinned bayatlık denetimi (yalnız BİLDİRİR; pinned'i kod yazmaz, kapı engellemez).
PIN_VER_RE = re.compile(r"(?<![\d.])v?(\d{1,4}\.\d{1,4}\.\d{1,4})(?!\d|\.\d)")
PIN_DURUM_RE = re.compile(r"Durum\s*\((\d{4}-\d{2}-\d{2})\)", re.I)
PIN_ARROW_RE = re.compile(r"→|->|⇒")
PIN_CLOSED_RE = re.compile(r"^#{1,6}\s+(kapanan|closed|kapanmış|kapanmis|arşiv|arsiv|archive)\b", re.I)


def check(root: Path, now: str, fix_safe: bool = False) -> dict:
    root = Path(root)
    report: dict = {"errors": [], "warnings": [], "info": {}}
    if not (root / ".bellek-vault").is_file():
        report["errors"].append("bellek vault'u değil (.bellek-vault yok)")
        return report
    # 0. git takibi — doctor'un kendi yazdığı sayaçlardan ÖNCE bakılır: yoksa doctor her koşuda
    #    kendi sayaç satırını "commit edilmemiş" diye bildirirdi.
    _git_denetimi(root, now, report)
    _derlenmis_motor(root, report)
    _sema(root, report)
    ids = _notlar(root, report)
    tampered = _degismezlik(root, report, ids)
    _yarim_tmp(root, now, report, fix_safe)
    _indeks(root, now, report, fix_safe, ids, tampered)
    _politika(root, report)
    _sayaclar(root, now, report)
    _ic_hatalar(root, report)
    _perms(root, now, report, fix_safe)
    _sessions(root, now, report, fix_safe)
    _backups(root, now, report, fix_safe)
    _git_lock(root, now, report, fix_safe)
    _opencode(root, report)
    _agy(root, report)
    _codex(report)
    _senkron(root, now, report)
    from . import kasa
    kasa.doktor(root, report)  # S-129: motor deposuna bağlı uzak, taşınmış kasa, eski yol izleri
    _cihazlar(root, now, report)
    _eski_pin(report)
    report["ok"] = not report["errors"]
    return report


def _git_denetimi(root: Path, now: str, report: dict) -> None:
    """git takibi ve ona bağlı denetimler (bekleyen, korumalı yapılandırma, sır, gizlilik, dışlama, kanca)."""
    if not vcs.is_repo(root):
        report["info"]["git"] = {"repo": False}
        report["warnings"].append("git takibi kapalı: hafıza değişiklikleri izlenmiyor (`bellek git init`)")
        return
    _git_bekleyen(root, report)
    guard = _git_korumali(root, report)
    _git_secrets(root, report, [p for p, _ in guard])
    _git_history(root, report)
    _git_gizlilik(root, now, report)
    _git_dislama(root, report)
    _git_kancalar(root, report)


def _git_bekleyen(root: Path, report: dict) -> None:
    """Commit edilmemiş değişiklikler."""
    try:
        pend = vcs.pending(root)
    except (RuntimeError, OSError) as e:
        pend = []
        report["warnings"].append(f"git durumu okunamadı: {e}")
    report["info"]["git"] = {"repo": True, "pending": len(pend)}
    # Yalnız sayaç dosyaları kirliyse uyarı yok: her komut sayaç yazar, sonraki commit onları da alır (S-187).
    if any(not audit.sayac_yolu_mu(p) for p in pend):
        report["warnings"].append(f"git: commit edilmemiş {len(pend)} değişiklik (`bellek commit`) — {pend[:3]}")


def _git_korumali(root: Path, report: dict) -> list:
    """Korumalı yapılandırma (politika, günlük, motor, kancalar, başlatıcı) motor komutu dışında değiştiyse HATADIR
    (D14 ile aynı sınıf): commit'e girmez, kapının ve kökenin dayandığı şey değişmiştir. `(yol, neden)` listesi döner."""
    try:
        guard = vcs.guarded(root)
    except (RuntimeError, OSError) as e:
        guard = []
        report["warnings"].append(f"korumalı yapılandırma denetlenemedi: {e}")
    report["info"]["guarded"] = [list(g) for g in guard]
    if guard:
        report["errors"].append(
            f"korumalı yapılandırma motor komutu dışında değişti: {[f'{p} ({why})' for p, why in guard[:5]]} — "
            "`bellek commit --geri-al <yol>` ile geri al; bilerek yaptıysan terminalden `bellek commit --onayla <yol>`")
    return guard


def _git_gizlilik(root: Path, now: str, report: dict) -> None:
    """Push öncesi gizlilik raporu (M24): HEAD + geçmişte sır deseni, mutlak ev yolu, e-posta.
    SALT OKUNUR; hata doctor'u durdurmaz (rapor alınamadıysa görünür)."""
    # S-125: kişisel bilgi (ev yolu, e-posta) taraması yalnız herkese açık olabilecek depoda; private olduğu
    # (çevrimdışı, son doğrulamadan) bilinen vault'ta atlanır. Sır taraması her durumda yapılır.
    try:
        from . import gizlilik, senkron
        priv = senkron.private_dogrulama(root, now)
        gz = gizlilik.push_check(root, kisisel=priv is None)
        if priv is not None:
            gz["kisisel_not"] = (f"atlandı: private depo {priv['slug']} (doğrulama {str(priv['ts'])[:10]})")
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError) as e:
        gz = {"ok": None, "error": str(e)[:160]}
        report["warnings"].append(f"gizlilik taraması yapılamadı: {gz['error']}")
    report["info"]["gizlilik"] = gz
    if gz.get("secrets"):
        shown = [f"{s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"{s['path']} ({s['pattern']})"
                 for s in gz["secrets"][:5]]
        report["warnings"].append(
            f"gizlilik: git'te izlenen içerikte sır deseni {len(gz['secrets'])} — {shown}. "
            "Push etmeden önce `bellek gizlilik` ile incele; sır geçmişten silinmeden klonda kalır")
    if gz.get("kismi_neden"):  # kayıp nesne/git hatası (tavan tek başına uyarı değildir)
        report["warnings"].append(f"gizlilik taraması yarım kaldı ({gizlilik.kismi_neden(gz)}) — {gizlilik.onarim(gz)}")


def _git_dislama(root: Path, report: dict) -> None:
    """Dışlama kuralı izlenmesi gereken yolu gizliyorsa (ya da sırrı izliyorsa) öteki git denetimleri kördür."""
    try:
        ign = vcs.ignore_problems(root)
    except (OSError, subprocess.SubprocessError) as e:
        ign = []
        report["warnings"].append(f"dışlama kuralları denetlenemedi: {e}")
    report["info"]["ignore_problems"] = [list(g) for g in ign]
    if ign:
        report["errors"].append(
            f"dışlama kuralları tespiti körleştiriyor: {[f'{p} ({why})' for p, why in ign[:5]]} — "
            "`git check-ignore -v --no-index <yol>` kuralın yerini gösterir (.gitignore, .git/info/exclude, global)")


def _git_kancalar(root: Path, report: dict) -> None:
    """Kullanıcının `git` komutlarının çalıştıracağı depo ayarı/kancası."""
    try:
        hz = vcs.repo_exec_hazards(root)
    except (OSError, subprocess.SubprocessError):
        hz = []
    report["info"]["repo_exec_hazards"] = hz
    if hz:
        report["warnings"].append(
            f"vault deposunda kod çalıştıran git ayarı/kancası: {hz[:5]} — motorun commit'leri bunları çalıştırmaz, "
            "senin `git` komutların çalıştırır; sen koymadıysan kaldır")


def _derlenmis_motor(root: Path, report: dict) -> None:
    """S-191: derlenmiş motor kopyaları git'te görünmez; başlatıcı doctor'u onları kullanmadan çalıştırır. Salt okunur."""
    sahte = derleme.denetle(root / derleme.MOTOR_REL)
    eksik = derleme.eksikler(root / derleme.MOTOR_REL)
    report["info"]["derleme"] = {"sahte": sahte, "eksik": len(eksik)}
    if sahte:
        report["errors"].append(f"derlenmiş motor dosyası kaynağıyla tutmuyor ve onun yerine çalışır: {sahte[:5]} — "
                                "`./bellek install --refresh` hepsini kaynaktan yeniler")
    if eksik:
        report["warnings"].append(f"motorun {len(eksik)} dosyasının bu Python için derlenmiş kopyası yok; kancalar yavaş açılır "
                                  "(sıradaki tur sonunda kendiliğinden yenilenir; hemen: `./bellek install --refresh`)")


def _sema(root: Path, report: dict) -> None:
    """Şema kapısı (M22): daha yeni motorun vault'u/notları bu motorca YAZILMAZ; görünür olmalı."""
    from . import SCHEMA_VERSION, vault as _vault
    vs = _vault.vault_schema(root)
    report["info"]["schema"] = {"vault": vs, "engine": SCHEMA_VERSION}
    if vs is None:
        report["errors"].append("vault şema damgası (.bellek-vault) okunamadı; yazma reddedilir")
    elif vs > SCHEMA_VERSION:
        report["errors"].append(f"vault şeması {vs} > motorun şeması {SCHEMA_VERSION}: yazma reddedilir — "
                                "motoru güncelle (`bellek update`)")


def _notlar(root: Path, report: dict) -> dict[str, str]:
    """Notlar: parse + şema + id/yol uyumu. Geçerli notların `id → göreli yol` eşlemesi döner."""
    paths = index.note_paths(root)
    ids: dict[str, str] = {}
    future: list[str] = []
    for p in paths:
        rel = index.rel_posix(p, root)
        if index.kirik_bag(p):
            report["errors"].append(f"kırık simgesel bağ {rel}: hedefi yok, not okunamadı. Hedefi geri getir ya da bağı sil "
                                    "(doctor bağa dokunmaz)")
            continue
        try:
            meta, body = frontmatter.parse(p.read_text(encoding="utf-8"))
            if schema.is_future(meta):
                future.append(rel)  # yorumlanmaz; aşağıda uyarı olarak bildirilir (hata/tahrifat değil)
                continue
            schema.validate(meta, body)
        except (frontmatter.FrontmatterError, schema.ValidationError, UnicodeDecodeError) as e:
            report["errors"].append(f"geçersiz not {rel}: {e}")
            continue
        if p.stem != meta["id"]:
            report["errors"].append(f"id/dosya adı uyuşmuyor: {rel} ↔ {meta['id']}")
        if meta["id"] in ids:
            report["errors"].append(f"yinelenen id: {meta['id']} ({ids[meta['id']]}, {rel})")
        ids[meta["id"]] = rel
    return ids


def _degismezlik(root: Path, report: dict, ids: dict[str, str]) -> list[str]:
    """Değişmezlik (D14): yazımdan sonra değişen authored kayıt; değişen yollar döner. Kapı yalnız dosya araçlarını
    görür (Bash, editör, betik görmez); bu kontrol aracı bilmeden içerikten yakalar.
    Yeni kayıtlar dosyanın bayt özetiyle, eskiler anlamsal içerik özetiyle karşılaştırılır."""
    tampered = []
    by_id = {row.get("id"): row for row in audit.iter_log(root) if row.get("op") in ("write", "adopt")}
    for nid, rel in ids.items():
        row = by_id.get(nid)
        if not row or row.get("path") != rel:
            continue
        data = (root / rel).read_bytes()  # bayt: read_text CRLF'yi LF'ye çevirip tahrifatı gizlerdi (index bayta bakar)
        raw = data.decode("utf-8", errors="replace")
        if row.get("file_sha256"):
            same = hashlib.sha256(data).hexdigest() == row["file_sha256"]
        else:
            meta, body = frontmatter.parse(raw)
            same = schema.content_hash(meta, body) == row.get("content_hash")
        if not same:
            tampered.append(rel)
    report["info"]["tampered"] = tampered
    if tampered:
        report["errors"].append(f"authored kayıt yazımdan sonra değişmiş (D14): {tampered[:5]} — "
                                "`bellek commit --geri-al <yol>` ile geri al (commit'lenmiş olsa da; ajan da "
                                "çalıştırabilir); düzeltme yeni kayıtla (`--supersedes`) yapılır")
    return tampered


def _yarim_tmp(root: Path, now: str, report: dict, fix_safe: bool) -> None:
    """`_atomic_write_new` artıkları yalnız notes/'ta değil, öneri ve reddedilen skill dizinlerinde de kalır."""
    tmps = sorted(p.relative_to(root).as_posix() for sub in ("notes", "proposals", "skills") if (root / sub).is_dir()
                  for p in (root / sub).rglob(".*.tmp"))
    if tmps:
        report["warnings"].append(f"yarım tmp dosyası: {len(tmps)}")
        if fix_safe:
            for t in tmps:
                (root / t).unlink(missing_ok=True)
            audit.count(root, now, "self_healed", kind="tmp", value=len(tmps))


def _indeks(root: Path, now: str, report: dict, fix_safe: bool, ids: dict[str, str], tampered: list[str]) -> None:
    """İndeksi hazırlar ve denetler. İndeks dosyası bozuksa bildirilir; `fix_safe` ise notlardan yeniden kurulup yeniden
    denetlenir. Kilitli ya da izinsiz dosya bozuk sayılmaz, hatası yükselir."""
    temiz = {"errors": list(report["errors"]), "warnings": list(report["warnings"]), "info": dict(report["info"])}
    try:
        return _indeks_kosusu(root, now, report, ids, tampered)
    except sqlite3.DatabaseError as e:
        if not index.bozuk_hatasi(e):
            raise
        hata = f"arama indeksi bozuk (.index/index.db: {e})"
    report.update(temiz)  # yarım kalan denetimin satırları kalmasın
    report["info"]["notes"] = len(ids)
    if not fix_safe:
        report["errors"].append(f"{hata}; indeks denetimleri yapılamadı. Kayıtlar (notes/) ayrı durur; "
                                "`bellek doctor --fix-safe` indeksi onlardan yeniden kurar")
        return
    try:
        index.onar(root, now)
        report["warnings"].append(f"{hata}: notlardan yeniden kuruldu")
        audit.count(root, now, "self_healed", kind="index")
        _indeks_kosusu(root, now, report, ids, tampered)
    except (OSError, ValueError, sqlite3.Error) as e:
        report["errors"].append(f"{hata}; notlardan yeniden kurulamadı: {type(e).__name__}: {e}")


def _indeks_kosusu(root: Path, now: str, report: dict, ids: dict[str, str], tampered: list[str]) -> None:
    _indeksi_hazirla(root, now, report)
    conn = index.connect(root)
    try:
        _indeks_denetimi(root, now, report, conn, ids, tampered)
    finally:
        conn.close()


def _indeksi_hazirla(root: Path, now: str, report: dict) -> None:
    """İndeks yoksa notlardan kurulur, varsa diskteki değişiklikler işlenir."""
    if not index.exists(root):
        # İndeks türetilmiştir (D13): yoksa (ör. yeni cihazdaki taze klon, `.index` gitignore'da) kurulur;
        # kurmadan saymak "indeks 0 not" diye sahte hata veriyordu.
        report["warnings"].append("indeks yoktu: notlardan kuruldu")
        index.rebuild(root, now)
        audit.count(root, now, "self_healed", kind="index")
    else:
        index.catch_up(root, now)


def _indeks_denetimi(root: Path, now: str, report: dict, conn, ids: dict[str, str], tampered: list[str]) -> None:
    """Açık indeks bağlantısıyla yapılan denetimler."""
    _indeks_notlari(report, conn, ids, tampered)
    state = index.validity(conn)
    # S-58: unutulan kayıt sayısı (gizlenen + tamamen silinen hedefler). Bunlar HATA değildir:
    # gizleme meşru bir kullanıcı kararıdır, `--tamamen` ile dosya silinmesi de motorun kendi
    # commit'iyle tarihe işlenir.
    report["info"]["forgotten"] = conn.execute(
        "SELECT COUNT(DISTINCT target) FROM notes_meta WHERE action='forget'").fetchone()[0]
    _celiskiler(report, conn, state)
    _kirik_isaretciler(report, conn)
    _zincirler(report, conn)
    _kaynak_curumesi(root, now, report, conn, state)
    _kart(root, now, report, conn, state)
    # S-72: pinned bayatlığı — sürüm/tarih/commit gerisinde kalmış belge bildirilir. Çökme doctor'u
    # durdurmaz (fail-open), pinned'e YAZILMAZ.
    try:
        _pinned_stale(root, now, report, conn)
    except Exception as e:  # noqa: BLE001 — fail-open; sayaç görünür
        audit.count(root, now, "failopen_total", where="doctor:pinned")
        report["warnings"].append(f"pinned bayatlık denetimi yapılamadı: {type(e).__name__}")
    _ders_karar(root, now, report, conn, state)
    report["info"]["notes"] = len(ids)
    docs = {r[0] for r in conn.execute("SELECT id FROM notes_meta WHERE kind='doc'")}
    report["info"]["active"] = sum(1 for k, v in state.items() if v == "active" and k not in docs)


def _indeks_notlari(report: dict, conn, ids: dict[str, str], tampered: list[str]) -> None:
    """İndeksteki not sayısı diskteki geçerli ve doğrulanmış notlarla tutar mı; indekslenemeyenler."""
    n_idx = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind != 'doc'").fetchone()[0]
    report["info"]["docs"] = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind = 'doc'").fetchone()[0]
    unv_paths = _koken(report, conn, tampered)
    _yeni_semali(report, conn)
    expected = len(ids) - len(unv_paths & set(ids.values()))
    if n_idx != expected:
        report["errors"].append(f"indeks {n_idx} not, diskte geçerli ve doğrulanmış {expected}")
    errs = conn.execute("SELECT path, error FROM index_errors ORDER BY path").fetchall()
    for e in errs:
        report["errors"].append(f"indekslenemedi {e['path']}: {e['error']}")


def _koken(report: dict, conn, tampered: list[str]) -> set[str]:
    """Köken: log karşılığı olmayan / özeti tutmayan not indekslenmez (index.py köken); yolları döner. Bu bir HATADIR:
    diskteki not ile hafızanın gördüğü ayrışmıştır (index_errors gibi) ve Bash ile bırakılmış sahte
    kayıt olabilir. `--fix-safe` authored dosyaya dokunmaz; karar kullanıcınındır."""
    unv = [dict(r) for r in conn.execute("SELECT path, id, reason FROM unverified ORDER BY path")]
    unv_paths = {u["path"] for u in unv}
    report["info"]["unverified"] = unv
    report["info"]["orphans"] = [u["path"] for u in unv if u["reason"].startswith(index.NO_LOG)]
    shown = [u for u in unv if u["path"] not in tampered]  # değişmiş kayıt yukarıda D14 olarak bildirildi
    if shown:
        report["errors"].append(
            f"log karşılığı olmayan ya da özeti tutmayan not: {len(shown)} — "
            f"{[u['path'] + ' (' + u['reason'] + ')' for u in shown[:5]]}. Bunlar indekslenmedi; karta, "
            "recall'a ve görünümlere GİRMEZ. Sen yazmadıysan dosyayı sil; yazım çöküşünden kalan kendi kaydınsa "
            "terminalden `bellek doctor --adopt <id>` ile benimse")
    return unv_paths


def _yeni_semali(report: dict, conn) -> None:
    """Daha yeni şemalı oldukları için indekslenmeyen notlar."""
    from . import SCHEMA_VERSION
    fut = index.future_schema(conn)
    report["info"]["future_schema"] = fut
    if fut:
        report["warnings"].append(
            f"daha yeni şemalı not: {len(fut)} ({[f['path'] + ' (şema ' + str(f['schema']) + ')' for f in fut[:5]]}) — "
            f"bu motor (şema {SCHEMA_VERSION}) onları indekslemez ve vault'a yazmaz; motoru güncelle (`bellek update`)")


def _celiskiler(report: dict, conn, state: dict[str, str]) -> None:
    """Çelişki: aynı scope+agent+entity+attribute için birden çok aktif kayıt."""
    conflicts = []
    rows = conn.execute("SELECT id, scope, agent, entity, attribute FROM notes_meta WHERE entity IS NOT NULL AND attribute IS NOT NULL AND action IS NULL").fetchall()
    groups: dict[tuple, list[str]] = {}
    for r in rows:
        if state.get(r["id"]) == "active":
            groups.setdefault((r["scope"], r["agent"] or "", r["entity"], r["attribute"]), []).append(r["id"])
    for k, v in sorted(groups.items()):
        if len(v) > 1:
            conflicts.append({"key": list(k), "ids": sorted(v)})
    if conflicts:
        report["warnings"].append(f"çelişki: {len(conflicts)} anahtar (bellek dispute / --supersedes ile çöz)")
    report["info"]["conflicts"] = conflicts


def _kirik_isaretciler(report: dict, conn) -> None:
    """Kırık işaretçi. Tamamen silinmiş (unutulmuş) bir hedefe işaret eden supersedes satırı kırık DEĞİLDİR: dosya
    `unut --tamamen` ile kullanıcı kararıyla silinmiştir (S-58). Yalnız sahipsiz hedefler hata."""
    forgotten_ids = {r[0] for r in conn.execute("SELECT DISTINCT target FROM notes_meta WHERE action='forget'")}
    broken = [dict(r) for r in conn.execute("SELECT src, dst FROM supersedes WHERE dst NOT IN (SELECT id FROM notes_meta)")
              if r["dst"] not in forgotten_ids]
    if broken:
        report["errors"].append(f"kırık supersedes işaretçisi: {broken[:5]}")


def _zincirler(report: dict, conn) -> None:
    """Zincir derinliği ve döngü.

    Aynı anahtarlı (scope+agent+entity+attribute) otomatik süpersede bir durumun zaman çizgisidir
    (sürüm 0.4.8 → 0.4.9 → …): uzunluğu kusur değildir, sayılmaz. Yalnız elle kurulan
    (`--supersedes`) ya da anahtarı farklı kayıtları bağlayan halkalar derinliğe girer.
    S-138: uyarı zincirin BAŞINI (en yeni, düzeltilecek halka) adlandırır, eski ara halkaları değil; eşik
    ve döngü denetimi aynıdır. Başı bütün eski halkaları doğrudan kapsayan zincir (gece turunun
    birleştirmesi, tek tarihçe kenarı) 2 sayılır; sonra eklenen her elle halka yeniden sayılır."""
    from . import zincir
    zc = zincir.chains(conn)
    max_depth = zc["threshold"]
    report["info"]["supersede_chains"] = {
        "deep": len(zc["deep"]), "collapsed": len(zc["collapsed"]), "cycle": len(zc["cycle"]),
        "longest": zc["deep"][0]["length"] if zc["deep"] else max(zc["length_dist"] or {0: 0})}
    if zc["deep"]:
        heads = [f"{d['id']} ({d['length']})" for d in zc["deep"][:5]]
        more = f" +{len(zc['deep']) - 5}" if len(zc["deep"]) > 5 else ""
        # S-165: uyarı değil bilgi; gece turu zinciri kendisi tek tarihçe kenarına indirir (kayıt silmez).
        report["info"]["supersede_chains"]["heads"] = heads + ([more.strip()] if more else [])
    if zc["cycle"]:
        report["warnings"].append(f"süpersede döngüsü: {zc['cycle'][:5]} (elle inceleme önerilir)")


def _kaynak_curumesi(root: Path, now: str, report: dict, conn, state: dict[str, str]) -> None:
    """Kaynak çürümesi. Yalnız aktif kayıtlar sayılır: geçersiz kılınmış/arşivlenmiş kaydın kaynağının
    değişmesi çürüme değil tarihtir; düzeltilmiş bayat kayıt oranı düşürmelidir."""
    fs = conn.execute("SELECT id, source_ref, source_status FROM notes_meta WHERE source_type='file' AND kind != 'doc' AND action IS NULL").fetchall()
    dist: dict[str, int] = {}
    for r in fs:
        if state.get(r["id"]) == "active":
            st_ = r["source_status"]
            if st_ == "missing" and index.source_elsewhere(r["source_ref"]):
                st_ = "baska_cihaz"  # başka cihazın dosyası: çürüme değil, bu makinede yok (orana girmez)
            dist[st_] = dist.get(st_, 0) + 1
    n_file = sum(v for k, v in dist.items() if k != "baska_cihaz")
    stale_ratio = (dist.get("stale", 0) + dist.get("missing", 0)) / n_file if n_file else None
    report["info"]["source_status"] = dist
    report["info"]["stale_ratio"] = None if stale_ratio is None else round(stale_ratio, 4)
    if stale_ratio is not None:
        audit.count(root, now, "stale_oran", value=round(stale_ratio, 4))
        warn_at = C.get("stale_ratio_warn")
        if stale_ratio > warn_at:
            report["warnings"].append(f"bayat kaynak oranı %{stale_ratio * 100:.1f} > %{warn_at * 100:g}")


def _kart(root: Path, now: str, report: dict, conn, state: dict[str, str]) -> None:
    """Kart taşması (S-64): kayıt sayısı bağlamı büyütmez (bütçe sabit) ama sığmayan tercih/ders
    her oturumda görünmez kalır; yalnız sözcüksel recall eşleşirse gelir. Sessiz kalmasın."""
    try:
        from . import inject, views
        pr = views.load_prefs(root)
        if pr["auto"]:
            _kart_tasmasi(root, now, report, conn, pr["card_chars"])
            eff = pr["card_chars"] if pr["card_chars"] is not None else C.get("card_budget_chars")
            _kart_kuyrugu(report, eff, inject.max_tail_chars(root))
            _pinned_boyu(report, conn, state, eff)
    except Exception as e:  # noqa: BLE001 — sayılır ve uyarıya yazılır; doctor çalışmayı sürdürür
        audit.count(root, now, "failopen_total", where="doctor:card", error=type(e).__name__)
        report["warnings"].append(f"kart denetimi yapılamadı: {type(e).__name__}")


def _kart_tasmasi(root: Path, now: str, report: dict, conn, budget: int | None) -> None:
    """Kart ölçüsü ve karta sığmayan tercih/kurallar."""
    from . import inject
    card = inject.build_card(root, "global", budget=budget, conn=conn, now=now, record_omitted=False)
    over = {k: v["omitted"] for k, v in card.sections.items()
            if k in ("Kullanıcı ve tercihler", "Kurallar ve dersler") and v["omitted"]}
    where = ["global"] if over else []
    # S-154: sığmayan kural ilk mesajla gelir; uyarı yalnız o paya da sığmayınca (ilk mesajda eksik) çıkar.
    boy = {r["id"]: len(r["text"]) + 12 for r in conn.execute("SELECT id, text FROM notes_meta")}
    tasan = sum(boy.get(i, 0) for i in card.rules_omitted)
    tasan = _proje_tasmasi(root, now, conn, budget, boy, over, where, tasan)
    report["info"]["card"] = {"chars": len(card.text), "sections": card.sections,
                              "ilk_mesajla": sum(over.values())}
    if over:
        report["info"]["card"]["tasan_kartlar"] = where
    if over and tasan + len(inject.KART_DISI_HEADER) > C.get("card_overflow_chars"):
        # S-126: tarihçe/bilgi bölümleri önce küçüldüğü için tercih/kural ancak KENDİ TOPLAMLARI kart
        # bütçesini aşınca düşer: bu, kayıt sayısının yapısal sorunudur (bütçe büyütülemez, S-65).
        report["warnings"].append(
            "kart taşıyor: " + ", ".join(f"{k} +{n}" for k, n in over.items())
            + f" — tercih ve kurallar tek başına kart bütçesini aşıyor ({', '.join(where)}); "
            "tarihçe bölümleri zaten küçüldü. Konuyu daha dar alt konulara böl (`bellek konu oner`, "
            "`bellek konu ata <id> --konu <alt-konu>`, S-98); eskiyen kaydı `bellek archive`, aynı "
            "konuyu aynı --entity/--attribute ile güncelle")


def _proje_tasmasi(root: Path, now: str, conn, budget: int | None, boy: dict, over: dict, where: list, tasan: int) -> int:
    """Proje kapsamında kart farklıdır (canlı satır + kapsam kayıtları): en kötü durumu da ölç. `over` ve `where`
    yerinde güncellenir, en büyük taşma (karakter) döner."""
    from . import inject
    for pid in projects.registry(root):
        try:
            pc = inject.build_card(root, pid, budget=budget, conn=conn, now=now, record_omitted=False)
        except Exception:  # noqa: BLE001 — ölçüm yardımcıdır, doctor'u düşürmez
            continue
        hit = False
        for k, v in pc.sections.items():
            if k in ("Kullanıcı ve tercihler", "Kurallar ve dersler") and v["omitted"]:
                hit = True
                if v["omitted"] > over.get(k, 0):
                    over[k] = v["omitted"]
        if hit:
            where.append(pid)
            tasan = max(tasan, sum(boy.get(i, 0) for i in pc.rules_omitted))
    return tasan


def _kart_kuyrugu(report: dict, eff: int, tail: int) -> None:
    """S-65: Claude Code tek kanca çıktısını 10.000'de kırpar. Etkin kart bütçesi (prefs ya da
    sabit) + en uzun kuyruk güvenli sınırı aşarsa kart sessizce kesilir: uyar."""
    report["info"]["card"]["tail_chars"] = tail
    # S-121: yeni sürüm bildirimi artık kartta değil, tur bağlamında: kart payı ayrılmaz.
    if eff + 2 + tail > C.get("hook_output_max_chars"):
        report["warnings"].append(
            f"kart + kuyruk {eff + 2 + tail} karakter: Claude Code kanca tavanı "
            f"{C.get('hook_output_max_chars')} — kart ya da kuyruk kırpılır"
            " (`bellek prefs ekonomik` ya da `card_chars` düşür)")


def _pinned_boyu(report: dict, conn, state: dict[str, str], eff: int) -> None:
    """S-72: pinned dosyası kart özet tavanının çok üstündeyse karta yalnız başı girer; dosya
    bölünmeli/yenilenmeli (engellemez, bildirir). Tavan kartla AYNI hesaptan (pin_limit_chars)."""
    from . import inject
    pins = [dict(r) for r in conn.execute(
        "SELECT id, path, body FROM notes_meta WHERE kind='doc' AND pinned=1")]
    pins = [r for r in pins if state.get(r["id"]) == "active"]
    limit = inject.pin_limit_chars(eff, len(pins) or 1)
    oversize = [(r["path"], len(r["body"])) for r in pins
                if limit and len(r["body"]) > limit * C.get("pinned_oversize_factor")]
    report["info"]["card"]["pin_limit"] = limit
    if oversize:
        shown = [f"{p} ({n} kr)" for p, n in oversize[:3]] + ([f"+{len(oversize) - 3}"] if len(oversize) > 3 else [])
        report["warnings"].append(
            f"pinned dosyası kart özet tavanının {C.get('pinned_oversize_factor'):g} katını aşıyor: "
            f"{shown} — karta yalnız özet girer; dosyayı böl ya da eskitilmiş bölümü arşivle")


def _ders_karar(root: Path, now: str, report: dict, conn, state: dict[str, str]) -> None:
    """Salt bilgi: ders ↔ kanıt ve bayat karar referans denetimi (doctor'u düşürmez, karta girmez)."""
    try:
        from . import denetle
        ders_rep = denetle.ders_denetle(root, conn=conn, state=state)
        karar_rep = denetle.karar_denetle(root, conn=conn, state=state)
        report["info"]["denetle"] = {
            "ders_aktif": ders_rep["aktif"],
            "ders_kanitsiz": ders_rep["sayim"]["kanitsiz"],
            "ders_kanit_kayip": ders_rep["sayim"]["kanit_kayip"],
            "ders_bozuk_esleme": len(ders_rep["bozuk_esleme"]),
            "karar_aktif": karar_rep["aktif"],
            "karar_suphe": karar_rep["sayim"]["suphe"],
        }
    except Exception as e:  # noqa: BLE001 — salt bilgi; doctor çalışmayı sürdürür
        audit.count(root, now, "failopen_total", where="doctor:denetle")
        report["warnings"].append(f"ders/karar denetimi yapılamadı: {type(e).__name__}")


def _politika(root: Path, report: dict) -> None:
    """Politika: kapı dosyayı varsayılanla birleştirerek uygular (gate.effective_policy), yani eksik girdi
    korumayı kaldırmaz; yine de dosya varsayılandan eksik/gevşekse HATADIR: ya kurcalanmıştır ya da
    bayattır. `--fix-safe` dokunmaz (politika authored yapılandırmadır, türetilmiş değil); eksikleri
    `bellek update` (taşınabilir vault) ya da `bellek init <vault>` ekler, gevşek ekseni kullanıcı düzeltir."""
    try:
        gaps = gate.policy_gaps(gate.load_policy_file(root))
    except (OSError, ValueError) as e:
        gaps = None
        report["errors"].append(f"policy.json okunamadı ({type(e).__name__}: {e}); kapı her düzenlemeyi reddeder")
    if gaps:
        report["info"]["policy_gaps"] = {"missing": gaps["missing"], "looser": {a: list(v) for a, v in gaps["looser"].items()}}
        if gaps["missing"]:
            report["errors"].append(f"policy.json varsayılan korumalardan eksik: {gaps['missing']} — kapı yine de "
                                    "uygular; dosyayı tamamlamak için `bellek update` ya da `bellek init <vault>`")
        if gaps["looser"]:
            _politika_eksenleri(report, gaps["looser"])
    dec = gate.decide(root, "policy", {"target": "notes/x.md"})
    if dec.permit:
        report["errors"].append("politika notes/ yolunu korumuyor")
    report["info"]["policy_sha256"] = dec.policy_sha256


def _politika_eksenleri(report: dict, looser: dict) -> None:
    """Varsayılandan eksik ya da gevşek politika eksenleri (`eksen → (dosyadaki, varsayılan)`)."""
    missing_axes = [(a, d) for a, (f, d) in looser.items() if f is None]
    looser_axes = [(a, f, d) for a, (f, d) in looser.items() if f is not None]
    if missing_axes:
        report["errors"].append("policy.json varsayılan eksenlerden eksik: " + ", ".join(
            f"{a} (varsayılan {d})" for a, d in missing_axes)
            + " — kapı varsayılanı uygular; dosyayı tamamlamak için `bellek update` ya da `bellek init <vault>`")
    if looser_axes:
        report["errors"].append("policy.json ekseni varsayılandan gevşek: " + ", ".join(
            f"{a}={f} (varsayılan {d})" for a, f, d in looser_axes)
            + " — kapı varsayılanı uygular; dosyayı düzelt")


def _sayaclar(root: Path, now: str, report: dict) -> None:
    """Sayaçlar: fail-open görünürlüğü."""
    totals: dict[str, float] = {}
    rows = audit.read_counters(root)
    for c in rows:
        if isinstance(c, dict) and c.get("name") in ("failopen_total", "inject_fail", "lock_conflict", "gate_blocked", "injection_echo", "index_fail",
                             "secret_blocked", "tamper_detected"):
            try:
                totals[c["name"]] = totals.get(c["name"], 0) + float(c.get("value", 1))
            except (TypeError, ValueError):
                continue  # bozuk sayaç satırı doctor'u düşürmez
    report["info"]["counters"] = totals
    _acik_olaylar(root, now, report, rows, totals)


def _acik_olaylar(root: Path, now: str, report: dict, rows: list, totals: dict[str, float]) -> None:
    """Yalnız son 7 günün AÇIK olayları uyarı üretir: eski ya da düzeldiği kanıtlanmış (S-152) olay kalıcı gürültü
    olmasın (sayılar info'da kalır). `git_fail` işi durdurmaz (D8), görünmeyince kayıtlar commit'siz kalıyordu."""
    from . import uyari
    uy = uyari.ozet(root, now, rows=rows)
    for ad in ("inject_fail", "index_fail"):
        if uy[ad]["acik"]:
            report["warnings"].append(f"{ad} (son {uyari.PENCERE_GUN} gün): {uy[ad]['acik']} — {audit.SAYAC_YOLU}")
    fo, gf = uy["failopen_total"], uy["git_fail"]
    if totals.get("failopen_total"):
        report["info"]["failopen_eski"] = fo["eski"]
    report["info"]["uyari_cozulen"] = fo["cozulen"] + gf["cozulen"]
    if fo["acik"]:
        lb = uyari._etiket(fo["son"])
        report["warnings"].append(f"fail-open olayı (son 7 gün): {fo['acik']} — son: {lb.get('where', '?')}: "
                                  f"{str(lb.get('error') or lb.get('reason') or '')[:80]} ({audit.SAYAC_YOLU}; "
                                  f"düzeldiyse `bellek hata cozuldu {uyari.anahtar(fo['son'])} --kanit \"...\"`)")
    if gf["acik"]:
        lb = uyari._etiket(gf["son"])
        report["warnings"].append(f"vault git commit'i başarısız (son 7 gün): {gf['acik']} — son: "
                                  f"{str(lb.get('neden') or lb.get('error') or '')[:120] or '?'} (iş durmadı; "
                                  "`bellek git status`; düzeldiyse `bellek hata cozuldu git_fail --kanit \"...\"`)")


def _ic_hatalar(root: Path, report: dict) -> None:
    """S-100: kayıtlı iç hatalar (yerel, git dışı); açık olan bildirilebilir."""
    from . import hatarapor
    acik = [r["id"] for r in hatarapor.liste(root) if r.get("durum") == "acik" and r.get("id")]
    report["info"]["hatalar_acik"] = len(acik)
    if acik:
        report["warnings"].append(f"açık iç hata: {len(acik)} ({', '.join(acik[:3])}) — `bellek hata`, "
                                  f"bildirmek: `bellek hata bildir <id>`, giderildiyse `bellek hata cozuldu <id>`")


ESKI_PIN = ("/usr/local/libexec/bellek-pin", "/etc/sudoers.d/bellek-pin", "/etc/bellek-pin.json", "/var/lib/bellek-pin")


def _eski_pin(report: dict) -> None:
    """S-161: sabit PIN yardımcısı kaldırıldı. Eski kurulumun root dosyaları kaldıysa (motor artık kullanmaz) kullanıcıya
    kendi terminalinde silmesi için tek komut söylenir; motor root dosyasına dokunmaz."""
    kalan = [y for y in ESKI_PIN if os.path.lexists(y)]
    if kalan:
        report["warnings"].append("eski PIN yardımcısı kurulu kalmış (0.105.0'dan beri kullanılmıyor); kendi terminalinizde "
                                  f"kaldırın: sudo rm -rf {' '.join(kalan)}")


def _pinned_paragraphs(body: str) -> list[str]:
    """Pinned gövdesini paragraflara böler; `Kapanan/Closed` bölümündeki metin ATLANIR (geçmiş anlatımı
    bayatlık değildir). Başlıklar paragrafa girmez."""
    out: list[str] = []
    cur: list[str] = []
    closed = False
    for ln in body.splitlines():
        if re.match(r"^#{1,6}\s", ln):
            if cur:
                if not closed:
                    out.append(" ".join(cur))
                cur = []
            closed = bool(PIN_CLOSED_RE.match(ln))
            continue
        if not ln.strip():
            if cur:
                if not closed:
                    out.append(" ".join(cur))
                cur = []
            continue
        if not closed:
            cur.append(ln.strip())
    if cur and not closed:
        out.append(" ".join(cur))
    return out


def _pinned_stale(root: Path, now: str, report: dict, conn) -> None:
    """Pinned belgelerin bayatlığı (S-72): (i) aynı paragrafta geçen proje sürümü depodaki gerçek sürümden
    eski, (ii) `Durum (YYYY-AA-GG)` eşikten eski, (iii) pinned'in son vault commit'i alias deposundaki son
    etiket/commit'ten geride. Geçmiş anlatımı (`0.18.0 → 0.22.0`) ve Kapanan bölümü yanlış pozitif üretmez.
    Yalnız uyarır: pinned'i kod yazmaz, doctor engellemez."""
    rep = report["info"].setdefault("pinned_stale", [])
    try:
        today = datetime.strptime(str(now)[:10], "%Y-%m-%d").date()
    except ValueError:
        return
    docs = [dict(r) for r in conn.execute("SELECT path, body FROM notes_meta WHERE kind='doc' AND pinned=1")]
    if not docs:
        return
    reg = projects.registry(root)
    live: dict[str, dict | None] = {}
    for pid in reg:
        live[pid] = projects.live_info(root, pid)
    warnings: list[str] = []
    seen: set[str] = set()
    for doc in docs:
        rel = doc["path"]
        for para in _pinned_paragraphs(doc["body"]):
            folded = textnorm.fold_tr(para).lower()
            history = bool(PIN_ARROW_RE.search(para))  # "0.18.0 → 0.22.0" geçmiş anlatımı: yalnız sürüm denetimi atlanır
            # (i) sürüm: yalnız paragrafta adı geçen projenin gerçek sürümüyle kıyaslanır
            for pid, info in live.items():
                if not info or history:
                    continue
                names = [reg[pid]["title"], pid]
                if not _names_in(names, folded):
                    continue
                versions = [tuple(int(x) for x in m.group(1).split(".")) for m in PIN_VER_RE.finditer(para)]
                vm = re.match(r"^v?(\d+)\.(\d+)\.(\d+)", str(info.get("version") or ""))
                if versions and vm and max(versions) < tuple(int(x) for x in vm.groups()):
                    msg = (f"{rel}: paragraftaki {reg[pid]['title']} sürümü "
                           f"v{'.'.join(map(str, max(versions)))} → depoda {info['version']} — pinned elle "
                           "güncellenmeli (kod pinned'e yazmaz)")
                    if msg not in seen:
                        seen.add(msg)
                        warnings.append(msg)
            # (ii) Durum tarihi
            for m in PIN_DURUM_RE.finditer(para):
                try:
                    d = datetime.strptime(m.group(1), "%Y-%m-%d").date()
                except ValueError:
                    continue
                age = (today - d).days
                if age > C.get("pinned_stale_days"):
                    msg = (f"{rel}: Durum ({m.group(1)}) {age} günlük (eşik "
                           f"{C.get('pinned_stale_days')} gün) — güncelleyince tarihi de yenile")
                    if msg not in seen:
                        seen.add(msg)
                        warnings.append(msg)
        # (iii) commit gerisinde: paragraf düzeyinde değil dosya düzeyinde, proje adı geçen dosyalarda
        body_folded = textnorm.fold_tr(doc["body"]).lower()
        # Yalnız elle yazılmış sürüm/Durum değeri taşıyan belge "geride" sayılır: değer içermeyen kural/çekirdek
        # belgeleri depo her ilerlediğinde yanlış uyarı üretirdi.
        if not (PIN_VER_RE.search(doc["body"]) or PIN_DURUM_RE.search(doc["body"])):
            continue
        pinned_date = _last_pinned_commit(root, rel)
        if not pinned_date:
            continue
        for pid, info in live.items():
            if not info:
                continue
            names = [reg[pid]["title"], pid]
            if not _names_in(names, body_folded):
                continue
            repo_date = max(info.get("tag_date") or "", info.get("commit_date") or "")
            if not repo_date or pinned_date >= repo_date:
                continue
            n = _commits_since(info["repo"], pinned_date)
            if n <= 0:
                continue
            msg = (f"{rel}, depodaki {n} commit gerisinde (pinned son commit {pinned_date[:10]} < depo "
                   f"{repo_date}) — sürüm/test sayısı gibi değerler pinned'e elle yazılmaz, türetilir")
            if msg not in seen:
                seen.add(msg)
                warnings.append(msg)
    report["warnings"] += warnings
    rep += [{"path": w.split(":", 1)[0], "warning": w} for w in warnings]


def _names_in(names: list, folded: str) -> bool:
    """Proje adı SÖZCÜK olarak geçiyor mu (alt dize değil: "boxllm" içindeki "x" ya da "proje-a köprüsü" eşleşmez).
    4 karakterden kısa ad yanlış eşleşme üretir, atlanır."""
    for n in names:
        f = textnorm.fold_tr(n).lower() if n else ""
        if len(f) >= 4 and re.search(r"(?<![\w-])" + re.escape(f) + r"(?![\w-])", folded):
            return True
    return False


def pinned_stale_warnings(root: Path, now: str) -> list[str]:
    """Tur sonu kancası için: yalnız bayatlık uyarıları (S-72). Çökme/bağlanamama: boş liste (fail-open)."""
    try:
        conn = index.connect(root)
    except Exception:  # noqa: BLE001
        return []
    try:
        rep: dict = {"info": {}, "warnings": []}
        _pinned_stale(root, now, rep, conn)
        return list(rep["warnings"])
    except Exception:  # noqa: BLE001 — bayatlık bilgisi turu asla bozmaz
        return []
    finally:
        conn.close()


def _last_pinned_commit(root: Path, rel: str) -> str:
    """Pinned dosyanın vault deposundaki son commit tarihi (YYYY-AA-GG); depo/kayıt yoksa ""."""
    if not vcs.is_repo(root):
        return ""
    try:
        r = vcs._git(root, "log", "-1", "--format=%cI", "--", rel)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return ""
    out = (r.stdout or "").strip()
    return out if re.match(r"^\d{4}-\d{2}-\d{2}T", out) else ""


def _commits_since(repo: str, date: str) -> int:
    """Alias deposunda bu tarihten SONRAKİ commit sayısı (yerel, ağ yok). Hata: 0."""
    try:
        out = projects.git_out(Path(repo), "rev-list", "--count", f"--since={date}", "HEAD")
        return int(out) if out and out.isdigit() else 0
    except (ValueError, OSError):
        return 0


def _senkron(root: Path, now: str, report: dict) -> None:
    """Otomatik senkron durumu (S-61): art arda hata ya da uzun süre başarılı senkron yoksa UYARI; uzak depo
    PUBLIC çıktıysa HATA (otomatik senkron zaten kapatılmıştır). Ağa çıkmaz: durum dosyası okunur."""
    from . import senkron
    try:
        sy = senkron.durum(root, now)
    except (OSError, RuntimeError, ValueError) as e:  # noqa: BLE001 — durum okunamadı: görünür, doctor düşmez
        report["warnings"].append(f"otomatik senkron durumu okunamadı: {type(e).__name__}")
        return
    report["info"]["senkron"] = sy
    gz = sy.get("gizlilik") or {}
    if gz and gz.get("private") is False:
        report["errors"].append(f"uzak depo PUBLIC: {gz.get('slug')} — gönderim durduruldu, otomatik senkron "
                                "kapatıldı; depoyu private yap, sonra `bellek sync otomatik --ac`")
    kr = sy.get("kritik")
    for w in sy.get("uyarilar") or []:
        # Kritik senkron hatası (yedek saatlerce geride) UYARI değil HATA: sessiz bozulma yok.
        (report["errors"] if kr and w.startswith("otomatik senkron art arda") else report["warnings"]).append(w)


# ---------------------------------------------------------------- çok cihazlı kasa (P3)
# Yönetici bu kadar gün görülmezse her cihazda doctor uyarır (devir kullanıcının elindedir, kendiliğinden olmaz).
YONETICI_SESSIZ_GUN = 2
_TRAILER_RE = re.compile(r"^" + re.escape(vcs.DEVICE_TRAILER) + r":[ \t]*(\S+)[ \t]*$", re.M)
_ANA_DALLAR = ("refs/remotes/origin/master", "refs/remotes/origin/main", "refs/heads/master", "refs/heads/main")


def _git_out(root: Path, *args: str) -> str | None:
    try:
        r = vcs._git(root, *args)
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return None
    return r.stdout if r.returncode == 0 else None


def _ana_dal(root: Path) -> str | None:
    """Paylaşılan ana dalın en güncel bilinen ucu: önce uzaktaki (son çekime göre), yoksa yereldeki."""
    for ref in _ANA_DALLAR:
        if _git_out(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}"):
            return ref
    return None


def _cihaz_dallari(root: Path) -> list[tuple[str, str]]:
    """(ref, cihaz kimliği) çiftleri: yereldeki ve uzaklardaki `cihaz/<id>` dalları."""
    out = _git_out(root, "for-each-ref", "--format=%(refname)", "refs/heads/cihaz/", "refs/remotes/") or ""
    res = []
    for ref in out.split():
        _, sep, cid = ref.partition("/cihaz/")
        if sep and cid and "/" not in cid and (ref.startswith("refs/heads/cihaz/") or ref.count("/") == 4):
            res.append((ref, cid))
    return res


def _politika_yoneticisi(text: str | None) -> str | None:
    if not text:
        return None
    try:
        pol = json.loads(text)
    except ValueError:
        return None
    c = pol.get("cihazlar") if isinstance(pol, dict) else None
    v = c.get("yonetici") if isinstance(c, dict) else None
    return v.strip() if isinstance(v, str) and v.strip() else None


def _damga(govde: str) -> str | None:
    m = _TRAILER_RE.findall(govde or "")
    return m[-1] if m else None


def _son_gorulme(root: Path, cid: str) -> int | None:
    """Bu cihazın damgasını taşıyan en yeni commit'in zamanı (bütün yerel ve uzak dallarda; ağa çıkmaz)."""
    out = _git_out(root, "log", "--all", "-n", "50", "-F", f"--grep={vcs.DEVICE_TRAILER}: {cid}",
                   "--format=%ct%x00%B%x1e")
    best = None
    for kayit in (out or "").split("\x1e"):
        ts, _, govde = kayit.strip().partition("\x00")
        if ts.isdigit() and _damga(govde) == cid:
            best = max(best or 0, int(ts))
    return best


def _cihazlar(root: Path, now: str, report: dict) -> None:
    """Çok cihazlı kasa uyarıları (salt okunur, ağa çıkmaz; dallar son çekime göre):
    - yönetici YONETICI_SESSIZ_GUN gündür görülmedi (yalnız uydu cihazda; devri kullanıcı yapar),
    - iki yönetici iddiası (politika çakışması ya da bir cihazın kendini yönetici yazdığı dal),
    - dallı modda senkronun bir cihaz dalından almadığı yönetici yolu değişikliği (açık kaldıkça),
    - dallı modda eski motor ana dala bir cihaz dalından geçmeden yazdı."""
    from . import tekil
    yid = tekil.yonetici_id(root)
    info: dict = {"mod": tekil.mod(root), "yonetici": yid}
    report["info"]["cihazlar"] = info
    if not vcs.is_repo(root):
        return
    _iki_yonetici(root, report, yid)
    if info["mod"] == "dalli":
        _tutulan_yollar(root, report)
    if yid is None:
        return
    info["rol"] = tekil.karar(root, now=now)["rol"]
    if info["rol"] == "uydu":
        _yonetici_sessiz(root, now, report, yid)
    if info["mod"] == "dalli":
        _eski_motor(root, report, yid)


def _yonetici_sessiz(root: Path, now: str, report: dict, yid: str) -> None:
    from . import tekil
    try:
        simdi = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return
    son = _son_gorulme(root, yid)
    report["info"]["cihazlar"]["yonetici_son"] = son
    ad = tekil.cihaz_adi(root, yid)
    oneri = ("tekil işler (gece denetimi, kart ve doktor bakımı, motor güncellemesi) bekliyor; yönetici kalıcı "
             "olarak kapalıysa bu cihazı yönetici yapmak için `bellek cihaz yonetici-ol` (insan onayıyla)")
    if son is None:
        # Hiç commit'i görülmedi: seçimin yapıldığı (politikanın son değiştiği) andan sayılır.
        ilk = (_git_out(root, "log", "-1", "--format=%ct", "--", "policy.json") or "").strip()
        if not ilk.isdigit():
            return
        gun = int((simdi - int(ilk)) // 86400)
        if gun >= YONETICI_SESSIZ_GUN:
            report["warnings"].append(f"yönetici cihazdan ({ad}) hiç commit görülmedi, seçim {gun} gün önce: {oneri}")
        return
    gun = int((simdi - son) // 86400)
    if gun >= YONETICI_SESSIZ_GUN:
        tarih = datetime.fromtimestamp(son, tz=timezone.utc).strftime("%Y-%m-%d")
        report["warnings"].append(f"yönetici cihaz ({ad}) {gun} gündür görülmedi (son commit {tarih}, son çekime "
                                  f"göre): {oneri}")


def _iki_yonetici(root: Path, report: dict, yid: str | None) -> None:
    from . import tekil
    if (_git_out(root, "ls-files", "-u", "--", "policy.json") or "").strip():
        report["errors"].append("policy.json çakışmada (iki cihaz aynı anda yönetici olmaya çalışmış olabilir): "
                                "birleştirme yarım; hangi cihazın yönetici olacağına sen karar ver, o cihazda "
                                "`bellek cihaz yonetici-ol` (insan onayıyla)")
        return
    ana = _ana_dal(root)
    ana_y = _politika_yoneticisi(_git_out(root, "show", f"{ana}:policy.json")) if ana else None
    iddia: dict[str, str] = {}  # kimlik -> nerede
    if ana_y:
        iddia[ana_y] = "ana dal"
    ben = tekil.kendi_id()
    if ben and yid == ben and ana_y and ana_y != ben:
        iddia.setdefault(ben, "bu cihazın politikası")
    for ref, cid in _cihaz_dallari(root):
        v = _politika_yoneticisi(_git_out(root, "show", f"{ref}:policy.json"))
        if v and v == cid and v != ana_y:  # cihaz kendini yönetici yazmış ama ana dal başkasını söylüyor
            iddia.setdefault(v, f"cihaz/{cid} dalı")
    if len(iddia) > 1:
        kim = ", ".join(f"{tekil.cihaz_adi(root, k)} ({v})" for k, v in sorted(iddia.items()))
        report["warnings"].append(f"iki yönetici iddiası: {kim}. Tekil işler yalnız bu cihazın politikasındaki "
                                  "yöneticide çalışır; hangisinin yönetici olacağına sen karar ver, o cihazda "
                                  "`bellek cihaz yonetici-ol` (insan onayıyla)")
        report["info"]["cihazlar"]["iddialar"] = iddia


def _cihaz_dali_ucu(root: Path, dal: str) -> str | None:
    """`cihaz/<id>` dalının bilinen ucu: önce uzaktaki (son çekime göre), yoksa yereldeki."""
    cid = dal[len("cihaz/"):] if dal.startswith("cihaz/") else ""
    refs = [ref for ref, c in _cihaz_dallari(root) if c == cid]
    for ref in sorted(refs, key=lambda r: not r.startswith("refs/remotes/")):
        uc = (_git_out(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}") or "").strip()
        if uc:
            return uc
    return None


def _blob(root: Path, rev: str, yol: str) -> str:
    return (_git_out(root, "rev-parse", "-q", "--verify", f"{rev}:{yol}") or "").strip()


def _tutulan_yollar(root: Path, report: dict) -> None:
    """Dallı senkronun tuttuğu yönetici yolu değişiklikleri (S-128 P2 → `senkron-durum.json` "dallar"
    "yonetici_bulgulari"): yönetici bir cihaz dalının değiştirdiği yönetici yolunu (politika vb.) ana dala almadı.
    Kayıt açık sayılır, ta ki o cihaz dalının ucundaki dosya bu cihazdakiyle aynı olana dek (yönetici değişikliği
    kendisi yaptı ya da cihaz ana dalı alıp geri döndü) ya da dal ortadan kalkana dek. Ağa çıkmaz, bir şey almaz."""
    from . import senkron
    from . import tekil
    kayit = senkron.dal_durumu(root).get("yonetici_bulgulari")
    if not isinstance(kayit, list):
        return
    acik: dict[tuple[str, str], str] = {}  # (dal, yol) -> ilk görülme
    for e in kayit:
        if not isinstance(e, dict):
            continue
        dal, yol = e.get("dal"), e.get("yol")
        if not (isinstance(dal, str) and dal.startswith("cihaz/") and isinstance(yol, str) and yol):
            continue
        if (dal, yol) in acik:
            continue
        uc = _cihaz_dali_ucu(root, dal)
        if not uc or _blob(root, uc, yol) == _blob(root, "HEAD", yol):
            continue
        acik[(dal, yol)] = str(e.get("ts") or "")
    if not acik:
        return
    ogeler = sorted(acik)
    report["info"]["cihazlar"]["tutulan_yollar"] = [{"dal": d, "yol": y, "ilk": acik[(d, y)]} for d, y in ogeler]
    goster = [f"{tekil.cihaz_adi(root, d[len('cihaz/'):])}: {y}" for d, y in ogeler[:5]]
    if len(ogeler) > 5:
        goster.append(f"+{len(ogeler) - 5}")
    report["warnings"].append(
        f"cihaz dalındaki yönetici yolu değişikliği ana dala alınmadı ({'; '.join(goster)}). Senkron bunu bilerek "
        "tutar: politika ve görünümler yalnız yöneticide değişir. İstiyorsan değişikliği bu cihazda kendin yap "
        "(politika için insan onayıyla); istemiyorsan o cihaz ana dalı aldığında uyarı kendiliğinden kapanır")


def _eski_motor(root: Path, report: dict, yid: str) -> None:
    """Dallı modda ana dala yalnız yönetici yazar; bir cihaz dalından geçmeden, yönetici dışından gelen commit eski
    (dalları bilmeyen) bir motorun izidir. Bakılan aralık dallı moda geçişten (politikadaki `mod` satırının son
    değişimi) bu yana."""
    from . import tekil
    ana = _ana_dal(root)
    if not ana:
        return
    gecis = (_git_out(root, "log", "-1", "--format=%ct", "-G", '"mod"', ana, "--", "policy.json") or "").strip()
    if not gecis.isdigit():
        return
    haric = [f"^{ref}" for ref, _ in _cihaz_dallari(root)]
    since = datetime.fromtimestamp(int(gecis), tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = _git_out(root, "log", "-n", "200", f"--since={since}", "--format=%x1e%H%x00%B", ana, *haric, "--")
    yazanlar: dict[str, int] = {}
    for kayit in (out or "").split("\x1e"):
        sha, sep, govde = kayit.strip().partition("\x00")
        if not sep:
            continue
        d = _damga(govde) or "damgasız"
        if d != yid:
            yazanlar[d] = yazanlar.get(d, 0) + 1
    if yazanlar:
        n = sum(yazanlar.values())
        kim = ", ".join(f"{tekil.cihaz_adi(root, k)} ({v})" for k, v in sorted(yazanlar.items()))
        report["warnings"].append(f"eski motor ana dala yazdı: {n} commit bir cihaz dalından geçmeden ana dala girdi "
                                  f"({kim}). Notlar ekleme olduğu için zararsızdır; o cihaz ilk senkronda yeni motoru "
                                  "alır; almadıysa o cihazda `bellek sync` çalıştır")
        report["info"]["cihazlar"]["eski_motor"] = yazanlar


def _perms(root: Path, now: str, report: dict, fix_safe: bool) -> None:
    """Gevşek izinli hassas dosya/dizin UYARIDIR (oturum istemleri, indeks, günlük). `--fix-safe` grup/diğer
    bitlerini kaldırır: içerik değişmez, git yalnız çalıştırma bitini izlediği için `git status`'ta değişiklik
    görünmez (günlük authored olsa da izin içerik değildir). Windows'ta denetim yoktur."""
    from . import bakim
    loose = bakim.loose_paths(root)
    report["info"]["loose_perms"] = [list(x) for x in loose]
    if not loose:
        return
    shown = [f"{p} ({m})" for p, m in loose[:5]] + ([f"+{len(loose) - 5}"] if len(loose) > 5 else [])
    if fix_safe:
        fixed = bakim.tighten(root)
        report["info"]["perms_fixed"] = fixed
        audit.count(root, now, "self_healed", kind="perms", value=len(fixed))
        report["warnings"].append(f"hassas dosya/dizin grup ya da diğerlerine açıktı: {shown} — 0600/0700 yapıldı")
    else:
        report["warnings"].append(f"hassas dosya/dizin grup ya da diğerlerine açık: {shown} — "
                                  "`bellek doctor --fix-safe` 0600/0700 yapar")


def _sessions(root: Path, now: str, report: dict, fix_safe: bool) -> None:
    """Saklama süresi dolmuş oturum durumu (bilgi; gece turu kendiliğinden siler, `--fix-safe` hemen)."""
    from datetime import datetime, timedelta, timezone
    from . import session
    cutoff = (datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
              - timedelta(days=C.get("session_retention_days"))).timestamp()
    old = session.old_sessions(root, cutoff)
    report["info"]["old_sessions"] = len(old)
    if old and fix_safe:
        gone = session.prune(root, cutoff)
        report["info"]["sessions_pruned"] = len(gone)
        audit.count(root, now, "self_healed", kind="sessions", value=len(gone))


def _opencode(root: Path, report: dict) -> None:
    """OpenCode/OpenChamber ayarlarının hafızayla ve token maliyetiyle uyumu (yalnız okur; 0.10.1, araçlar 0.11.0).

    Yalnız vault'ta OpenCode eklentisi kuruluysa bakılır. Ayar dosyası yoksa ya da okunamıyorsa sessiz geçer:
    bu denetim bilgi verir, hiçbir zaman HATA üretmez. Düzeltme: `bellek openchamber --uygula`."""
    if not (root / ".opencode" / "plugins" / "bellek.js").is_file():
        return
    from . import openchamber, skillscan
    if openchamber.ek_var_mi():
        d = openchamber.durum()
        report["info"]["opencode"] = {k: d[k] for k in ("warming", "warming_interval", "warming_minutes", "compaction_auto",
                                                        "compaction_buffer", "compaction_keep_tokens")}
        if d["kurulu"]:
            report["info"]["opencode"]["araclar"] = d["araclar"]
        ost = openchamber.oto_durum()
        if ost:
            report["info"]["opencode"]["otomatik"] = {k: ost.get(k) for k in ("surum", "son", "bekleyen", "kullanici")}
            if ost.get("otomatik") is False:
                report["info"]["opencode"]["otomatik"]["otomatik"] = False
        kullanici = set(ost.get("kullanici") or ())
        for b in openchamber.bulgular(d):
            if b["anahtar"] in kullanici:
                ek = " (sizin ayarınız; önerilene çekmek: `bellek openchamber --uygula`)"
            elif ost.get("otomatik") is False:
                ek = " (otomatik kurulum kapalı; elle: `bellek openchamber --uygula`)"
            else:
                ek = " (otomatik kurulur; hemen: `bellek openchamber --uygula`)"
            report["warnings"].append(f"opencode: {b['anahtar']} — {b['neden']}{ek}")
        if ost.get("bekleyen"):
            report["warnings"].append("opencode: OpenChamber açık ve parola korumalı olduğu için şu ayarlar bekliyor, uygulama "
                                      "kapalıyken kendiliğinden yazılır: " + ", ".join(ost["bekleyen"]))
    else:
        report["info"]["opencode"] = {}
    # küresel skill listesi: tanımlar her tura yazılır, gövde yalnız çağrılınca gelir (0.12.0)
    sk = skillscan.durum()
    report["info"]["opencode"]["skills"] = {k: sk[k] for k in ("skill_sayisi", "reklam_yapan", "tanim_karakter")}
    for b in skillscan.bulgular():
        report["warnings"].append(f"opencode: skill {b['kimlik']} — {b['neden']} (`bellek openchamber --uygula`)")
    if sk["tanim_karakter"] > skillscan.ESIK_TOPLAM_KARAKTER:
        report["warnings"].append(f"opencode: skill tanımları tur başına ~{sk['tanim_karakter']} karakter; "
                                  "gereksizleri `bellek openchamber` ile görüp yasaklayın")


AGY_EVENTS = ("SessionStart", "PreInvocation", "PreToolUse", "PostToolUse", "Stop")


def _agy(root: Path, report: dict) -> None:
    """agy vault kanca dosyasının sağlığı (`.agents/hooks.json`; yalnız okur, UYARI üretir): çözülüyor mu, beş olay
    da var mı (PreToolUse yoksa agy yazma kapısı YOK). S-165: genel köprü yok; eski köprü girdisi kaldıysa uyarır."""
    import json as _json
    from . import eskikopru
    p = Path(root) / ".agents" / "hooks.json"
    mine = None
    if p.is_file():
        try:
            data = _json.loads(p.read_text(encoding="utf-8-sig"))
            mine = data.get("bellek") if isinstance(data, dict) else None
        except (OSError, ValueError) as e:
            report["warnings"].append(f"agy: kanca dosyası okunamadı ({p}): {type(e).__name__}")
    if isinstance(mine, dict):
        missing = [e for e in AGY_EVENTS if not mine.get(e)]
        if missing:
            gate = " (PreToolUse yok: agy'de yazma kapısı KAPALI)" if "PreToolUse" in missing else ""
            report["warnings"].append(f"agy: kancalarda eksik olay: {', '.join(missing)}{gate} (`bellek install --refresh`)")
    kalan = eskikopru.kalanlar()
    if kalan:
        report["warnings"].append(f"eski genel köprü girdisi duruyor ({', '.join(kalan)}); bellek yalnız kasa klasöründe "
                                  "çalışır: `bellek install --refresh` temizler")


def _codex(report: dict) -> None:
    """Codex elle güncellenince yanındaki programlar eski kalabilir; o zaman komut çalıştıramayabilir."""
    from . import cihazkur
    x = cihazkur.codex_eksik()
    if x:
        report["warnings"].append(f"codex: yanındaki program eksik ya da eski ({', '.join(x)}); ana cihazda `bellek cihaz kur` yeniler")


def _backups(root: Path, now: str, report: dict, fix_safe: bool) -> None:
    """Host dosyası yedekleri (`<ad>.bak.N`): en yeni `host_backup_keep` dışındakiler UYARI, `--fix-safe` budar.
    git'te izlenen yedek ayrıca bildirilir: `.gitignore`'daki `*.bak.*` izlenen dosyayı kapsamaz ve motor geçmişi
    yeniden yazmaz; budanan izlenen yedek sonraki commit'te silme olarak işlenir."""
    from . import bakim
    keep = C.get("host_backup_keep")
    extra = bakim.excess_backups(root, keep)
    report["info"]["excess_backups"] = extra
    if extra:
        if fix_safe:
            gone = bakim.prune_host_backups(root, keep)
            audit.count(root, now, "self_healed", kind="backups", value=len(gone))
            report["warnings"].append(f"host dosyası yedeği birikmişti: {len(gone)} eski yedek silindi (en yeni {keep} kaldı)")
        else:
            report["warnings"].append(f"host dosyası yedeği birikmiş: {len(extra)} fazla ({extra[:3]}) — en yeni {keep} "
                                      "kalır; `bellek doctor --fix-safe` ya da `bellek install --refresh` budar")
    if not vcs.is_repo(root):
        return
    try:
        r = vcs._git(root, "ls-files", "-z", "--", ":(glob)**/*.bak.*", ":(glob)*.bak.*")
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return
    tracked = [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else []
    report["info"]["tracked_backups"] = tracked
    if tracked:
        report["warnings"].append(f"git'te izlenen yedek dosyası: {len(tracked)} ({tracked[:3]}) — dışlama kuralı izlenen "
                                  "dosyayı kapsamaz; izlemeden çıkarmak için `git rm --cached <yol>` (geçmişte kalır)")


def _git_lock(root: Path, now: str, report: dict, fix_safe: bool) -> None:
    """`.git/index.lock` artığı her commit'i engeller. Kanca onu hiç silmez (çalışan git'in kilidini silmek
    index'i bozabilir). `--fix-safe` yalnız kilit `git_stale_lock_seconds`'tan eskiyse VE bu depoda çalışan git
    süreci görünmüyorsa siler; süreç listesi okunamıyorsa (Linux dışı) yalnız bildirir."""
    from . import bakim
    lk = bakim.git_lock(root)
    if lk is None:
        return
    age, stale_after = int(lk["age"]), C.get("git_stale_lock_seconds")
    running = bakim.git_running(root) if age >= stale_after else True
    report["info"]["git_index_lock"] = {"age": age, "running": running}
    if age < stale_after:
        report["warnings"].append(f"`.git/index.lock` var ({age} sn): çalışan bir git işlemi olabilir; bitmesini bekle")
    elif running:
        report["warnings"].append(f"`.git/index.lock` eski ({age} sn) ama bu depoda çalışan git süreci var; dokunulmadı")
    elif running is None:
        report["warnings"].append(f"`.git/index.lock` bayat görünüyor ({age} sn) ve commit'leri engelliyor; çalışan git "
                                  "süreci denetlenemedi — çalışan git yoksa elle sil: `rm .git/index.lock`")
    elif fix_safe:
        try:
            lk["path"].unlink()
            audit.count(root, now, "self_healed", kind="git_lock")
            report["warnings"].append(f"bayat `.git/index.lock` silindi ({age} sn, çalışan git süreci yoktu)")
        except OSError as e:
            report["warnings"].append(f"bayat `.git/index.lock` silinemedi: {e}")
    else:
        report["warnings"].append(f"bayat `.git/index.lock` ({age} sn, çalışan git süreci yok) commit'leri engelliyor — "
                                  "`bellek doctor --fix-safe` siler")


def _git_secrets(root: Path, report: dict, skip: list[str]) -> None:
    """Commit dışı kalan gizli bilgi taşıyan dosya HATADIR (vault'ta duruyor; yedeğe/eşitlemeye girebilir);
    boyut sınırı yüzünden taranamayan dosya uyarıdır. Değer hiçbir zaman raporda yoktur."""
    try:
        sec = vcs.secret_suspects(root, skip=skip)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        report["warnings"].append(f"gizli bilgi taraması yapılamadı: {e}")
        return
    report["info"]["secret"] = [list(s) for s in sec]
    hits = [f"{p} ({why})" for p, why in sec if not filescan.unscanned(why)]
    big = [f"{p} ({why})" for p, why in sec if filescan.unscanned(why)]
    fix = ("dosyayı vault'tan çıkar; bilerek tutuyorsan `.gitignore`'a ekle ya da terminalden "
           "`bellek commit --onayla <yol>`")
    if hits:
        report["errors"].append(f"gizli bilgi taşıyabilen dosya commit'e alınmadı: {hits[:5]} — {fix}")
    if big:
        report["warnings"].append(f"taranamayan dosya commit'e alınmadı: {big[:5]} — {fix}")


def _git_history(root: Path, report: dict) -> None:
    """Motor dışı commit'in HEAD'e soktuğu şüpheli HATADIR; taban geçmişte değilse (rebase/eşitleme) uyarıdır."""
    try:
        hist = vcs.history_check(root)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        report["warnings"].append(f"motor dışı commit denetimi yapılamadı: {e}")
        return
    report["info"]["history"] = hist
    report["info"]["trusted_base"] = vcs.trusted_base(root)
    rows = [e for e in hist if e["kind"] != vcs.TABAN]
    if rows:
        report["errors"].append(
            "motor dışı commit korumalı yola/nota dokundu ya da gizli bilgi taşıyor: "
            f"{[e['path'] + ' (commit ' + e['commit'][:12] + ': ' + e['reason'] + ')' for e in rows[:5]]} — "
            "`bellek commit --geri-al <yol>` ile geri al (ajan da çalıştırabilir; yol güvenilen içeriğe döner, motor "
            "commit'ler); bilerek yaptıysan terminalden `bellek commit --onayla <yol>`"
            + ("; gizli bilgi geri alındıktan sonra da geçmişte kalır: anahtarı iptal et, push etmeden geçmişi temizle"
               if any(e["kind"] == "gizli" for e in rows) else ""))
    try:
        rv = vcs.revert_in_progress(root)
    except (OSError, subprocess.SubprocessError):
        rv = None
    report["info"]["revert_in_progress"] = rv
    if rv:
        # Yarım revert'te motorun commit'i ya çakışmaya takılır ya da revert'in yarısını sessizce yutar.
        flagged = {e["path"] for e in rows}
        try:
            ours = bool(flagged) and set(vcs.commit_paths(root, rv)) <= flagged
        except RuntimeError:
            ours = False
        report["errors"].append(
            f"yarım kalmış `git revert {rv[:12]}` (REVERT_HEAD): motorun commit'leri ya düşer ya da yarım değişikliği "
            "yutar — " + ("bulgulu commit'in revert'i: `bellek commit --geri-al <yol>` bırakıp toparlar"
                          if ours else "kullanıcı terminalde `git revert --continue` ya da `git revert --abort` ile bitirir"))
    for e in hist:
        if e["kind"] == vcs.TABAN:
            report["warnings"].append(f"{e['reason']} — beklediğin bir eşitlemeyse terminalden "
                                      "`bellek commit --onayla taban`")


def kabul_et(root: Path, rel: str, now: str, neden: str) -> bool:
    """Commit'lenmiş, kökeni tutmayan notun ŞİMDİKİ sürümünü kullanıcının onayıyla yeni köken yapar (`commit --onayla`,
    S-144): günlüğe dosyanın özetiyle `op=adopt` satırı eklenir, eski satır durur. Silinmiş not için satır yazılmaz."""
    import hashlib
    p = Path(root) / rel
    if not p.exists():
        return True
    try:
        data = p.read_bytes()
        meta, body = frontmatter.parse(index._decode(data))
        schema.validate(meta, body)
    except (OSError, UnicodeDecodeError, frontmatter.FrontmatterError, schema.ValidationError):
        return False
    if p.stem != meta.get("id"):
        return False
    audit.log_event(root, now, {"turn_id": f"onay-{now}", "op": "adopt", "id": p.stem, "path": rel,
                                "content_hash": schema.content_hash(meta, body),
                                "file_sha256": hashlib.sha256(data).hexdigest(),
                                "policy_sha256": gate.policy_sha256(root), "kind": meta.get("kind"),
                                "authored_by": meta.get("authored_by"), "previous_reason": neden})
    index.catch_up(Path(root), now, refresh_sources=False)
    return True


def adopt(root: Path, nids: list[str], now: str) -> list[dict]:
    """Log karşılığı OLMAYAN karantina notunu kullanıcının açık kararıyla benimser: `op=adopt` log
    satırı (dosyanın bayt özetiyle) yazılır, not indekse girer. Yalnız yetim içindir (yazım dosyayı koyup
    log'u eklemeden çöktüyse); log'u olan ama özeti tutmayan (değişmiş) not benimsenmez, `git checkout`
    ile geri alınır (D14). CLI bunu yalnız etkileşimli terminalden çağırır."""
    import hashlib
    root = Path(root)
    index.catch_up(root, now, refresh_sources=False)
    rows = {u["id"]: u for u in index.unverified(root)}
    out = []
    for nid in dict.fromkeys(nids):  # yinelenen kimlik iki `adopt` satırı yazmasın
        u = rows.get(nid)
        if u is None:
            out.append({"id": nid, "adopted": False, "reason": "karantinada böyle bir not yok"})
            continue
        if not u["reason"].startswith(index.NO_LOG):
            out.append({"id": nid, "adopted": False, "reason": f"{u['reason']}; değişmiş kayıt benimsenmez, "
                                                                "`bellek commit --geri-al <yol>` ile geri al"})
            continue
        p = root / u["path"]
        try:
            data = p.read_bytes()
            meta, body = frontmatter.parse(index._decode(data))
            schema.validate(meta, body)
        except (OSError, UnicodeDecodeError, frontmatter.FrontmatterError, schema.ValidationError) as e:
            out.append({"id": nid, "adopted": False, "reason": f"okunamadı/geçersiz: {e}"})
            continue
        if p.stem != meta.get("id"):
            out.append({"id": nid, "adopted": False, "reason": "id/dosya adı uyuşmuyor"})
            continue
        conn = index.connect(root)
        try:
            other = conn.execute("SELECT path FROM notes_meta WHERE id=?", (nid,)).fetchone()
        finally:
            conn.close()
        if other is not None:
            out.append({"id": nid, "adopted": False, "reason": f"aynı id'li doğrulanmış kayıt var: {other['path']}"})
            continue
        audit.log_event(root, now, {"turn_id": f"adopt-{now}", "op": "adopt", "id": nid, "path": u["path"],
                                    "content_hash": schema.content_hash(meta, body),
                                    "file_sha256": hashlib.sha256(data).hexdigest(),
                                    "policy_sha256": gate.policy_sha256(root), "kind": meta.get("kind"),
                                    "authored_by": meta.get("authored_by"), "previous_reason": u["reason"]})
        audit.count(root, now, "manual_interventions", kind="adopt")
        out.append({"id": nid, "adopted": True, "path": u["path"]})
    index.catch_up(root, now, refresh_sources=False)
    return out
