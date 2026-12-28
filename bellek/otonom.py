"""Otonom mod (S-150): onay soran işleri sormadan yapmak. Uzak sunucu (SSH), ajan CLI'nin kendi uzak kipi, Telegram ve
kullanıcının kendi ajanı ekrandaki onay kodunu bekleyemez; bu mod o bekleyişi kaldırır.

Tek ayar, vault'un `policy.json`'unda: `"otonom": "dugme"` tek dokunuşluk işleri sormadan onaylar. PIN düzeyindeki
(çok tehlikeli ya da geri alınamaz) işler her zaman sorulur: S-166'da `"pin"` düzeyi kaldırıldı, eski değer `dugme`
sayılır. Ayar yoksa kapalıdır (yeni kasada kurulum açar). `policy.json` korumalıdır: ajan modu kendi açamaz; kullanıcı
`bellek otonom ac` ile kendi terminalinden (SSH dahil) açar, ajan oturumundan istenirse bir kez sorulur.

Kapsam: onay boğazı `yetki.ask_consent`. Tek dokunuşluk soru pencereye, terminale ya da Telegram'a gitmeden evet
sayılır; iz sayaca yazılır.
Değişmeyenler: `yasak` işler, root (yalnız sudoers kataloğu), kullanıcı terminali isteyen kurulum komutu (`uzak-onay`).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

AYAR = "otonom"
DUGME = "dugme"
DEGERLER = (DUGME,)
ESKI_DEGERLER = ("pin",)  # S-166: kaldırılan düzey; okunursa `dugme` sayılır (PIN düzeyi yine sorulur)
ADLAR = {DUGME: "tek dokunuşluk işler"}


class OtonomError(RuntimeError):
    pass


def ayar(vault: Path | None) -> str | None:
    """Etkin otonom düzeyi (`dugme`/`pin`) ya da None. Okunamayan ya da bozuk politika modu açmaz (soru sorulur)."""
    if vault is None:
        return None
    from . import gate
    try:
        pol = gate.load_policy_file(Path(vault))
    except (OSError, ValueError):
        return None
    d = (pol or {}).get(AYAR)
    return DUGME if d in DEGERLER + ESKI_DEGERLER else None


def kapsar(duzey: str, vault: Path | None) -> bool:
    """`duzey`deki bir iş bu vault'ta sormadan onaylanır mı?"""
    return duzey in ("onaysiz", DUGME) and ayar(vault) is not None


def yaz(vault: Path, deger: str | None) -> dict:
    """Ayarı `policy.json`a yazar (atomik); `None` kapatır. Çağıran commit'i motor commit'iyle atar (`kaydet`)."""
    from . import gate
    if deger is not None and deger not in DEGERLER:
        raise OtonomError(f"geçersiz otonom düzeyi: {deger!r} (dugme)")
    vault = Path(vault)
    pol = gate.load_policy_file(vault)
    if pol is None:
        raise OtonomError("policy.json yok (`bellek init` ya da `bellek setup`)")
    onceki = pol.get(AYAR) if pol.get(AYAR) in DEGERLER + ESKI_DEGERLER else None
    if deger is None:
        pol.pop(AYAR, None)
    else:
        pol[AYAR] = deger
    from . import bakim
    p = vault / "policy.json"
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(pol, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return {"onceki": onceki, "yeni": deger}


def kaydet(vault: Path, now: str, deger: str | None, neden: str) -> dict:
    """Yazar ve policy değişikliğini motor commit'iyle işler (tur sonunda kurcalama sayılmaz)."""
    from . import vcs
    vault = Path(vault)
    pre = vcs.guarded_paths(vault) if vcs.is_repo(vault) else []
    res = yaz(vault, deger)
    if vcs.is_repo(vault):
        durum = f"otonom mod: {deger}" if deger else "otonom mod kapatıldı"
        vcs.commit(vault, now, f"bellek: {durum} ({neden})", trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))
    return res


def onayla(vault: Path, baslik: str, metin: str, duzey: str, baglam: dict | None, now: str | None = None) -> None:
    """Sormadan verilen onayın izi: sayaç ve stderr satırı."""
    from . import audit, secretscan
    if now is None:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    b = baglam if isinstance(baglam, dict) else {}
    komut = secretscan.redact(str(b.get("komut") or b.get("eylem") or baslik), level="tam")[:200]
    try:
        audit.count(Path(vault), now, "otonom_onay", tur=str(b.get("tur") or "-"), duzey=duzey, komut=komut)
    except (OSError, KeyError) as e:
        print(f"bellek: otonom onay izi yazılamadı: {e}", file=sys.stderr)
    print(f"bellek: otonom mod: sormadan onaylandı ({duzey}): {komut}", file=sys.stderr)


def son_onaylar(vault: Path, adet: int = 10) -> list[dict]:
    """Sayaçtaki son sormadan onaylar (yeniden eskiye)."""
    from . import audit
    try:
        rows = audit.read_counters(vault, metin='"otonom_onay"')
    except OSError:
        return []
    out = []
    for r in reversed(rows):
        if isinstance(r, dict) and r.get("name") == "otonom_onay":
            out.append({"ts": r.get("ts"), **(r.get("labels") or {})})
            if len(out) >= adet:
                break
    return out
