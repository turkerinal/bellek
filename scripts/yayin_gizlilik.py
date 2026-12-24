#!/usr/bin/env python3
"""Halka açık yayın öncesi gizlilik kapısı (S-115).

Bir git referansının (varsayılan HEAD) ağacındaki her metin dosyasını tarar; bulgu varsa çıkış 1 döner ve
yayın yapılmaz. Vault'u tarayan `bellek gizlilik`ten ayrıdır: bu betik motorun HALKA AÇIK anlık görüntüsü içindir.

Kurallar:
- Ev dizini yolları (`/home/<ad>/`, `/Users/<ad>/`): yer tutucu adlar dışında her ad bulgudur.
- E-posta adresleri: örnek alan adları (example.com …) ve GitHub noreply dışında her adres bulgudur.
- Gerçek cihaz kimliği (çok cihaz, P4): `c-` + 8 küçük onaltılık karakter. Kod ve testler uydurma ad kullanır
  (`cihaz-ornek-a`); tek karakterin tekrarı (`c-00000000`) yer tutucu sayılır.
- Kasa izi: ağaçta kökte `.bellek-vault` ya da `policy.json` + `notes/<yıl>/` varsa kişisel kasa karışmıştır (S-129).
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
WIN_EV_RE = re.compile(r"(?i)(?<![\w.])[A-Za-z]:[\\/]Users[\\/]([A-Za-z0-9._<>-]+)")
ROOT_EV_RE = re.compile(r"(?<![\w.])/root/[A-Za-z0-9._-]+")
EPOSTA_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
ETIKET_RE = re.compile(r"^v\d{1,4}\.\d{1,4}\.\d{1,4}$")
# Cihaz kimliği `bellek cihaz tanit` biçimi (c- + 8 onaltılık); önünde/arkasında sözcük ya da tire karakteri olmamalı.
CIHAZ_ID_RE = re.compile(r"(?<![\w-])c-([0-9a-f]{8})(?![\w-])")
# Kesin biçimli sır desenleri (`bellek.secretscan.PRECISE` ile uyumlu; betik bağımsız çalışır).
SIR_DESENLERI = (
    ("private_key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    ("openai_key", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")),
    ("slack_token", re.compile(r"\bxox[abpors]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b")),
    ("stripe_key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{24,}\b")),
    ("pypi_token", re.compile(r"\bpypi-AgEI[A-Za-z0-9_-]{50,}")),
    ("telegram_token", re.compile(r"(?<![A-Za-z0-9_-])(?:bot)?\d{8,10}:(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}(?![A-Za-z0-9_-])")),
)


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
                       capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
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
    for m in WIN_EV_RE.finditer(satir):
        if m.group(1).lower() not in YER_TUTUCU_ADLAR:
            bulgular.append(f"ev dizini yolu ({m.group(0)})")
    if ROOT_EV_RE.search(satir):
        bulgular.append("root ev dizini yolu")
    for m in CIHAZ_ID_RE.finditer(satir):
        if len(set(m.group(1))) > 1:
            bulgular.append("cihaz kimliği")
    for m in EPOSTA_RE.finditer(satir):
        alan = m.group(1).lower()
        yerel = m.group(0).split("@", 1)[0].lower()
        once = satir[:m.start()]
        if yerel == "git" or once.endswith(("://", ":")) or alan.rsplit(".", 1)[-1] in ORNEK_TLD:
            continue  # ssh adresi, URL içindeki örnek kimlik bilgisi, ayrılmış/örnek alan adı
        if not any(alan == a or alan.endswith("." + a) for a in ORNEK_ALANLAR):
            bulgular.append("e-posta adresi")
    for ad, rx in SIR_DESENLERI:
        if rx.search(satir):
            bulgular.append(f"gizli bilgi deseni ({ad})")
    for i, rx in enumerate(yasaklar, 1):
        if rx.search(satir):
            bulgular.append(f"yasak liste satırı #{i}")
    return bulgular


_NOT_YOLU_RE = re.compile(r"^notes/\d{4}/")


def kasa_izi(yollar: list[str]) -> str | None:
    """Ağaç kişisel bir bellek kasası gibi mi görünüyor? (S-129: motor deposuna kasa dosyası karışmasın.)"""
    s = set(yollar)
    if ".bellek-vault" in s:
        return "kasa izi: kökte .bellek-vault (kişisel kasa işareti)"
    if "policy.json" in s and any(_NOT_YOLU_RE.match(y) for y in s):
        return "kasa izi: kökte policy.json ve notes/<yıl>/ (kişisel kasa düzeni)"
    return None


def tara(depo: Path, ref: str, yasaklar: list[re.Pattern]) -> list[tuple[str, int, str]]:
    sonuc = []
    yollar = dosyalar(depo, ref)
    iz = kasa_izi(yollar)
    if iz:
        sonuc.append((".bellek-vault" if ".bellek-vault" in yollar else "policy.json", 0, iz))
    for yol in yollar:
        for adkural in satir_tara(yol, yasaklar):
            sonuc.append((yol, 0, adkural))
        txt = icerik(depo, ref, yol)
        if txt is None:
            continue
        for n, satir in enumerate(txt.splitlines(), 1):
            for kural in satir_tara(satir, yasaklar):
                sonuc.append((yol, n, kural))
    return sonuc


def yerel_etiketle(depo: Path, ref: str, etiket: str) -> str:
    """Yalnız YEREL git etiketi oluşturur; ASLA `git push` çalıştırmaz."""
    if not ETIKET_RE.fullmatch(etiket):
        raise ValueError(f"geçersiz sürüm etiketi: {etiket!r} (beklenen: vX.Y.Z)")
    var = subprocess.run(["git", "-C", str(depo), "rev-parse", "-q", "--verify", f"refs/tags/{etiket}"],
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    if var.returncode == 0:
        raise FileExistsError(f"etiket zaten var: {etiket}")
    subprocess.run(["git", "-C", str(depo), "tag", etiket, ref],
                   capture_output=True, text=True, encoding="utf-8", errors="replace", check=True)
    return f"git push origin main --tags  # (veya: git push origin {etiket})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="halka açık yayın öncesi gizlilik kapısı")
    ap.add_argument("--depo", default=".", help="git deposu (varsayılan: bulunulan dizin)")
    ap.add_argument("--ref", default="HEAD", help="taranacak referans (etiket ya da commit)")
    ap.add_argument("--yasak", help="yasak sözcük listesi (varsayılan ~/.config/bellek/yayin-yasak.txt)")
    ap.add_argument("--yasaksiz", action="store_true", help="liste olmadan yalnız yerleşik kurallar")
    ap.add_argument("--etiket", help="gizlilik temizse yalnız yerel vX.Y.Z etiketi hazırla (ASLA push yapmaz)")
    a = ap.parse_args(argv)
    if a.etiket and not ETIKET_RE.fullmatch(a.etiket):
        print(f"yayin_gizlilik: geçersiz sürüm etiketi: {a.etiket!r} (beklenen: vX.Y.Z)", file=sys.stderr)
        return 2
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
    if a.etiket:
        try:
            push_komutu = yerel_etiketle(Path(a.depo), a.ref, a.etiket)
        except (ValueError, FileExistsError, subprocess.CalledProcessError) as e:
            print(f"YAYIN ETİKETİ OLUŞTURULAMADI: {e}", file=sys.stderr)
            return 1
        print(f"YEREL ETİKET HAZIR: {a.etiket} ({a.ref}) — push YAPILMADI")
        print(f"Kullanıcı push komutu: {push_komutu}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
