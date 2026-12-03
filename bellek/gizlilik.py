"""Push öncesi gizlilik denetimi (`bellek gizlilik`, doctor info): git'te İZLENEN içerikte sır,
mutlak ev yolu ve e-posta arar.

Kapsam: HEAD'in yanı sıra tüm dallardan erişilebilen bloblar (commit yoksa indeksteki izlenen
dosyalar). Push edilen şey yalnız son ağaç değil, geçmiştir de: bir kez commit edilmiş sır
klonda kalır. Bu yüzden geçmiş taranır. Tarama SINIRLIDIR (`constants`: nesne, blob ve bayt
tavanı); tavan aşılırsa rapor "kısmi" der, sessizce eksik tarama yapmaz.

Sır deseni `secretscan`'den gelir (`filescan.level_for`: kaynak/belge yalnız biçimli belirteçler,
elle yazılan yüzey ve tehlikeli adlı dosya bütün desenler). Sonuç gizli DEĞERİ asla taşımaz:
yalnız desen adı ve `yol:satır` konumu.

Bu modül YAZMAZ: günlük satırı, indeks ve git durumu değişmez; ağa çıkmaz, push etmez.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from . import constants as C, filescan, secretscan, vcs

# Ev dizini biçimleri: POSIX (/home/<ad>/, /Users/<ad>/, /root/) ve Windows (C:\Users\<ad>\).
ABS_HOME = re.compile(r"(?<![\w.-])(?:/(?:home|Users)/[A-Za-z0-9._-]+/|/root/|[A-Za-z]:[\\/]Users[\\/][^\\/\s]+[\\/])")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET_LINES = {name: rx for name, rx in secretscan.PATTERNS}
DANGEROUS = "tehlikeli_ad"


def _git(root: Path, *args: str, data: bytes | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), *args], input=data,
                              capture_output=True, timeout=vcs.TIMEOUT * 3)
    except (subprocess.TimeoutExpired, OSError):
        # Zaman aşımı/çalıştırılamama: taranamadı demektir; çağıranlar bunu "kısmi" sayar (sessiz temiz değil).
        return subprocess.CompletedProcess(["git", *args], 128, b"", b"git failed")


def _remote_has_refs(root: Path, remote: str) -> bool:
    r = _git(root, "for-each-ref", "--count=1", "--format=%(refname)", f"refs/remotes/{remote}/")
    return r.returncode == 0 and bool(r.stdout.strip())


def _tracked_objects(root: Path, remote: str | None = None) -> tuple[dict[str, set[str]], bool]:
    """{blob_oid: {yol}} ve sınır nedeniyle kesildi mi. Önce tüm dallardan erişilebilen nesneler;
    commit yoksa indeksteki izlenen dosyalar. `remote` verilirse o uzağın izleme dallarından erişilebilen
    nesneler dışarıda kalır (zaten gönderilmiş: yeniden taramak kapıya bir şey katmaz)."""
    limit = C.get("gizlilik_max_objects")
    neg = ["--not", f"--remotes={remote}"] if remote else []
    r = _git(root, "rev-list", "--objects", "--all", *neg)
    if remote and r.returncode == 0:
        # Artımlı tarama: boş çıktı "gönderilecek yeni nesne yok" demektir; tam geçmişe düşülmez.
        out: dict[str, set[str]] = {}
        for n, line in enumerate(r.stdout.decode("utf-8", "replace").splitlines()):
            if n >= limit:
                return out, True
            oid, _, path = line.partition(" ")
            if path:
                out.setdefault(oid, set()).add(path)
        return out, False
    if r.returncode != 0 or not r.stdout.strip():
        r = _git(root, "rev-list", "--objects", "HEAD")
    out: dict[str, set[str]] = {}
    if r.returncode == 0 and r.stdout.strip():
        for n, line in enumerate(r.stdout.decode("utf-8", "replace").splitlines()):
            if n >= limit:
                return out, True
            oid, _, path = line.partition(" ")
            if path:
                out.setdefault(oid, set()).add(path)
        return out, False
    # Commit yok (yeni `git init`): izlenen/staged dosyalar da push edilecek ağacın parçasıdır.
    r = _git(root, "ls-files", "-s", "-z")
    for n, rec in enumerate(x for x in r.stdout.decode("utf-8", "replace").split("\0") if x):
        if n >= limit:
            return out, True
        try:
            meta, path = rec.split("\t", 1)
            oid = meta.split()[1]
        except (ValueError, IndexError):
            continue
        out.setdefault(oid, set()).add(path)
    return out, False


def _more_paths(root: Path, objects: dict[str, set[str]], remote: str | None = None) -> None:
    """`rev-list --objects` her blobu YALNIZ ilk görülen yolla verir; aynı içerik başka (ör. `id_rsa`) adla da
    commit'lenmiş olabilir. Geçmişin ham değişiklik listesinden her blobun bütün yolları eklenir (en iyi çaba)."""
    neg = ["--not", f"--remotes={remote}"] if remote else []
    r = _git(root, "log", "--all", *neg, "--raw", "--no-abbrev", "--no-renames", "--root", "-m", "-z", "--format=")
    if r.returncode != 0:
        return
    parts = r.stdout.decode("utf-8", "replace").split("\0")
    limit = C.get("gizlilik_max_objects") * 4
    for n in range(len(parts) - 1):
        meta = parts[n]
        if n >= limit:
            break
        if meta.startswith(":"):
            f = meta.split()
            if len(f) >= 5 and f[4][:1] in "AMC" and f[3] in objects:
                objects[f[3]].add(parts[n + 1])


