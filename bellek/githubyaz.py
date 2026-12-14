"""GitHub yazımının onaylanan şeye BAĞLANMASI (S-143, S-144): `bellek iste -- git push …` / `gh …`.

Düzey `duzey` tablosundan gelir. Bu modül onay metnindeki hedefin ve içeriğin, çalışacak komutunkiyle aynı olmasını sağlar:
- `git push`: uzak ve adlar açık yazılır; her ad o anki nesneye SABİTLENİR (`<sha>:refs/…`). Onaydan sonra dala yeni commit
  gelse de yalnız onaylanan commit gider. git'in kısaltılmış uzun seçenekleri (`--del`, `--mir`, `--rec=x`) tam adlarıyla
  aynı sayılır.
- `gh`: etkin depo (`-R` her biçimi, `GH_REPO`, `gh repo set-default`, uzaklar) hesaplanır, onayda GÖSTERİLEN depo alt
  sürece `GH_REPO` ile verilir. Argümandaki dosyaların özeti alınır; onaydan sonra değişmişse komut çalışmaz.
- Vault deposuna gönderim yoktur (`bellek senkron`); gönderim kapısının gizlilik taraması (`pushgate`) aynen uygulanır;
  sır dosyası ya da vault içindeki dosya `gh` argümanı olamaz.
Program yalnız PATH'teki `gh`/`git`tir, kabuksuz çalışır; git'in genel seçeneklerinden yalnız `-C <dizin>` kabul edilir.
"""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import subprocess
from pathlib import Path

from .duzey import DUGME, ONAYSIZ, PIN


class GithubYazError(Exception):
    pass


_GH_API_YAZ = frozenset({"POST", "PATCH", "PUT", "DELETE"})
_API_KISA = {"X": "--method", "f": "--raw-field", "F": "--field", "H": "--header", "q": "--jq", "t": "--template", "p": "--preview"}
_API_DEGERLI = frozenset({*_API_KISA.values(), "--input", "--cache", "--hostname"})

# `git push` uzun seçenekleri (git kısaltılmış uzun seçenek kabul eder: tek anlamlı her önek geçerlidir).
_PUSH_UZUN = ("--all", "--branches", "--mirror", "--tags", "--follow-tags", "--no-follow-tags", "--atomic", "--no-atomic",
              "--dry-run", "--receive-pack", "--exec", "--signed", "--no-signed", "--push-option", "--repo", "--force",
              "--no-force", "--force-with-lease", "--no-force-with-lease", "--force-if-includes",
              "--no-force-if-includes", "--no-verify", "--verify", "--thin", "--no-thin", "--quiet", "--verbose",
              "--progress", "--no-progress", "--recurse-submodules", "--no-recurse-submodules", "--set-upstream",
              "--delete", "--prune", "--porcelain", "--ipv4", "--ipv6")
_PUSH_DEGERLI = frozenset({"--push-option", "--repo", "--receive-pack", "--exec", "--recurse-submodules"})
_PUSH_RISKLI = frozenset({"--force", "--force-with-lease", "--force-if-includes", "--delete", "--mirror", "--prune"})
_PUSH_YASAK = frozenset({"--receive-pack", "--exec"})
_PUSH_TOPLU = frozenset({"--all", "--branches", "--tags", "--follow-tags", "--mirror", "--prune"})
_KISA = {"f": "--force", "d": "--delete", "n": "--dry-run", "q": "--quiet", "v": "--verbose", "u": "--set-upstream",
         "o": "--push-option", "4": "--ipv4", "6": "--ipv6"}
# Alt sürecin ve denetimin ortamından atılanlar: başka depo, başka yapılandırma ya da başka program seçtirir.
_ORTAM_AT = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_COMMON_DIR",
             "GIT_CONFIG", "GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "GIT_SSH", "GIT_SSH_COMMAND", "GIT_EXEC_PATH",
             "GIT_PROXY_COMMAND", "GH_HOST", "GH_CONFIG_DIR", "LD_PRELOAD", "BASH_ENV", "ENV")


