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

import json
import re
import subprocess
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from . import constants as C, filescan, secretscan, vcs

# Ev dizini biçimleri: POSIX (/home/<ad>/, /Users/<ad>/, /root/) ve Windows (C:\Users\<ad>\).
ABS_HOME = re.compile(r"(?<![\w.-])(?:/(?:home|Users)/[A-Za-z0-9._-]+/|/root/|[A-Za-z]:[\\/]Users[\\/][^\\/\s]+[\\/])")
EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SECRET_LINES = {name: rx for name, rx in secretscan.PATTERNS}
DANGEROUS = "tehlikeli_ad"
BACKUP_PREFIX = "gizlilik-yedek-"
_IDENT_RX = re.compile(r"^(?P<name>.*?) <(?P<email>[^>]*)> (?P<date>\d+ [+-]\d{4})$")


class GizlilikError(RuntimeError):
    """Gizlilik denetimi ön koşul hatası (dizin yok, git deposu değil, uzak belirsiz)."""


def root_label(root: Path) -> str:
    """Taranan kökün güvenli kısa adı (dizin taban adı; mutlak ev yolu basılmaz)."""
    try:
        resolved = Path(root).expanduser().resolve()
    except OSError:
        resolved = Path(root)
    return resolved.name or str(resolved)


def _git(root: Path, *args: str, data: bytes | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    run_env = vcs._env() if env is None else {**vcs._env(), **env}
    kw: dict = {"capture_output": True, "timeout": vcs.TIMEOUT * 3, "env": run_env}
    if data is None:
        kw["stdin"] = subprocess.DEVNULL
    else:
        kw["input"] = data
    try:
        return subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), *args], **kw)
    except (subprocess.TimeoutExpired, OSError):
        # Zaman aşımı/çalıştırılamama: taranamadı demektir; çağıranlar bunu "kısmi" sayar (sessiz temiz değil).
        return subprocess.CompletedProcess(["git", *args], 128, b"", b"git failed")


def resolve_repo(path: str | Path) -> Path:
    """Verilen dizinin git çalışma ağacı kökünü (`rev-parse --show-toplevel`) döndürür.
    Dizin yoksa, dizin değilse ya da git çalışma ağacı içinde değilse `GizlilikError` fırlatır."""
    raw = str(path)
    if not raw.strip():
        raise GizlilikError("--path boş olamaz")
    try:
        target = Path(raw).expanduser().resolve()
    except OSError as e:
        raise GizlilikError(f"yol açılamadı: {Path(raw).name or raw} ({type(e).__name__})") from None
    label = root_label(target)
    if not target.exists():
        raise GizlilikError(f"dizin bulunamadı: {label}")
    if not target.is_dir():
        raise GizlilikError(f"dizin değil: {label}")
    if not vcs.available():
        raise GizlilikError("git kurulu değil")
    r = _git(target, "rev-parse", "--show-toplevel")
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").lower()
        if "dubious ownership" in err:
            raise GizlilikError(f"git deposu açılamadı (sahiplik uyuşmuyor): {label}")
        if "must be run in a work tree" in err:
            raise GizlilikError(f"git çalışma ağacı değil (çıplak depo ya da .git dizini): {label}")
        raise GizlilikError(f"git deposu değil: {label}")
    top = r.stdout.decode("utf-8", "replace").rstrip("\r\n")
    if not top:
        raise GizlilikError(f"git deposu kökü okunamadı: {label}")
    try:
        resolved = Path(top).resolve()
    except OSError:
        resolved = Path(top)
    if not resolved.is_dir():
        raise GizlilikError(f"git deposu kökü bulunamadı: {label}")
    return resolved


def resolve_remote(root: Path, want: str | None = None) -> str:
    """Herhangi bir git deposu için uzak adı çözer: istenen ad, yoksa `origin`, yoksa tek uzak."""
    r = _git(root, "remote")
    if r.returncode != 0:
        raise GizlilikError(f"uzak depolar okunamadı: {root_label(root)}")
    have = [x.strip() for x in r.stdout.decode("utf-8", "replace").splitlines() if x.strip()]
    if want:
        if want not in have:
            raise GizlilikError(f"uzak depo yok: {want}")
        return want
    if "origin" in have:
        return "origin"
    if len(have) == 1:
        return have[0]
    if not have:
        raise GizlilikError("uzak depo tanımlı değil")
    raise GizlilikError(f"birden çok uzak var ({', '.join(have)}); `--gonderilecek <uzak>` ile seç")


def _remote_has_refs(root: Path, remote: str) -> bool:
    r = _git(root, "for-each-ref", "--count=1", "--format=%(refname)", f"refs/remotes/{remote}/")
    return r.returncode == 0 and bool(r.stdout.strip())


class _Eksik:
    """Taramanın tavan dışındaki eksikleri: git'in `missing` dediği nesneler ({oid: yollar}) ve düşen git çağrısı."""

    def __init__(self) -> None:
        self.kayip: dict[str, set[str]] = {}
        self.git_hatasi = False


def _commitsiz(root: Path) -> bool:
    """Yeni `git init`: HEAD doğmamış ve hiç ref yok. Bozuk ref ya da git hatası commitsiz sayılmaz."""
    if _git(root, "rev-parse", "--verify", "--quiet", "HEAD").returncode == 0:
        return False
    r = _git(root, "for-each-ref", "--count=1")
    return r.returncode == 0 and not r.stdout.strip()


