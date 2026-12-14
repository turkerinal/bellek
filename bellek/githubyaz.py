"""GitHub yazımı uzak onayla (S-143): ajanın GitHub'a yazan komutu kapıda RET yerine kullanıcının onayına gider.

Kabuk kapısı ağa yazan `gh` alt komutlarını ajan kabuğundan reddeder (S-61). Kullanıcı PC başında değilken yayın
(etiket, sürüm notu) beklemesin diye, uzak onay (`bellek uzak-onay kur`, S-139/S-142) AÇIKKEN ajan aynı komutu
`bellek github-yaz --neden "…" -- <komut>` ile ister: motor komutu sınıflandırır, kullanıcıya Telegram'dan (ve
masaüstü/terminal varsa oradan da; ilk gelen kazanır) sorar, onay gelirse komutu AYNEN, kabuksuz ve bir kez çalıştırır.

Seviyeler:
- `dugme` (✅ Onayla yeter): olağan `git push` (dal ya da etiket), `gh release create|upload|edit`,
  `gh repo fork`, `gh workflow run`.
- `kod` (düğme + 4 haneli kod): zorla/silen/ayna `git push` (`-f`, `--force*`, `+ref`, `:ref`, `--delete`,
  `--mirror`, `--prune`), `gh release delete|delete-asset`, `gh repo delete|rename|archive|unarchive|transfer|edit|
  sync`, `gh repo create` (`--push` ile klasörü açık depoya gönderebilir), `gh workflow enable|disable`, yazan her
  `gh api` çağrısı.
- Hiç yok (yalnız kullanıcı): hesap ve sır işleri (`gh auth`, `secret`, `variable`, `ssh-key`, `gpg-key`), `gist`
  (içerik dışarı gönderir), `codespace`; tanınmayan her şey.

Sınırlar: uzak onay KAPALIYSA komut reddedilir ve bugünkü davranış sürer (kullanıcı kendi terminalinde çalıştırır).
Program yalnız `gh` ya da `git push`tur, PATH'teki `gh`/`git` ile kabuksuz çalışır; git'in genel seçenekleri (`-c`,
`-C`, `--git-dir`…) ve kod çalıştırabilen gönderim seçenekleri (`--receive-pack`, `--exec`) reddedilir. Vault
deposuna gönderim reddedilir (vault `bellek senkron` yolundan gider). `git push`ta gönderim kapısının gizlilik
taraması (`pushgate`) aynen uygulanır: sır bulunursa sorulmaz bile. `gh` argümanlarındaki dosyalar (sürüm eki,
`--notes-file`, `@dosya`, `--input`) sır dosyası ya da vault içindeyse komut sorulmadan reddedilir. Onay tek kullanımlıktır, isteğin içeriğine
(komut, dizin, uzak) bağlıdır; her onay/ret uzak onay denetimine yazılır.

Bu modül kapıyı başka hiçbir yönde gevşetmez.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

DUGME, KOD = "dugme", "kod"


class GithubYazError(Exception):
    pass


_GH_SEVIYE = {
    "release": {"create": DUGME, "upload": DUGME, "edit": DUGME, "delete": KOD, "delete-asset": KOD},
    "repo": {"create": KOD, "fork": DUGME, "delete": KOD, "rename": KOD, "archive": KOD, "unarchive": KOD,
             "transfer": KOD, "edit": KOD, "sync": KOD},
    "workflow": {"run": DUGME, "enable": KOD, "disable": KOD},
}
_GH_YASAK = frozenset({"auth", "secret", "variable", "ssh-key", "gpg-key", "gist", "codespace", "alias",
                       "extension", "config"})
_GH_API_YAZ = frozenset({"POST", "PATCH", "PUT", "DELETE"})
_GH_API_ALAN = ("-f", "--raw-field", "-F", "--field", "--input")
# `gh` genel seçenekleri: yalnız hedef depo seçimi.
_GH_DEPO = ("-R", "--repo")

_PUSH_RISKLI = frozenset({"-f", "--force", "--force-if-includes", "-d", "--delete", "--mirror", "--prune"})
_PUSH_YASAK = ("--receive-pack", "--exec", "-c", "--upload-pack")
_PUSH_DEGERLI = ("-o", "--push-option", "--repo")


def _gh_api_yazar_mi(rest: list[str]) -> bool:
    method = "GET"
    for i, a in enumerate(rest):
        if a in ("-X", "--method") and i + 1 < len(rest):
            method = rest[i + 1].upper()
        elif a.startswith("--method="):
            method = a.split("=", 1)[1].upper()
        elif a.startswith("-X") and len(a) > 2:
            method = a[2:].lstrip("=").upper()
    return method in _GH_API_YAZ or any(a in _GH_API_ALAN or a.split("=", 1)[0] in _GH_API_ALAN
                                        or (a[:2] in ("-f", "-F") and len(a) > 2 and not a.startswith("--"))
                                        for a in rest)


def _push_konumsal(args: list[str]) -> list[str]:
    """`git push` argümanlarından seçenek olmayanlar (uzak, refspec'ler); değer alan seçeneklerin değeri atlanır."""
    out, i = [], 0
    while i < len(args):
        a = args[i]
        if a == "--":
            out.extend(args[i + 1:])
            break
        if a in _PUSH_DEGERLI:
            i += 2
            continue
        if not a.startswith("-"):
            out.append(a)
        i += 1
    return out


def git_push_riskli(args: list[str]) -> bool:
    """`git push` argümanları (alt komuttan sonrası) zorla/silen/ayna gönderim mi?"""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a in _PUSH_DEGERLI:
            i += 2
            continue
        if a in _PUSH_RISKLI or a.startswith("--force"):
            return True
        if a.startswith("-") and not a.startswith("--") and len(a) > 2 and ("f" in a[1:] or "d" in a[1:]):
            return True  # birleşik kısa bayraklar: `-fu`, `-uf`, `-df` (şüphede riskli)
        i += 1
    return any(ref.startswith(("+", ":")) for ref in _push_konumsal(args)[1:])  # ilki uzak adı/URL'si


def siniflandir(argv: list[str]) -> tuple[str, str]:
    """(seviye, açıklama). İzin verilmeyen komut `GithubYazError`."""
    if not argv:
        raise GithubYazError("komut yok: `bellek github-yaz --neden \"…\" -- gh release create …`")
    prog = argv[0]
    if prog not in ("gh", "git"):
        raise GithubYazError(f"yalnız `gh` ya da `git push` çalıştırılır (yol ya da başka program olmaz): {prog!r}")
    if prog == "git":
        if len(argv) < 2 or argv[1] != "push":
            raise GithubYazError("git için yalnız `git push …` (genel seçenekler -c/-C/--git-dir kabul edilmez; "
                                 "komutu deponun klasöründe çalıştır)")
        rest = argv[2:]
        for a in rest:
            if a in _PUSH_YASAK or any(a.startswith(y + "=") for y in _PUSH_YASAK):
                raise GithubYazError(f"bu gönderim seçeneği kabul edilmez: {a}")
        if git_push_riskli(rest):
            return KOD, "git push: zorla, silen ya da ayna gönderim (uzaktaki geçmişi/etiketi değiştirir)"
        return DUGME, "git push: dal ya da etiket gönderimi"
    # gh: yalnız -R/--repo genel seçeneği
    i, rest = 1, argv[1:]
    while i < len(argv) and argv[i].startswith("-"):
        a = argv[i]
        if a in _GH_DEPO:
            i += 2
            continue
        if any(a.startswith(d + "=") for d in _GH_DEPO):
            i += 1
            continue
        raise GithubYazError(f"gh genel seçeneği kabul edilmez: {a}")
    if i >= len(argv):
        raise GithubYazError("gh alt komutu yok")
    sub, rest = argv[i], argv[i + 1:]
    if sub in _GH_YASAK:
        raise GithubYazError(f"`gh {sub}` hesap, sır ya da dışarı gönderim işidir; yalnız kullanıcı kendi "
                             "terminalinde yapar")
    if sub == "api":
        if not _gh_api_yazar_mi(rest):
            raise GithubYazError("bu `gh api` çağrısı yazmıyor; onaya gerek yok, doğrudan çalıştır")
        return KOD, "gh api: GitHub'a doğrudan yazan API çağrısı"
    alt = next((a for a in rest if not a.startswith("-")), "")
    seviye = _GH_SEVIYE.get(sub, {}).get(alt)
    if seviye is None:
        raise GithubYazError(f"`gh {sub} {alt}`".rstrip() + " bu yoldan istenemez (kapı bunu engellemiyorsa "
                             "doğrudan çalıştır; engelliyorsa komutu kullanıcıya ver)")
    return seviye, f"gh {sub} {alt}"


def _git_cikti(cwd: str, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _depo_bilgisi(argv: list[str], cwd: str) -> str:
    """Onay metni için hedef depo: `-R` verildiyse o, yoksa çalışma klasörünün uzağı."""
    if argv[0] == "gh":
        for i, a in enumerate(argv):
            if a in _GH_DEPO and i + 1 < len(argv):
                return argv[i + 1]
            for d in _GH_DEPO:
                if a.startswith(d + "="):
                    return a.split("=", 1)[1]
    top = _git_cikti(cwd, "rev-parse", "--show-toplevel")
    if not top:
        return "(git deposu değil; gh hedefi bu klasöre göre seçer)"
    if argv[0] == "git":
        from . import pushgate
        _, url = pushgate.resolve_target(Path(top), argv[2:])
    else:
        url = _git_cikti(top, "remote", "get-url", "origin")
    return f"{url or '(uzak bilinmiyor)'} · klasör {Path(top).name}"


def _ref_ozeti(argv: list[str], cwd: str) -> str:
    """`git push`ta gönderilen her yerel adın işaret ettiği commit (onaylanan şey içerikle bağlı olsun)."""
    if argv[0] != "git":
        return ""
    satirlar = []
    for ref in _push_konumsal(argv[2:])[1:7]:
        src = ref.lstrip("+").split(":", 1)[0]
        if not src:
            satirlar.append(f"  {ref} → (uzaktaki ad SİLİNİR)")
            continue
        sha = _git_cikti(cwd, "rev-parse", "--short", f"{src}^{{}}")
        if sha:
            satirlar.append(f"  {ref} → {sha}")
    return ("\nGönderilenler:\n" + "\n".join(satirlar)) if satirlar else ""


def _dosya_denetimi(argv: list[str], cwd: str, vault: Path | None) -> None:
    """`gh` argümanındaki dosya sır dosyası ya da vault içindeyse RET (sürüm eki/notu olarak dışarı gitmesin)."""
    from . import shellgate
    adaylar = []
    for a in argv[1:]:
        for parca in (a, a.split("=", 1)[1] if a.startswith("-") and "=" in a else None,
                      a.split("=", 1)[1].lstrip("@") if "=@" in a else None, a.lstrip("@") if a.startswith("@") else None,
                      a.split("#", 1)[0] if "#" in a else None):
            if parca:
                adaylar.append(parca)
    vk = None
    if vault is not None:
        try:
            vk = Path(vault).resolve()
        except OSError:
            vk = None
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


def hazirla(argv: list[str], cwd: str, vault: Path | None, neden: str | None) -> dict:
    """Komutu doğrular ve onay metnini kurar. Onay sorulmaz, komut çalışmaz."""
    seviye, aciklama = siniflandir(argv)
    if not neden or not neden.strip():
        raise GithubYazError("--neden gerekli: kullanıcı onay mesajında neden istendiğini görmeli")
    if argv[0] == "gh":
        _dosya_denetimi(argv, cwd, vault)
    if argv[0] == "git":
        from . import pushgate
        top = _git_cikti(cwd, "rev-parse", "--show-toplevel")
        if not top:
            raise GithubYazError("bu klasör bir git deposu değil")
        if pushgate._in_vault(Path(top), vault):
            raise GithubYazError("vault deposu buradan gönderilmez; vault `bellek senkron` yolundan gider")
        red = pushgate.check(shlex.join(argv), cwd, vault)
        if red:
            raise GithubYazError(red)
    komut = shlex.join(argv)
    metin = (f"bellek, ajanın GitHub'a şu yazımı yapmasını istiyor:\n\n"
             f"Komut: {komut}\nDepo: {_depo_bilgisi(argv, cwd)}\nEtkisi: {aciklama}"
             f"{_ref_ozeti(argv, cwd)}\n\nAjanın gerekçesi:\n{neden.strip()[:500]}\n\n"
             + ("Bu RİSKLİ bir yazım: geri almak zor olabilir. " if seviye == KOD else "")
             + "Onaylıyor musunuz?")
    return {"seviye": seviye, "aciklama": aciklama, "komut": komut, "metin": metin,
            "baslik": "bellek — GitHub yazımı" + (" (riskli)" if seviye == KOD else "")}


def calistir(argv: list[str], cwd: str, vault: Path | None, neden: str | None, now: str, ask=None) -> int:
    """Uzak onay açıksa sorar; onaylanırsa komutu kabuksuz, bir kez çalıştırır. Dönüş: komutun çıkış kodu, ret 1,
    hata 2."""
    from . import audit, uzakonay, yetki
    if not uzakonay.etkin():
        raise GithubYazError("uzak onay kapalı: GitHub yazımı ajandan yapılamaz. Komutu tek bir ```bash bloğunda "
                             "kullanıcıya ver; kullanıcı kendi terminalinde çalıştırır (ya da `bellek uzak-onay kur` "
                             "ile uzak onayı açar).")
    h = hazirla(argv, cwd, vault, neden)
    prog = shutil.which(argv[0])
    if not prog:
        raise GithubYazError(f"bu sistemde `{argv[0]}` yok")
    baglam = {"tur": "github_kod" if h["seviye"] == KOD else "github", "komut": h["komut"], "dizin": cwd}
    sor = ask or (lambda: yetki.ask_consent(h["baslik"], h["metin"], timeout=uzakonay.omur(), root=vault,
                                            baglam=baglam))
    try:
        ok = sor()
    except yetki.YetkiError as e:
        raise GithubYazError(f"onay sorulamadı: {e}") from e
    if vault is not None:
        try:
            audit.count(vault, now, "github_yaz", sonuc="onay" if ok else "ret", seviye=h["seviye"])
        except OSError:
            pass
    if not ok:
        print("bellek github-yaz: kullanıcı onaylamadı; komut çalıştırılmadı. Başka yoldan deneme.", file=sys.stderr)
        return 1
    print(f"bellek github-yaz: onaylandı, çalıştırılıyor: {h['komut']}", file=sys.stderr)
    env = {**os.environ, "GH_PROMPT_DISABLED": "1", "GIT_TERMINAL_PROMPT": "0"}
    try:
        return subprocess.run([prog, *argv[1:]], cwd=cwd, stdin=subprocess.DEVNULL, env=env).returncode
    except OSError as e:
        raise GithubYazError(f"çalıştırılamadı: {e}") from e
