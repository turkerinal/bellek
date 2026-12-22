"""S-152: sayaç uyarıları düzeldiğinin kanıtı varsa 7 günlük pencere beklenmeden kapanır.

Kanıt iki türlüdür:
- otomatik: `night:llm` arızasından SONRA hatasız biten tam gece turu (`.index/gece-durum.json`);
- beyan: `bellek hata cozuldu <git_fail|failopen:YER> --kanit "<kanıt>"` → `uyari_cozuldu` sayaç satırı.
Başarılı tek bir commit `git_fail` için kanıt sayılmaz: hata yalnız belli bir ortamda (ör. sandbox) çıkıyor olabilir.
Kapanış geçmişi silmez ve yalnız kendinden önceki olayları kapsar; yeni olay uyarıyı yeniden açar.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import audit

PENCERE_GUN = 7
EN_AZ_KANIT = 10
COZULDU = "uyari_cozuldu"
_AD = ("git_fail", "failopen_total", "inject_fail", "index_fail")


def _ts(v) -> datetime | None:
    try:
        return datetime.strptime(str(v), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _etiket(c: dict) -> dict:
    lb = c.get("labels")
    return lb if isinstance(lb, dict) else {}


def anahtar(c) -> str | None:
    """Uyarı anahtarı. Enjeksiyon ve indeks olayları yalnız yaşlanarak kapanır."""
    ad = c.get("name") if isinstance(c, dict) else None
    if not isinstance(ad, str) or ad not in _AD:
        return None
    return ad if ad != "failopen_total" else f"failopen:{_etiket(c).get('where', '?')}"


def is_anahtar(s: str) -> bool:
    return s == "git_fail" or (s.startswith("failopen:") and len(s) > len("failopen:"))


def _kapanislar(root: Path, rows: list, simdi: datetime | None) -> dict[str, datetime]:
    out: dict[str, datetime] = {}

    def ekle(k: str, t: datetime | None) -> None:
        # Gelecek tarihli kapanış henüz olmamış olayları gizleyemez.
        if t is not None and (simdi is None or t <= simdi) and (k not in out or t > out[k]):
            out[k] = t

    for c in rows:
        if isinstance(c, dict) and c.get("name") == COZULDU and _etiket(c).get("kanit"):
            ekle(str(_etiket(c).get("uyari")), _ts(c.get("ts")))
    from . import gece
    son = gece.load_last_run(root)
    if isinstance(son, dict) and son.get("ok") is True:
        ekle("failopen:night:llm", _ts(son.get("ts")))
    return out


def ozet(root: Path, now: str, *, rows: list | None = None) -> dict[str, dict]:
    """{sayaç: {"acik", "eski", "cozulen", "son"}}; `son` açık olan son sayaç satırıdır.
    Tarihi okunamayan olay açık sayılır (gizlenmez)."""
    if rows is None:
        rows = audit.read_counters(root)
    simdi = _ts(now)
    sinir = simdi - timedelta(days=PENCERE_GUN) if simdi else None
    kapali = _kapanislar(root, rows, simdi)
    out = {ad: {"acik": 0, "eski": 0, "cozulen": 0, "son": None} for ad in _AD}
    for c in rows:
        k = anahtar(c)
        if k is None:
            continue
        o, t = out[c["name"]], _ts(c.get("ts"))
        try:
            n = int(float(c.get("value", 1)))
        except (TypeError, ValueError, OverflowError):
            n, t = 1, None
        if n <= 0:
            continue
        if t is not None and sinir is not None and t < sinir:
            o["eski"] += n
        elif t is not None and is_anahtar(k) and k in kapali and t < kapali[k]:
            o["cozulen"] += n
        else:
            o["acik"] += n
            o["son"] = c
    return out


def kapat(root: Path, now: str, k: str, kanit: str) -> int:
    """Uyarıyı kanıtla kapatır, kapanan olay sayısını döndürür. Kanıt yoksa ya da açık olay yoksa ValueError."""
    from . import hatarapor
    if not is_anahtar(k):
        raise ValueError(f"bilinmeyen uyarı: {k} (git_fail ya da failopen:<yer>)")
    kanit = " ".join((kanit or "").split())
    if len(kanit) < EN_AZ_KANIT:
        raise ValueError('kanıt gerekli: --kanit "<sorunun düzeldiğini gösteren ölçüm>"')
    simdi = _ts(now)
    sinir = simdi - timedelta(days=PENCERE_GUN) if simdi else None
    # Pencereden eski olay sayılmaz, eski kapanış da pencere içindeki olayı kapatmaz: önceki günler okunmaz.
    rows = audit.read_counters(root, since=sinir.strftime("%Y-%m-%d") if sinir else None)
    onceki = _kapanislar(root, rows, simdi).get(k)
    n = 0
    for c in rows:
        t = _ts(c.get("ts")) if anahtar(c) == k else None
        if t is not None and simdi is not None and sinir <= t < simdi and (onceki is None or t >= onceki):
            n += 1
    if not n:
        raise ValueError(f"açık uyarı yok: {k}")
    audit.count(root, now, COZULDU, uyari=k, kanit=hatarapor.temizle(kanit, root)[:300], olay=n)
    return n
