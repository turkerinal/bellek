"""Proje deposu gönderim kapısı: ajan kabuğundan vault DIŞI bir git deposunda `git push` çalıştırılırsa,
uzak GitHub'da açık (public) ya da görünürlüğü BİLİNMİYORSA gönderilecek içerik `gizlilik.push_check` ile taranır;
sır bulunursa gönderim reddedilir (karar insanındır: kendi terminalinde gönderir ya da sırrı temizler).

- Vault'un kendi gönderimi burada ele alınmaz: vault deposuna `git push` kabuk kapısında zaten RET'tir
  (gönderim `bellek senkron` yolundan, kendi gizlilik kapısıyla yapılır).
- Görünürlük: yerel yol / `file://` uzak açık değildir (taranmaz). GitHub uzağı için yalnız
  `gh repo view --json visibility` kısa zaman aşımıyla sorulur; yanıt yoksa, `gh` yoksa ya da GitHub dışı bir
  uzaksa görünürlük "bilinmiyor" sayılır ve TARANIR (kapalı hata: şüphede tara). Yalnız PRIVATE atlanır.
- Depo kökü çözülemezse (`cd "$X" && git push`) taranamaz; güvenli taraf RET'tir, ileti açık dizin ister.
- Tarama yalnız uzağa henüz gönderilmemiş nesneleri kapsar (`push_check(remote=…)`; ilk gönderimde tam geçmiş).
  Tavan aşımı (kısmi tarama) tek başına RET sebebi değildir; RET yalnız bulunan sırdır.

Bu modül YAZMAZ ve push ETMEZ; ağa yalnız `gh repo view` (salt okunur, zaman aşımlı) ile çıkar.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import gizlilik, shellgate, vcs

GH_TIMEOUT = 5  # saniye: `gh repo view` yanıtı gelmezse görünürlük "bilinmiyor" (tara)
_MAX_LOC = 8
_GH_URL = re.compile(r"^(?:https?://(?:[^@/]+@)?github\.com/|(?:ssh://)?git@github\.com[:/])"
                     r"(?P<slug>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+?)(?:\.git)?/?$", re.I)
# `git push` seçeneklerinden değer alanlar (değer uzak adı sanılmasın).
_PUSH_VALUE_OPTS = ("-o", "--push-option", "--receive-pack", "--exec")


def github_slug(url: str | None) -> str | None:
    m = _GH_URL.match((url or "").strip())
    return m.group("slug") if m else None


def _is_local(url: str) -> bool:
    u = url.strip()
    if u.startswith("file://"):
        return True
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", u) or re.match(r"^[^/\s]+@[^/\s]+:", u):
        return False  # URL ya da scp biçimi (`git@host:yol`)
    if re.match(r"^[A-Za-z]:[\\/]", u):
        return True  # Windows sürücü yolu
    return ":" not in u.split("/", 1)[0]  # `host:yol` scp biçimi değilse yerel yol


def _gh_visibility(slug: str) -> str | None:
    """`gh repo view <slug> --json visibility`: PUBLIC | PRIVATE | INTERNAL ya da None (gh yok/hata/zaman aşımı)."""
    try:
        r = subprocess.run(["gh", "repo", "view", slug, "--json", "visibility", "-q", ".visibility"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=GH_TIMEOUT, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    v = (r.stdout or "").strip().upper()
    return v if r.returncode == 0 and v in ("PUBLIC", "PRIVATE", "INTERNAL") else None


def visibility(url: str | None) -> str:
    """"local" | "private" | "public" | "unknown". Yalnız local ve private taramayı atlatır."""
    if not url:
        return "unknown"
    if _is_local(url):
        return "local"
    slug = github_slug(url)
    if not slug:
        return "unknown"
    v = _gh_visibility(slug)
    if v == "PRIVATE":
        return "private"
    if v == "PUBLIC":
        return "public"
    return "unknown"  # INTERNAL da kurum içinde açıktır: taranır


def _git(top: Path, *args: str) -> str | None:
    r = gizlilik._git(top, *args)
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None


def _remotes(top: Path) -> list[str]:
    out = _git(top, "remote")
    return [x.strip() for x in (out or "").splitlines() if x.strip()]


def resolve_target(top: Path, args: list[str]) -> tuple[str | None, str | None]:
    """`git push <args>` için (uzak adı | None, uzak URL'si | None). Ad verilmezse `@{push}` ya da varsayılan uzak."""
    want = None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            want = args[i + 1] if i + 1 < len(args) else None
            break
        if a.startswith("--repo="):
            want = a.split("=", 1)[1]
            break
        if a == "--repo":
            want = args[i + 1] if i + 1 < len(args) else None
            break
        if a in _PUSH_VALUE_OPTS:
            i += 2
            continue
        if not a.startswith("-"):
            want = a
            break
        i += 1
    remotes = _remotes(top)
    if want and want not in remotes:
        return None, want  # doğrudan URL/yol
    name = want
    if not name:
        up = _git(top, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{push}")
        if up and "/" in up:
            cand = next((r for r in sorted(remotes, key=len, reverse=True) if up.startswith(r + "/")), None)
            name = cand
    if not name:
        try:
            name = gizlilik.resolve_remote(top, None)
        except gizlilik.GizlilikError:
            return None, None
    url = _git(top, "remote", "get-url", "--push", name) or _git(top, "remote", "get-url", name)
    return name, url


def push_urls(top: Path, args: list[str]) -> list[str]:
    """Gönderimin gideceği BÜTÜN adresler: uzakta birden çok `pushurl` (ya da `url`) tanımlıysa git hepsine gönderir."""
    name, url = resolve_target(top, args)
    cok = (_git(top, "remote", "get-url", "--push", "--all", name) or "") if name else ""
    return list(dict.fromkeys([x.strip() for x in cok.splitlines() if x.strip()] or ([url] if url else [])))


def _in_vault(top: Path, vault: Path | None) -> bool:
    if vault is None:
        return False
    try:
        t, v = top.resolve(), Path(vault).resolve()
    except OSError:
        return False
    return t == v or v in t.parents


def check(script: str | None, cwd: str, vault: Path | None) -> str | None:
    """RET gerekçesi (str) ya da None (izin). Betikte `git push` yoksa hızla None döner."""
    if not script or "push" not in script:
        return None
    calls = shellgate.push_calls(script, cwd, vault)
    if not calls:
        return None
    if not vcs.available():
        return None  # git yoksa push da çalışamaz
    for top, args in calls:
        if top is None:
            return ("bellek push gate: blocked. The repository of this `git push` could not be resolved, so it "
                    "could not be scanned for secrets. Run it with a literal path: `git -C <repo dir> push ...`.")
        if _in_vault(top, vault):
            continue  # vault gönderimi kabuk kapısında ve senkronda ele alınır
        name, url = resolve_target(top, args)
        # Birden çok adres: en açık olanına göre karar verilir.
        gor = {visibility(u) for u in push_urls(top, args) or [url]}
        if gor <= {"local", "private"}:
            continue
        vis = "public" if "public" in gor else "unknown"
        from . import kasa
        iz = kasa.kasa_izi(top)
        if iz:  # S-129: kişisel kasa izi taşıyan depo herkese açık/bilinmeyen uzağa hiç gönderilmez
            where = {"public": "a PUBLIC GitHub repository", "unknown": "a remote whose visibility is unknown"}[vis]
            return (f"bellek push gate: blocked. Repository '{gizlilik.root_label(top)}' looks like a personal bellek "
                    f"vault ({iz}) and `git push` goes to {where}. Personal memory never goes to a public remote. "
                    f"Do not push. Tell the user; a vault is backed up only to a private repository "
                    f"(`bellek github kur`).")
        rep = gizlilik.push_check(top, remote=name)
        secrets = rep.get("secrets") or []
        if not secrets:
            continue
        locs = ", ".join(f"{s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"{s['path']} ({s['pattern']})"
                         for s in secrets[:_MAX_LOC])
        more = f" (+{len(secrets) - _MAX_LOC} more)" if len(secrets) > _MAX_LOC else ""
        where = {"public": "a PUBLIC GitHub repository", "unknown": "a remote whose visibility is unknown"}[vis]
        return (f"bellek push gate: blocked. `git push` in repository '{gizlilik.root_label(top)}' goes to {where} "
                f"and the commits to be pushed contain {len(secrets)} possible secret(s) (values not shown): "
                f"{locs}{more}. Do not push. Tell the user; a human must decide: remove the secret from the "
                f"commits (details: `bellek gizlilik --path <repo dir> --gonderilecek`), or the user pushes "
                f"from their own terminal after review.")
    return None
