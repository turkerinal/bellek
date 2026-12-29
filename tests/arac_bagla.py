"""Hermetik PATH dizinine sistem aracı bağlama: gerçek claude/opencode sızmasın diye testler yalnız gerekeni bağlar."""
import os
import shlex
import shutil
from pathlib import Path

import tests

TEMEL = ("python3", "sh", "env", "git", "dirname")


def bagla(bindir: Path, ad: str, hedef: str | None) -> None:
    """`bindir/ad` → `hedef`. Araç yoksa ya da ad zaten varsa dokunmaz.

    Claude Code içinde PATH'teki git, `~/.claude` altındaki koruyucu sarmalayıcıdır. Oraya sembolik bağ, bağın içinden
    yazılabileceği için ev korumasına (`tests._cit`) takılır; bu durumda hedefi yalnız çalıştıran betik yazılır."""
    yol = Path(bindir) / ad
    if not hedef or os.path.lexists(yol):
        return
    hedef = os.path.abspath(hedef)
    if any(hedef.startswith(k + os.sep) for k in tests._KORUNAN):
        yol.write_text(f'#!/bin/sh\nexec {shlex.quote(hedef)} "$@"\n', encoding="utf-8", newline="")
        yol.chmod(0o755)
    else:
        yol.symlink_to(hedef)


def temel_araclar(bindir: Path, **ozel: str) -> None:
    """TEMEL araçları bağlar; `ozel` PATH aramasının yerine geçen hedeflerdir (ör. python3=sys.executable)."""
    for ad in TEMEL:
        bagla(bindir, ad, ozel.get(ad) or shutil.which(ad))
