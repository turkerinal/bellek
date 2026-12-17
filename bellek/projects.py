"""Proje kayıt defteri: `projects/<project_id>.md` (authored) ve cwd → scope çözümü.

Kapsam bir yol değil kararlı kimliktir (K6). Klasör taşınınca yeni alias eklenir:
alias eklemek yeni bir dosya sürümü DEĞİL, registry dosyasının yeni kopyasıdır —
registry `notes/` dışında olduğu için D14 kapsamında `projects/` de yalnız-ekleme
mantığıyla yazılır: alias listesi `projects/<id>.md` yerine `projects/<id>.<n>.md`
dosyalarının birleşimidir.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import constants as C
from . import frontmatter, index, schema, secretscan, textnorm

# Canlı satır yalnız `vX.Y.Z` biçimli etiketi kabul eder: depodan gelen serbest metin karta girmez.
LIVE_TAG_RE = re.compile(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
PROJECTS_DIR_NAME = "bellek-projects"

_CONFIG_WARNED: set[Path] = set()


def _config_file() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "bellek" / "config.json"


def _config_warn(cfg: Path, why: str) -> None:
    if cfg in _CONFIG_WARNED:  # komut başına bir uyarı (find_vault ve projects_dir de okuyor)
        return
    _CONFIG_WARNED.add(cfg)
    print(f"bellek: {cfg} okunamadı ({why}); yok sayıldı", file=sys.stderr)


def _read_config() -> dict:
    cfg = _config_file()
    try:
        d = json.loads(cfg.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:  # bozuk yapılandırma komutu düşürmesin
        _config_warn(cfg, type(e).__name__)
        return {}
    if not isinstance(d, dict):
        _config_warn(cfg, f"{type(d).__name__}, nesne değil")
        return {}
    return d


def projects_dir(root: Path) -> Path:
    """Vault'un varsayılan proje çalışma klasörü: yapılandırmadaki `projects` (o vault için yazılmışsa),
    yoksa vault'un yanındaki `bellek-projects/`."""
    root = Path(root).resolve()
    cfg = _read_config()
    v, p = cfg.get("vault"), cfg.get("projects")
    if v is not None and not isinstance(v, str):
        raise ValueError(f"config.json: 'vault' metin olmalı ({type(v).__name__} değil)")
    if p is not None and not isinstance(p, str):
        raise ValueError(f"config.json: 'projects' metin olmalı ({type(p).__name__} değil)")
    if p and v and Path(v).expanduser().resolve() == root:
        return Path(p).expanduser()
    return root.parent / PROJECTS_DIR_NAME


def add(root: Path, project_id: str, aliases: list[str], title: str, now: str) -> Path:
    if not schema.SCOPE_RE.match(project_id) or project_id == schema.GLOBAL_SCOPE:
        raise ValueError(f"geçersiz project_id: {project_id!r}")
    d = Path(root) / "projects"
    d.mkdir(parents=True, exist_ok=True)
    norm = sorted({str(Path(a).expanduser().resolve()) for a in aliases})
    meta = {"project_id": project_id, "aliases": norm, "title": title or project_id, "created": now}
    body = f"# {title or project_id}\n"
    # `projects/` da authored kayıttır ve git'e girer: notlarla aynı gizli bilgi taraması.
    leaks = secretscan.scan_record(meta, body)
    if leaks:
        raise ValueError(f"secret_detected: gizli bilgi deseni: {secretscan.describe(leaks)}; kayıt yazılmadı")
    from .vault import _atomic_write_new
    data = frontmatter.dump(meta, body)
    # Özel (tmp adı benzersiz) + yalnız-yeni yazım: eşzamanlı iki `add` aynı sürüm numarasını alıp birbirini ezmez.
    n = 1
    while True:
        p = d / (f"{project_id}.md" if n == 1 else f"{project_id}.{n}.md")
        try:
            _atomic_write_new(p, data)
            return p
        except FileExistsError:
            n += 1


def list_projects(root: Path) -> dict[str, list[str]]:
    conn = index.connect(root)
    try:
        index.index_projects(conn, root)
        conn.commit()
        out: dict[str, list[str]] = {}
        for r in conn.execute("SELECT project_id, alias FROM projects ORDER BY project_id, alias"):
            if r["alias"] != r["project_id"]:
                out.setdefault(r["project_id"], []).append(r["alias"])
            else:
                out.setdefault(r["project_id"], [])
        return out
    finally:
        conn.close()


