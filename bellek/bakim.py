"""Bakım: hassas dosya izinleri, host dosyası yedeklerinin budanması, bayat `.git/index.lock` tespiti.

İzin kararı (tek kullanıcılı makine, umask'e saygı):
- Motorun ürettiği ve kullanıcının okumak için açmadığı hassas dosyalar 0600, dizinleri 0700: oturum
  durumları (yakalanan istemler düz metin), `index.db` ve yan dosyaları (bütün kayıt metni, enjeksiyon ve
  recall telemetrisi), `log/*.jsonl`. İzin yalnız YENİ dosyaya verilir; var olanı `doctor` bildirir,
  `doctor --fix-safe` sıkılaştırır.
- `notes/**`, `pinned/**`, `current/**` kullanıcının editörle okuduğu, git ile taşınan belgelerdir: umask'e
  bırakılır (0644 & ~umask). git yalnız çalıştırma bitini sakladığı için 0600 klonda zaten 0644'e döner;
  gizliliği vault dizininin (ev dizininin) izni sağlar. Sıkı isteyen kullanıcı umask 077 kullanır.
Windows'ta POSIX izin bitleri yoktur: bütün izin işlemleri sessizce atlanır (`enabled`, serve-token ile aynı
`os.name` ayrımı).

Bu modül YAPMAZ: dosya içeriğine dokunmaz, git deposunu değiştirmez, çalışan bir git'in kilidini silmez.
"""

from __future__ import annotations

import os
import re
import stat
import time
from pathlib import Path

PRIVATE_FILE = 0o600
PRIVATE_DIR = 0o700
PRIVATE_DIRS = (".index", ".index/sessions", ".locks")


def enabled() -> bool:
    return os.name != "nt"


def mkdir_private(path: Path, levels: int = 1) -> Path:
    """`path`'in son `levels` parçasını (yoksa) 0700 oluşturur; üst dizinler olağan izinle. Var olana dokunmaz."""
    path = Path(path)
    chain = [path, *path.parents][:max(1, levels)]
    chain[-1].parent.mkdir(parents=True, exist_ok=True)
    for d in reversed(chain):
        try:
            d.mkdir(mode=PRIVATE_DIR)
        except FileExistsError:
            pass
    return path


def open_private(path: Path, flags: int) -> int:
    """`os.open` 0600 ile (yalnız oluşturulursa uygulanır)."""
    return os.open(path, flags, PRIVATE_FILE)


def sensitive_paths(root: Path) -> list[tuple[Path, int]]:
    """[(yol, istenen izin)]: motorun hassas dizinleri ve dosyaları. Sembolik bağ listeye girmez."""
    root = Path(root)
    out = [(root / d, PRIVATE_DIR) for d in PRIVATE_DIRS]
    files = [root / ".index" / f"index.db{s}" for s in ("", "-wal", "-shm")]
    files += [root / ".index" / "hatalar.json"]  # S-100: yerel iç hata kaydı
    for d, pat in ((root / ".index" / "sessions", "*.json"), (root / "log", "*.jsonl")):
        try:
            files += sorted(d.glob(pat)) if d.is_dir() else []
        except OSError:
            continue
    out += [(f, PRIVATE_FILE) for f in files]
    return [(p, m) for p, m in out if _regular_or_dir(p, m)]


def _regular_or_dir(p: Path, want: int) -> bool:
    try:
        st = os.lstat(p)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) if want == PRIVATE_DIR else stat.S_ISREG(st.st_mode)


def loose_paths(root: Path) -> list[tuple[str, str]]:
    """[(göreli yol, mevcut izin)]: grup/diğerlerine izin veren hassas dosya/dizin. Windows'ta boş."""
    if not enabled():
        return []
    out = []
    for p, _ in sensitive_paths(root):
        try:
            mode = os.lstat(p).st_mode & 0o777
        except OSError:
            continue
        if mode & 0o077:
            out.append((p.relative_to(root).as_posix(), oct(mode)))
    return out


def tighten(root: Path) -> list[str]:
    """Gevşek hassas yolları 0600/0700 yapar (içerik değişmez; git yalnız çalıştırma bitini izler, bu
    bit dokunulmadan kalır: sıkılaştırma `git status`'ta değişiklik olarak görünmez)."""
    if not enabled():
        return []
    done = []
    # İstenen mod (`_want`) kullanılmaz: yalnız grup/diğer bitleri kalkar, sahibin bitleri (çalıştırma dahil) aynen kalır.
    for p, _want in sensitive_paths(root):
        try:
            mode = os.lstat(p).st_mode & 0o777
            if mode & 0o077:
                os.chmod(p, mode & ~0o077)  # sahibin bitleri (çalıştırma dahil) aynen kalır
                done.append(p.relative_to(root).as_posix())
        except OSError:
            continue
    return done


