"""Otonom mod (S-150): onay soran işleri sormadan yapmak. Uzak sunucu (SSH), ajan CLI'nin kendi uzak kipi, Telegram ve
kullanıcının kendi ajanı masaüstündeki Onayla tuşunu bekleyemez; bu mod o bekleyişi kaldırır.

Tek ayar, vault'un `policy.json`'unda: `"otonom": "dugme"` tek dokunuşluk işleri, `"otonom": "pin"` PIN düzeyindekileri de
sormadan onaylar. Ayar yoksa (varsayılan) kapalıdır. `policy.json` korumalıdır: ajan modu kendi açamaz; kullanıcı
`bellek otonom ac` ile kendi terminalinden (SSH dahil) açar, ajan oturumundan istenirse bir kez sorulur.

Kapsam: onay boğazı `yetki.ask_consent`. Modun kapsadığı düzeydeki soru pencereye, terminale ya da Telegram'a gitmeden
evet sayılır; iz sayaca yazılır, PIN düzeyindeki iş Telegram etkinse bilgi olarak bildirilir (yanıt beklenmez).
Değişmeyenler: `yasak` işler, PIN'siz root (PIN yardımcısı ve sudoers sınırı), kullanıcı terminali isteyen kurulum
komutları (`pin`, `uzak-onay`).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

AYAR = "otonom"
DUGME, PIN = "dugme", "pin"
DEGERLER = (DUGME, PIN)
_SIRA = {"onaysiz": 0, DUGME: 1, PIN: 2}
ADLAR = {DUGME: "tek dokunuşluk işler", PIN: "tek dokunuş ve PIN düzeyindeki işler"}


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
    return d if d in DEGERLER else None


def kapsar(duzey: str, vault: Path | None) -> bool:
    """`duzey`deki bir iş bu vault'ta sormadan onaylanır mı?"""
    a = ayar(vault)
    return a is not None and _SIRA.get(duzey, 2) <= _SIRA[a]


def yaz(vault: Path, deger: str | None) -> dict:
    """Ayarı `policy.json`a yazar (atomik); `None` kapatır. Çağıran commit'i motor commit'iyle atar (`kaydet`)."""
    from . import gate
    if deger is not None and deger not in DEGERLER:
        raise OtonomError(f"geçersiz otonom düzeyi: {deger!r} (dugme | pin)")
    vault = Path(vault)
    pol = gate.load_policy_file(vault)
    if pol is None:
        raise OtonomError("policy.json yok (`bellek init` ya da `bellek setup`)")
    onceki = pol.get(AYAR) if pol.get(AYAR) in DEGERLER else None
    if deger is None:
        pol.pop(AYAR, None)
    else:
        pol[AYAR] = deger
    p = vault / "policy.json"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(pol, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")
    tmp.replace(p)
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
    """Sormadan verilen onayın izi: sayaç (her iş) ve PIN düzeyinde Telegram bilgi mesajı (en iyi çaba, beklemez)."""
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
    if duzey == PIN:
        _bildir(f"ℹ️ bellek otonom mod: sormadan onaylandı (PIN düzeyi)\n\n{secretscan.redact(baslik, level='tam')}\n"
                f"{komut}\n\nKapatmak için: ./bellek otonom kapat")


def _bildir(metin: str) -> None:
    from . import uzakonay
    try:
        cfg = uzakonay.ayar()
        if cfg is None:
            return
        from . import uzak_telegram
        for soh in cfg["sohbetler"]:
            uzak_telegram.gonder(cfg["token"], soh, metin[:4000], zaman_asimi=5.0)
    except Exception as e:  # noqa: BLE001 — bildirim süs: iş durmaz
        print(f"bellek: otonom bildirimi gönderilemedi ({type(e).__name__})", file=sys.stderr)


def son_onaylar(vault: Path, adet: int = 10) -> list[dict]:
    """Sayaçtaki son sormadan onaylar (yeniden eskiye)."""
    p = Path(vault) / "log" / "counters.jsonl"
    try:
        satirlar = p.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for s in reversed(satirlar):
        if '"otonom_onay"' not in s:
            continue
        try:
            r = json.loads(s)
        except ValueError:
            continue
        if r.get("name") == "otonom_onay":
            out.append({"ts": r.get("ts"), **(r.get("labels") or {})})
            if len(out) >= adet:
                break
    return out