def resolve_scope(root: Path, cwd: str | None) -> str:
    """En uzun alias öneki kazanır; eşleşme yoksa `global`. Vault'un kendisi `global`."""
    if not cwd:
        return schema.GLOBAL_SCOPE
    c = Path(cwd).expanduser()
    try:
        c = c.resolve()
    except OSError:
        return schema.GLOBAL_SCOPE
    best, best_len = schema.GLOBAL_SCOPE, -1
    for pid, aliases in list_projects(root).items():
        for a in aliases:
            ap = Path(a)
            if c == ap or ap in c.parents:
                if len(a) > best_len:
                    best, best_len = pid, len(a)
    return best


def _version_key(p: Path) -> tuple:
    stem = p.name[:-3]  # ".md"
    base, dot, n = stem.rpartition(".")
    if dot and n.isdigit():
        return (base, int(n), p.name)
    return (stem, 1, p.name)


def registry(root: Path) -> dict[str, dict]:
    """`projects/<id>[.n].md` birleşimi: {project_id: {"title", "aliases"}}. İndekse dokunmaz (doctor ve
    kart yolu indeks olmadan da okuyabilir); bozuk dosya sessizce atlanır (fail-open)."""
    d = Path(root) / "projects"
    out: dict[str, dict] = {}
    if not d.is_dir():
        return out
    # Sürüm sırası: `<id>.md` (1) < `<id>.2.md` < … < `<id>.10.md`; sözlüksel sıra `.10` < `.2` < `.md` verip en
    # ESKİ dosyanın başlığını sona bırakıyordu. Sayı sırası: en yeni sürüm son uygulanır, başlığı o belirler.
    for p in sorted(d.glob("*.md"), key=_version_key):
        try:
            meta, _ = frontmatter.parse(p.read_text(encoding="utf-8"))
        except (frontmatter.FrontmatterError, OSError, UnicodeDecodeError):
            continue
        pid = meta.get("project_id")
        if not isinstance(pid, str) or not schema.SCOPE_RE.match(pid):
            continue
        ent = out.setdefault(pid, {"title": pid, "aliases": []})
        title = meta.get("title")
        if isinstance(title, str) and title.strip():
            ent["title"] = title.strip()
        for a in meta.get("aliases") or []:
            if isinstance(a, str) and a and a not in ent["aliases"]:
                ent["aliases"].append(a)
    return out