# ---------------------------------------------------------------- host dosyası yedekleri
# Kurulum, değişecek host dosyasının yedeğini `<ad>.bak.<n>` olarak alır (hosts/install._backup). Yalnız bu
# düzene TAM uyan düzenli dosyalar budanır; n büyüdükçe yenidir.

def backup_re(name: str) -> re.Pattern:
    return re.compile(re.escape(name) + r"\.bak\.([1-9][0-9]{0,8})")


def backups(target: Path) -> list[tuple[int, Path]]:
    """`target` için motorun yedekleri, eskiden yeniye: [(n, yol)]."""
    target = Path(target)
    rx = backup_re(target.name)
    out = []
    try:
        entries = list(target.parent.iterdir()) if target.parent.is_dir() else []
    except OSError:
        return []
    for f in entries:
        m = rx.fullmatch(f.name)
        if m and f.is_file() and not f.is_symlink():
            out.append((int(m.group(1)), f))
    return sorted(out)


def next_backup(target: Path) -> Path:
    """Sıradaki yedek adı: en büyük n + 1 (budanan aralık doldurulmaz; numara yaşı gösterir)."""
    have = backups(target)
    n = have[-1][0] + 1 if have else 1
    return Path(target).with_name(f"{Path(target).name}.bak.{n}")


def prune_backups(target: Path, keep: int) -> list[Path]:
    """En yeni `keep` yedek dışındakileri siler; silinenleri döndürür."""
    have = backups(target)
    gone = []
    for _, f in have[:max(0, len(have) - max(0, keep))]:
        try:
            f.unlink()
            gone.append(f)
        except OSError:
            continue
    return gone


def host_backup_targets(root: Path) -> list[Path]:
    from .vcs import HOST_FILES
    return [Path(root) / rel for rels in HOST_FILES.values() for rel in rels]


def excess_backups(root: Path, keep: int) -> list[str]:
    out = []
    for t in host_backup_targets(root):
        have = backups(t)
        out += [f.relative_to(root).as_posix() for _, f in have[:max(0, len(have) - keep)]]
    return out


def prune_host_backups(root: Path, keep: int) -> list[str]:
    root = Path(root)
    return [f.relative_to(root).as_posix() for t in host_backup_targets(root) for f in prune_backups(t, keep)]


# ---------------------------------------------------------------- bayat git kilidi
# `.git/index.lock` artığı sonraki her commit'i engeller. Motor onu HİÇBİR ZAMAN kancada silmez: çalışan bir
# git işleminin kilidini silmek index'i bozabilir ve kancanın bunu kesin bilmesinin ucuz yolu yoktur. doctor
# bildirir; `--fix-safe` yalnız kilit yeterince eskiyse VE bu depoda çalışan git süreci görünmüyorsa siler.
# Süreç listesi okunamıyorsa (Linux /proc yok: macOS, Windows) silmez, komutu kullanıcıya bırakır.

def git_lock(root: Path, now: float | None = None) -> dict | None:
    """{"path", "age"} ya da None (kilit yok)."""
    p = Path(root) / ".git" / "index.lock"
    try:
        st = os.lstat(p)
    except OSError:
        return None
    return {"path": p, "age": (time.time() if now is None else now) - st.st_mtime}


def git_running(root: Path) -> bool | None:
    """Bu depoda çalışan git süreci var mı (Linux /proc)? Bilinemiyorsa None."""
    proc = Path("/proc")
    if not proc.is_dir() or not (proc / "self").exists():
        return None
    try:
        want = Path(root).resolve()
    except OSError:
        return None
    try:
        pids = [d for d in proc.iterdir() if d.name.isdigit()]
    except OSError:
        return None
    for d in pids:
        try:
            argv = (d / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        if not argv or not argv[0] or os.path.basename(argv[0].decode("utf-8", "replace")) not in ("git", "git.exe"):
            continue
        if _proc_in_repo(d, argv, want):
            return True
    return False


def _proc_in_repo(d: Path, argv: list[bytes], want: Path) -> bool:
    paths = []
    try:
        paths.append(Path(os.readlink(d / "cwd")))
    except OSError:
        return True  # sürecin dizini okunamıyor: bu depoda olabilir (temkinli taraf)
    args = [a.decode("utf-8", "replace") for a in argv]
    paths += [Path(args[i + 1]) for i, a in enumerate(args[:-1]) if a == "-C"]
    for p in paths:
        try:
            r = p.resolve() if p.is_absolute() else (paths[0] / p).resolve()
        except OSError:
            return True
        if r == want or want in r.parents:
            return True
    return False
