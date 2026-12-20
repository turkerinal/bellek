"""Git uzak adresleri, kimlik bilgilerini maskeleme ve adres çözümleme."""

from __future__ import annotations

import os
import re
from pathlib import Path

from .. import vcs


# Uzak adres şemaları: yalnız veri taşıyan protokoller. `ext::` gibi taşıyıcılar komut çalıştırır.
# scp biçimi (`kullanici@makine:yol`): kullanıcı ve makine `-` ile başlayamaz (ssh'a seçenek olarak geçerdi,
# CVE-2017-1000117 sınıfı); makine boşluk ya da `/` içeremez.
_URL_OK = re.compile(r"^(https?://|ssh://|git://|file://|[A-Za-z0-9._][A-Za-z0-9._-]*@[^:/\s-][^:/\s]*:|/|\.\.?/|~/)")
# Windows yerel yolu: sürücü harfi (C:\ ya da C:/), UNC (\\sunucu\pay) ya da .\ / ..\ . POSIX'te kabul edilmez:
# orada `C:\x` git'e scp biçimli ssh adresi gibi görünür.
_URL_OK_NT = re.compile(r"^([A-Za-z]:[\\/]|\\\\[^\\/]+[\\/]|\.\.?\\)")


def url_ok(url: str, nt: bool | None = None) -> bool:
    """Uzak adres güvenli bir taşıyıcı mı (ext::/fd:: gibi komut çalıştıranlar hayır)?"""
    if _URL_OK.match(url):
        return True
    return bool((os.name == "nt" if nt is None else nt) and _URL_OK_NT.match(url))


_DRIVER_CFG = re.compile(r"^(merge\..*\.(driver|name)|core\.(sshcommand|gitproxy)|credential\..*)$", re.I)


class SyncError(RuntimeError):
    """Senkron reddedildi/başarısız: ileti kullanıcıya olduğu gibi gösterilir."""


_CRED = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)([^/@]+)@")


def mask_url(url: str | None) -> str | None:
    """Adres içindeki kimlik bilgisini (`kullanici:parola@`, `belirtec@`) gösterimden siler; ssh `git@` kalır."""
    if not isinstance(url, str):
        return url
    m = _CRED.match(url)
    if not m or (m.group(1).lower() in ("ssh://", "git://") and ":" not in m.group(2)):
        return url
    return m.group(1) + "***@" + url[m.end():]


def _net_env(root: Path | None = None) -> dict:
    """Ağa çıkan git çağrılarının ortamı: terminal/anahtarlık istemi kapalı. Kilitli bir anahtarlıkta
    kimlik yardımcısı (gh, GCM) kullanıcıdan yanıt bekleyip asılı kalabilir: GIT_TERMINAL_PROMPT=0,
    GCM_INTERACTIVE=never."""
    return {**vcs._net_env(root, kasa=True), "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _config_hazards(root: Path) -> list[str]:
    """Senkronun çağıracağı ağ komutlarını ele geçirebilecek YEREL ayarlar (komut çalıştırır)."""
    r = vcs._git(root, "config", "--local", "--name-only", "--get-regexp", _DRIVER_CFG.pattern)
    if r.returncode != 0:
        return []
    return [k for k in dict.fromkeys(r.stdout.split()) if _DRIVER_CFG.match(k)]


_NET_URL = re.compile(r"^(?:https?|ssh|git)://", re.I)
_SCP_URL = re.compile(r"^(?:[^@/:]+@)?([^/:]+):(?!//)(.+)$")  # git@host:yol (git'in kuralı: ilk '/'dan önce ':')
_ANON_PUBLIC_RC = 0
# Kimliksiz okuma reddi: depo herkese açık DEĞİL. Ağ/çözümleme hataları bu listede yok → "bilinmiyor".
_ANON_DENIED = re.compile(r"authentication|could not read username|terminal prompts disabled|\b40[134]\b|"
                          r"not found|does not exist|access denied|permission denied|forbidden|"
                          r"does not appear to be a git repository|unauthorized", re.I)


def is_network_url(url: str | None, nt: bool | None = None) -> bool:
    """Ağ üzerindeki uzak mı (https/http/ssh/git ya da scp biçimi)? Yerel yol ve file:// değildir. Windows'ta
    `C:\\x`, `C:/x`, `\\\\sunucu\\pay` de yereldir (POSIX'te `C:\\x` git için scp biçimli ssh adresidir)."""
    u = (url or "").strip()
    if not u or u.lower().startswith("file://") or u.startswith(("/", "./", "../", "~")):
        return False
    if (os.name == "nt" if nt is None else nt) and _URL_OK_NT.match(u):
        return False
    return bool(_NET_URL.match(u) or _SCP_URL.match(u))


def anon_probe_url(url: str) -> str | None:
    """Kimliksiz okuma denemesinin adresi: ssh/scp/https adresi `https://host/yol` biçimine çevrilir (kullanıcı
    ve ssh portu atılır); git:// olduğu gibi kalır (zaten kimliksiz protokoldür)."""
    u = (url or "").strip()
    m = re.match(r"^(https?|ssh|git)://(?:[^@/]*@)?([^/:]+)(?::(\d+))?(/.*)$", u, re.I)
    if m:
        scheme, host, port, path = m.group(1).lower(), m.group(2), m.group(3), m.group(4)
        if scheme == "git":
            return u if "@" not in u.split("//", 1)[1].split("/", 1)[0] else f"git://{host}{path}"
        keep_port = f":{port}" if port and scheme in ("http", "https") else ""
        return f"{'http' if scheme == 'http' else 'https'}://{host}{keep_port}{path}"
    m = _SCP_URL.match(u)
    if m:
        return f"https://{m.group(1)}/{m.group(2).lstrip('/')}"
    return None


def _anon_env(home: str) -> dict:
    """Kimliksiz okuma denemesi için yalıtılmış git ortamı (kullanıcı kimliği ve global ayarlar kapalı)."""
    env = {k: v for k, v in vcs.clean_environ().items()
           if not k.startswith(("GIT_", "SSH_", "GH_", "GITHUB_", "XDG_CONFIG", "CURL_", "NETRC"))}
    env.update({"HOME": home, "XDG_CONFIG_HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                "GIT_ASKPASS": "", "SSH_ASKPASS": "", "LC_ALL": "C"})
    if os.name == "nt":
        # Windows'ta Git ve libcurl global ayar/_netrc için USERPROFILE okur; HOME tek başına yetmez.
        env["USERPROFILE"] = home
        env.pop("HOMEDRIVE", None)
        env.pop("HOMEPATH", None)
    return env


def _slug_of(url: str) -> str:
    from .. import github
    return github.remote_slug(url) or f"url:{mask_url(anon_probe_url(url) or url)}"
