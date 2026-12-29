"""Devir işlerinin cihaz içi durumu (S-172): hangi devir çalışıyor, bitti, yarıda kaldı; oturum kimliği, mod, kısa
sonuç. Durdurma (`devret --durdur`) ve yarım işi sürdürme (`devret --devam <iş>`) buradan beslenir.

Kalıcı kayıt kasadaki devir episode'udur; bu dosyalar yalnız bu cihazdadır (`$XDG_STATE_HOME/bellek/devir`, 0600)
ve ham çıktı tutmaz: görev metni (kısaltılmış), kısa sonuç özeti, kimlikler ve zamanlar. Yeni servis yoktur: durum,
devri çalıştıran `bellek devret` sürecinin kendisi tarafından yazılır.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import time
from pathlib import Path

from .. import _io

DURUM_ENV = "BELLEK_DEVRET_DURUM"  # BELLEK_DEVIR* önekli değil: o önek devir işaretidir
AZAMI_IS = 200  # en eski biten işler silinir
GOREV_AZAMI = 4000
OZET_AZAMI = 600
CALISIYOR, BITTI, HATA, ZAMAN_ASIMI, DURDURULDU, YARIM, SORU = (
    "calisiyor", "bitti", "hata", "zaman_asimi", "durduruldu", "yarim", "soru_bekliyor")
YARIM_KALANLAR = (ZAMAN_ASIMI, DURDURULDU, YARIM)
ID_RE = re.compile(r"^dv-\d{4}-\d{6}-[a-z]+-[0-9a-f]{4}$")
_NT = os.name == "nt"


class IsHatasi(RuntimeError):
    pass


# S-174 akıllı dağıtım: kotası dolan ya da girişi düşen CLI `hepsi` sürüsünde bir süre atlanır. Kalıplar ölçülen gerçek
# hata metinlerinden (2026-12-19: Claude dökümleri, opencode.db, ~/.gemini, yalıtılmış HOME'da giriş denemesi).
# Eşzamanlı istek sınırı ve "model dolu" geçicidir: engel sayılmaz. Codex'in kota metni ölçülmedi (genel kalıp).
# `RESOURCE_EXHAUSTED` tek başına kanıt değil: Google eşzamanlılık ve dakikalık sınırda da verir (dış inceleme); ölçülen
# agy kota metinleri "Individual quota reached" ve "Third-party quota reached" (S-97) taşır.
_KOTA_RE = re.compile(r"you've hit your [\w -]{1,20}limit|usage limit reached|GoUsageLimitError|quota reached|"
                      r"exhausted your quota|token limitiniz aşıldı|daily_tok", re.I)
_GIRIS_RE = re.compile(r"not logged in|not signed in|please run /login|run `?codex login", re.I)
ENGEL_SURESI = {"kota": 60 * 60, "giris": 12 * 60 * 60}


def engel_turu(metin: str) -> str | None:
    """Başarısız devrin çıktısı kota ya da giriş engeli mi? (`kota` | `giris` | None)"""
    if _GIRIS_RE.search(metin or ""):
        return "giris"
    if _KOTA_RE.search(metin or ""):
        return "kota"
    return None


def _ts(s: str | None) -> float | None:
    try:
        import calendar
        return float(calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))) if s else None
    except (TypeError, ValueError):
        return None


def engeller(simdi: float | None = None) -> dict:
    """Hedef → son biten işi engelliyse o kayıt. Her hedefin YALNIZ en son biten işine bakılır: sonraki başarılı devir
    engeli kaldırır; engel süresi (kota 1 saat, giriş 12 saat) geçince de kalkar."""
    simdi = time.time() if simdi is None else simdi
    son: dict = {}
    for rec in liste(AZAMI_IS):
        t = _ts(rec.get("bitis"))
        if t is None or rec.get("durum") in (CALISIYOR, DURDURULDU, ZAMAN_ASIMI):
            continue
        if rec["to"] not in son or t > son[rec["to"]][0]:
            son[rec["to"]] = (t, rec)
    return {to: rec for to, (t, rec) in son.items()
            if rec.get("engel") in ENGEL_SURESI and simdi - t < ENGEL_SURESI[rec["engel"]]}


def dizin() -> Path:
    o = os.environ.get(DURUM_ENV)
    if o:
        return Path(o)
    x = os.environ.get("XDG_STATE_HOME")
    kok = Path(x) if x and Path(x).is_absolute() else Path.home() / ".local" / "state"
    return kok / "bellek" / "devir"


def is_id_mi(s: str | None) -> bool:
    return bool(s) and bool(ID_RE.match(s))


def _yol(is_id: str) -> Path:
    if not is_id_mi(is_id):
        raise IsHatasi(f"geçersiz iş kimliği: {is_id}")
    return dizin() / f"{is_id}.json"


def _yaz(rec: dict) -> None:
    p = _yol(rec["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(p.parent, 0o700)
    except OSError:
        pass
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(rec, ensure_ascii=False, indent=2) + "\n")
        _io.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def oku(is_id: str) -> dict | None:
    try:
        d = json.loads(_yol(is_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and d.get("id") == is_id else None


def _simdi() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _budama() -> None:
    try:
        dosyalar = sorted(dizin().glob("dv-*.json"), key=lambda p: p.stat().st_mtime)
    except OSError:
        return
    fazla = len(dosyalar) - AZAMI_IS
    for p in dosyalar:
        if fazla <= 0:
            break
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = {}
        if d.get("durum") != CALISIYOR:
            p.unlink(missing_ok=True)
            fazla -= 1


def basla(to: str, source: str, mode: str, task: str, *, model: str | None = None, efor: str | None = None,
          cwd: str | None = None, session: str | None = None, devam_eden: str | None = None,
          worktree_base: str | None = None) -> dict:
    is_id = f"dv-{time.strftime('%m%d-%H%M%S')}-{to}-{secrets.token_hex(2)}"
    gorev = task.strip()
    rec = {"id": is_id, "to": to, "from": source, "mode": mode, "model": model, "efor": efor, "cwd": cwd,
           "gorev": gorev if len(gorev) <= GOREV_AZAMI else gorev[:GOREV_AZAMI] + " […kesildi]",
           "session": session, "durum": CALISIYOR, "baslangic": _simdi(), "pid": None, "devam_eden": devam_eden}
    if worktree_base:
        rec["worktree_base"] = worktree_base
    _yaz(rec)
    _budama()
    return rec


def guncelle(is_id: str, **kw) -> dict | None:
    rec = oku(is_id)
    if rec is None:
        return None
    rec.update(kw)
    _yaz(rec)
    return rec


def bitir(is_id: str, res) -> dict | None:
    """`res`: devir.Sonuc. Durdurma istenmişse durum `durduruldu`, zaman aşımı `zaman_asimi`."""
    rec = oku(is_id)
    if rec is None:
        return None
    if rec.get("durdur_istendi"):
        durum = DURDURULDU
    elif res.extra.get("zaman_asimi"):
        durum = ZAMAN_ASIMI
    else:
        durum = (SORU if res.extra.get("sorular") else BITTI) if res.ok else HATA
    ozet = " ".join((res.text or "").split())
    if durum == HATA:
        engel = engel_turu(" ".join([res.text or "", *map(str, res.extra.get("errors") or [])]))
        if engel:
            rec["engel"] = engel
    rec.update({"durum": durum, "bitis": _simdi(), "cikis": res.exit_code, "session": res.session or rec.get("session"),
                "model": res.extra.get("model") or rec.get("model"), "sure_sn": round(res.seconds, 1),
                "ozet": ozet if len(ozet) <= OZET_AZAMI else ozet[:OZET_AZAMI] + "…", "pid": None})
    if res.extra.get("sorular"):
        rec["sorular"] = res.extra["sorular"]
    _yaz(rec)
    return rec


def _canli(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if _NT:
        return True  # Windows'ta sorgu yok: çalışıyor sayılır (durdurma taskkill ile denenir)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _bizim_mi(rec: dict) -> bool:
    """PID yeniden kullanılmış olabilir: Linux'ta komut satırı hedef CLI'yi içermeli."""
    pid = rec.get("pid")
    cmd = Path(f"/proc/{pid}/cmdline")
    if not cmd.exists():
        return _canli(pid)
    try:
        return rec["to"].encode() in cmd.read_bytes()
    except OSError:
        return False


def durumu(rec: dict) -> str:
    """Kayıttaki durum; çalışıyor görünen ama süreci olmayan iş `yarim` sayılır (devret süreci öldürülmüş)."""
    if rec.get("durum") == CALISIYOR and rec.get("pid") and not _canli(rec["pid"]):
        return YARIM
    return rec.get("durum") or "?"


def liste(n: int = 20) -> list[dict]:
    try:
        dosyalar = sorted(dizin().glob("dv-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for p in dosyalar[:n]:
        d = oku(p.stem)
        if d:
            d["durum"] = durumu(d)
            out.append(d)
    return out


def durdur(is_id: str, bekle: float = 5.0) -> dict:
    """Çalışan devri durdurur: önce SIGTERM (CLI oturumunu kaydedebilsin), sonra SIGKILL; bütün süreç grubu."""
    rec = oku(is_id)
    if rec is None:
        raise IsHatasi(f"iş bulunamadı: {is_id}")
    if durumu(rec) != CALISIYOR:
        raise IsHatasi(f"iş çalışmıyor (durum: {durumu(rec)})")
    pid = rec.get("pid")
    if not pid:
        raise IsHatasi("işin süreci henüz başlamadı; birazdan yeniden deneyin")
    if not _bizim_mi(rec):
        raise IsHatasi("kayıttaki süreç artık bu devre ait değil; dokunulmadı")
    rec = guncelle(is_id, durdur_istendi=True, durdurma=_simdi()) or rec
    if _NT:
        tk = os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "taskkill.exe")
        subprocess.run([tk, "/T", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15)
        time.sleep(min(bekle, 2.0))
        subprocess.run([tk, "/F", "/T", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15)
        return rec
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return rec
    except PermissionError as e:
        raise IsHatasi(f"süreç durdurulamadı: {e}") from None
    son = time.monotonic() + bekle
    while time.monotonic() < son:
        try:
            os.killpg(pid, 0)
        except ProcessLookupError:
            return rec
        time.sleep(0.1)
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return rec


def surdurme_istemi(rec: dict, yeni: str) -> str:
    """Yarım kalan işte asıl görev yeniden verilir: yarım tur yönergeyi oturuma kaydetmemiş olabilir (S-171)."""
    yeni = yeni.strip()
    if rec.get("durum") not in YARIM_KALANLAR:
        return yeni
    return (f"Önceki tur yarıda kesildi ({rec.get('durum')}). Asıl görev:\n{rec.get('gorev') or '(kayıtta yok)'}\n\n"
            f"Yeni yönerge:\n{yeni or 'Asıl göreve kaldığın yerden devam et.'}")


def devralma_istemi(gorev: str, onceki: str) -> str:
    """Kotası biten modelin yarım bıraktığı `yaz` işini başka model sürdürür (S-208): baştan yapması istenmez."""
    return (f"{gorev}\n\nDevralma notu: bu işe {onceki} başladı, kotası ya da girişi bittiği için yarıda kaldı. Yaptığı değişiklikler bu "
            "klasörde duruyor. Önce ne yapıldığına bak (git status, git diff, dosyalar), baştan yapma, kalan yerden sürdür. "
            "Dışarıya etkisi olan adımı (push, yayın, ileti) yapılmadığını doğrulamadan yineleme.")


def satir(rec: dict) -> str:
    gorev = " ".join((rec.get("gorev") or "").split())[:70]
    return (f"{rec['id']} · {rec.get('from')} → {rec.get('to')} · {rec.get('mode')} · {rec.get('durum')} · "
            f"oturum {rec.get('session') or '-'}{' · ENGEL ' + rec['engel'] if rec.get('engel') else ''} · {gorev}")