def _blob_sizes(root: Path, oids: list[str]) -> dict[str, int]:
    if not oids:
        return {}
    r = _git(root, "cat-file", "--batch-check", data="".join(o + "\n" for o in oids).encode())
    out = {}
    if r.returncode != 0:
        return out
    for line in r.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[1] == "blob" and parts[2].isdigit():
            out[parts[0]] = int(parts[2])
    return out


def _blobs(root: Path, oids: list[str]) -> dict[str, bytes]:
    """Tek `cat-file --batch`; sıra girdi sırasıdır (git sözleşmesi)."""
    if not oids:
        return {}
    r = _git(root, "cat-file", "--batch", data="".join(o + "\n" for o in oids).encode())
    buf, pos, out = r.stdout, 0, {}
    if r.returncode != 0:
        return out
    for oid in oids:
        end = buf.find(b"\n", pos)
        head = buf[pos:end].split()
        if end < 0 or len(head) != 3 or head[1] != b"blob" or not head[2].isdigit():
            break
        size = int(head[2])
        out[oid] = buf[end + 1:end + 1 + size]
        pos = end + 1 + size + 1
    return out


def _line(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def _secret_line(text: str, name: str) -> int:
    if name == "password_phrase":  # tek desen değil, işlev: satır satır ara
        for n, ln in enumerate(text.split("\n"), 1):
            if secretscan._password_phrase(ln):
                return n
        return 0
    rx = _SECRET_LINES.get(name)
    m = rx.search(text) if rx else None
    return _line(text, m.start()) if m else 0


def _path_of(paths: set[str]) -> str:
    return sorted(paths)[0]


def push_check(root: Path, remote: str | None = None) -> dict:
    """Git'te izlenen içeriğin gizlilik raporu. Kararlı biçim:
    `{"secrets": [...], "abs_paths": n, "emails": n, "ok": bool, ...}`. Sır bulunursa `ok` False.

    `remote` verilirse (gönderim kapısı) yalnız o uzağa HENÜZ GÖNDERİLMEMİŞ nesneler taranır: uzakta olan
    geçmiş geri alınamaz ve zaten taranmıştır; tam geçmiş tavanı aşınca kapı kalıcı kilitlenmesin (S-91).
    Uzağın izleme dalı yoksa (ilk gönderim) tam geçmiş taranır."""
    root = Path(root)
    rep: dict = {"repo": False, "ok": True, "secrets": [], "abs_paths": 0, "emails": 0,
                 "abs_examples": [], "email_examples": [],
                 "scanned": {"objects": 0, "blobs": 0, "bytes": 0, "truncated": False}}
    if not vcs.is_repo(root):
        rep["note"] = "git deposu değil; taranacak izlenen içerik yok"
        return rep
    rep["repo"] = True
    if remote and not _remote_has_refs(root, remote):
        remote = None
    rep["kapsam"] = f"gönderilecek ({remote})" if remote else "tam geçmiş"
    objects, truncated = _tracked_objects(root, remote)
    _more_paths(root, objects, remote)
    sizes = _blob_sizes(root, list(objects))
    if objects and not sizes:
        truncated = True  # `cat-file` hiç yanıt vermedi (git hatası/zaman aşımı): temiz diye raporlanmaz
    max_blob = filescan.MAX_BYTES
    max_total = C.get("gizlilik_max_total_bytes")
    max_blobs = C.get("gizlilik_max_blobs")
    accepted, total = [], 0
    for oid, paths in objects.items():
        size = sizes.get(oid)
        if size is None or size < 0:
            continue
        if size > max_blob or len(accepted) >= max_blobs or total + size > max_total:
            truncated = True
            continue
        accepted.append(oid)
        total += size
    data = _blobs(root, accepted)
    if len(data) < len(accepted):
        truncated = True  # eksik/okunamayan nesne: tarama tam değil
    examples = C.get("gizlilik_examples")
    seen_secret: set[tuple[str, str, int]] = set()
    abs_seen: set[tuple[str, int]] = set()
    mail_seen: set[tuple[str, int]] = set()
    for oid in accepted:
        raw = data.get(oid)
        if raw is None:
            continue
        paths = objects[oid]
        rel = _path_of(paths)
        if not filescan.is_binary(raw):
            text = raw.decode("utf-8", "replace")
            # Aynı içerik birden çok yolda olabilir: EN SIKI düzey uygulanır (elle yazılan/tehlikeli adlı yol varsa "tam").
            level = "tam" if any(filescan.level_for(p) == "tam" for p in paths) else "kesin"
            for name in secretscan.scan(text, level=level):
                key = (rel, name, _secret_line(text, name))
                if key not in seen_secret:
                    seen_secret.add(key)
                    rep["secrets"].append({"path": rel, "line": key[2], "pattern": name})
            for m in ABS_HOME.finditer(text):
                rep["abs_paths"] += 1
                key = (rel, _line(text, m.start()))
                if key not in abs_seen:
                    abs_seen.add(key)
                    if len(rep["abs_examples"]) < examples:
                        rep["abs_examples"].append({"path": rel, "line": key[1]})
            for m in EMAIL.finditer(text):
                rep["emails"] += 1
                key = (rel, _line(text, m.start()))
                if key not in mail_seen:
                    mail_seen.add(key)
                    if len(rep["email_examples"]) < examples:
                        rep["email_examples"].append({"path": rel, "line": key[1]})
        for prel in sorted(paths):  # tehlikeli ad HERHANGİ bir yolda olabilir
            if filescan.dangerous_name(prel) and (prel, DANGEROUS, 0) not in seen_secret:
                seen_secret.add((prel, DANGEROUS, 0))
                rep["secrets"].append({"path": prel, "line": 0, "pattern": DANGEROUS})
    rep["secrets"].sort(key=lambda s: (s["path"], s["line"], s["pattern"]))
    rep["scanned"] = {"objects": len(sizes) or len(objects), "blobs": len(accepted), "bytes": total, "truncated": truncated}
    rep["ok"] = not rep["secrets"] and not truncated
    return rep
