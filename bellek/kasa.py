"""Kasa (vault) korumaları (S-129).

- Kasanın uzak deposu bellek motorunun kendi (herkese açık) deposu olamaz (`motor_deposu_mu`).
- Kasa izi taşıyan bir depo herkese açık uzağa gönderilmez (`kasa_izi`).
- Önceki sürümlerin (0.79-0.103) `~/bellek` → `~/bellek-vault` taşımasından kalan eski klasörde (`.bellek-tasindi.json`)
  komut çalışmaz, yeni yer söylenir (`tasindi`). Taşımanın kendisi 0.104.0'da kaldırıldı (S-159)."""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from . import vcs

TASINDI = ".bellek-tasindi.json"


def _git(root: Path, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    return vcs._git(Path(root), *args, timeout=timeout)


def tasindi(root: Path) -> dict | None:
    """Bu klasör başka yere taşınmış bir kasa mı? İşaret dosyası `{"yeni": <yol>, ...}`; yoksa/bozuksa None."""
    try:
        d = json.loads((Path(root) / TASINDI).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("yeni"), str) and d["yeni"] else None


def tasindi_iletisi(root: Path, d: dict) -> str:
    return (f"bellek: bu kasa taşındı → {d['yeni']}. Eski klasör ({root}) yalnız yedek olarak duruyor; orada "
            f"çalışma. Yeni klasörde aç.")


def motor_depolari() -> set[str]:
    """bellek motorunun ve eklerinin herkese açık depoları (`sahip/depo`, küçük harf)."""
    from . import extra, github, guncelleme, hatarapor
    s = {hatarapor.DEPO.lower()}
    urls = [guncelleme.VARSAYILAN_DEPO, extra.VARSAYILAN_DEPO]
    try:
        urls.append(guncelleme.ayar()["depo"])
    except Exception:  # noqa: BLE001 — ayar okunamadı: yerleşik liste yeter
        pass
    for u in urls:
        sl = github.remote_slug(u)
        if sl:
            s.add(sl.lower())
    return s


def motor_deposu_mu(url: str | None) -> bool:
    from . import github
    sl = github.remote_slug(url)
    return bool(sl) and sl.lower() in motor_depolari()


def uzaklar(root: Path) -> dict[str, list[str]]:
    """{uzak adı: [fetch/push adresleri]} (ağa çıkmaz)."""
    r = _git(root, "remote", "-v", timeout=30)
    out: dict[str, list[str]] = {}
    if r.returncode != 0:
        return out
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] not in out.get(parts[0], []):
            out.setdefault(parts[0], []).append(parts[1])
    return out


def uzak_motor_hatalari(root: Path) -> list[str]:
    """Kasanın bir uzağı motorun kendi deposunu gösteriyorsa HATA iletileri (çevrimdışı denetim)."""
    if not vcs.is_repo(root):
        return []
    hatalar = []
    for ad, urls in uzaklar(root).items():
        if any(motor_deposu_mu(u) for u in urls):
            hatalar.append(f"kasanın uzağı '{ad}' bellek motorunun kendi (herkese açık) deposunu gösteriyor — "
                           "notlar oraya gönderilmez, senkron durduruldu. Kişisel kasa için private bir depo kullan: "
                           f"`git remote set-url {ad} <private depo adresi>`")
    return hatalar
_YIL = re.compile(r"^\d{4}$")


def kasa_izi(top: Path, ref: str = "HEAD") -> str | None:
    """Bu depo bir bellek kasası gibi görünüyor mu? (`ref` ağacında kökte `.bellek-vault`, ya da kökte
    `policy.json` ile `notes/<yıl>/`.) Gerekçe metni ya da None. Okunamazsa None (karar çağırana kalır)."""
    r = _git(top, "ls-tree", "--name-only", ref, timeout=30)
    if r.returncode != 0:
        return None
    adlar = set(r.stdout.splitlines())
    if ".bellek-vault" in adlar:
        return "kökte .bellek-vault işareti var"
    if "policy.json" in adlar and "notes" in adlar:
        n = _git(top, "ls-tree", "--name-only", f"{ref}:notes", timeout=30)
        if n.returncode == 0 and any(_YIL.match(x) for x in n.stdout.splitlines()):
            return "kökte policy.json ve notes/<yıl>/ var"
    return None


def doktor(root: Path, report: dict) -> None:
    t = tasindi(root)
    if t:
        report["errors"].append(f"bu kasa taşındı → {t['yeni']}; eski klasörde çalışma")
        return
    report["errors"].extend(uzak_motor_hatalari(Path(root)))
