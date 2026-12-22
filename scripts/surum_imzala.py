#!/usr/bin/env python3
"""HEAD'e imzalı sürüm etiketi koyar (S-183). Proje sahibinin kendi terminalinde çalışır; parolayı ssh-keygen sorar.

    python3 scripts/surum_imzala.py --anahtar ~/.ssh/bellek-surum

Etiketi göndermez. Sürüm `bellek/__init__.py` içinden okunur; açık anahtar `bellek/imza_anahtarlari` içinde değilse durur.
"""

import argparse
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from bellek import surumimza  # noqa: E402
from bellek.hosts.install import read_version  # noqa: E402


def git(depo: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(depo), *a], check=True, capture_output=True, text=True, encoding="utf-8").stdout.strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="imzalı sürüm etiketi oluştur (göndermez)")
    ap.add_argument("--anahtar", required=True, help="özel imza anahtarı")
    ap.add_argument("--depo", default=str(REPO), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    depo = Path(a.depo)
    if git(depo, "status", "--porcelain", "--untracked-files=no"):
        print("kaydedilmemiş değişiklik var; önce commit edin", file=sys.stderr)
        return 1
    surum = read_version(depo)
    etiket, sha = f"v{surum}", git(depo, "rev-parse", "HEAD")
    with tempfile.TemporaryDirectory(prefix="bellek-imza-") as t:
        f = Path(t) / "surum"
        f.write_bytes(surumimza.metin(etiket, sha))
        if subprocess.run(["ssh-keygen", "-Y", "sign", "-f", str(Path(a.anahtar).expanduser()), "-n", surumimza.ALAN,
                           str(f)]).returncode:
            print("imzalanamadı", file=sys.stderr)
            return 1
        ileti = f"Bellek {surum}\n\n{surumimza.satir(f.with_name('surum.sig').read_text(encoding='utf-8'))}\n"
    neden = surumimza.dogrula(surumimza.anahtarlar(depo / "bellek"), etiket, sha, ileti)
    if neden:
        print(f"etiket oluşturulmadı: {neden}", file=sys.stderr)
        return 1
    git(depo, "tag", "-a", etiket, sha, "-m", ileti)
    print(f"{etiket} imzalandı ({sha[:12]}). Göndermek: git push origin {etiket}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
