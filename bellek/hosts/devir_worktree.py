"""Açıkça paylaştırılan yazma işleri: tek commit, hedef başına ayrı Git dalı ve çalışma ağacı."""

from __future__ import annotations

import secrets
import shutil
import subprocess
from pathlib import Path

from .. import constants, projects, vcs
from . import devir


def paylastir(targets: list[str], paylar: list[str], ortak: str) -> dict[str, str]:
    if len(targets) < 2:
        raise devir.DevirError("--worktree en az iki ayrı hedef ister")
    if devir.depth() >= constants.get("devir_max_depth"):
        raise devir.DevirError("zincirleme devir kapalı")
    if devir.caller() in targets:
        raise devir.DevirError("kendine devir yok")
    gorevler = {}
    for pay in paylar:
        ad, _, gorev = pay.partition("=")
        ad = ad.strip()
        if ad not in targets or ad in gorevler or not gorev.strip():
            raise devir.DevirError(f"geçersiz ya da tekrarlanan --pay: {ad}; her hedefe bir görev verin")
        gorevler[ad] = (f"{ortak.strip()}\n\nYour assignment ({ad}): {gorev.strip()}\n"
                        "Work only in your current Git worktree, on its assigned branch. Test your changes. "
                        "Commit only your own changes locally if permitted. Report any uncommitted files. "
                        "Do not switch branches, merge, push or change other worktrees.")
    for ad in targets:
        if ad not in gorevler:
            raise devir.DevirError(f"--pay {ad}=GÖREV eksik")
        if not shutil.which(ad):
            raise devir.DevirError(f"{ad} kurulu değil")
    return gorevler


def _git(repo: Path, *args: str) -> str:
    try:
        r = vcs._git(repo, *args, timeout=120)
    except (OSError, subprocess.SubprocessError) as e:
        raise devir.DevirError(f"git {args[0]} çalışmadı: {e}") from e
    if r.returncode:
        raise devir.DevirError(f"git {args[0]}: {r.stderr.strip()[-500:]}")
    return r.stdout.rstrip("\r\n")


def _hazirla(root: Path, repo: Path, targets: list[str]) -> tuple[str, dict[str, Path]]:
    """İlk ajan başlamadan önce bütün dalları aynı SHA'dan aç. Yarım kurulumda yalnız boş işleri geri al."""
    if (projects.projects_dir(root).resolve() not in repo.parents or root.resolve() in (repo, *repo.parents)
            or not vcs.is_repo(repo) or Path(_git(repo, "rev-parse", "--show-toplevel")).resolve() != repo):
        raise devir.DevirError("--worktree için --cwd, projeler dizininde bir Git proje kökü olmalı")
    base = _git(repo, "rev-parse", "--verify", "HEAD^{commit}")
    if _git(repo, "status", "--porcelain", "--untracked-files=normal"):
        raise devir.DevirError("proje temiz değil; önce bekleyen değişiklikleri gözden geçirin")
    grup = secrets.token_hex(6)
    alanlar = {}
    for t in targets:
        dal = f"devret-{grup}-{t}"
        yol = repo.parent / dal
        try:
            _git(repo, "worktree", "add", "-b", dal, str(yol), base)
        except devir.DevirError as e:
            kalan = []
            for p in alanlar.values():
                try:
                    _git(repo, "worktree", "remove", str(p))
                    _git(repo, "branch", "-d", p.name)
                except devir.DevirError:
                    kalan.append(str(p))
            raise devir.DevirError(f"{e}; ajan başlatılmadı. Kontrol edin: {', '.join([*kalan, str(yol)])}") from e
        alanlar[t] = yol
    return base, alanlar


def calistir(root: Path, repo: Path, targets: list[str], gorevler: dict[str, str], *,
             timeout: int | None, models: dict, efor: str | None) -> list[devir.Sonuc]:
    base, alanlar = _hazirla(root, repo.resolve(), targets)
    isler = {t: (alanlar[t], gorevler[t]) for t in targets}
    return devir._paralel(isler, "yaz", timeout, models, efor, True, base=base)


def dal_denetle(yol: Path) -> None:
    if not vcs.is_repo(yol) or _git(yol, "symbolic-ref", "HEAD") != f"refs/heads/{yol.name}":
        raise devir.DevirError(f"atanan çalışma ağacı ya da dal değişti: {yol}")


def sonuc(res: devir.Sonuc, yol: Path, base: str) -> None:
    res.extra.update(worktree=str(yol), branch=yol.name, base=base)
    try:
        dal_denetle(yol)
        res.extra["head"] = _git(yol, "rev-parse", "HEAD")
        res.extra["dirty"] = bool(_git(yol, "status", "--porcelain", "--untracked-files=normal"))
    except devir.DevirError as e:
        res.ok = False
        res.text += f"\nÇalışma ağacı doğrulanamadı: {e}"
