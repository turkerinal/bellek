"""GitHub erişimi (S-61): kimlik tespiti, private depo kurma/doğrulama, klonlama.

Ağ YALNIZ burada ve `senkron.py`de (git alt süreçleri) bulunur; yazma yolu (vault/gate/index)
bu modülü import etmez (D2). Bu modül karar vermez, politika yazmaz, günlük tutmaz.

Kimlik:
- Önce `gh` CLI (mutlak yol `shutil.which` ile). `gh auth status` başarılıysa kimlik hazırdır ve
  git kimlik bilgisi yardımcısı (`gh auth git-credential`) zaten küresel ayardadır.
- Yoksa `GITHUB_TOKEN` / `GH_TOKEN` ortam değişkeni: REST çağrıları `api.github.com`'a gider. Belirteç
  HİÇBİR yere yazılmaz: ne vault'a, ne depo yerel git ayarına, ne komut satırına (süreç listesine düşer).
  Klonda belirteç yalnız geçici bir `GIT_ASKPASS` betiğinin ortamından okunur ve iş bitince silinir.

Bu modül YAPMAZ: push etmez, uzak adres yazmaz (`senkron.set_remote`), onay istemez (CLI/yetki).
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request
from contextlib import contextmanager
from pathlib import Path
from . import _io

API = "https://api.github.com"
TIMEOUT = 20  # sn: tek HTTP/gh çağrısı
_UA = "bellek"
_ENV_HIDE = ("GITHUB_TOKEN", "GH_TOKEN")  # alt sürece geçmez: sır süreç ortamında dolaşmasın
# Sahip/depo adı: GitHub kuralları (harf, rakam, `_`, `-`, `.`); en çok 100 karakter.
_SLUG_PART = re.compile(r"[A-Za-z0-9_.-]{1,100}")
_URL_FORMS = (
    re.compile(r"^(?:https?|git)://(?:[^@/]+@)?(?:www\.)?github\.com(?::\d+)?/([^/]+)/([^/]+?)(?:\.git)?/?(?:[?#].*)?$", re.I),
    re.compile(r"^ssh://(?:[^@/]+@)?(?:ssh\.)?github\.com(?::\d+)?/([^/]+)/([^/]+?)(?:\.git)?/?$", re.I),
    re.compile(r"^(?:[^@/]+@)?(?:ssh\.)?github\.com:([^/]+)/([^/]+?)(?:\.git)?/?$", re.I),
)


class GithubError(RuntimeError):
    """GitHub erişimi başarısız: ileti kullanıcıya gösterilir; sır içermez."""


def _scrub(text: str) -> str:
    """İletiden belirteç değerini siler (hata metni ortama sızmasın)."""
    out = str(text)
    # Tanımlı OLAN her belirteç silinir: GITHUB_TOKEN ve GH_TOKEN ayrı değerler taşıyabilir; yalnız `token()`'ın
    # seçtiği silinirse öteki hata metninde açık kalırdı.
    # Uzun değer önce: biri ötekinin parçasıysa kısası önce silinince uzununun kalanı açıkta kalırdı.
    for t in sorted({(os.environ.get(k) or "").strip() for k in _ENV_HIDE} - {""}, key=len, reverse=True):
        out = out.replace(t, "***")
    return out[:400]  # önce sil, sonra kes: sınırda öneki sızmasın (B-10)


def gh() -> str | None:
    """`gh` CLI'ın mutlak yolu (PATH'e konan sahte araç çağrılmaz diye tam yol kullanılır)."""
    return shutil.which("gh")


def token() -> str | None:
    for k in _ENV_HIDE:
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    return None


def _env() -> dict:
    """Alt süreç ortamı: belirteç gizlenir, istem kapatılır (asılı kalan soru yok)."""
    e = {k: v for k, v in os.environ.items() if k not in _ENV_HIDE}
    e.update({"GIT_TERMINAL_PROMPT": "0", "GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1"})
    return e


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=kw.pop("timeout", TIMEOUT), stdin=subprocess.DEVNULL,
                              env=kw.pop("env", None) or _env(), **kw)
    except subprocess.TimeoutExpired:
        raise GithubError(f"komut zaman aşımına uğradı: {Path(cmd[0]).name}") from None
    except OSError as e:
        raise GithubError(f"komut çalıştırılamadı ({Path(cmd[0]).name}): {type(e).__name__}") from None


class _Http(Exception):
    def __init__(self, code: int, body: str = ""):
        self.code, self.body = code, body
        super().__init__(f"HTTP {code}")


def _rest(method: str, path: str, body: dict | None = None) -> dict:
    """REST çağrısı; belirteç yalnız başlıkta. Hata `_Http` (kod) ya da GithubError (ağ)."""
    t = token()
    if not t:
        raise GithubError("GITHUB_TOKEN/GH_TOKEN tanımlı değil")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method,
                                 headers={"Authorization": f"Bearer {t}", "Accept": "application/vnd.github+json",
                                          "User-Agent": _UA, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:  # noqa: S310 — sabit https adresi
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise _Http(e.code, _scrub(getattr(e, "reason", ""))) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        raise GithubError(f"ağ hatası: {type(e).__name__}") from None
    try:
        out = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise GithubError("GitHub yanıtı çözülemedi") from None
    return out if isinstance(out, dict) else {}


def _gh_json(g: str, *args: str) -> dict | None:
    r = _run([g, *args])
    if r.returncode != 0:
        return None
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return None
    return out if isinstance(out, dict) else None


def _gh_login(g: str) -> str | None:
    r = _run([g, "api", "user", "--jq", ".login"])
    name = r.stdout.strip() if r.returncode == 0 else ""
    return name if name and _SLUG_PART.fullmatch(name) else None


def auth() -> dict:
    """{"ok", "yontem": "gh"|"token"|None, "kullanici", "hata"}. Ağ yalnız token yolunda."""
    g = gh()
    if g:
        try:
            r = _run([g, "auth", "status"])
        except GithubError as e:
            r = None
            err = str(e)
        else:
            err = ""
        if r is not None and r.returncode == 0:
            return {"ok": True, "yontem": "gh", "gh": g, "kullanici": _gh_login(g), "hata": None}
        err = err or _scrub((r.stderr or r.stdout) if r is not None else "")
    else:
        err = "gh kurulu değil"
    if token():
        try:
            me = _rest("GET", "/user")
        except _Http as e:
            return {"ok": False, "yontem": "token", "kullanici": None,
                    "hata": f"belirteç reddedildi (HTTP {e.code})"}
        except GithubError as e:
            return {"ok": False, "yontem": "token", "kullanici": None, "hata": str(e)}
        login = me.get("login")
        return {"ok": True, "yontem": "token", "kullanici": login if isinstance(login, str) else None, "hata": None}
    return {"ok": False, "yontem": None, "kullanici": None, "hata": err}


def remote_slug(url: str | None) -> str | None:
    """GitHub uzak adresinden `sahip/depo`; GitHub değilse (yerel yol, file://) None."""
    if not isinstance(url, str) or not url.strip():
        return None
    for rx in _URL_FORMS:
        m = rx.match(url.strip())
        if m:
            owner, repo = m.group(1), m.group(2)
            if all(_SLUG_PART.fullmatch(p) and p not in (".", "..") for p in (owner, repo)):
                return f"{owner}/{repo}"
    return None


def split_slug(slug: str) -> tuple[str, str]:
    """`sahip/depo` → (sahip, depo); biçim bozuksa GithubError."""
    parts = (slug or "").strip().strip("/").split("/")
    if len(parts) != 2 or not all(_SLUG_PART.fullmatch(p) and p not in (".", "..") for p in parts):
        raise GithubError(f"geçersiz depo adı: {slug!r} (biçim: sahip/depo)")
    return parts[0], parts[1]


def _use_gh() -> str | None:
    """Depo işlerinde kullanılacak `gh`: kurulu VE kimlikli. `gh` kurulu ama kimliksizse (GH_TOKEN alt sürece verilmez)
    ve belirteç varsa REST yoluna düşülür; yoksa özel depo "yok" (404) sanılırdı (B-4)."""
    g = gh()
    if not g or not token():
        return g
    try:
        return g if _run([g, "auth", "status"]).returncode == 0 else None
    except GithubError:
        return None


def repo_state(sahip: str, depo: str) -> dict:
    """Uzak deponun durumu: {"durum": "var"|"yok"|"bilinmiyor", "private": bool|None, "boyut": int}.

    "yok" yalnız GitHub'un 404'ünde söylenir; ağ hatası "bilinmiyor"dur (var olan depoyu yok sanıp
    yeniden kurmaya çalışmak tehlikelidir)."""
    sahip, depo = split_slug(f"{sahip}/{depo}")
    out = {"durum": "bilinmiyor", "private": None, "boyut": 0}
    g = _use_gh()
    if g:
        r = _run([g, "api", f"repos/{sahip}/{depo}"])
        if r.returncode == 0:
            try:
                info = json.loads(r.stdout)
            except ValueError:
                return out
            if not isinstance(info, dict):
                return out
            return _state_of(info)
        txt = f"{r.stderr} {r.stdout}"
        if "HTTP 404" in txt or "Not Found" in txt:
            out["durum"] = "yok"
        return out
    try:
        info = _rest("GET", f"/repos/{sahip}/{depo}")
    except _Http as e:
        if e.code == 404:
            out["durum"] = "yok"
        return out
    except GithubError:
        return out
    return _state_of(info)


def _state_of(info: dict) -> dict:
    private = info.get("private")
    size = info.get("size")
    return {"durum": "var", "private": private if isinstance(private, bool) else None,
            "boyut": int(size) if isinstance(size, int) else 0,
            "dolu": bool((isinstance(size, int) and size > 0) or info.get("pushed_at"))}


def repo_is_private(sahip: str, depo: str) -> bool | None:
    """Depo private mı? Depo yoksa/ağ hatasında None (bilinmiyor); asla tahmin etmez."""
    st = repo_state(sahip, depo)
    return st["private"] if st["durum"] == "var" else None


def create_private_repo(sahip: str, depo: str, aciklama: str = "") -> dict:
    """PRIVATE depo kurar (yalnız kurar; sahipliği/private'lığı çağıran doğrular)."""
    sahip, depo = split_slug(f"{sahip}/{depo}")
    aciklama = (aciklama or "bellek vault (private)").strip()[:350]
    g = _use_gh()
    if g:
        r = _run([g, "repo", "create", f"{sahip}/{depo}", "--private", "--description", aciklama])
        if r.returncode != 0:
            raise GithubError(f"depo kurulamadı: {_scrub(r.stderr or r.stdout)}")
        return {"yontem": "gh", "depo": f"{sahip}/{depo}"}
    t = token()
    if not t:
        raise GithubError("GitHub kimliği yok (`gh auth login` ya da GITHUB_TOKEN)")
    try:
        me = _rest("GET", "/user")
    except (_Http, GithubError) as e:
        raise GithubError(f"kimlik doğrulanamadı: {e}") from None
    body = {"name": depo, "private": True, "description": aciklama, "auto_init": False}
    path = "/user/repos" if str(me.get("login")).lower() == sahip.lower() else f"/orgs/{sahip}/repos"
    try:
        _rest("POST", path, body)
    except _Http as e:
        raise GithubError(f"depo kurulamadı (HTTP {e.code})") from None
    except GithubError as e:
        raise GithubError(f"depo kurulamadı: {e}") from None
    return {"yontem": "token", "depo": f"{sahip}/{depo}"}


def clone_url(sahip: str, depo: str) -> str:
    """Klon adresi: `gh` SSH protokolü seçtiyse SSH, yoksa HTTPS (kimlik yardımcısı gh'dedir)."""
    sahip, depo = split_slug(f"{sahip}/{depo}")
    g = gh()
    if g:
        r = _run([g, "config", "get", "git_protocol"])
        if r.returncode == 0 and r.stdout.strip().lower() == "ssh":
            return f"git@github.com:{sahip}/{depo}.git"
    return f"https://github.com/{sahip}/{depo}.git"


@contextmanager
def _askpass():
    """Belirteçli klon için geçici `GIT_ASKPASS`: sır yalnız ortamda, dosyada yalnız betik."""
    t = token()
    if not t:
        yield {}
        return
    d = Path(tempfile.mkdtemp(prefix="bellek-gh-"))
    try:
        p = d / "askpass.sh"
        p.write_text('#!/bin/sh\nprintf \'%s\\n\' "$BELLEK_GH_TOKEN"\n', encoding="utf-8", newline="")
        p.chmod(0o700)
        env = _env()
        env.update({"GIT_ASKPASS": str(p), "BELLEK_GH_TOKEN": t, "GIT_TERMINAL_PROMPT": "0"})
        yield env
    finally:
        _io.rmtree(d, ignore_errors=True)


def clone(slug: str, hedef: Path) -> dict:
    """`sahip/depo`yu hedefe klonlar (yalnız okuma; push yok). Hedef var ve doluysa reddeder."""
    sahip, depo = split_slug(slug)
    hedef = Path(hedef).expanduser()
    if hedef.exists() and (not hedef.is_dir() or any(hedef.iterdir())):
        raise GithubError(f"hedef klasör dolu ya da dizin değil: {hedef} — boş bir yol ver")
    arg = f"./{hedef}" if str(hedef).startswith("-") else str(hedef)  # seçenek sanılmasın (B-18)
    g = _use_gh()
    if g:
        r = _run([g, "repo", "clone", f"{sahip}/{depo}", arg], timeout=300)
        if r.returncode != 0:
            raise GithubError(f"klon başarısız: {_scrub(r.stderr or r.stdout)}")
        return {"yontem": "gh", "hedef": str(hedef), "url": clone_url(sahip, depo)}
    if not token():
        raise GithubError("klon için GitHub kimliği yok (`gh auth login` ya da GITHUB_TOKEN)")
    with _askpass() as env:
        r = _run(["git", "clone", "--", f"https://github.com/{sahip}/{depo}.git", arg], env=env, timeout=300)
    if r.returncode != 0:
        raise GithubError(f"klon başarısız: {_scrub(r.stderr or r.stdout)}")
    return {"yontem": "token", "hedef": str(hedef), "url": f"https://github.com/{sahip}/{depo}.git"}


# ---------------------------------------------------------------- hata raporu (S-100)

MAX_URL = 7000  # GitHub ön doldurulmuş issue bağlantısı ~8 KB'ta kesilir


def issue_url(baslik: str, govde: str) -> str:
    """S-100: önceden doldurulmuş issue bağlantısı; issue'yu kullanıcı tarayıcıda kendisi gönderir."""
    import urllib.parse
    from . import hatarapor
    base = f"https://github.com/{hatarapor.depo()}/issues/new?"
    baslik = baslik[:200]

    def kur(n: int) -> str:
        g = govde if n >= len(govde) else govde[:n] + ("\n```" if govde[:n].count("```") % 2 else "") + "\n…"
        return base + urllib.parse.urlencode({"title": baslik, "body": g, "labels": "bug"})
    if len(kur(len(govde))) <= MAX_URL:
        return kur(len(govde))
    lo, hi = 0, len(govde)  # sığan en uzun gövde (UTF-8 kodlaması karakter başına 3-9 bayt)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        lo, hi = (mid, hi) if len(kur(mid)) <= MAX_URL else (lo, mid - 1)
    return kur(lo)


def mevcut_issue(hid: str, timeout: float = 4.0) -> str | None:
    """Aynı parmak izli açık/kapalı issue (anonim, salt okunur arama; yalnız parmak izi gider). Çevrimdışı,
    özel depo ya da hız sınırı: None."""
    import urllib.parse
    import urllib.request
    from . import hatarapor
    if not isinstance(hid, str) or not hatarapor.KIMLIK.fullmatch(hid):
        return None  # yalnız biçimli parmak izi ağa gider (bozuk kayıt alanı değil)
    q = urllib.parse.quote(f'"{hid}" repo:{hatarapor.depo()} is:issue')
    req = urllib.request.Request(f"https://api.github.com/search/issues?q={q}&per_page=1",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "bellek"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 — sabit https adresi
            items = json.loads(resp.read(1 << 16).decode("utf-8")).get("items") or []
        url = items[0].get("html_url") if isinstance(items, list) and items and isinstance(items[0], dict) else None
    except Exception:  # noqa: BLE001
        return None
    return url if isinstance(url, str) and url.startswith("https://github.com/") else None
