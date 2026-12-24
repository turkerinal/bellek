"""Kayıt bırakmayan oturumun kendiliğinden yazılan özeti: değişen dosyalar + kullanıcının ilk ve son isteğinden alıntı.

Model çağrılmaz. Alıntı "o oturumda ne istenmişti" sorusuna elle aramada yanıt verir; bu özet mesajdan önceki
otomatik aramaya hiç girmez (`recall._eligible_sql`, mode="strict").

Gizlilik: özel blok çıkarılır, sonra mesajın TAMAMI taranır (kesmeden önce: sınırda bölünen sır desenini yitirir).
Bulgu olan mesajdan hiç alıntı alınmaz; maskeli alıntı da yazılmaz.
"""

from __future__ import annotations

from pathlib import Path

from . import secretscan, textnorm

REF_LIKE = "bellek-hook:%:session:%"
ILK_AZAMI, SON_AZAMI, DOSYA_AZAMI = 220, 110, 90
AYRAC = " · istek: "
ASGARI_TERIM = 3  # "tamam bunu yap" gibi kısa mesaj konuyu söylemez


def ref(host: str, key: str) -> str:
    return f"bellek-hook:{host}:session:{key}"


def _temiz(prompt: str) -> str:
    """Alıntıya uygun tek satırlık metin; uygun değilse ""."""
    t, _ = textnorm.strip_private(prompt)
    if secretscan.scan(t) or textnorm.is_ack_only(t) or len(textnorm.terms(t)) < ASGARI_TERIM:
        return ""
    return " ".join(t.split()).replace(str(Path.home()), "~")


def _kirp(t: str, n: int) -> str:
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0] + "…"


def alintilar(prompts: list[str], atla: tuple[str, ...] = ()) -> tuple[str, str]:
    """(ilk istek, son istek); bulunamayan ya da ilkiyle aynı olan "" döner. `atla`: bot iletilerinin önekleri."""
    uygun = [p for p in prompts if isinstance(p, str) and not p.startswith(atla)]
    # Baştan ve sondan ilk uygun mesajda durur: uzun oturumun bütün mesajları taranmaz.
    ilk = next(filter(None, map(_temiz, uygun)), "")
    son = next(filter(None, map(_temiz, reversed(uygun))), "")
    return _kirp(ilk, ILK_AZAMI), _kirp(son, SON_AZAMI) if son != ilk else ""


def kur(key: str, host: str, edits: list[str], prompts: list[str], atla: tuple[str, ...] = ()) -> tuple[str, str]:
    """Kaydın (metin, gövde) ikilisi. Alıntı metindedir: anlam araması yalnız metni gömer, gövdede kalınca oturum
    bulunmuyordu (S-193). Oturum kartı alıntıyı göstermez (`kart_metni`)."""
    shown = ", ".join(Path(e).name for e in edits[:5]) + (f" (+{len(edits) - 5})" if len(edits) > 5 else "")
    ilk, son = alintilar(prompts, atla)
    if ilk:
        shown = _kirp(shown, DOSYA_AZAMI)  # 500 karakterlik kayıt metninde alıntıya yer kalsın; tam liste gövdede
    text = f"Oturum {key} ({host}): {len(edits)} dosya değişti, hafıza kaydı yazılmadı — {shown}"
    text += (AYRAC + ilk if ilk else "") + (f" · son: {son}" if son else "")
    return text[:500], text + "\n\n## Dosyalar\n" + "\n".join(f"- {e}" for e in edits)


def kart_metni(text: str) -> tuple[str, bool]:
    """(alıntısız metin, alıntı çıkarıldı mı): kart kendiliğinden bağlama girer, alıntı yalnız elle aramada görünür."""
    bas, ayrac, _ = text.partition(AYRAC)
    return bas, bool(ayrac)