def ortami_temizle() -> None:
    for k in list(os.environ):
        if k in _ORTAM_AT or k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_")):
            os.environ.pop(k, None)


def api_coz(rest: list[str]) -> tuple[list[tuple[str, str]], list[str]]:
    """`gh api` argümanları (pflag): ([(uzun ad, değer)], konumsal). Kısa bayraklar kümelenir ve değeri bitişik alabilir:
    `-iXDELETE`, `-Fprivate=false`, `-X=PUT`."""
    ops: list[tuple[str, str]] = []
    konum: list[str] = []
    i = 0
    while i < len(rest):
        a = rest[i]
        i += 1
        if a == "--":
            konum += rest[i:]
            break
        if a.startswith("--"):
            ad, es, v = a.partition("=")
            if not es and ad in _API_DEGERLI:
                v, i = rest[i] if i < len(rest) else "", i + 1
            ops.append((ad, v))
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 1):
                if ch not in _API_KISA:
                    ops.append((f"-{ch}", ""))
                    continue
                v = a[k + 1:].removeprefix("=")
                if not a[k + 1:]:
                    v, i = rest[i] if i < len(rest) else "", i + 1
                ops.append((_API_KISA[ch], v))
                break
        else:
            konum.append(a)
    return ops, konum


def api_yontemi(rest: list[str]) -> str:
    """`gh api` çağrısının HTTP yöntemi; verilmediyse alan gönderiyorsa POST, yoksa GET."""
    ops, _ = api_coz(rest)
    y = [v.strip().upper() for ad, v in ops if ad == "--method"]
    return y[-1] if y else "POST" if any(ad in ("--field", "--raw-field", "--input") for ad, _ in ops) else "GET"


def push_coz(args: list[str]) -> tuple[list[tuple[str, str | None]], list[str]]:
    """`push` sonrası argümanlar → ([(tam seçenek adı, değer)], konumsal). Kısaltma tam adına çevrilir; birden çok ada
    uyan (belirsiz) kısaltma uyduğu HER ad olarak döner: şüphede riskli. Tanınmayan seçenek olduğu gibi kalır."""
    ops: list[tuple[str, str | None]] = []
    konum: list[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            konum += args[i:]
            break
        if a.startswith("--"):
            ad, es, deger = a.partition("=")
            adlar = [ad] if ad in _PUSH_UZUN else [x for x in _PUSH_UZUN if x.startswith(ad)] or [ad]
            v = deger if es else None
            if not es and len(adlar) == 1 and adlar[0] in _PUSH_DEGERLI and i < len(args):
                v = args[i]
                i += 1
            ops += [(x, v) for x in adlar]
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:], 1):
                if ch == "o":  # değer alır: kalan harfler ya da sonraki sözcük
                    v = a[k + 1:] or None
                    if v is None and i < len(args):
                        v = args[i]
                        i += 1
                    ops.append(("--push-option", v))
                    break
                ops.append((_KISA.get(ch, f"-{ch}"), None))
        else:
            konum.append(a)
    return ops, konum


def git_push_riskli(args: list[str], top: Path | None = None) -> bool:
    """`git push` argümanları zorla/silen/ayna gönderim mi? `top` verilirse uzağın yapılandırmasına da bakılır
    (`remote.X.mirror`, `remote.X.push = +…` düz gönderimi zorlar)."""
    ops, konum = push_coz(args)
    if any(ad in _PUSH_RISKLI for ad, _ in ops) or any(ref.startswith(("+", ":")) for ref in konum[1:]):
        return True
    if top is None:
        return False
    from . import pushgate
    ad, _ = pushgate.resolve_target(top, args)
    if not ad:
        return False
    if (_git_cikti(str(top), "config", "--get", f"remote.{ad}.mirror") or "").lower() in ("true", "yes", "on", "1"):
        return True
    return len(konum) < 2 and any(x.startswith(("+", ":")) for x in
                                  (_git_cikti(str(top), "config", "--get-all", f"remote.{ad}.push") or "").splitlines())


