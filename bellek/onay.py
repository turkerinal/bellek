"""Onaylanan GitHub kurulumunu ya da otomatik senkronu yapar (S-61).

S-165: onay tek yoldan alınır (`cli._onay_al`: kendi terminalinde soru, ajan oturumunda sohbete yazılan onay kodu ya da
Telegram). Eskiden ayrık süreçte süresiz bekleyen ayrı bir pencere ve durum dosyası (`.locks/onay.json`) vardı.
"""

from __future__ import annotations

from pathlib import Path

from . import vcs


class OnayError(RuntimeError):
    """Onaylanan iş yapılamadı."""


def _commit_policy(root: Path, now: str, mesaj: str) -> dict:
    pre = vcs.guarded_paths(root) if vcs.is_repo(root) else []
    return vcs.commit(root, now, mesaj, trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))


def perform(root: Path, now: str, istek: dict) -> dict:
    """Onaylanan işi yapar (ağ YALNIZ burada: `githubkur.kur`). Hata `OnayError`/KurError olarak yükselir."""
    from . import githubkur, senkron
    eylem = istek.get("eylem")
    if eylem == "github":
        return githubkur.kur(root, now, sahip=istek.get("sahip"), depo=istek.get("depo") or githubkur.VARSAYILAN_DEPO,
                             aciklama=istek.get("aciklama") or "", remote=istek.get("remote") or "origin")
    if eylem == "senkron":
        rem = istek.get("remote") or "origin"
        if not senkron.list_remotes(root):
            raise OnayError("uzak depo yok: önce `bellek github kur`")
        senkron.resolve_remote(root, rem)
        senkron.otomatik_yaz(root, True, rem)
        _commit_policy(root, now, "bellek: otomatik senkron açıldı (kullanıcı onayı)")
        return {"ok": True, "otomatik": True, "uzak": rem}
    raise OnayError(f"bilinmeyen onay eylemi: {eylem!r}")
