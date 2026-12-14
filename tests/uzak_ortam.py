"""Uzak onay testleri için süreç içi sahte güven kaynağı ve sahte Telegram. Üründe karşılığı yoktur: ortam
değişkeniyle açılamaz, ağ kullanılmaz."""

import json
import os
import subprocess
import time
from pathlib import Path
from unittest import mock

from bellek import pin, uzakonay

TOKEN = "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
DOGRU_PIN = "482915"


def pin_kur(test, calistir: bool = False, dogru: str = DOGRU_PIN) -> None:
    """Süreç içi sahte PIN yardımcısı (root yok). Çalıştırılan root argv'leri `test.pin_cagrilari`nda."""
    test.pin_cagrilari = []

    def cagir(op, istek=None, **kw):
        if op == "durum":
            v = {"kurulu": True, "calistir": calistir, "bekle_sn": 0}
        elif op == "dogrula":
            v = {"sonuc": "dogru"} if istek["pin"] == dogru else {"sonuc": "yanlis", "kalan": 4}
        else:
            if not calistir or istek["pin"] != dogru:
                return subprocess.CompletedProcess([], 97)
            test.pin_cagrilari.append(istek["argv"])
            return subprocess.CompletedProcess([], 0)
        return subprocess.CompletedProcess([], 0, stdout=json.dumps(v).encode())
    # `_dokumu_kapat` gerçek süreçte geri alınamaz: test süreci kendi /proc'unu okuyamaz olurdu (test_pin alt süreçte sınar).
    for ad, yeni in (("_cagir", cagir), ("_dokumu_kapat", lambda: None)):
        m = mock.patch.object(pin, ad, yeni)
        m.start()
        test.addCleanup(m.stop)


def _sahte_root(betik: str, girdi: bytes = b"") -> None:
    p = Path(uzakonay.AYAR_YOLU)
    if betik == uzakonay._SIL:
        p.unlink()
        return
    p.write_bytes(girdi)
    p.chmod(0o640)


class SahteTelegram:
    """Motorun gönderdiği mesajları kaydeder; düğmelerdeki anahtarı ve tuşları testin okumasına izin verir."""

    def __init__(self):
        self.mesajlar: list[dict] = []
        self.duzenlemeler: list[dict] = []
        self.basarisiz = False

    def gonder(self, token, sohbet, metin, dugmeler=None):
        assert token == TOKEN
        if self.basarisiz:
            return None
        self.mesajlar.append({"id": len(self.mesajlar) + 1, "sohbet": sohbet, "metin": metin,
                              "dugmeler": [d for x in dugmeler or [] for d in (x if isinstance(x, list) else [x])]})
        return len(self.mesajlar)

    def duzenle(self, token, sohbet, mesaj_id, metin):
        self.duzenlemeler.append({"sohbet": sohbet, "id": mesaj_id, "metin": metin})
        return True

    def anahtar(self, istek_id: str, tur: str = "e") -> str:
        son = time.time() + 5  # istek dosyası mesajdan önce görünür: düğme bir an sonra gelir
        while True:
            for m in reversed(list(self.mesajlar)):
                for etiket, cb in m["dugmeler"]:
                    p = cb.split("|")
                    if etiket in ("✅ Onayla", "❌ Reddet") and p[0] == "uo2" and p[1] == istek_id and p[2] == tur:
                        return p[3]
            if time.time() > son:
                break
            time.sleep(0.01)
        raise AssertionError("düğme yok")

    def tuslar(self, girilen: str) -> list[str]:
        """Son tuş takımında `girilen` rakamlarına ve Tamam'a karşılık gelen opak anahtarlar."""
        m = next((m for m in reversed(self.mesajlar) if any(e == "✅ Tamam" for e, _ in m["dugmeler"])), None)
        assert m, "tuş takımı yok"
        harita = {e: cb.split("|")[3] for e, cb in m["dugmeler"]}
        return [harita[c] for c in girilen] + [harita["✅ Tamam"]]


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
