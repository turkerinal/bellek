"""Uzak onay testleri için süreç içi sahte güven kaynağı. Üründe karşılığı yoktur: ortam değişkeniyle açılamaz."""

import os
from pathlib import Path
from unittest import mock

from bellek import uzakonay


def _sahte_root(betik: str, girdi: bytes = b"") -> None:
    p = Path(uzakonay.AYAR_YOLU)
    if betik == uzakonay._SIL:
        p.unlink()
        return
    p.write_bytes(girdi)
    p.chmod(0o640)


def kur_ortam(test, d: Path) -> Path:
    """Ayarı, kuyruğu ve root adımını `d` altına yönlendirir; test bitince geri alır. Kuyruk dizinini döndürür."""
    cfg, q = d / "cfg", d / "q"
    cfg.mkdir(mode=0o700)
    for ad, deger in (("AYAR_YOLU", str(cfg / "uzak-onay.json")), ("AYAR_SAHIBI", os.getuid()),
                      ("_ilk_ad_alani", lambda: True), ("_ev", lambda: d / "ev"),
                      ("kuyruk_dizini", lambda: q), ("_root_calistir", _sahte_root)):
        m = mock.patch.object(uzakonay, ad, deger)
        m.start()
        test.addCleanup(m.stop)
    return q