def _nesne_satirlari(cikti: bytes, out: dict[str, set[str]], limit: int, eksik: _Eksik) -> bool:
    """`rev-list --objects` çıktısını `out`a ekler (`?oid` = `--missing=print`in kaybı); True: nesne tavanı aşıldı."""
    for n, line in enumerate(cikti.decode("utf-8", "replace").splitlines()):
        if n >= limit:
            return True
        oid, _, path = line.partition(" ")
        if oid.startswith("?"):
            eksik.kayip.setdefault(oid[1:], set())
        elif path:
            out.setdefault(oid, set()).add(path)
    return False


def _indeks_nesneleri(root: Path, out: dict[str, set[str]], limit: int, eksik: _Eksik) -> bool:
    """İzlenen/staged dosyaları `out`a ekler; True: nesne tavanı aşıldı. Alt modül (160000) bu depoda blob değildir."""
    r = _git(root, "ls-files", "-s", "-z")
    if r.returncode != 0:
        eksik.git_hatasi = True
        return False
    for n, rec in enumerate(x for x in r.stdout.decode("utf-8", "replace").split("\0") if x):
        if n >= limit:
            return True
        try:
            meta, path = rec.split("\t", 1)
            mode, oid = meta.split()[:2]
        except ValueError:
            continue
        if mode != "160000":
            out.setdefault(oid, set()).add(path)
    return False


