"""Kutudan gelen ajan işini yapmak (S-198): iş başına ayrı dal ve çalışma ağacı, test, ezmeden birleştirme.

- Projesiz iş salt okunurdur (`oku` modu, kasa klasöründe). İşi veren cihaza `tam` yetki verilmişse (S-201) ana cihazdaki
  gibi yazar ve komut çalıştırır; tehlikeli eylemi yapmaz, kullanıcıya sorar.
- Proje işi, uzaktaki hedef dalın güncel ucundan açılan `is/<iş>` dalında, kullanıcının çalışma klasöründen ayrı bir
  çalışma ağacında yapılır. Ajan commit ve push yapmaz; değişikliği, testi ve gönderimi burası yönetir.
- Birleştirme: hedef dal işin dalına alınır, TEST yeniden koşar, hedef dala zorlamasız gönderilir. Bu sırada öteki
  cihaz gönderdiyse Git reddeder ve adımlar yeni uçla yinelenir. Çakışma, kalan test ya da izin yokluğunda hedef dala
  dokunulmaz; iş kendi dalında kalır ve kullanıcıya sorulur.
- Herkese açık olduğu bilinen ya da gizliliği doğrulanamayan depoya hiçbir şey gönderilmez.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from pathlib import Path

from . import kutu, vcs

DENEME = 4
TEST_SN = 1800
KIMLIK = ("-c", "user.name=bellek", "-c", "user.email=bellek@localhost")


class IsHatasi(RuntimeError):
    pass


def _git(yol: Path, *args: str) -> str:
    r = vcs._git(yol, *args, ident=True, timeout=300)
    if r.returncode:
        raise IsHatasi(f"git {args[0]}: {' '.join((r.stderr or r.stdout).split())[-400:]}")
    return r.stdout.strip()


def _ag(yol: Path, *args: str) -> subprocess.CompletedProcess:
    from . import senkron
    try:
        return senkron._git_net(yol, *args, timeout=300)
    except subprocess.SubprocessError as e:
        raise IsHatasi(f"git {args[0]}: {type(e).__name__}") from None


def _getir(depo: Path, dal: str) -> str | None:
    """Uzak dalın ucu; dal yoksa None."""
    r = _ag(depo, "fetch", "--quiet", "--no-tags", "origin", f"+refs/heads/{dal}:refs/remotes/origin/{dal}")
    if r.returncode:
        if "couldn't find remote ref" in r.stderr:
            return None
        raise IsHatasi(f"proje deposuna ulaşılamadı: {' '.join(r.stderr.split())[-300:]}")
    return _git(depo, "rev-parse", f"refs/remotes/origin/{dal}")


def gizli_mi(url: str) -> bool:
    from . import github
    from .senkron import anonim_okunur
    from .integrations.transport import is_network_url
    if not is_network_url(url):
        return True
    # `cihaz kur`un depo başına anahtar takma adı (~/.ssh/config: Host github.com-<depo>)
    url = re.sub(r"^git@github\.com-[\w.-]+:", "git@github.com:", url)
    slug = github.remote_slug(url)
    if slug:
        try:
            v = github.repo_is_private(*slug.split("/", 1))
            if v is not None:
                return v is True
        except Exception:  # noqa: BLE001 — API'ye ulaşılamadı: kimliksiz okuma denemesi
            pass
    return anonim_okunur(url) is False


def _depo(p: dict) -> Path:
    depo = Path(p["yol"])
    if not depo.exists() and p["uzak"]:
        depo.parent.mkdir(parents=True, exist_ok=True)
        r = _ag(depo.parent, "clone", "--quiet", "--", p["uzak"], str(depo))
        if r.returncode:
            raise IsHatasi(f"proje klonlanamadı: {' '.join(r.stderr.split())[-300:]}")
    if not vcs.is_repo(depo):
        raise IsHatasi(f"proje bir Git deposu değil: {depo}")
    return depo


def _istem(j: dict, p: dict | None, projeler: str = "") -> str:
    if p is None:
        return j["metin"] if not projeler else (
            f"{j['metin']}\n\nYou may read, write and run commands on this device, as on the user's main device. Do project work "
            f"under {projeler}. Do NOT delete user data, publish, push, spend money, change credentials or security settings, or "
            "work around a refused action. When the job needs one of these, ask with `./bellek iste --neden \"<why>\" -- <command>` "
            "(the user approves on Telegram), or stop and ask with the question block, saying exactly what would run.")
    ek = ("Work only in the current Git worktree. Leave your changes uncommitted: the caller commits, tests and merges them. "
          "Do not switch branches, commit, merge or push.")
    if j["devam"]:
        ek += (f" This continues job {j['devam']}: its earlier changes are already on this branch. If the working tree has "
               "merge conflict markers, resolve them so that both sides' intent is kept.")
    return f"{j['metin']}\n\n{ek}"


def _olustur(pid: int) -> None:
    for s in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pid, s)
        except (OSError, AttributeError):
            return
        time.sleep(2)


devir = None  # `bellek.hosts.devir`; çekirdek konakları içe aktarmaz, `bellek kutu calis` verir


def ajan(j: dict, cwd: Path, mod: str, istem: str, iptal_mi, ek_dizin: str | None = None) -> tuple[str, str, list]:
    """(durum, metin, sorular). İptal ya da servis kapanışı bütün süreç grubunu durdurur."""
    bitti, kesildi = threading.Event(), threading.Event()

    def basladi(pid: int) -> None:
        def gozle() -> None:
            while not bitti.wait(1):
                if iptal_mi():
                    kesildi.set()
                    _olustur(pid)
                    return
        threading.Thread(target=gozle, daemon=True).start()
    try:
        r = devir._run(j["ajan"], istem, cwd=cwd, mode=mod, timeout=kutu.AJAN_ZAMAN_ASIMI, on_start=basladi,
                       ek_dizin=ek_dizin)
    except devir.DevirError as e:
        return kutu.HATA, str(e), []
    finally:
        bitti.set()
    if kesildi.is_set():
        return kutu.IPTAL, "\n".join(["iş sürerken iptal edildi", *r.extra.get("agy_notlar", ())]), []
    if r.extra.get("zaman_asimi"):
        return kutu.ZAMAN_ASIMI, r.text, []
    return (kutu.BITTI if r.ok else kutu.HATA), r.text, r.extra.get("sorular") or []


def _test(yol: Path, p: dict) -> str | None:
    """None: geçti. Yoksa çıktının sonu."""
    from ._proc import run_group
    try:
        r = run_group(p["test"], yol, vcs.clean_environ(), TEST_SN)
    except subprocess.TimeoutExpired:
        return f"test {TEST_SN} sn içinde bitmedi"
    except OSError as e:
        return f"test başlatılamadı: {type(e).__name__}"
    return None if r.returncode == 0 else ((r.stdout or "") + (r.stderr or ""))[-1500:].strip() or f"çıkış {r.returncode}"


def _sir_var(yol: Path, taban: str) -> bool:
    from . import secretscan
    fark = "\n".join(s[1:] for s in _git(yol, "diff", "--no-color", "--no-ext-diff", taban, "HEAD").splitlines()
                     if s.startswith("+") and not s.startswith("+++"))
    return secretscan.redact(fark) != fark


def yap(root: Path, j: dict, p: dict | None, agac: Path, iptal_mi, tam: bool = False) -> dict:
    if p is None:
        dizin = ""
        if tam:
            from .projects import projects_dir
            d = projects_dir(Path(root))
            d.mkdir(parents=True, exist_ok=True)
            dizin = str(d)
        durum, metin, sorular = ajan(j, Path(root), "tam" if tam else "oku", _istem(j, None, dizin), iptal_mi, dizin or None)
        return {"durum": durum, "ozet": metin, **({"sorular": sorular} if sorular else {})}
    depo, dal, hedef = _depo(p), f"is/{j['id']}", p["dal"]
    url = _git(depo, "remote", "get-url", "origin")
    uc = _getir(depo, hedef)
    if uc is None:
        raise IsHatasi(f"uzakta {hedef} dalı yok")
    bas = uc
    if j["devam"]:
        eski = f"is/{j['devam']}"
        bas = _getir(depo, eski)
        if bas is None:
            r = vcs._git(depo, "rev-parse", "-q", "--verify", f"refs/heads/{eski}")
            bas = r.stdout.strip() if r.returncode == 0 else None
        if bas is None:
            raise IsHatasi(f"sürdürülecek dal bulunamadı: {eski}")
    agac.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _git(depo, "worktree", "add", "-q", "-b", dal, str(agac), bas)
    if j["devam"]:
        vcs._git(agac, *KIMLIK, "merge", "--no-edit", "-q", uc)  # çakışma işaretleri ağaçta kalır: ajan çözecek
    durum, metin, sorular = ajan(j, agac, "tam" if tam else "yaz", _istem(j, p), iptal_mi)
    sonuc = _bitir(agac, depo, url, dal, hedef, uc, j, p, durum, metin, sorular)
    if not vcs._git(agac, "status", "--porcelain").stdout.strip():
        _git(depo, "worktree", "remove", "--force", str(agac))  # her şey dalda
    if sonuc["durum"] == kutu.BITTI:
        vcs._git(depo, "branch", "-D", dal)  # içerik hedef dalda (ya da değişiklik yok)
    return sonuc


def _bitir(agac: Path, depo: Path, url: str, dal: str, hedef: str, uc: str, j: dict, p: dict, durum: str,
           metin: str, sorular: list) -> dict:
    def son(d: str, ne: str, **ek) -> dict:
        return {"durum": d, "ozet": f"{ne}\n\n{metin}".strip(), "dal": dal, **ek}

    if _git(agac, "symbolic-ref", "HEAD") != f"refs/heads/{dal}":
        return son(kutu.HATA, f"Ajan iş dalından çıkmış; hiçbir şey gönderilmedi. Klasör: {agac}")
    if vcs._git(agac, "diff", "--check").returncode and _git(agac, "diff", "--name-only", "--diff-filter=U"):
        isaretli = _git(agac, "grep", "-lE", "^(<<<<<<<|>>>>>>>) ") if vcs._git(
            agac, "grep", "-qE", "^(<<<<<<<|>>>>>>>) ").returncode == 0 else ""
        if isaretli:
            return son(kutu.CAKISMA, f"Ajan çakışmayı çözemedi: {', '.join(isaretli.split())}. Klasör: {agac}")
    _git(agac, "add", "-A")
    if vcs._git(agac, "diff", "--cached", "--quiet").returncode or \
            vcs._git(agac, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0:
        _git(agac, "commit", "-q", "-m", f"{j['baslik']}\n\nBellek-Is: {j['id']}")
    if durum != kutu.BITTI:
        return son(durum, f"Ajan işi bitiremedi; yarım değişiklikler yalnız bu cihazda, {dal} dalında.")
    if sorular:  # karar beklenirken hiçbir şey birleştirilmez; yanıt bu daldan sürer
        return son(kutu.INCELEME, f"Ajan sizin kararınızı bekliyor; hiçbir şey gönderilmedi. Dal bu cihazda: {dal}",
                   sorular=sorular)
    if _git(agac, "rev-parse", "HEAD^{tree}") == _git(agac, "rev-parse", f"{uc}^{{tree}}"):
        return {"durum": kutu.BITTI, "ozet": f"Değişiklik yok.\n\n{metin}"}
    if _sir_var(agac, uc):
        return son(kutu.INCELEME, f"Değişiklikte gizli bilgiye benzeyen metin var; gönderilmedi. Dal bu cihazda: {dal}")
    if not p["gonder"]:
        return son(kutu.INCELEME, f"Değişiklik yalnız bu cihazda, {dal} dalında (bu projeye gönderme izni yok).")
    if not gizli_mi(url):
        return son(kutu.INCELEME, f"Proje deposunun gizli olduğu doğrulanamadı; gönderilmedi. Dal bu cihazda: {dal}")

    def dali_gonder() -> str:
        r = _ag(agac, "push", "--quiet", "origin", f"HEAD:refs/heads/{dal}")
        return f"Dal: {dal}" if r.returncode == 0 else f"Dal yalnız bu cihazda ({dal}); gönderilemedi: {r.stderr.strip()[-200:]}"

    for _ in range(DENEME):
        yeni = _getir(depo, hedef)
        if yeni is None:
            raise IsHatasi(f"uzakta {hedef} dalı yok")
        r = vcs._git(agac, *KIMLIK, "merge", "--no-edit", "-q", yeni)
        if r.returncode:
            dosyalar = _git(agac, "diff", "--name-only", "--diff-filter=U").split("\n")
            vcs._git(agac, "merge", "--abort")
            return son(kutu.CAKISMA, f"{hedef} dalındaki yeni değişikliklerle çakıştı: {', '.join(filter(None, dosyalar))}. "
                                     f"{hedef} dalına dokunulmadı. {dali_gonder()}")
        if p["test"]:
            kalan = _test(agac, p)
            vcs._git(agac, "checkout", "-q", "--", ".")  # testin değiştirdiği izlenen dosyalar birleşmeye girmesin
            if kalan is not None:
                return son(kutu.HATA, f"Test geçmedi; {hedef} dalına alınmadı. {dali_gonder()}\n{kalan}")
        if not p["birlestir"]:
            return son(kutu.INCELEME, f"İnceleme bekliyor; {hedef} dalına alınmadı. {dali_gonder()}")
        r = _ag(agac, "push", "--quiet", "origin", f"HEAD:refs/heads/{hedef}")
        if r.returncode == 0:
            c = _git(agac, "rev-parse", "HEAD")
            if j["devam"]:
                _ag(agac, "push", "--quiet", "origin", "--delete", f"refs/heads/is/{j['devam']}")
            return {"durum": kutu.BITTI, "commit": c, "ozet": f"{hedef} dalına alındı ({c[:10]}); test geçti.\n\n{metin}"}
        if not any(x in r.stderr for x in ("non-fast-forward", "fetch first", "failed to update ref", "cannot lock ref",
                                           "incorrect old value")):
            return son(kutu.INCELEME, f"{hedef} dalına gönderilemedi: {' '.join(r.stderr.split())[-300:]}. {dali_gonder()}")
    return son(kutu.INCELEME, f"{hedef} dalı sürekli değişti; {DENEME} denemede alınamadı. {dali_gonder()}")
