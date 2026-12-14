"""Uzak onay (S-142) için en küçük Telegram Bot API istemcisi: mesaj gönder, düzenle.

Motor onay mesajını yönlendiriciye bırakmadan KENDİSİ gönderir: onayı taşıyan anahtar yalnız düğmenin
`callback_data`sında durur, hiçbir dosyaya ya da sokete yazılmaz (aynı kullanıcıyla çalışan ajan kuyruğu ve
soketi görebilir, Telegram'daki düğmeyi göremez). Yalnız `sendMessage` ve `editMessageText` çağrılır;
`getUpdates` hiç çağrılmaz (güncellemeleri yönlendirici okur, çakışma olmaz).

Token hiçbir hata iletisine, günlüğe ya da çıktıya yazılmaz. Ağ hatası onay akışını bozmaz: çağıran sonucu
(mesaj kimliği ya da None) kendisi değerlendirir.
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request

API = "https://api.telegram.org"
TOKEN_RE = re.compile(r"\d{3,20}:[A-Za-z0-9_-]{20,100}")
ZAMAN_ASIMI = 10.0
_YANIT_AZAMI = 256 * 1024


def token_gecerli(token) -> bool:
    return isinstance(token, str) and TOKEN_RE.fullmatch(token) is not None


def _cagir(token: str, yontem: str, govde: dict, zaman_asimi: float) -> dict | None:
    if not token_gecerli(token) or not re.fullmatch(r"[A-Za-z]+", yontem):
        return None
    istek = urllib.request.Request(f"{API}/bot{token}/{yontem}", data=json.dumps(govde).encode("utf-8"),
                                   headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(istek, timeout=zaman_asimi) as y:  # noqa: S310 — sabit https adresi
            veri = json.loads(y.read(_YANIT_AZAMI).decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(veri, dict) or veri.get("ok") is not True:
        return None
    sonuc = veri.get("result")
    return sonuc if isinstance(sonuc, dict) else None


def gonder(token: str, sohbet: int, metin: str, dugmeler: list | None = None,
           zaman_asimi: float = ZAMAN_ASIMI) -> int | None:
    """Düz metin mesaj gönderir (biçimlendirme yok). `dugmeler`: tek satır [(etiket, callback_data)] ya da satır
    listesi. Sınırı aşan metin KESİLMEZ: gönderilmez (None). Mesaj iletmeye ve kopyalamaya kapalıdır. Mesaj kimliği
    ya da None."""
    if len(metin) > 4096:
        return None
    govde: dict = {"chat_id": int(sohbet), "text": metin, "disable_web_page_preview": True, "protect_content": True}
    if dugmeler:
        satirlar = dugmeler if isinstance(dugmeler[0], list) else [dugmeler]
        govde["reply_markup"] = {"inline_keyboard": [[{"text": e, "callback_data": c} for e, c in st] for st in satirlar]}
    sonuc = _cagir(token, "sendMessage", govde, zaman_asimi)
    mid = (sonuc or {}).get("message_id")
    return mid if isinstance(mid, int) and not isinstance(mid, bool) else None


def duzenle(token: str, sohbet: int, mesaj_id: int, metin: str, zaman_asimi: float = 5.0) -> bool:
    """Mesajın metnini değiştirir ve düğmelerini kaldırır."""
    govde = {"chat_id": int(sohbet), "message_id": int(mesaj_id), "text": metin[-4096:],
             "reply_markup": {"inline_keyboard": []}}
    return _cagir(token, "editMessageText", govde, zaman_asimi) is not None
