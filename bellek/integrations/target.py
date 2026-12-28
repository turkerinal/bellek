"""Senkronizasyon hedefini sabitleme ve doğrulama."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from .. import vcs
from .transport import SyncError, _config_hazards, _net_env, _slug_of, is_network_url, mask_url


# ---------------------------------------------------------------- gönderim hedefi (S-151)
# Kasanın gönderildiği depo İLK gönderimde sabitlenir. Her gönderimden önce git'in GERÇEKTEN gideceği adres (insteadOf
# ve pushInsteadOf uygulanmış, gönderimle aynı ortamda) bu sabitle karşılaştırılır; farklıysa gönderim soru sormadan
# REDDEDİLİR ve nedeni yazılır. Sabit `.git/` altındadır: korumalı yol (ajan yazamaz, düzeyi PIN değil yasak),
# commit'lenmez (geçmiş geri alınarak eskiye dönmez), `git clean` silmez. Değiştirmek yalnız kullanıcının kendi
# terminalinden: `bellek sync hedef --sabitle` ya da `bellek git remote <adres>` (eski sabiti siler).
HEDEF_DOSYA = "bellek-senkron-hedef.json"
_YONLENDIREN_CFG = re.compile(r"^core\.(sshcommand|gitproxy)$", re.I)


def _git_dizini(root: Path) -> Path | None:
    g = Path(root) / ".git"
    if g.is_dir():
        return g
    r = vcs._git(root, "rev-parse", "--absolute-git-dir")
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def hedef_yolu(root: Path) -> Path | None:
    g = _git_dizini(root)
    return g / HEDEF_DOSYA if g is not None else None


def hedef_oku(root: Path) -> dict | None:
    """Sabitlenmiş hedef: dict, yoksa None. Dosya var ama okunamıyor/bozuk: `{"bozuk": True}` (gönderim REDDEDİLİR;
    bozuk dosya ilk gönderim sayılıp yeniden sabitlenmez)."""
    p = hedef_yolu(root)
    if p is None or not p.exists():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"bozuk": True}
    return v if isinstance(v, dict) and isinstance(v.get("slug"), str) and v["slug"] else {"bozuk": True}


def hedef_yaz(root: Path, slug: str, now: str, kaynak: str) -> dict:
    p = hedef_yolu(root)
    if p is None:
        raise SyncError("git dizini bulunamadı; gönderim hedefi sabitlenemedi")
    v = {"slug": slug, "ts": now, "kaynak": kaynak}
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(v, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="")
    os.replace(tmp, p)
    return v


def hedef_sil(root: Path) -> bool:
    p = hedef_yolu(root)
    if p is None or not p.exists():
        return False
    p.unlink()
    return True


def _git_cikti(root: Path, *args: str, env: dict) -> list[str] | None:
    try:
        r = subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), *args], cwd=str(root), env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return [x.strip() for x in r.stdout.splitlines() if x.strip()] if r.returncode == 0 else None


def etkin_hedef(root: Path, rem: str) -> dict:
    """Gönderimin gerçekten gideceği yer, gönderimle AYNI ortamda git'e sorulur (`remote get-url --push --all`
    insteadOf/pushInsteadOf'u uygular). `yazili`: kasanın kendi `.git/config`indeki adres (yönlendirme uygulanmamış).
    Dönüş: {urls, slug (tek hedef; birden çoksa None), yazili_slug, yerel (hiçbiri ağda değil), yonlendiren
    (kasa yapılandırmasındaki komut çalıştıran ssh/vekil ayarları)}."""
    root = Path(root)
    urls = _git_cikti(root, "remote", "get-url", "--push", "--all", rem, env=_net_env(root)) or []
    yazili = (_git_cikti(root, "config", "--local", "--get-all", f"remote.{rem}.pushurl", env=vcs._env())
              or _git_cikti(root, "config", "--local", "--get-all", f"remote.{rem}.url", env=vcs._env()) or [])
    ag = [u for u in urls if is_network_url(u)]
    slugs = sorted({_slug_of(u) for u in ag})
    yz = sorted({_slug_of(u) for u in yazili if is_network_url(u)})
    yon = [k for k in _config_hazards(root) if _YONLENDIREN_CFG.match(k)]
    return {"urls": [mask_url(u) for u in urls], "url": urls[0] if len(urls) == 1 else None,
            "slug": slugs[0] if len(slugs) == 1 else None, "slugs": slugs,
            "yazili_slug": yz[0] if len(yz) == 1 else None, "yerel": bool(urls) and not ag and not yz,
            "karisik": bool(ag) and len(ag) < len(urls), "yonlendiren": yon}


def _hedef_ipucu() -> str:
    return ("hedefi sen değiştirdiysen kendi terminalinde `./bellek sync hedef --sabitle` çalıştır "
            "(ajan oturumundan çalışmaz)")


def hedef_denetimi(root: Path, rem: str, now: str) -> dict:
    """Gönderimden hemen önce: git'in gideceği depo sabitlenmiş depo mu? `ok` False ise gönderim YAPILMAZ, soru
    sorulmaz; `neden` kullanıcıya yazılır. Sabit yoksa (ilk gönderim) yalnız kasa yapılandırmasındaki adres ile
    gerçekten gidilecek adres aynı depoysa sabitlenir."""
    e = etkin_hedef(root, rem)
    if e["yonlendiren"]:
        return {"ok": False, **e, "neden": f"kasa deposunda gönderimi başka komuta yönlendirebilen git ayarı var "
                f"({', '.join(e['yonlendiren'][:3])}); kaldır: `git -C <kasa> config --unset <anahtar>`"}
    if not e["urls"]:
        return {"ok": False, **e, "neden": f"'{rem}' uzağının gönderim adresi okunamadı"}
    if e["yerel"]:
        return {"ok": True, **e, "sabit": None}
    if e.get("karisik"):
        return {"ok": False, **e, "neden": "gönderim hem ağ hem yerel hedefe gidiyor; kasa tek bir private depoya gönderilir"}
    if not e["slugs"]:
        return {"ok": False, **e, "neden": f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) başka bir yere "
                "yönlendiriliyor (git `insteadOf` ayarı); gönderilmedi"}
    if e["slug"] is None:
        return {"ok": False, **e, "neden": "gönderim birden çok depoya gidiyor (" + ", ".join(e["slugs"][:3]) +
                "); kasa tek bir private depoya gönderilir"}
    sabit = hedef_oku(root)
    if sabit is not None and sabit.get("bozuk"):
        return {"ok": False, **e, "sabit": None, "neden": "sabitlenmiş gönderim hedefi okunamıyor (dosya bozuk ya da "
                "değiştirilmiş); " + _hedef_ipucu()}
    if sabit is None:
        if e["yazili_slug"] != e["slug"]:
            return {"ok": False, **e, "sabit": None, "neden": f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) "
                    f"başka bir depoya ({e['slug']}) yönlendiriliyor (git `insteadOf` ayarı); gönderilmedi"}
        sabit = hedef_yaz(root, e["slug"], now, "ilk_gonderim")
        return {"ok": True, **e, "sabit": sabit, "yeni_sabit": True}
    if sabit["slug"] != e["slug"]:
        return {"ok": False, **e, "sabit": sabit, "neden": f"gönderim hedefi değişmiş: sabit depo {sabit['slug']}, "
                f"şimdiki {e['slug']}; gönderilmedi. " + _hedef_ipucu()}
    return {"ok": True, **e, "sabit": sabit}


def hedef_sabitle(root: Path, rem: str, now: str) -> dict:
    """`bellek sync hedef --sabitle` (yalnız insan): şimdiki hedefi sabitler. Yönlendirme varsa reddeder."""
    e = etkin_hedef(root, rem)
    if e["yonlendiren"]:
        raise SyncError(f"kasa deposunda gönderimi yönlendirebilen git ayarı var ({', '.join(e['yonlendiren'][:3])}); "
                        "önce kaldır")
    if e["yerel"] or not e["urls"]:
        raise SyncError(f"'{rem}' ağdaki bir depoyu göstermiyor; sabitlenecek hedef yok")
    if e["slug"] is None:
        raise SyncError("gönderim birden çok depoya gidiyor; tek adres bırak")
    if e["yazili_slug"] != e["slug"]:
        raise SyncError(f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) başka bir depoya ({e['slug']}) "
                        "yönlendiriliyor (git `insteadOf` ayarı); önce o ayarı kaldır")
    return {**e, "sabit": hedef_yaz(root, e["slug"], now, "kullanici")}