def _git_cikti(cwd: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def push_hazirla(args: list[str], cwd: str, vault: Path | None) -> dict:
    """`git push <args>`i doğrular ve sabitler: {"argv", "sonra", "metin"}. Onay sorulmaz, gönderilmez."""
    from . import pushgate
    ops, konum = push_coz(args)
    for ad, _v in ops:
        if ad in _PUSH_YASAK:
            raise GithubYazError(f"bu gönderim seçeneği kabul edilmez: {ad}")
        if ad not in _PUSH_UZUN:
            raise GithubYazError(f"tanınmayan `git push` seçeneği: {ad}")
        if ad in _PUSH_TOPLU:
            raise GithubYazError(f"`{ad}` ne gönderileceğini belirsiz bırakır: uzağı ve adları tek tek yaz "
                                 "(`git push origin main v1.2.0`)")
    top = _git_cikti(cwd, "rev-parse", "--show-toplevel")
    if not top:
        raise GithubYazError("bu klasör bir git deposu değil")
    if pushgate._in_vault(Path(top), vault):
        raise GithubYazError("vault deposu buradan gönderilmez; vault `bellek senkron` yolundan gider")
    depo_op = [v for ad, v in ops if ad == "--repo" and v]
    if len(konum) < 2 or depo_op:
        raise GithubYazError("onaya bağlanabilmesi için uzağı ve gönderilecek adları açık yaz: "
                             "`git push <uzak> <dal ya da etiket> …`")
    uzak, refler = konum[0], konum[1:]
    _, url = pushgate.resolve_target(Path(top), [uzak])
    if not url:
        raise GithubYazError(f"uzak çözülemedi: {uzak}")
    adresler = pushgate.push_urls(Path(top), [uzak])
    if len(adresler) > 1:
        raise GithubYazError(f"`{uzak}` birden çok adrese gönderiyor ({', '.join(adresler)}); adresi açık yaz: "
                             "`git push <adres> <ad>`")
    zorla = any(ad in ("--force", "--force-with-lease", "--force-if-includes") for ad, _ in ops)
    sil = any(ad == "--delete" for ad, _ in ops)
    yeni, satir, izle = [], [], []
    for ref in refler:
        arti, govde = ("+", ref[1:]) if ref.startswith("+") else ("", ref)
        kaynak, iki, hedef = govde.partition(":")
        if sil or (iki and not kaynak):
            ad = kaynak if sil else hedef
            tam = ad if ad.startswith("refs/") else _uzak_ad(top, uzak, ad)
            yeni.append(f":{tam}")
            satir.append(f"  {tam} → uzaktan SİLİNİR")
            continue
        sha = _git_cikti(top, "rev-parse", "--verify", "--quiet", f"{kaynak}^{{object}}") if kaynak else None
        if not sha:
            raise GithubYazError(f"gönderilecek ad çözülemedi: {ref}")
        tam = _git_cikti(top, "rev-parse", "--symbolic-full-name", kaynak) or ""
        if not iki:
            if not tam.startswith("refs/"):
                raise GithubYazError(f"hedef adı belirsiz: `{ref}` yerine `{ref}:refs/heads/<dal>` yaz")
            hedef = tam
        elif not hedef.startswith("refs/"):
            hedef = ("refs/tags/" if tam.startswith("refs/tags/") else "refs/heads/") + hedef
        yeni.append(f"{arti}{sha}:{hedef}")
        ozet = _git_cikti(top, "log", "-1", "--format=%h %s", sha) or sha[:12]
        satir.append(f"  {hedef} ← {ozet[:100]}" + ("  (ZORLA)" if arti or zorla else ""))
        if tam.startswith("refs/heads/") and hedef.startswith("refs/heads/"):
            izle.append((tam[len("refs/heads/"):], hedef[len("refs/heads/"):]))
    secenek = []
    for ad, v in ops:
        if ad == "--set-upstream" or ad == "--delete":
            continue
        secenek.append(ad if v is None else f"{ad}={v}")
    sonra = []
    if any(ad == "--set-upstream" for ad, _ in ops) and uzak in (_git_cikti(top, "remote") or "").split():
        sonra = [["git", "-C", top, "branch", f"--set-upstream-to={uzak}/{h}", y] for y, h in izle]
    return {"argv": ["git", "-C", top, "push", *secenek, uzak, *yeni], "sonra": sonra, "env": {}, "url": url,
            "metin": f"Depo: {url} · klasör {Path(top).name}\nGönderilenler:\n" + "\n".join(satir)}


def _uzak_ad(top: str, uzak: str, ad: str) -> str:
    """Silinecek kısa adın tam hâli: yerelde yalnız etiket olarak biliniyorsa `refs/tags/`, yoksa `refs/heads/`."""
    etiket = _git_cikti(top, "rev-parse", "--verify", "--quiet", f"refs/tags/{ad}")
    dal = _git_cikti(top, "rev-parse", "--verify", "--quiet", f"refs/remotes/{uzak}/{ad}") \
        or _git_cikti(top, "rev-parse", "--verify", "--quiet", f"refs/heads/{ad}")
    if etiket and dal:
        raise GithubYazError(f"`{ad}` hem dal hem etiket: `:refs/heads/{ad}` ya da `:refs/tags/{ad}` yaz")
    return f"refs/tags/{ad}" if etiket else f"refs/heads/{ad}"


# ---------------------------------------------------------------- gh

def gh_depo_secenegi(argv: list[str]) -> str | None:
    """`-R x`, `-Rx`, `-R=x`, `--repo x`, `--repo=x`; birden çoksa sonuncusu (pflag). Yoksa None."""
    out, i = None, 1
    while i < len(argv):
        a = argv[i]
        if a == "--":
            break
        if a in ("-R", "--repo"):
            out = argv[i + 1] if i + 1 < len(argv) else out
            i += 2
            continue
        if a.startswith("--repo="):
            out = a.split("=", 1)[1]
        elif a.startswith("-R") and len(a) > 2:
            out = a[2:].lstrip("=")
        i += 1
    return out


def gh_etkin_depo(argv: list[str], cwd: str) -> str | None:
    """gh'nin yazacağı depo: `-R` > `GH_REPO` > `gh repo set-default` > uzaklar (upstream, github, origin)."""
    from . import pushgate
    acik = gh_depo_secenegi(argv) or os.environ.get("GH_REPO")
    if acik:
        return pushgate.github_slug(acik) or acik
    uzaklar = (_git_cikti(cwd, "remote") or "").split()
    for u in uzaklar:
        v = _git_cikti(cwd, "config", "--get", f"remote.{u}.gh-resolved")
        if v:
            return pushgate.github_slug(_git_cikti(cwd, "remote", "get-url", u)) if v == "base" else v
    for u in [x for x in ("upstream", "github", "origin") if x in uzaklar] + [x for x in uzaklar
                                                                               if x not in ("upstream", "github", "origin")]:
        s = pushgate.github_slug(_git_cikti(cwd, "remote", "get-url", u))
        if s:
            return s
    return None


# Değeri serbest metin ya da başka ad olan `gh pr|issue` seçenekleri: içindeki adres hedef depo DEĞİLDİR.
_DEGERLI = frozenset({"-b", "--body", "-t", "--title", "-F", "--body-file", "-c", "--comment", "-a", "--assignee", "-l", "--label",
                      "-m", "--milestone", "-p", "--project", "-r", "--reviewer", "-R", "--repo", "-B", "--base", "-H", "--head",
                      "-T", "--template", "--recover", "--reason", "--subject", "--match-head-commit", "-A", "--author-email",
                      "--add-assignee", "--add-label", "--add-project", "--add-reviewer", "--remove-assignee", "--remove-label",
                      "--remove-project", "--remove-reviewer", "-n", "--name", "--branch-repo", "--duplicate-of", "--parent",
                      "--type"})


# Aynı harfin değer ALMADIĞI işler: `gh pr review -a <adres>` onaylar, `gh pr merge -m <adres>` birleştirir.
_DEGERSIZ = {"review": {"-a", "-c", "-r", "--comment"}, "merge": {"-m", "-r"}, "develop": {"-c"}}


def _konum_depo(argv: list[str]) -> str | None:
    """`gh issue comment https://github.com/o/r/issues/3`: konumsal adres `-R`den önce gelir. Seçenek değerindeki (gövde,
    başlık) adres ve konum almayan `create` sayılmaz."""
    from .duzey import _gh_ayikla
    alt, islem, kalan = _gh_ayikla(argv)
    if alt not in ("pr", "issue") or islem == "create":
        return None
    i = 0
    while i < len(kalan):
        if kalan[i] in _DEGERLI and kalan[i] not in _DEGERSIZ.get(islem, ()):
            i += 2
            continue
        m = re.match(r"https?://(?:www\.)?github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/\d", kalan[i], re.I)
        if m:
            return m[1]
        i += 1
    return None


# Depoyu konumsal argümanla alan `gh repo` işleri: yazılmazsa hangi deponun etkileneceği gh'nin sezgisine kalır.
_REPO_KONUM = frozenset({"delete", "edit", "archive", "unarchive", "sync", "fork"})


def gh_hazirla(argv: list[str], cwd: str, vault: Path | None) -> dict:
    from .duzey import GH_YASAK, _gh_ayikla
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        a = argv[i]
        if a in ("-R", "--repo"):
            i += 2
        elif a.startswith(("--repo=", "-R")):
            i += 1
        else:
            raise GithubYazError(f"gh genel seçeneği kabul edilmez: {a}")
    alt, islem, kalan = _gh_ayikla(argv)
    if not alt:
        raise GithubYazError("gh alt komutu yok")
    if alt in GH_YASAK:
        raise GithubYazError(f"`gh {alt}` ({GH_YASAK[alt]}) bu yoldan çalıştırılmaz; kullanıcı kendi terminalinde yapar")
    _dosya_denetimi(argv, cwd, vault)
    if any(a == "--hostname" or a.startswith("--hostname=") for a in argv):
        raise GithubYazError("yalnız github.com: --hostname kabul edilmez")
    env = {"GH_PROMPT_DISABLED": "1", "GH_HOST": "github.com"}
    if alt == "repo":
        poz = next((a for a in kalan if not a.startswith("-")), None)
        if islem == "create":
            hedef = poz
        elif islem == "rename":
            hedef = gh_depo_secenegi(argv)
        elif islem in _REPO_KONUM:
            hedef = poz
        else:
            hedef = poz or gh_depo_secenegi(argv)
        if not hedef:
            raise GithubYazError(f"depoyu açık yaz: `gh repo {islem} " + ("-R <sahip/depo> <yeni ad>`" if islem == "rename"
                                                                           else "<sahip/depo>`"))
    else:
        hedef = gh_etkin_depo(argv, cwd)
        if alt == "gist":
            hedef = "gist (kişisel hesap)"
        elif _konum_depo(argv):
            acik = gh_depo_secenegi(argv)
            hedef = _konum_depo(argv)  # adres bağımsız değişkeni depoyu kendisi seçer
            if acik and acik.lower() != hedef.lower():
                raise GithubYazError(f"komut iki ayrı depo gösteriyor ({acik}, {hedef}); birini yaz")
        elif alt in ("ssh-key", "gpg-key"):
            hedef = "GitHub hesabınız"
        elif hedef is None:
            raise GithubYazError("hedef depo belirlenemedi: `-R <sahip/depo>` ekle")
        else:
            env["GH_REPO"] = hedef
    return {"argv": list(argv), "sonra": [], "env": env, "url": hedef, "metin": f"Depo: {hedef}"}


def dosya_ozetleri(words: list[str], cwd: str) -> dict[str, str]:
    """Argümanlarda geçen var olan dosyaların özetleri: onaydan sonra değişen dosyayla komut çalışmaz."""
    out = {}
    for w in words:
        for parca in {w, w.split("=", 1)[-1], w.split("#", 1)[0], w.split("=", 1)[-1].lstrip("@"), w.lstrip("@")}:
            y = os.path.join(cwd, os.path.expanduser(parca)) if parca and "\0" not in parca and len(parca) < 4096 else ""
            if not y or y in out or not os.path.isfile(y):
                continue
            h = hashlib.sha256()
            try:
                with open(y, "rb") as f:
                    for b in iter(lambda: f.read(1 << 20), b""):
                        h.update(b)
            except OSError:
                continue
            out[y] = h.hexdigest()
    return out


# Değeri dosya değil düz metin olan seçenekler: başlıkta geçen `.env` sözü dosya göndermek değildir.
_METIN = frozenset({"-t", "--title", "-b", "--body", "-n", "--notes", "--subject", "--comment", "--description"})


def _dosya_denetimi(argv: list[str], cwd: str, vault: Path | None) -> None:
    """`gh` argümanındaki dosya sır dosyası ya da vault içindeyse RET (sürüm eki/notu olarak dışarı gitmesin)."""
    from . import shellgate
    from .duzey import _gh_ayikla
    alt, islem, _ = _gh_ayikla(argv) if argv[:1] == ["gh"] else ("", "", [])
    metin = _METIN - _DEGERSIZ.get(islem, set()) if alt in ("pr", "issue", "release") else frozenset()
    adaylar = []
    for k, a in enumerate(argv[1:], 1):
        if argv[k - 1] in metin or a.startswith("--") and a.split("=", 1)[0] in metin:
            continue
        for parca in (a, a.split("=", 1)[1] if a.startswith("-") and "=" in a else None,
                      a.split("=", 1)[1].lstrip("@") if "=@" in a else None, a.lstrip("@") if a.startswith("@") else None,
                      a.split("#", 1)[0] if "#" in a else None,
                      a[2:] if a.startswith(("-F", "-f")) and not a.startswith("--") and len(a) > 2 else None):
            if parca:
                adaylar.append(parca)
    vk = None
    if vault is not None:
        try:
            vk = Path(vault).resolve()
        except OSError:
            vk = None
    adaylar += [re.sub(f"/(?:{shellgate._FX_SUZULEN}|{shellgate._FX_GENIS})(?=/|$)", "", w) for w in adaylar if "__bellek_" in w]
    for w in adaylar:
        if shellgate._sir_label(w, cwd):
            raise GithubYazError(f"komut bir sır dosyasını içeriyor ({w}); GitHub'a gönderilmez")
        if vk is not None:
            try:
                y = (Path(cwd) / os.path.expanduser(w)).resolve()
            except (OSError, ValueError):
                continue
            if (y == vk or vk in y.parents) and y.exists():
                raise GithubYazError(f"komut vault içindeki bir yolu içeriyor ({w}); kişisel bellek GitHub'a "
                                     "bu yoldan gönderilmez")


def hazirla(argv: list[str], cwd: str, vault: Path | None) -> dict | None:
    """Tek bir `git push` / yazan `gh` komutunu doğrular ve sabitler: {"duzey", "aciklama", "argv", "env", "sonra",
    "metin"}. Komut bunlardan biri değilse None."""
    from . import duzey, pushgate
    if not argv:
        return None
    if argv[0] == "git":
        args = argv[1:]
        while args[:1] == ["-C"] and len(args) > 2:
            cwd, args = os.path.join(cwd, os.path.expanduser(args[1])), args[2:]
        if args[:1] != ["push"]:
            if "push" in args and args[0].startswith("-"):
                raise GithubYazError("git genel seçenekleri (`-c`, `--git-dir`…) gönderimde kabul edilmez; "
                                     "`git -C <klasör> push …` yaz")
            return None
        h = push_hazirla(args[1:], cwd, vault)
        red = pushgate.check(shlex.join(argv), cwd, vault)
        if red:
            raise GithubYazError(red)
        d, ne = duzey.push_duzeyi(Path(h["argv"][2]), args[1:], vault)
    elif argv[0] == "gh":
        d, ne = duzey.gh_duzeyi(argv)
        if d == ONAYSIZ:
            return None
        h = gh_hazirla(argv, cwd, vault)
        if d == DUGME and duzey.gh_izinli(argv, cwd, vault):
            d = ONAYSIZ
    else:
        return None
    return {**h, "duzey": d, "aciklama": ne}


__all__ = ["DUGME", "ONAYSIZ", "PIN", "GithubYazError", "hazirla"]
