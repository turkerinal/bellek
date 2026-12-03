#!/usr/bin/env python3
"""Halka açık yayın öncesi gizlilik kapısı (S-115).

Bir git referansının (varsayılan HEAD) ağacındaki her metin dosyasını tarar; bulgu varsa çıkış 1 döner ve
yayın yapılmaz. Vault'u tarayan `bellek gizlilik`ten ayrıdır: bu betik motorun HALKA AÇIK anlık görüntüsü içindir.

Kurallar:
- Ev dizini yolları (`/home/<ad>/`, `/Users/<ad>/`): yer tutucu adlar dışında her ad bulgudur.
- E-posta adresleri: örnek alan adları (example.com …) ve GitHub noreply dışında her adres bulgudur.
- Yasak sözcük listesi: KİŞİSEL terimler (ad, hesap, sağlayıcı, hitap …) depoya YAZILMAZ; satır başına bir düzenli
  ifade olarak `~/.config/bellek/yayin-yasak.txt` (ya da `BELLEK_YAYIN_YASAK`) dosyasından okunur, büyük/küçük harf
  duyarsız. Liste yoksa betik çıkış 2 ile durur (`--yasaksiz` yalnız yerleşik kuralları çalıştırır).

Kullanım: python3 scripts/yayin_gizlilik.py [--depo YOL] [--ref v0.52.0] [--yasak DOSYA] [--yasaksiz]
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

YER_TUTUCU_ADLAR = {"u", "k", "ad", "user", "kullanici", "gizli", "baska", "runner", "x", "<ad>", "me", "name", "you"}
ORNEK_ALANLAR = ("example.com", "example.org", "example.net", "users.noreply.github.com", "localhost")
ORNEK_TLD = {"invalid", "local", "test", "example", "localhost", "c", "ev"}
EV_RE = re.compile(r"(?<![\w.])(?:/home/|/Users/)([A-Za-z0-9._<>-]+)")
EPOSTA_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")


def yasak_yolu(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser()
    env = os.environ.get("BELLEK_YAYIN_YASAK", "").strip()
    if env:
        return Path(env).expanduser()
    cfg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(cfg) if cfg and os.path.isabs(cfg) else Path.home() / ".config"
    return base / "bellek" / "yayin-yasak.txt"


def yasaklari_oku(p: Path) -> list[re.Pattern]:
    out = []
    for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            out.append(re.compile(line, re.IGNORECASE))
        except re.error as e:
            raise SystemExit(f"yasak listesi {p}:{i} geçersiz düzenli ifade: {e}")
    return out


def dosyalar(depo: Path, ref: str) -> list[str]:
    r = subprocess.run(["git", "-C", str(depo), "ls-tree", "-r", "--name-only", ref],
                       capture_output=True, text=True, check=True)
    return [x for x in r.stdout.splitlines() if x]


def icerik(depo: Path, ref: str, yol: str) -> str | None:
    r = subprocess.run(["git", "-C", str(depo), "show", f"{ref}:{yol}"], capture_output=True, check=True)
    if b"\0" in r.stdout[:8192]:
        return None  # ikili dosya
    return r.stdout.decode("utf-8", errors="replace")


def satir_tara(satir: str, yasaklar: list[re.Pattern]) -> list[str]:
    bulgular = []
    for m in EV_RE.finditer(satir):
        if m.group(1).lower() not in YER_TUTUCU_ADLAR:
            bulgular.append(f"ev dizini yolu ({m.group(0)})")
    for m in EPOSTA_RE.finditer(satir):
        alan = m.group(1).lower()
        yerel = m.group(0).split("@", 1)[0].lower()
        once = satir[:m.start()]
        if yerel == "git" or once.endswith(("://", ":")) or alan.rsplit(".", 1)[-1] in ORNEK_TLD:
            continue  # ssh adresi, URL içindeki örnek kimlik bilgisi, ayrılmış/örnek alan adı
        if not any(alan == a or alan.endswith("." + a) for a in ORNEK_ALANLAR):
            bulgular.append("e-posta adresi")
    for i, rx in enumerate(yasaklar, 1):
        if rx.search(satir):
            bulgular.append(f"yasak liste satırı #{i}")
    return bulgular


def tara(depo: Path, ref: str, yasaklar: list[re.Pattern]) -> list[tuple[str, int, str]]:
    sonuc = []
    for yol in dosyalar(depo, ref):
        for adkural in satir_tara(yol, yasaklar):
            sonuc.append((yol, 0, adkural))
        txt = icerik(depo, ref, yol)
        if txt is None:
            continue
        for n, satir in enumerate(txt.splitlines(), 1):
            for kural in satir_tara(satir, yasaklar):
                sonuc.append((yol, n, kural))
    return sonuc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="halka açık yayın öncesi gizlilik kapısı")
    ap.add_argument("--depo", default=".", help="git deposu (varsayılan: bulunulan dizin)")
    ap.add_argument("--ref", default="HEAD", help="taranacak referans (etiket ya da commit)")
    ap.add_argument("--yasak", help="yasak sözcük listesi (varsayılan ~/.config/bellek/yayin-yasak.txt)")
    ap.add_argument("--yasaksiz", action="store_true", help="liste olmadan yalnız yerleşik kurallar")
    a = ap.parse_args(argv)
    yasaklar: list[re.Pattern] = []
    if not a.yasaksiz:
        p = yasak_yolu(a.yasak)
        if not p.is_file():
            print(f"yayin_gizlilik: yasak listesi yok: {p} (kişisel terimleri satır başına bir düzenli ifade "
                  "olarak yazın; depoya koymayın)", file=sys.stderr)
            return 2
        yasaklar = yasaklari_oku(p)
    bulgular = tara(Path(a.depo), a.ref, yasaklar)
    for yol, n, kural in bulgular:
        print(f"{yol}:{n}: {kural}")
    if bulgular:
        print(f"GİZLİLİK: {len(bulgular)} bulgu — yayın YAPILMAZ", file=sys.stderr)
        return 1
    print(f"GİZLİLİK TEMİZ ({a.ref}, {len(yasaklar)} yasak ifade)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