def git_out(path: Path, *args: str) -> str | None:
    """YEREL git sorgusu: argüman listesi (shell yok), 1 sn zaman aşımı, ağ yok. Hata/zaman aşımı None.
    Yalnız okuma komutları için; bu modül diske/tarihe yazmaz."""
    # GIT_DIR/GIT_WORK_TREE gibi sızan değişkenler `-C` yolunu geçersiz kılıp satırı başka depodan kurardı.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0")
    # Kullanıcı yapılandırması çıktı biçimini bozmasın (imza satırı, renk); yalnız okuma komutları.
    safe = ("-c", "log.showSignature=false", "-c", "color.ui=false")
    try:
        r = subprocess.run(["git", *safe, "-C", str(path), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=C.get("live_git_timeout_seconds"),
                           env=env, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _live_cache_path(root: Path) -> Path:
    return Path(root) / ".bellek" / "live.json"


def _live_cache(root: Path) -> dict:
    try:
        d = json.loads(_live_cache_path(root).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError, UnicodeDecodeError):
        return {}


def _live_cache_put(root: Path, sha: str, info: dict) -> None:
    """HEAD sha'sına göre önbellek (D13: karta yazılan türev; notes/projects'e yazılmaz). Yazılamazsa sessiz."""
    d = _live_cache(root)
    d[sha] = info
    keys = list(d)[-int(C.get("live_cache_entries")):]
    try:
        p = _live_cache_path(root)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")  # eşzamanlı kancalar aynı tmp'yi ezmesin
        try:
            tmp.write_text(json.dumps({k: d[k] for k in keys}, ensure_ascii=False, sort_keys=True), encoding="utf-8", newline="")
            tmp.replace(p)
        finally:
            tmp.unlink(missing_ok=True)
    except OSError:
        pass


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _valid_live(c) -> bool:
    """Önbellekten okunan kayıt dosyadan gelir (bozulabilir/elle değişebilir): yazarken uygulanan kurallar okurken de."""
    if not isinstance(c, dict):
        return False
    v, t = c.get("version"), c.get("tag")
    return (isinstance(v, str) and bool(re.match(r"^v\d{1,4}\.\d{1,4}\.\d{1,4}$", v))
            and isinstance(t, str) and bool(LIVE_TAG_RE.match(t))
            and isinstance(c.get("tag_date"), str) and bool(_DATE_RE.match(c["tag_date"]))
            and isinstance(c.get("commit_date"), str) and bool(_DATE_RE.match(c["commit_date"]))
            and isinstance(c.get("subject"), str))


def _short(s: str, limit: int) -> str:
    s = textnorm.one_line(s)
    return s if len(s) <= limit else s[: max(0, limit - 1)].rstrip() + "…"


def live_info(root: Path, scope: str) -> dict | None:
    """Kapsam projesinin alias deposundan sürüm/commit bilgisi. Depo, etiket ya da git yoksa None (fail-open).

    Döner: {"project", "version" ("vX.Y.Z"), "tag", "tag_date", "commit_date", "subject", "head", "repo"}.
    Kart satırı yalnız doğrulanmış `vX.Y.Z` ve `YYYY-AA-GG` değerlerinden kurulur."""
    ent = registry(root).get(scope)
    if not ent:
        return None
    # S-153: projenin birden çok klonu olabilir (eski geliştirme deposu + yayın klonu); kart en yeni sürümü taşıyanı
    # gösterir, eşitlikte ilk alias. İlkini almak canlıda 25 sürüm eski satır basıyordu.
    best: tuple[tuple[int, ...], str, str, str, tuple] | None = None
    for alias in ent["aliases"]:
        repo = Path(alias).expanduser()
        if not repo.is_dir():
            continue
        head = git_out(repo, "rev-parse", "HEAD")
        if not head:
            continue
        # HEAD'den erişilen EN YÜKSEK sürüm etiketi (aynı commit'te birden çok etiket olabilir: describe keyfi seçer).
        tag, m = "", None
        for cand in (git_out(repo, "tag", "--merged", "HEAD", "--sort=-v:refname") or "").splitlines():
            m = LIVE_TAG_RE.match(cand.strip())
            if m:
                tag = cand.strip()
                break
        if not m:
            continue
        ver = tuple(int(x) for x in m.groups())
        if best is None or ver > best[0]:
            best = (ver, str(repo), head, tag, m.groups())
    if best is not None:
        _, yol, head, tag, parcalar = best
        repo = Path(yol)
        key = f"{head}:{tag}"  # aynı HEAD'e sonradan atılan etiket de yeni anahtar üretir
        cached = _live_cache(root).get(key)
        if _valid_live(cached):
            return {**cached, "subject": _short(cached["subject"], C.get("live_subject_max_chars")),
                    "project": ent["title"], "head": head, "repo": str(repo)}
        metas = git_out(repo, "log", "-1", "--format=%cs%x00%s")
        if not metas or "\x00" not in metas:
            return None
        commit_date, subject = metas.split("\x00", 1)
        tag_date = git_out(repo, "log", "-1", "--format=%cs", tag) or commit_date
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", commit_date):
            return None
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", tag_date):
            tag_date = commit_date
        info = {"version": "v" + ".".join(parcalar), "tag": tag, "tag_date": tag_date,
                "commit_date": commit_date, "subject": _short(subject, C.get("live_subject_max_chars"))}
        _live_cache_put(root, key, info)
        return {**info, "project": ent["title"], "head": head, "repo": str(repo)}
    return None


def live_line(root: Path, scope: str) -> str:
    """Kart başlığına giren TEK satır; bilgi yoksa "" (satır çıkmaz, kart yine kurulur).
    Biçim (İngilizce, modele girer): `project <ad>: vX.Y.Z (tag DATE) · last commit DATE · «<konu ≤60>»`. Diske yalnız .bellek
    önbelleği yazılır; pinned/notes/projects'e YAZILMAZ (D13)."""
    info = live_info(root, scope)
    if not info:
        return ""
    return (f"project {info['project']}: {info['version']} (tag {info['tag_date']}) · "
            f"last commit {info['commit_date']} · «{info['subject']}»")


def dumps(d: dict) -> str:
    return json.dumps(d, ensure_ascii=False, indent=2, sort_keys=True)
