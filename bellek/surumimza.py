"""Sürüm imzası (S-183): kendiliğinden güncelleme yalnız proje sahibinin imzaladığı etiketi kurar.

İmza, etiketin iletisinde `bellek-imza: <base64>` satırıdır; `ssh-keygen -Y` biçimindedir ve etiket adı ile commit'i kapsar.
`git tag -s` kullanılmaz: S-183 öncesi motorlar imzalı etikette `git verify-tag` ister, `allowed_signers` ayarı olmayan
kullanıcıda düşer ve o motor hiç güncellenemezdi. Doğrulama kullanıcının git, gpg ya da ssh ayarına bakmaz.
"""

from __future__ import annotations

import base64
import re
import shutil
import subprocess
import tempfile
import textwrap
from pathlib import Path

DOSYA = "imza_anahtarlari"
ALAN = "bellek-surum"
SATIR = re.compile(r"^bellek-imza: ([A-Za-z0-9+/]+={0,2})$", re.M)
ANAHTAR = re.compile(r"^(ssh-ed25519 [A-Za-z0-9+/]+={0,2})(?:\s.*)?$")


def anahtarlar(paket: Path) -> list[str]:
    """`paket` (motorun `bellek/` klasörü) içindeki açık anahtarlar; dosya yoksa ya da boşsa []."""
    try:
        satirlar = (Path(paket) / DOSYA).read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return []
    return [m.group(1) for s in satirlar if (m := ANAHTAR.match(s.strip()))]


def metin(etiket: str, sha: str) -> bytes:
    return f"{ALAN}\n{etiket}\n{sha}\n".encode()


def satir(imza: str) -> str:
    """`ssh-keygen -Y sign` çıktısını tek satıra indirir."""
    return "bellek-imza: " + "".join(s for s in imza.splitlines() if s and not s.startswith("-----"))


def dogrula(guvenilen: list[str], etiket: str, sha: str, ileti: str) -> str:
    """"" = güvenilen anahtarla imzalı; değilse neden. Hiçbir durumda hata yükseltmez."""
    if not guvenilen:
        return "motorda güvenilen imza anahtarı yok"
    ara = shutil.which("ssh-keygen")
    if not ara:
        return "imza doğrulanamadı: ssh-keygen bulunamadı"
    bulunan = SATIR.findall(ileti)
    if len(bulunan) != 1:
        return f"{etiket} bellek imzası taşımıyor"
    try:
        base64.b64decode(bulunan[0], validate=True)
        with tempfile.TemporaryDirectory(prefix="bellek-imza-") as t:
            izinli, imza = Path(t) / "izinli", Path(t) / "imza"
            izinli.write_text("".join(f'bellek namespaces="{ALAN}" {a}\n' for a in guvenilen), encoding="utf-8", newline="")
            imza.write_text("-----BEGIN SSH SIGNATURE-----\n" + "\n".join(textwrap.wrap(bulunan[0], 70))
                            + "\n-----END SSH SIGNATURE-----\n", encoding="utf-8", newline="")
            r = subprocess.run([ara, "-Y", "verify", "-f", str(izinli), "-I", "bellek", "-n", ALAN, "-s", str(imza)],
                               input=metin(etiket, sha), capture_output=True, timeout=30)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"imza doğrulanamadı: {type(e).__name__}"
    return "" if r.returncode == 0 else f"{etiket} imzası güvenilen anahtarla doğrulanamadı"
