"""Uzak onay testleri için süreç içi sahte güven kaynağı ve sahte Telegram. Üründe karşılığı yoktur: ortam
değişkeniyle açılamaz, ağ kullanılmaz."""

import os
import re
from pathlib import Path
from unittest import mock

from bellek import uzakonay

TOKEN = "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"


def _sahte_root(betik: str, girdi: bytes = b"") -> None:
    p = Path(uzakonay.AYAR_YOLU)
    if betik == uzakonay._SIL:
        p.unlink()
        return
    p.write_bytes(girdi)
    p.chmod(0o640)


class SahteTelegram:
    """Motorun gönderdiği mesajları kaydeder; düğmelerdeki anahtarı ve kodu testin okumasına izin verir."""

    def __init__(self):
        self.mesajlar: list[dict] = []
        self.duzenlemeler: list[dict] = []
        self.basarisiz = False

    def gonder(self, token, sohbet, metin, dugmeler=None):
        assert token == TOKEN
        if self.basarisiz:
            return None
        self.mesajlar.append({"id": len(self.mesajlar) + 1, "sohbet": sohbet, "metin": metin,
                              "dugmeler": list(dugmeler or [])})
        return len(self.mesajlar)

    def duzenle(self, token, sohbet, mesaj_id, metin):
        self.duzenlemeler.append({"sohbet": sohbet, "id": mesaj_id, "metin": metin})
        return True

    def anahtar(self, istek_id: str, tur: str = "e") -> str:
        for m in reversed(self.mesajlar):
            for _, cb in m["dugmeler"]:
                p = cb.split("|")
                if p[0] == "uo2" and p[1] == istek_id and p[2] == tur:
                    return p[3]
        raise AssertionError("düğme yok")

    def kod(self) -> str:
        for m in reversed(self.mesajlar):
            k = re.search(r"Onay kodu: (\d{4})", m["metin"])
            if k:
                return k.group(1)
        raise AssertionError("kod mesajı yok")


def kur_ortam(test, d: Path) -> Path:
    """Ayarı, kuyruğu, root adımını ve Telegram'ı `d` altına/sahteye yönlendirir; test bitince geri alır.
    Kuyruk dizinini döndürür; sahte Telegram `test.tg`dir."""
    cfg, q = d / "cfg", d / "q"
    cfg.mkdir(mode=0o700)
    test.tg = SahteTelegram()
    for ad, deger in (("AYAR_YOLU", str(cfg / "uzak-onay.json")), ("AYAR_SAHIBI", os.getuid()),
                      ("_ilk_ad_alani", lambda: True), ("_ev", lambda: d / "ev"),
                      ("kuyruk_dizini", lambda: q), ("_root_calistir", _sahte_root),
                      ("_tg_gonder", test.tg.gonder), ("_tg_duzenle", test.tg.duzenle)):
        m = mock.patch.object(uzakonay, ad, deger)
        m.start()
        test.addCleanup(m.stop)
    return q
