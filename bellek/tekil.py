"""Tekil işler yalnız yönetici cihazda (çok cihazlı tasarım, P3).

Birden fazla cihaz aynı kasayı kullanınca tek elden yapılması gereken işler (gece LLM denetimi, gün içi kart ve
doktor bakımı, yinelenme taraması, motor güncellemesi) her cihazda ayrı ayrı çalışırsa kotayı iki kez yakar ve aynı
kayıtları aynı anda yeniden yazar. Bu modül tek bir soruyu yanıtlar: bu iş BU cihazda çalışabilir mi?

Kural:
- `policy.json`'da yönetici seçilmemişse (`cihazlar.yonetici` yok; varsayılan `cihazlar.mod=tek-dal`) her cihaz
  bugünkü gibi her işi yapar. Kod birleşince davranış, kullanıcı yönetici seçene dek değişmez.
- Yönetici seçilmişse yalnız o cihaz yapar; uydu işi atlar ve nedenini söyler (sessiz atlama yok).
- Kimlik ve rol çekirdeği (`bellek.cihaz`, P1) yüklenemezse ya da hata verirse karar bugünkü davranıştır (izin):
  ikinci bir gece turu işi bozmaz, hiç çalışmayan gece turu ise sessizce bozar. Olay `failopen_total` sayılır.

Bu modül YAZMAZ: rolü seçmez, politikayı değiştirmez; yalnız okur. Yönetici değişikliği insan onaylı
`bellek cihaz yonetici-ol` komutundadır (P1).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

# Kullanıcıya gösterilen iş adları (anahtar: çağıran yerin kısa adı).
ISLER = {
    "gece": "gece LLM denetimi",
    "bakim": "gün içi kart ve doktor bakımı",
    "night": "yinelenme taraması (gece turu)",
    "update": "motor güncellemesi",
}

# Kasadaki cihaz kayıt dosyası adı yalnız bu karakterlerden oluşur (yol kaçışı yok).
_ID_RE = re.compile(r"^[0-9A-Za-z._-]{1,40}$")
_AD_RE = re.compile(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü._ -]")


def _cihaz_modulu():
    """P1'in çekirdeği; yoksa None (P1 birleşmeden önce bugünkü davranış)."""
    try:
        from . import cihaz  # type: ignore[attr-defined]
    except ImportError:
        return None
    return cihaz


def cihazlar_ayari(root: Path) -> dict:
    """`policy.json`'daki `cihazlar` nesnesi ({} = yok ya da okunamadı)."""
    try:
        from . import gate
        pol = gate.load_policy_file(Path(root)) or {}
    except (OSError, ValueError):
        return {}
    c = pol.get("cihazlar")
    return c if isinstance(c, dict) else {}


def yonetici_id(root: Path) -> str | None:
    """Seçilmiş yöneticinin kimliği (`cihazlar.yonetici`), yoksa None."""
    v = cihazlar_ayari(root).get("yonetici")
    if isinstance(v, str) and _ID_RE.match(v.strip()):
        return v.strip()
    return None


def mod(root: Path) -> str:
    """Akış modu: P1 varsa onun yanıtı, yoksa politika, o da yoksa `tek-dal`."""
    c = _cihaz_modulu()
    if c is not None and hasattr(c, "mod"):
        try:
            m = c.mod(Path(root))
            if isinstance(m, str) and m:
                return m
        except Exception:  # noqa: BLE001 — okunamayan mod bugünkü akıştır
            pass
    m = cihazlar_ayari(root).get("mod")
    return m if isinstance(m, str) and m else "tek-dal"


def cihaz_adi(root: Path, cid: str | None) -> str:
    """Kasadaki `cihazlar/<id>.json` kaydının adı; okunamazsa kimliğin kendisi."""
    if not cid or not _ID_RE.match(cid):
        return cid or "?"
    try:
        d = json.loads((Path(root) / "cihazlar" / f"{cid}.json").read_text(encoding="utf-8"))
        ad = d.get("ad") if isinstance(d, dict) else None
    except (OSError, ValueError):
        ad = None
    if isinstance(ad, str) and ad.strip():
        return _AD_RE.sub("", ad.strip())[:40] or cid
    return cid


def karar(root: Path, is_: str = "", now: str = "") -> dict:
    """Bu iş bu cihazda çalışabilir mi?

    Dönüş: {"izin": bool, "rol": "yonetici" | "uydu" | "", "yonetici": id | None, "neden": str}.
    `rol` "" = yönetici seçilmemiş ya da çekirdek yok (bugünkü davranış)."""
    root = Path(root)
    yid = yonetici_id(root)
    if yid is None:
        return {"izin": True, "rol": "", "yonetici": None, "neden": ""}
    c = _cihaz_modulu()
    if c is None or not hasattr(c, "yonetici_mi"):
        return {"izin": True, "rol": "", "yonetici": yid, "neden": ""}
    try:
        ben = bool(c.yonetici_mi(root))
    except Exception as e:  # noqa: BLE001 — rol okunamadı: bugünkü davranış, görünür sayaç
        if now:
            try:
                from . import audit
                audit.count(root, now, "failopen_total", where="tekil", error=type(e).__name__)
            except (OSError, KeyError):
                pass
        return {"izin": True, "rol": "", "yonetici": yid, "neden": ""}
    if ben:
        return {"izin": True, "rol": "yonetici", "yonetici": yid, "neden": ""}
    ad = ISLER.get(is_, is_ or "bu iş")
    neden = (f"bu cihaz uydu: {ad} yalnız yönetici cihazda ({cihaz_adi(root, yid)}) çalışır. "
             "Bu cihazı yönetici yapmak için burada `bellek cihaz yonetici-ol` (insan onayıyla)")
    return {"izin": False, "rol": "uydu", "yonetici": yid, "neden": neden}


def uydu_mu(root: Path) -> bool:
    """Kısa yol: yönetici seçilmiş ve bu cihaz o değil."""
    return karar(root)["rol"] == "uydu"


def kendi_id() -> str | None:
    """Bu cihazın kimliği: P1'in `kimlik()`'i (sözlük, nesne ya da metin), yoksa commit damgasındaki kimlik."""
    c = _cihaz_modulu()
    if c is not None and hasattr(c, "kimlik"):
        try:
            k = c.kimlik()
        except Exception:  # noqa: BLE001 — kimlik okunamadı: damga kimliğine düşülür
            k = None
        if isinstance(k, dict):
            k = k.get("id")
        elif k is not None and not isinstance(k, str):
            k = getattr(k, "id", None)
        if isinstance(k, str) and _ID_RE.match(k.strip()):
            return k.strip()
    try:
        from . import vcs
        return vcs.device_id()
    except Exception:  # noqa: BLE001
        return None