def _tracked_objects(root: Path, remote: str | None, eksik: _Eksik) -> tuple[dict[str, set[str]], bool]:
    """{blob_oid: {yol}} ve sınır nedeniyle kesildi mi. Önce tüm dallardan erişilebilen nesneler;
    commit yoksa indeksteki izlenen dosyalar. `remote` verilirse o uzağın izleme dallarından erişilebilen
    nesneler dışarıda kalır (zaten gönderilmiş: yeniden taramak kapıya bir şey katmaz).

    Geçmişte kayıp nesne varsa `rev-list` düşer (S-186): kayıplar işaretlenerek yeniden listelenir, okunabilen
    kısım taranır ve eksik `eksik`e yazılır; geçmiş taranmadan indekse düşülüp temiz denmez."""
    limit = C.get("gizlilik_max_objects")
    secim = [f"--exclude=refs/heads/{BACKUP_PREFIX}*", "--all", *(["--not", f"--remotes={remote}"] if remote else [])]
    out: dict[str, set[str]] = {}
    r = r_all = _git(root, "rev-list", "--objects", *secim)
    if r.returncode == 0:
        # Artımlı taramada boş çıktı "gönderilecek yeni nesne yok" demektir; tam geçmişe düşülmez.
        if remote or r.stdout.strip():
            return out, _nesne_satirlari(r.stdout, out, limit, eksik)
        r = _git(root, "rev-list", "--objects", "HEAD")
        if r.returncode == 0 and r.stdout.strip():
            return out, _nesne_satirlari(r.stdout, out, limit, eksik)
    # `--all` boş ve HEAD doğmamış: yalnız dışlanan yedek dallar olabilir, eksik yok.
    bos = r_all.returncode == 0 and _git(root, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0
    if bos or _commitsiz(root):
        # Commit yok (yeni `git init`): izlenen/staged dosyalar da push edilecek ağacın parçasıdır.
        return out, _indeks_nesneleri(root, out, limit, eksik)
    r = _git(root, "rev-list", "--objects", "--missing=print", *secim)
    kesildi = _nesne_satirlari(r.stdout, out, limit, eksik)
    if r.returncode != 0 or not eksik.kayip:
        eksik.git_hatasi = True
    if not remote:  # geçmişin ucu okunamıyorsa bile elde duran dosyalar taranır
        kesildi = _indeks_nesneleri(root, out, limit, eksik) or kesildi
    return out, kesildi


def _more_paths(root: Path, objects: dict[str, set[str]], remote: str | None, eksik: _Eksik) -> None:
    """`rev-list --objects` her blobu YALNIZ ilk görülen yolla verir; aynı içerik başka (ör. `id_rsa`) adla da
    commit'lenmiş olabilir. Geçmişin ham değişiklik listesinden her blobun bütün yolları eklenir.

    Liste alınamazsa tarama kısmidir. Gönderim kapısında neden gönderilmiş üst commit'in kayıp ağacı olabilir (fark
    onunla alınır); o kayıp kapıyı kilitlemesin diye yollar gönderilecek commit'lerin kendi ağaçlarından okunur."""
    def ekle(oid: str, yol: str) -> None:
        yollar = objects.get(oid)
        if yollar is None:
            yollar = eksik.kayip.get(oid)
        if yollar is not None:
            yollar.add(yol)

    secim = [f"--exclude=refs/heads/{BACKUP_PREFIX}*", "--all", *(["--not", f"--remotes={remote}"] if remote else [])]
    r = _git(root, "log", *secim, "--raw", "--no-abbrev", "--no-renames", "--root", "-m", "-z", "--format=")
    if r.returncode != 0:
        if _commitsiz(root):
            return
        c = _git(root, "rev-list", *secim) if remote else None
        if c is None or c.returncode != 0:
            eksik.git_hatasi = True
            return
        for commit in c.stdout.decode("ascii", "replace").split():
            a = _git(root, "ls-tree", "-r", "-z", commit)
            if a.returncode != 0:
                eksik.git_hatasi = True
                return
            for rec in a.stdout.decode("utf-8", "replace").split("\0"):
                meta, _, yol = rec.partition("\t")
                if yol:
                    ekle(meta.split()[2], yol)
        return
    parts = r.stdout.decode("utf-8", "replace").split("\0")
    limit = C.get("gizlilik_max_objects") * 4
    for n in range(len(parts) - 1):
        meta = parts[n]
        if n >= limit:
            break
        if meta.startswith(":"):
            f = meta.split()
            if len(f) >= 5 and f[4][:1] in "AMC":
                ekle(f[3], parts[n + 1])


def _blob_sizes(root: Path, oids: list[str], eksik: _Eksik | None = None) -> dict[str, int]:
    """Blob boyutları. Klasör, etiket gibi blob olmayanlar sessizce atlanır; `missing` olanlar `eksik`e yazılır."""
    if not oids:
        return {}
    r = _git(root, "cat-file", "--batch-check", data="".join(o + "\n" for o in oids).encode())
    out = {}
    satirlar = r.stdout.decode("utf-8", "replace").splitlines() if r.returncode == 0 else []
    for line in satirlar:
        parts = line.split()
        if len(parts) == 3 and parts[1] == "blob" and parts[2].isdigit():
            out[parts[0]] = int(parts[2])
        elif eksik is not None and len(parts) == 2 and parts[1] == "missing":
            eksik.kayip.setdefault(parts[0], set())
        elif eksik is not None and not (len(parts) == 3 and parts[1] in ("tree", "commit", "tag") and parts[2].isdigit()):
            eksik.git_hatasi = True
    if eksik is not None and len(satirlar) != len(oids):
        eksik.git_hatasi = True
    return out


def kismi_neden(rep: dict) -> str:
    """Yarım kalan taramanın insan için nedeni; tam taramada boş metin."""
    if not (rep.get("scanned") or {}).get("truncated"):
        return ""
    adlar = {"kayip_nesne": f"depoda {(rep.get('kayip') or {}).get('nesne', 0)} nesne kayıp",
             "git_hatasi": "git geçmişinin bir kısmı okunamadı", "tavan": "tarama tavanı aşıldı"}
    return ", ".join(adlar[n] for n in rep.get("kismi_neden") or ["tavan"])


def onarim(rep: dict) -> str:
    """Kayıp nesne ya da git hatası varsa onarım yolu; yoksa boş metin. Değer değil, yalnız yol yazılır."""
    neden = rep.get("kismi_neden") or ()
    if "kayip_nesne" in neden:
        yollar = (rep.get("kayip") or {}).get("yollar") or []
        return ("onarım: önce yedek al, sonra `git fetch --refetch <uzak>`; gönderilmemişse dosyanın aynı hali için "
                "`git hash-object -w <dosya>`; liste: `git fsck --full`" + (f"; kayıp: {', '.join(yollar)}" if yollar else ""))
    if "git_hatasi" in neden:
        return "yeniden dene; sürerse depoyu `git fsck --full` ile denetle"
    return ""


class _OkumaHatasi(RuntimeError):
    """`cat-file --batch` başlayamadı, hatayla bitti ya da süresi doldu: o ana dek okunanlar da sayılmaz."""


def _blob_akisi(root: Path, oids: list[str]):
    """(oid, içerik) çiftlerini girdi sırasıyla TEK TEK verir (tek `cat-file --batch`); bütün çıktı belleğe alınmaz.
    Bulunamayan nesnede akış biter (eksik kalanı çağıran sayar), git hatasında ve zaman aşımında `_OkumaHatasi`.
    Süre sınırı yalnız git beklenirken işler: çağıranın nesneyi taradığı süre sayılmaz."""
    if not oids:
        return
    with tempfile.TemporaryFile() as girdi:  # boru değil: uzun liste yazılırken git de çıktıda bekleyip kilitlenmesin
        girdi.write("".join(o + "\n" for o in oids).encode())
        girdi.seek(0)
        try:
            p = subprocess.Popen(["git", *vcs.SAFE_CFG, "-C", str(root), "cat-file", "--batch"], stdin=girdi,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=vcs._env())
        except OSError:
            raise _OkumaHatasi from None
        kalan, bas = vcs.TIMEOUT * 3, time.monotonic()  # `bas` None: git beklenmiyor
        bitti = threading.Event()

        def bekci() -> None:
            while not bitti.wait(0.2):
                b = bas
                if b is not None and time.monotonic() - b > kalan:
                    p.kill()
                    return

        threading.Thread(target=bekci, daemon=True).start()
        try:
            for oid in oids:
                head = p.stdout.readline().split()
                if len(head) != 3 or head[1] != b"blob" or not head[2].isdigit():
                    break
                size = int(head[2])
                veri = p.stdout.read(size)
                if len(veri) != size or p.stdout.read(1) != b"\n":
                    break
                gecen, bas = time.monotonic() - bas, None
                kalan -= gecen
                yield oid, veri
                del veri
                bas = time.monotonic()
            while p.stdout.read(1 << 16):  # git'in çıkış kodu için kalanı boşalt
                pass
            if p.wait() != 0:
                raise _OkumaHatasi
        finally:
            bitti.set()
            if p.poll() is None:
                p.kill()
            p.stdout.close()
            p.wait()


def _blobs(root: Path, oids: list[str]) -> dict[str, bytes]:
    """Hepsi birden bellekte: yalnız toplamı tavanla sınırlı listeler için. Git hatasında boş."""
    try:
        return dict(_blob_akisi(root, oids))
    except _OkumaHatasi:
        return {}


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


def _sir_serbest(root: Path) -> tuple[str, ...]:
    """Sır taramasından muaf önekler (S-134): yalnız bellek kasasında (`.bellek-vault` işareti) `vcs.SIR_SERBEST`.
    Başka depoda boş: kasa dışı bir depodaki `cihaz-yedek/` klasörü her zamanki gibi taranır."""
    return tuple(vcs.SIR_SERBEST) if (Path(root) / ".bellek-vault").is_file() else ()


def _hepsi_serbest(paths, serbest) -> bool:
    """Nesnenin BÜTÜN yolları muaf önekte mi (aynı içerik kasanın başka yerinde de varsa taranır)."""
    return bool(paths) and all(any(p.startswith(o) for o in serbest) for p in paths)


def push_check(root: Path, remote: str | None = None, *, kisisel: bool = True) -> dict:
    """Git'te izlenen içeriğin gizlilik raporu. Kararlı biçim:
    `{"secrets": [...], "abs_paths": n, "emails": n, "ok": bool, ...}`. Sır bulunursa `ok` False.

    `kisisel=False` (S-125): mutlak ev yolu / e-posta sayımı yapılmaz (`kisisel_atlandi: True`; sayılar 0).
    Yalnız private olduğu doğrulanmış vault için çağrılır; sır taraması ve `ok` ölçütü aynen kalır.

    `remote` verilirse (gönderim kapısı) yalnız o uzağa HENÜZ GÖNDERİLMEMİŞ nesneler taranır: uzakta olan
    geçmiş geri alınamaz ve zaten taranmıştır; tam geçmiş tavanı aşınca kapı kalıcı kilitlenmesin (S-91).
    Uzağın izleme dalı yoksa (ilk gönderim) tam geçmiş taranır."""
    root = Path(root)
    rep: dict = {"repo": False, "ok": False, "root": root_label(root), "secrets": [], "abs_paths": 0, "emails": 0,
                 "abs_examples": [], "email_examples": [],
                 "scanned": {"objects": 0, "blobs": 0, "bytes": 0, "truncated": False}}
    if not vcs.is_repo(root):
        rep["note"] = "git deposu değil; taranacak izlenen içerik yok"
        return rep
    rep["repo"] = True
    rep["kisisel_atlandi"] = not kisisel
    serbest = _sir_serbest(root)
    if remote and not _remote_has_refs(root, remote):
        remote = None
    rep["kapsam"] = f"gönderilecek ({remote})" if remote else "tam geçmiş"
    eksik = _Eksik()
    objects, truncated = _tracked_objects(root, remote, eksik)
    sizes = _blob_sizes(root, list(objects), eksik)
    _more_paths(root, objects, remote, eksik)
    max_blob = filescan.MAX_BYTES
    max_total = C.get("gizlilik_max_total_bytes")
    max_blobs = C.get("gizlilik_max_blobs")
    kapsanan, buyuk_gunluk = _gunluk_onekleri(root, objects, sizes)
    accepted, total, muaf = [], 0, 0
    for oid, paths in objects.items():
        size = sizes.get(oid)
        if size is None or size < 0:
            continue
        if serbest and _hepsi_serbest(paths, serbest):
            muaf += 1  # S-134: cihaz parçaları kasada bilerek düz durur; ne sır ne boyut sayılır
            continue
        if oid in kapsanan:
            continue  # aynı günlüğün daha yeni sürümünün bayt öneki: içeriği o sürümle taranır
        sinir = C.get("gizlilik_max_log_bytes") if oid in buyuk_gunluk else max_blob
        if size > sinir or len(accepted) >= max_blobs or total + size > max_total:
            truncated = True
            continue
        accepted.append(oid)
        total += size
    examples = C.get("gizlilik_examples")
    seen_secret: set[tuple[str, str, int]] = set()
    abs_seen: set[tuple[str, int]] = set()
    mail_seen: set[tuple[str, int]] = set()
    okunan = 0
    try:
        for oid, raw in _blob_akisi(root, accepted):
            okunan += 1
            paths = objects[oid]
            rel = _path_of(paths)
            text = raw.decode("utf-8", "replace") if not filescan.is_binary(raw) else filescan.utf16_text(raw)
            if text is not None:
                # Aynı içerik birden çok yolda olabilir: EN SIKI düzey uygulanır (elle yazılan/tehlikeli adlı yol varsa "tam").
                level = "tam" if any(filescan.level_for(p) == "tam" for p in paths) else "kesin"
                for name in secretscan.scan(text, level=level):
                    key = (rel, name, _secret_line(text, name))
                    if key not in seen_secret:
                        seen_secret.add(key)
                        rep["secrets"].append({"path": rel, "line": key[2], "pattern": name})
                if kisisel:  # S-125: private-doğrulanmış vault'ta atlanır; sır ve tehlikeli ad denetimi kalır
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
    except _OkumaHatasi:
        okunan = 0
        rep.update(secrets=[], abs_paths=0, emails=0, abs_examples=[], email_examples=[])
    if okunan < len(accepted):
        eksik.git_hatasi = True  # eksik/okunamayan nesne: tarama tam değil
    if eksik.kayip or eksik.git_hatasi:
        # Yalnız sorunlu depoda yazılır: neden tavan aşımından ayrılır (onarım ister, tavan istemez).
        rep["kismi_neden"] = [ad for ad, var in (("kayip_nesne", eksik.kayip), ("git_hatasi", eksik.git_hatasi),
                                                 ("tavan", truncated)) if var]
        if eksik.kayip:
            yollar = sorted({y for oid, ys in eksik.kayip.items() for y in ys | objects.get(oid, set())})
            rep["kayip"] = {"nesne": len(eksik.kayip), "yollar": yollar[:examples]}
        truncated = True
    rep["secrets"].sort(key=lambda s: (s["path"], s["line"], s["pattern"]))
    rep["scanned"] = {"objects": len(sizes) or len(objects), "blobs": len(accepted), "bytes": total, "truncated": truncated}
    rep["ok"] = not rep["secrets"] and not truncated
    if serbest:
        rep["sir_serbest"] = {"onek": list(serbest), "nesne": muaf}
    return rep


def _scan_rev_secrets(root: Path, rev_args: list[str]) -> list[dict]:
    """Verilen rev aralığındaki izlenen nesnelerde sır konumlarını döndürür (değer yok)."""
    limit = C.get("gizlilik_max_objects")
    r = _git(root, "rev-list", "--objects", *rev_args)
    if r.returncode != 0:
        raise GizlilikError(f"git geçmişi okunamadı: {root_label(root)}")
    objects: dict[str, set[str]] = {}
    for n, line in enumerate(r.stdout.decode("utf-8", "replace").splitlines()):
        if n >= limit:
            break
        oid, _, path = line.partition(" ")
        if path:
            objects.setdefault(oid, set()).add(path)
    sizes = _blob_sizes(root, list(objects))
    max_blob = filescan.MAX_BYTES
    max_total = C.get("gizlilik_max_total_bytes")
    max_blobs = C.get("gizlilik_max_blobs")
    serbest = _sir_serbest(root)
    accepted, total = [], 0
    for oid in objects:
        size = sizes.get(oid)
        if size is None or size < 0:
            continue
        if serbest and _hepsi_serbest(objects[oid], serbest):
            continue
        if size > max_blob or len(accepted) >= max_blobs or total + size > max_total:
            continue
        accepted.append(oid)
        total += size
    data = _blobs(root, accepted)
    seen: set[tuple[str, str, int]] = set()
    secrets: list[dict] = []
    for oid in accepted:
        raw = data.get(oid)
        if raw is None:
            continue
        paths = objects[oid]
        rel = _path_of(paths)
        text = raw.decode("utf-8", "replace") if not filescan.is_binary(raw) else filescan.utf16_text(raw)
        if text is not None:
            level = "tam" if any(filescan.level_for(p) == "tam" for p in paths) else "kesin"
            for name in secretscan.scan(text, level=level):
                key = (rel, name, _secret_line(text, name))
                if key not in seen:
                    seen.add(key)
                    secrets.append({"path": rel, "line": key[2], "pattern": name})
        for prel in sorted(paths):
            if filescan.dangerous_name(prel) and (prel, DANGEROUS, 0) not in seen:
                seen.add((prel, DANGEROUS, 0))
                secrets.append({"path": prel, "line": 0, "pattern": DANGEROUS})
    secrets.sort(key=lambda s: (s["path"], s["line"], s["pattern"]))
    return secrets


def _gunluk_onekleri(root: Path, objects: dict, sizes: dict) -> tuple[set, set]:
    """Yalnız eklenerek büyüyen günlükler (`log/*.jsonl`) her commit'te yeni bir sürüm bırakır; `counters.jsonl` 1 MiB
    blob tavanını geçince tarama "kısmi" kalıp senkronu durduruyordu (2026-12-19). Her günlük yolu için en büyük
    sürüm (`buyuk`, daha yüksek `gizlilik_max_log_bytes` tavanıyla taranır) ve onun BAYT ÖNEKİ olduğu doğrulanan
    eski sürümler (`kapsanan`, ayrıca taranmaz: içerikleri en büyük sürümde zaten var). Önek olmayan sürüm normal
    yoldan taranır ya da tavanı aşarsa tarama kısmi kalır: kapıya güvenilmez, içerik karşılaştırılır."""
    yollar: dict[str, list[str]] = {}
    for oid, paths in objects.items():
        if len(paths) == 1:
            (rel,) = tuple(paths)
            if _is_tracked_log_jsonl(rel) and isinstance(sizes.get(oid), int) and sizes[oid] >= 0:
                yollar.setdefault(rel, []).append(oid)
    kapsanan: set = set()
    buyuk: set = set()
    tavan = C.get("gizlilik_max_log_bytes")
    for oids in yollar.values():
        oids.sort(key=lambda o: sizes[o], reverse=True)
        enbuyuk = oids[0]
        if sizes[enbuyuk] > tavan:
            continue
        buyuk.add(enbuyuk)
        if len(oids) == 1:
            continue
        # En büyük sürüm ilk gelir ve bellekte kalır; eskiler tek tek karşılaştırılıp bırakılır (yüzlerce sürüm olabilir).
        ana, onekler = None, set()
        try:
            for o, b in _blob_akisi(root, oids):
                if ana is None:
                    ana = b
                elif ana.startswith(b):
                    onekler.add(o)
        except _OkumaHatasi:
            continue
        kapsanan |= onekler
    return kapsanan, buyuk


def _is_tracked_log_jsonl(rel: str) -> bool:
    return rel.startswith("log/") and rel.endswith(".jsonl") and rel.count("/") == 1


def _redact_json_value(val, level: str) -> tuple[object, list[str]]:
    if isinstance(val, str):
        return secretscan.redact_with_hits(val, level=level, replacement="[GIZLI]")
    if isinstance(val, list):
        out_list = []
        hits: list[str] = []
        for item in val:
            new_item, item_hits = _redact_json_value(item, level)
            out_list.append(new_item)
            for h in item_hits:
                if h not in hits:
                    hits.append(h)
        return out_list, hits
    if isinstance(val, dict):
        out_dict = {}
        hits = []
        for k, v in val.items():
            if isinstance(k, str):
                nk, kh = secretscan.redact_with_hits(k, level=level, replacement="[GIZLI]")
                for h in kh:
                    if h not in hits:
                        hits.append(h)
            else:
                nk = k
            nv, vh = _redact_json_value(v, level)
            for h in vh:
                if h not in hits:
                    hits.append(h)
            out_dict[nk] = nv
        return out_dict, hits
    return val, []


def _redact_jsonl_blob(raw: bytes, rel: str) -> tuple[bytes, list[dict]]:
    """`log/*.jsonl` içeriğindeki sır eşleşmelerini `[GIZLI]` ile değiştirir; (yeni_baytlar, konumlar)."""
    if filescan.is_binary(raw):
        return raw, []
    level = filescan.level_for(rel)
    out_lines: list[bytes] = []
    locations: list[dict] = []
    changed = False
    # Satırlar BAYT olarak bölünür (yalnız \n, \r\n, \r): str.splitlines U+2028 gibi ayırıcılarda da böler, JSON
    # dizesindeki böyle bir karakter satırı ikiye ayırıp satır numarasını kaydırırdı. Değişmeyen satır özgün
    # baytlarıyla kalır: UTF-8 olmayan bir bayt geçmiş yeniden yazılırken sessizce U+FFFD'ye dönmesin.
    for lineno, raw_line in enumerate(raw.splitlines(keepends=True), 1):
        line = raw_line.decode("utf-8", "replace")
        if line.endswith("\r\n"):
            body, eol = line[:-2], "\r\n"
        elif line.endswith(("\n", "\r")):
            body, eol = line[:-1], line[-1]
        else:
            body, eol = line, ""
        hits: list[str] = []
        new_body = body
        stripped = body.strip()
        parsed = None
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(body)
            except ValueError:
                parsed = None
        if parsed is not None:
            new_obj, hits = _redact_json_value(parsed, level)
            if hits:
                new_body = json.dumps(new_obj, ensure_ascii=False, sort_keys=True)
            # Güvenlik ağı: JSON serileştirme sonrası hâlâ eşleşme varsa ham satırda da maskele.
            if secretscan.scan(new_body, level=level):
                new_body, extra = secretscan.redact_with_hits(new_body, level=level, replacement="[GIZLI]")
                for h in extra:
                    if h not in hits:
                        hits.append(h)
        else:
            new_body, hits = secretscan.redact_with_hits(body, level=level, replacement="[GIZLI]")
        if hits:
            changed = True
            for pat in hits:
                locations.append({"path": rel, "line": lineno, "pattern": pat})
            out_lines.append((new_body + eol).encode("utf-8"))
        else:
            out_lines.append(raw_line)
    if not changed:
        return raw, []
    return b"".join(out_lines), locations


def _parse_commit(raw: bytes) -> tuple[str, list[str], dict[str, str], bytes]:
    sep = raw.find(b"\n\n")
    if sep < 0:
        raise GizlilikError("commit nesnesi okunamadı")
    header = raw[:sep].decode("utf-8", "replace")
    message = raw[sep + 2:]
    tree = ""
    parents: list[str] = []
    ident_env: dict[str, str] = {}
    for line in header.splitlines():
        if line.startswith("tree "):
            tree = line[5:].strip()
        elif line.startswith("parent "):
            parents.append(line[7:].strip())
        elif line.startswith("author "):
            m = _IDENT_RX.match(line[7:])
            if m:
                ident_env["GIT_AUTHOR_NAME"] = m.group("name")
                ident_env["GIT_AUTHOR_EMAIL"] = m.group("email")
                ident_env["GIT_AUTHOR_DATE"] = m.group("date")
        elif line.startswith("committer "):
            m = _IDENT_RX.match(line[10:])
            if m:
                ident_env["GIT_COMMITTER_NAME"] = m.group("name")
                ident_env["GIT_COMMITTER_EMAIL"] = m.group("email")
                ident_env["GIT_COMMITTER_DATE"] = m.group("date")
    if not tree:
        raise GizlilikError("commit ağacı okunamadı")
    return tree, parents, ident_env, message


def _build_tree(root: Path, base_tree: str, updates: list[tuple[str, str, str]]) -> str:
    with tempfile.TemporaryDirectory(prefix="bellek-gizlilik-") as td:
        idx = str(Path(td) / "index")
        env = {"GIT_INDEX_FILE": idx}
        r = _git(root, "read-tree", base_tree, env=env)
        if r.returncode != 0:
            raise GizlilikError(f"git read-tree başarısız: {r.stderr.decode('utf-8', 'replace').strip()[:160]}")
        for mode, blob_oid, rel in updates:
            r = _git(root, "update-index", "--cacheinfo", f"{mode},{blob_oid},{rel}", env=env)
            if r.returncode != 0:
                raise GizlilikError(f"git update-index başarısız: {r.stderr.decode('utf-8', 'replace').strip()[:160]}")
        r = _git(root, "write-tree", env=env)
        if r.returncode != 0:
            raise GizlilikError(f"git write-tree başarısız: {r.stderr.decode('utf-8', 'replace').strip()[:160]}")
        return r.stdout.decode("utf-8", "replace").strip()


def _commit_tree(root: Path, tree_oid: str, parents: list[str], ident_env: dict[str, str], message: bytes) -> str:
    args = ["commit-tree", tree_oid]
    for p in parents:
        args.extend(["-p", p])
    r = _git(root, *args, data=message, env=ident_env)
    if r.returncode != 0:
        raise GizlilikError(f"git commit-tree başarısız: {r.stderr.decode('utf-8', 'replace').strip()[:160]}")
    return r.stdout.decode("utf-8", "replace").strip()


def _unique_backup_branch(root: Path, branch: str) -> str:
    safe = re.sub(r"[^0-9A-Za-z._-]", "-", branch).strip("-") or "dal"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    base = f"{BACKUP_PREFIX}{safe}-{ts}"
    cand = base
    n = 1
    while _git(root, "show-ref", "--verify", "--quiet", f"refs/heads/{cand}").returncode == 0:
        cand = f"{base}-{n}"
        n += 1
    return cand


def temizle(root: Path, remote: str | None = None) -> dict:
    """Uzağa henüz gönderilmemiş (`<remote>/<branch>..HEAD`) commit'lerdeki izlenen `log/*.jsonl`
    satırlarında `secretscan` eşleşmelerini `[GIZLI]` ile maskeler, yalnız o commit'leri yeniden
    yazar, yedek dal tutar ve ardından gizlilik taramasını yeniden çalıştırır.

    Ön koşullar (aksi halde `GizlilikError`, hiçbir şeye dokunulmaz):
    - Git deposu olmalı ve çalışma ağacı temiz olmalı.
    - Ayrık HEAD olmamalı; uzak izleme dalı (`refs/remotes/<remote>/<branch>`) mevcut olmalı.
    - Zaten uzağa gönderilmiş geçmişte sır bulunmamalı (gönderilmiş geçmişe asla dokunulmaz).
    """
    root = Path(root)
    if not vcs.is_repo(root):
        raise GizlilikError(f"git deposu değil: {root_label(root)}")
    rem = resolve_remote(root, remote)

    # 1. Çalışma ağacı temiz mi?
    st = _git(root, "status", "--porcelain", "--untracked-files=all")
    if st.returncode != 0:
        raise GizlilikError(f"git durumu okunamadı: {root_label(root)}")
    if st.stdout.strip():
        raise GizlilikError("çalışma ağacı temiz değil; önce değişiklikleri commit et veya temizle")

    # 2. Geçerli dal (ayrık HEAD değil) ve uzak izleme dalı
    br = _git(root, "symbolic-ref", "--short", "HEAD")
    if br.returncode != 0 or not br.stdout.strip():
        raise GizlilikError("ayrık HEAD üzerinde temizleme yapılamaz; bir dalda olmalısın")
    branch = br.stdout.decode("utf-8", "replace").strip()
    remote_ref = f"refs/remotes/{rem}/{branch}"
    if _git(root, "rev-parse", "--verify", "--quiet", remote_ref).returncode != 0:
        raise GizlilikError(f"uzak izleme dalı bulunamadı: {rem}/{branch} (yalnız gönderilmemiş commit'ler temizlenebilir)")

    # 3. Gönderilmiş geçmişte sır varsa reddet (gönderilmiş geçmişe asla dokunulmaz)
    pushed_secrets = _scan_rev_secrets(root, [remote_ref])
    if pushed_secrets:
        locs = ", ".join(
            f"{s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"{s['path']} ({s['pattern']})"
            for s in pushed_secrets[:8]
        )
        more = f" (+{len(pushed_secrets) - 8} daha)" if len(pushed_secrets) > 8 else ""
        raise GizlilikError(
            f"gönderilmiş geçmişte ({rem}/{branch}) sır bulundu; gönderilmiş geçmiş değiştirilmez: {locs}{more}"
        )

    # 4. Gönderilmemiş commit aralığı (<remote>/<branch>..HEAD)
    head_r = _git(root, "rev-parse", "HEAD")
    if head_r.returncode != 0 or not head_r.stdout.strip():
        raise GizlilikError("HEAD okunamadı")
    old_head = head_r.stdout.decode("utf-8", "replace").strip()

    rev_r = _git(root, "rev-list", "--reverse", "--topo-order", f"{remote_ref}..HEAD")
    if rev_r.returncode != 0:
        raise GizlilikError(f"commit aralığı okunamadı: {rem}/{branch}..HEAD")
    commits = [c.strip() for c in rev_r.stdout.decode("utf-8", "replace").splitlines() if c.strip()]

    blob_cache: dict[tuple[str, str], tuple[str, bool, list[dict]]] = {}
    mapping: dict[str, str] = {}
    redacted_seen: set[tuple[str, int, str]] = set()
    redacted_locs: list[dict] = []
    rewritten_count = 0

    for old_oid in commits:
        raw_c = _git(root, "cat-file", "commit", old_oid)
        if raw_c.returncode != 0:
            raise GizlilikError(f"commit okunamadı: {old_oid[:12]}")
        tree_oid, parents, ident_env, message = _parse_commit(raw_c.stdout)
        ls_r = _git(root, "ls-tree", "-r", "-z", old_oid, "--", "log/")
        updates: list[tuple[str, str, str]] = []
        if ls_r.returncode == 0 and ls_r.stdout:
            for ent in ls_r.stdout.split(b"\0"):
                if not ent:
                    continue
                tab = ent.find(b"\t")
                if tab < 0:
                    continue
                meta = ent[:tab].decode("utf-8", "replace").split()
                rel = ent[tab + 1:].decode("utf-8", "replace")
                if len(meta) != 3 or meta[1] != "blob" or not _is_tracked_log_jsonl(rel):
                    continue
                mode, _, blob_oid = meta
                cache_key = (blob_oid, rel)
                if cache_key not in blob_cache:
                    b_r = _git(root, "cat-file", "blob", blob_oid)
                    if b_r.returncode != 0:
                        raise GizlilikError(f"blob okunamadı: {rel}")
                    new_bytes, locs = _redact_jsonl_blob(b_r.stdout, rel)
                    if locs:
                        h_r = _git(root, "hash-object", "-w", "--stdin", data=new_bytes)
                        if h_r.returncode != 0:
                            raise GizlilikError(f"blob yazılamadı: {rel}")
                        new_blob_oid = h_r.stdout.decode("utf-8", "replace").strip()
                        blob_cache[cache_key] = (new_blob_oid, True, locs)
                    else:
                        blob_cache[cache_key] = (blob_oid, False, [])
                new_blob_oid, changed, locs = blob_cache[cache_key]
                if changed:
                    updates.append((mode, new_blob_oid, rel))
                    for loc in locs:
                        key = (loc["path"], loc["line"], loc["pattern"])
                        if key not in redacted_seen:
                            redacted_seen.add(key)
                            redacted_locs.append(loc)

        new_parents = [mapping.get(p, p) for p in parents]
        if updates or new_parents != parents:
            new_tree = _build_tree(root, tree_oid, updates) if updates else tree_oid
            new_oid = _commit_tree(root, new_tree, new_parents, ident_env, message)
            mapping[old_oid] = new_oid
            rewritten_count += 1
        else:
            mapping[old_oid] = old_oid

    redacted_locs.sort(key=lambda s: (s["path"], s["line"], s["pattern"]))
    backup_branch: str | None = None
    new_head = mapping.get(old_head, old_head)

    if new_head != old_head:
        backup_branch = _unique_backup_branch(root, branch)
        br_c = _git(root, "branch", backup_branch, old_head)
        if br_c.returncode != 0:
            raise GizlilikError(f"yedek dal oluşturulamadı: {br_c.stderr.decode('utf-8', 'replace').strip()[:160]}")
        up = _git(root, "update-ref", f"refs/heads/{branch}", new_head, old_head)
        if up.returncode != 0:
            raise GizlilikError(f"dal güncellenemedi: {up.stderr.decode('utf-8', 'replace').strip()[:160]}")
        rst = _git(root, "reset", "--hard", new_head)
        if rst.returncode != 0:
            raise GizlilikError(f"çalışma ağacı güncellenemedi: {rst.stderr.decode('utf-8', 'replace').strip()[:160]}")
        # Vault git-state kaydı eski HEAD'i tutuyorsa yeni HEAD'e ilerlet (motor dışı commit sayılmasın).
        try:
            gst = vcs._load_state(root)
            if gst and gst.get("head") == old_head:
                vcs._save_state(root, {**gst, "head": new_head})
        except OSError:
            pass

    scan_rep = push_check(root, remote=rem)
    return {
        "ok": scan_rep["ok"],
        "root": root_label(root),
        "branch": branch,
        "remote": rem,
        "range": f"{rem}/{branch}..HEAD",
        "rewritten_commits": rewritten_count,
        "backup_branch": backup_branch,
        "redacted": redacted_locs,
        "scan": scan_rep,
    }
