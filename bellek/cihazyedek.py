"""Cihaz yedeği (S-132): GitHub'ın getiremediği cihaz parçaları kasada ŞİFRELİ durur.

Laptop kurtarma sınaması (2026-12-12) yalnız GitHub'la 52 öğeden 25'inin geri geldiğini gösterdi: cihaz kimliği,
`~/.config/bellek` (LLM anahtarı, gece ayarı), Telegram belirteci/ayarı/eşleşmesi/kuyruğu, MCP girişleri ve
kayıtları, elle eklenen skill'ler ve proje klasöründe gönderilmemiş iş yalnız yerel yedekte vardı. Bu modül onları
kasanın içinde, `cihaz-yedek/` altında şifreli tutar; kasa zaten gizli depoya senkronlanır.

Şifreleme `age` ile (dış program; motor stdlib kalır):
- `cihaz-yedek/alici.txt`: açık anahtar (`age1…`). Yedek almak YALNIZ bunu ister: hiçbir cihazda sır gerekmez,
  otomatik senkron yedeği kendiliğinden tazeler.
- `cihaz-yedek/anahtar.age`: gizli anahtar, kullanıcının parolasıyla kilitli (`age -p`, scrypt). Parola yalnız
  kullanıcının terminalinde, `age`'in kendi isteminde yazılır; motor parolayı görmez, saklamaz.
- `cihaz-yedek/<cihaz>/paket.age`: o cihazın şifreli paketi (tar.gz). `icerik.json`: şifresiz özet (öğe adları,
  sayılar; değer ya da özet yok). `projeler.json`: proje klasörünün YALNIZ bilgi listesi (ad, yol, uzak, dal,
  son commit, kirli mi); içerik gitmez.
- Kasaya bağlı projeler (gömülü motorun kaynak klonu, servis birimlerinin gösterdiği proje, `bagli-projeler.txt`)
  için pakete yalnız uzaklarda olmayan commit'ler (git bundle), commit edilmemiş değişiklik ve küçük izlenmeyen
  dosyalar girer; kod zaten kendi deposundadır.

Paket içeriği değişmedikçe yeniden şifrelenmez (age çıktısı her seferinde farklıdır, kasa geçmişi şişmesin): son
paketin düz içerik özeti cihazda `~/.local/state/bellek/cihaz-yedek.json`'da durur, kasaya yazılmaz.

Bu modül YAPMAZ: parola sormaz ya da okumaz, servis etkinleştirmez, var olan dosyanın üstüne `--ustune` olmadan
yazmaz, ağa çıkmaz (geri yüklemede eksik proje klonu dışında).
"""

from __future__ import annotations

import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import _io

DIZIN = "cihaz-yedek"
ALICI = f"{DIZIN}/alici.txt"
ANAHTAR = f"{DIZIN}/anahtar.age"
BAGLI_LISTE = f"{DIZIN}/bagli-projeler.txt"
PAKET = "paket.age"
ICERIK = "icerik.json"
PROJELER = "projeler.json"
SURUM = 1
KIMLIK_ONBELLEK = "cihaz-yedek-kimlik.txt"  # ~/.config/bellek altında, 0600; pakete GİRMEZ
OTO_ARALIK_SN = 30 * 60
DOSYA_SINIR = 2 * 1024 * 1024          # tek dosya: üstü atlanır (adıyla icerik.json'a)
TOPLAM_SINIR = 64 * 1024 * 1024        # paket düz boyutu: aşılırsa yedek alınmaz
ATLANAN_DIZIN = {"stt", "venv", ".venv", "__pycache__", "node_modules", ".cache", "cache", "Cache", "models",
                 "model", "vektor", "ses", ".git"}
ATLANAN_DOSYA = ("*.pyc", "*.tmp", "*.lock", "*.sock")
BIRIM_ONEK = ("telegram-yonlendirici", "ema-tts", "hata-bildir")
_ALICI_RE = re.compile(r"^age1[0-9a-z]{58}$")
_AGE_TIMEOUT = 120


class YedekHata(RuntimeError):
    """Kullanıcıya gösterilen hata (değer içermez)."""


# ---------------------------------------------------------------- yollar


def _xdg(var: str, default: str) -> Path:
    x = os.environ.get(var)
    return Path(x) if x and Path(x).is_absolute() else Path.home() / default


def config_home() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def data_home() -> Path:
    return _xdg("XDG_DATA_HOME", ".local/share")


def state_home() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state")


def kimlik_onbellek() -> Path:
    return config_home() / "bellek" / KIMLIK_ONBELLEK


def durum_dosyasi() -> Path:
    return state_home() / "bellek" / "cihaz-yedek.json"


def _goster(p: Path) -> str:
    """Kasaya yazılan yol: ev dizinine göre (`~/…`); mutlak ev yolu kasaya girmez."""
    try:
        return "~/" + Path(p).relative_to(Path.home()).as_posix()
    except ValueError:
        return Path(p).as_posix()


def _coz(s: str) -> Path:
    return Path.home() / s[2:] if s.startswith("~/") else Path(s)


def _arc(p: Path) -> str | None:
    """Paketteki ad: `ev/<ev dizinine göre yol>`; ev dışındaki yol (ör. ev dışı XDG) pakete girmez."""
    try:
        return "ev/" + Path(p).relative_to(Path.home()).as_posix()
    except ValueError:
        return None


def kaynaklar() -> list[tuple[str, Path]]:
    """Pakete giren dosya/dizinler: (etiket, yol). Yalnız var olanlar alınır."""
    c, d, s, h = config_home(), data_home(), state_home(), Path.home()
    out = [
        ("bellek ayarları ve cihaz kimliği", c / "bellek"),
        ("Telegram ayarı ve belirteci", c / "telegram-yonlendirici"),
        ("Telegram eşleşmesi ve kuyruğu", s / "telegram-yonlendirici"),
        ("Telegram verisi", d / "telegram-yonlendirici"),
        ("bellek servisi ayarı", c / "bellek-servis"),
        ("bellek servisi durumu", s / "bellek-servis"),
        ("güvenlik ayarı", c / "guvenlik"),
        ("güvenlik verisi", d / "guvenlik"),
        ("MCP girişleri (OAuth)", d / "opencode" / "mcp-auth.json"),
        ("OpenCode asistan ajanı", c / "opencode" / "agents" / "asistan.md"),
        ("telegram-bildir", h / ".local" / "bin" / "telegram-bildir"),
        ("asistan-oc", h / ".local" / "bin" / "asistan-oc"),
    ]
    sd = c / "systemd" / "user"
    if sd.is_dir():
        for p in sorted(sd.iterdir()):
            if p.is_file() and not p.is_symlink() and p.name.startswith(BIRIM_ONEK):
                out.append(("servis birimi", p))
    return out


def skill_dizinleri() -> list[Path]:
    h, c = Path.home(), config_home()
    return [h / ".claude" / "skills", h / ".agents" / "skills", h / ".gemini" / "config" / "skills",
            c / "opencode" / "skills"]


def mcp_dosyalari() -> dict[str, tuple[Path, str]]:
    """host -> (dosya, MCP anahtarı)."""
    h, c = Path.home(), config_home()
    return {"claude": (h / ".claude.json", "mcpServers"),
            "opencode": (c / "opencode" / "opencode.json", "mcp"),
            "agy": (h / ".gemini" / "config" / "mcp_config.json", "mcpServers")}


def age_yolu() -> tuple[str | None, str | None]:
    return shutil.which("age"), shutil.which("age-keygen")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- toplama


def _atla(p: Path) -> bool:
    return any(fnmatch.fnmatchcase(p.name, g) for g in ATLANAN_DOSYA)


def _dosyalar(kok: Path, haric: set[Path]) -> tuple[list[Path], list[dict], list[dict]]:
    """(alınan dosyalar, atlananlar, sembolik bağlar)."""
    if kok.is_symlink():
        return [], [], [{"yol": _goster(kok), "hedef": os.readlink(kok)}]
    if kok.is_file():
        return ([kok] if kok.resolve() not in haric else []), [], []
    al, atla, bag = [], [], []
    for dp, dn, fn in os.walk(kok):
        d = Path(dp)
        keep = []
        for n in sorted(dn):
            q = d / n
            if n in ATLANAN_DIZIN:
                atla.append({"yol": _goster(q), "neden": "yeniden kurulur/önbellek"})
            elif q.is_symlink():
                bag.append({"yol": _goster(q), "hedef": os.readlink(q)})
            else:
                keep.append(n)
        dn[:] = keep
        for n in sorted(fn):
            q = d / n
            if q.is_symlink():
                bag.append({"yol": _goster(q), "hedef": os.readlink(q)})
            elif _atla(q) or q.resolve() in haric:
                continue
            elif q.is_file():
                al.append(q)
    return al, atla, bag


def _git(cwd: Path, *a: str, inp: bytes | None = None, timeout: int = 60) -> subprocess.CompletedProcess:
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    return subprocess.run(["git", "-C", str(cwd), *a], input=inp, capture_output=True, timeout=timeout, env=env)


def temiz_uzak(url: str) -> str:
    """Uzak adresinden kullanıcı/belirteç kısmı ayıklanır (`https://x:tok@host/…` → `https://host/…`)."""
    url = (url or "").strip()
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^@/]*@", r"\1", url, flags=re.I)


def _proje_bilgi(p: Path) -> dict:
    d: dict = {"ad": p.name, "yol": _goster(p)}
    if not (p / ".git").exists():
        d["git"] = False
        return d
    d["git"] = True
    r = _git(p, "remote", "get-url", "origin")
    d["uzak"] = temiz_uzak(r.stdout.decode("utf-8", "replace")) if r.returncode == 0 else None
    r = _git(p, "rev-parse", "--abbrev-ref", "HEAD")
    d["dal"] = r.stdout.decode().strip() if r.returncode == 0 else None
    r = _git(p, "log", "-1", "--format=%h %cI")
    if r.returncode == 0 and r.stdout.strip():
        h, _, t = r.stdout.decode().strip().partition(" ")
        d["son_commit"], d["son_commit_tarih"] = h, t
    r = _git(p, "status", "--porcelain", "--untracked-files=normal")
    d["kirli"] = bool(r.stdout.strip()) if r.returncode == 0 else None
    r = _git(p, "rev-list", "--count", "--branches", "--tags", "--not", "--remotes")
    d["gonderilmemis_commit"] = int(r.stdout.strip() or 0) if r.returncode == 0 else None
    return d


def bagli_projeler(root: Path, pdir: Path, metinler: list[str]) -> list[Path]:
    """Kasaya bağlı projeler: motorun kaynak klonu, toplanan ayar/birim metinlerinde adı geçen proje klasörleri,
    kullanıcının `cihaz-yedek/bagli-projeler.txt` listesi. Yalnız proje klasörünün doğrudan alt klasörleri."""
    if not pdir.is_dir():
        return []
    try:
        pr = pdir.resolve()
    except OSError:
        return []
    out: set[str] = set()
    try:
        src = Path((Path(root) / ".bellek" / "motor" / "SOURCE").read_text(encoding="utf-8").strip())
        if src.resolve().parent == pr:
            out.add(src.resolve().name)
    except (OSError, ValueError):
        pass
    adlar = {q.name for q in pr.iterdir() if q.is_dir() and not q.name.startswith(".")}
    oneks = {str(pdir).rstrip("/") + "/", str(pr).rstrip("/") + "/", _goster(pr).rstrip("/") + "/"}
    for t in metinler:
        for o in oneks:
            i = t.find(o)
            while i >= 0:
                ad = re.match(r"[^/\s\"'=:;]+", t[i + len(o):])
                if ad and ad.group(0) in adlar:
                    out.add(ad.group(0))
                i = t.find(o, i + 1)
    try:
        for ln in (Path(root) / BAGLI_LISTE).read_text(encoding="utf-8").splitlines():
            ln = ln.split("#", 1)[0].strip()
            if ln in adlar:
                out.add(ln)
    except OSError:
        pass
    return [pr / a for a in sorted(out)]


def _proje_paketi(p: Path) -> tuple[dict[str, bytes], dict]:
    """Bağlı projenin paket parçaları: gönderilmemiş commit'ler (bundle), commit edilmemiş değişiklik, küçük
    izlenmeyen dosyalar. Kod uzaktadır; burada yalnız uzağın bilmediği iş durur."""
    parca: dict[str, bytes] = {}
    bilgi = _proje_bilgi(p)
    if not bilgi.get("git"):
        bilgi["not"] = "git deposu değil: içerik alınmadı"
        return parca, bilgi
    refs = ["--branches", "--tags"]
    if _git(p, "rev-parse", "-q", "--verify", "refs/stash").returncode == 0:
        refs.append("refs/stash")
    with tempfile.TemporaryDirectory(prefix="bellek-cy-") as td:
        b = Path(td) / "is.bundle"
        r = _git(p, "bundle", "create", str(b), *refs, "--not", "--remotes", timeout=300)
        if r.returncode == 0 and b.is_file():
            parca["is.bundle"] = b.read_bytes()
    r = _git(p, "diff", "--binary", "HEAD")
    if r.returncode == 0 and r.stdout:
        parca["degisiklik.diff"] = r.stdout
    r = _git(p, "ls-files", "-z", "--others", "--exclude-standard")
    atla = []
    if r.returncode == 0:
        for rel in [x for x in r.stdout.decode("utf-8", "replace").split("\0") if x]:
            q = p / rel
            if q.is_symlink() or not q.is_file():
                continue
            if q.stat().st_size > DOSYA_SINIR:
                atla.append({"yol": rel, "boyut": q.stat().st_size})
                continue
            parca[f"izlenmeyen/{rel}"] = q.read_bytes()
    if atla:
        bilgi["atlanan_izlenmeyen"] = atla
    bilgi["pakette"] = sorted({k if not k.startswith("izlenmeyen/") else "izlenmeyen/" for k in parca})
    return parca, bilgi


def topla(root: Path) -> dict:
    """Paketin düz içeriği. {"uyeler": {arcname: (bytes, mode)}, "icerik": {...}, "projeler": [...]}"""
    from .projects import projects_dir
    root = Path(root)
    haric = {kimlik_onbellek().resolve(), durum_dosyasi().resolve()}
    uyeler: dict[str, tuple[bytes, int]] = {}
    ogeler, atlanan, baglar, metinler = [], [], [], []
    toplam = 0

    def ekle(arc: str, data: bytes, mode: int) -> None:
        nonlocal toplam
        uyeler[arc] = (data, mode & 0o777)
        toplam += len(data)

    for etiket, yol in kaynaklar():
        if not (yol.exists() or yol.is_symlink()):
            continue
        al, at, bg = _dosyalar(yol, haric)
        sayi = 0
        for f in al:
            st = f.stat()
            if st.st_size > DOSYA_SINIR:
                atlanan.append({"yol": _goster(f), "neden": "büyük", "boyut": st.st_size})
                continue
            arc = _arc(f)
            if arc is None:
                atlanan.append({"yol": _goster(f), "neden": "ev dizini dışında"})
                continue
            data = f.read_bytes()
            ekle(arc, data, st.st_mode)
            sayi += 1
            if st.st_size < 256 * 1024:
                metinler.append(data.decode("utf-8", "replace"))
        atlanan += at
        baglar += bg
        ogeler.append({"etiket": etiket, "yol": _goster(yol), "dosya": sayi})
    # MCP kayıtları: yalnız MCP bölümü (dosyanın geri kalanı her ajanın kendi önbelleği)
    mcp_ozet = {}
    for host, (f, anahtar) in mcp_dosyalari().items():
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(d, dict):
            continue
        parca: dict = {}
        if isinstance(d.get(anahtar), dict) and d[anahtar]:
            parca[anahtar] = d[anahtar]
        if host == "claude" and isinstance(d.get("projects"), dict):
            pk = {k: v["mcpServers"] for k, v in d["projects"].items()
                  if isinstance(v, dict) and isinstance(v.get("mcpServers"), dict) and v["mcpServers"]}
            if pk:
                parca["projects"] = pk
        if parca:
            ekle(f"mcp/{host}.json", json.dumps(parca, ensure_ascii=False, sort_keys=True, indent=1).encode(), 0o600)
            mcp_ozet[host] = sorted(parca.get(anahtar, {}))
            metinler.append(json.dumps(parca))
    # Elle eklenen skill'ler (motorun kendi skill'leri setup ile gelir)
    from .vcs import ENGINE_SKILLS
    skill_ozet = []
    for sd in skill_dizinleri():
        if not sd.is_dir():
            continue
        for k in sorted(sd.iterdir()):
            if k.name in ENGINE_SKILLS or k.name.startswith("."):
                continue
            if k.is_symlink():
                baglar.append({"yol": _goster(k), "hedef": os.readlink(k)})
                continue
            if not k.is_dir():
                continue
            al, at, bg = _dosyalar(k, haric)
            for f in al:
                if f.stat().st_size > DOSYA_SINIR:
                    atlanan.append({"yol": _goster(f), "neden": "büyük", "boyut": f.stat().st_size})
                    continue
                arc = _arc(f)
                if arc is not None:
                    ekle(arc, f.read_bytes(), f.stat().st_mode)
            atlanan += at
            baglar += bg
            skill_ozet.append(_goster(k))
    # Proje klasörü: bağlı olanların gönderilmemiş işi pakete, hepsi bilgi listesine
    try:
        pdir = projects_dir(root)
    except (OSError, ValueError):
        pdir = Path(root).parent / "bellek-projects"
    bagli = bagli_projeler(root, pdir, metinler)
    projeler, bagli_ozet = [], []
    if pdir.is_dir():
        bset = {b.name for b in bagli}
        for q in sorted(pdir.iterdir()):
            if not q.is_dir() or q.name.startswith(".") or q.is_symlink():
                continue
            if q.name in bset:
                parcalar, bilgi = _proje_paketi(q)
                for k, v in parcalar.items():
                    ekle(f"proje/{q.name}/{k}", v, 0o600)
                bilgi["bagli"] = True
                bagli_ozet.append(q.name)
            else:
                bilgi = _proje_bilgi(q)
                bilgi["bagli"] = False
            projeler.append(bilgi)
    # Paketten geri kurulmayan ama yeri bilinmesi gereken: wayland-mcp ve benzeri MCP program klasörleri
    yeniden = []
    w = data_home() / "wayland-mcp"
    if w.is_dir():
        yeniden.append(_proje_bilgi(w) | {"not": "ortamı yeniden kurulur; yalnız kaynağı yazılır"})
    if toplam > TOPLAM_SINIR:
        raise YedekHata(f"paket çok büyük ({toplam // (1024 * 1024)} MB > {TOPLAM_SINIR // (1024 * 1024)} MB): "
                        "icerik.json'daki büyük öğeleri gözden geçir")
    icerik = {"surum": SURUM, "ogeler": ogeler, "mcp": mcp_ozet, "skill": skill_ozet, "bagli_projeler": bagli_ozet,
              "sembolik_bag": baglar, "atlanan": atlanan, "yeniden_kurulur": yeniden,
              "dosya_sayisi": len(uyeler), "boyut": toplam}
    meta = json.dumps({"icerik": icerik, "baglar": baglar}, ensure_ascii=False, sort_keys=True, indent=1)
    uyeler["meta.json"] = (meta.encode(), 0o600)
    return {"uyeler": uyeler, "icerik": icerik, "projeler": projeler}


def ozet(uyeler: dict[str, tuple[bytes, int]], alici: str) -> str:
    """Paketin düz içerik özeti (yalnız cihazda saklanır): alıcı değişirse paket yeniden şifrelenir."""
    h = hashlib.sha256(alici.encode())
    for arc in sorted(uyeler):
        data, mode = uyeler[arc]
        h.update(f"\0{arc}\0{mode:o}\0{len(data)}\0".encode())
        h.update(data)
    return h.hexdigest()


def tar_yap(uyeler: dict[str, tuple[bytes, int]]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(None, "w:gz", fileobj=buf, format=tarfile.PAX_FORMAT) as t:
        for arc in sorted(uyeler):
            data, mode = uyeler[arc]
            ti = tarfile.TarInfo(arc)
            ti.size, ti.mode, ti.mtime = len(data), mode or 0o600, 0
            t.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


# ---------------------------------------------------------------- age


def _age(argv: list[str], inp: bytes | None, tty: bool = False) -> bytes:
    age, _ = age_yolu()
    if not age:
        raise YedekHata("`age` kurulu değil (ör. `sudo pacman -S age`, `sudo apt install age`, `brew install age`)")
    try:
        r = subprocess.run([age, *argv], input=inp, stdout=subprocess.PIPE,
                           stderr=None if tty else subprocess.PIPE, timeout=None if tty else _AGE_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise YedekHata("age zaman aşımı") from None
    if r.returncode != 0:
        err = "" if tty else (r.stderr or b"").decode("utf-8", "replace").strip().splitlines()[-1:]
        raise YedekHata(f"age başarısız (çıkış {r.returncode})" + (f": {err[0][:160]}" if err else ""))
    return r.stdout


def alici_oku(root: Path) -> str | None:
    try:
        for ln in (Path(root) / ALICI).read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if _ALICI_RE.match(ln):
                return ln
    except OSError:
        pass
    return None


def sifrele(data: bytes, alici: str) -> bytes:
    return _age(["-r", alici], data)


def _kimlik_dosyasi(kimlik: bytes, td: str) -> Path:
    p = Path(td) / "kimlik.txt"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _io.O_BINARY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(kimlik)
    return p


def coz(data: bytes, kimlik: bytes) -> bytes:
    with tempfile.TemporaryDirectory(prefix="bellek-cy-") as td:
        os.chmod(td, 0o700)
        p = _kimlik_dosyasi(kimlik, td)
        try:
            return _age(["-d", "-i", str(p)], data)
        finally:
            p.unlink(missing_ok=True)


def _kimlik_alici(kimlik: bytes) -> str | None:
    m = re.search(rb"#\s*public key:\s*(age1[0-9a-z]{58})", kimlik)
    if m:
        return m.group(1).decode()
    _, kg = age_yolu()
    if not kg:
        return None
    with tempfile.TemporaryDirectory(prefix="bellek-cy-") as td:
        p = _kimlik_dosyasi(kimlik, td)
        r = subprocess.run([kg, "-y", str(p)], capture_output=True, timeout=30)
        p.unlink(missing_ok=True)
    s = r.stdout.decode().strip()
    return s if r.returncode == 0 and _ALICI_RE.match(s) else None


def kimlik_bul(root: Path, dosya: str | None = None) -> tuple[bytes, str]:
    """Gizli anahtar: verilen dosya > cihazdaki önbellek > kasadaki parolalı anahtar (age parolayı terminalde
    kendisi sorar). (kimlik, kaynak)"""
    if dosya:
        return Path(dosya).expanduser().read_bytes(), "dosya"
    ob = kimlik_onbellek()
    if ob.is_file():
        return ob.read_bytes(), "cihazdaki anahtar"
    a = Path(root) / ANAHTAR
    if not a.is_file():
        raise YedekHata(f"kasada {ANAHTAR} yok: önce `bellek cihaz-yedek anahtar` (kullanıcı terminalinde)")
    return _age(["-d", str(a)], None, tty=True), "kasadaki parolalı anahtar"


def kimlik_sakla(kimlik: bytes) -> Path:
    p = kimlik_onbellek()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(kimlik)
    os.replace(tmp, p)
    return p


def anahtar_olustur(root: Path, sakla: bool = False, yenile: bool = False) -> dict:
    """Yeni anahtar çifti: açık yarısı `alici.txt`'ye, gizli yarısı parolayla `anahtar.age`'e. Parola `age -p`
    isteminde kullanıcının terminalinde yazılır. Çift, yazmadan önce bir deneme şifrelemesiyle doğrulanır."""
    root = Path(root)
    age, kg = age_yolu()
    if not age or not kg:
        raise YedekHata("`age` ve `age-keygen` kurulu değil (ör. `sudo pacman -S age`)")
    a, al = root / ANAHTAR, root / ALICI
    if (a.exists() or al.exists()) and not yenile:
        raise YedekHata("kasada zaten bir anahtar var; yenilemek için --yenile (eski paketler sonraki "
                        "senkronda yeni anahtarla yeniden şifrelenir)")
    r = subprocess.run([kg], capture_output=True, timeout=30)
    if r.returncode != 0:
        raise YedekHata("age-keygen başarısız")
    kimlik = r.stdout
    alici = _kimlik_alici(kimlik)
    if not alici:
        raise YedekHata("age-keygen çıktısında açık anahtar bulunamadı")
    deneme = os.urandom(32)
    if coz(sifrele(deneme, alici), kimlik) != deneme:
        raise YedekHata("anahtar çifti doğrulanamadı")
    (root / DIZIN).mkdir(parents=True, exist_ok=True)
    tmp = a.with_name(f".{a.name}.{os.getpid()}.tmp")
    try:
        r = subprocess.run([age, "-p", "-a", "-o", str(tmp)], input=kimlik, timeout=None)
        if r.returncode != 0 or not tmp.is_file():
            raise YedekHata("parolalı anahtar yazılamadı (age -p iptal edildi ya da başarısız)")
        os.replace(tmp, a)
    finally:
        tmp.unlink(missing_ok=True)
    al.write_text("# bellek cihaz yedeği açık anahtarı (gizli değil). Gizli yarısı anahtar.age içinde, parolalı.\n"
                  f"{alici}\n", encoding="utf-8", newline="")
    out = {"alici": alici, "yazilan": [ANAHTAR, ALICI], "saklandi": None}
    if sakla:
        out["saklandi"] = _goster(kimlik_sakla(kimlik))
    return out


# ---------------------------------------------------------------- yedek al


def _oku_durum() -> dict:
    try:
        d = json.loads(durum_dosyasi().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _yaz_durum(d: dict) -> None:
    p = durum_dosyasi()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8", newline="")
    os.replace(tmp, p)


def _cihaz_id(root: Path | None = None) -> tuple[str, bool]:
    """(cihaz id, misafir mi). Misafir: `BELLEK_CIHAZ` etiketi ya da kasadaki kaydı misafir diyen cihaz
    (ör. bulut oturumu); misafir yedek almaz, gizli anahtarı tutmaz, paket açmaz."""
    from . import cihaz
    k = cihaz.kimlik()
    misafir = bool(k.get("misafir"))
    if not misafir and root is not None:
        kayit = cihaz.kayit_oku(root, k["id"]) or {}
        misafir = kayit.get("misafir") is True or kayit.get("rol") == "misafir"
    return k["id"], misafir


class MisafirCihaz(RuntimeError):
    pass


def misafir_engeli(root: Path, is_: str) -> None:
    """Misafir cihazda gizli anahtara dokunan işleri durdurur."""
    cid, misafir = _cihaz_id(root)
    if misafir:
        raise MisafirCihaz(f"{cid} misafir (geçici) cihaz: {is_} burada yapılmaz; gizli anahtar misafire gelmez")


def _yaz_json_degisirse(p: Path, obj, haric=("zaman",)) -> bool:
    def norm(o):
        return {k: v for k, v in o.items() if k not in haric} if isinstance(o, dict) else o
    try:
        eski = json.loads(p.read_text(encoding="utf-8"))
        if norm(eski) == norm(obj):
            return False
    except (OSError, ValueError):
        pass
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="")
    return True


def al(root: Path, now: str | None = None, kuru: bool = False, zorla: bool = False) -> dict:
    """Bu cihazın paketini kasaya yazar (değişmediyse dokunmaz). Commit'i çağıran atar (yazılan yollar döner)."""
    root = Path(root)
    now = now or _now()
    cid, misafir = _cihaz_id(root)
    if misafir:
        return {"atlandi": "misafir (geçici) ortam: cihaz yedeği tutulmaz", "yazilan": []}
    if not cid.startswith("c-"):
        return {"atlandi": "cihaz tanıtılmamış (`bellek cihaz tanit`)", "yazilan": []}
    alici = alici_oku(root)
    if not alici:
        return {"atlandi": f"kasada açık anahtar yok ({ALICI}): `bellek cihaz-yedek anahtar`", "yazilan": []}
    t = topla(root)
    oz = ozet(t["uyeler"], alici)
    hedef = root / DIZIN / cid
    dur = _oku_durum()
    degisti = zorla or dur.get("ozet") != oz or dur.get("kasa") != str(root.resolve()) \
        or not (hedef / PAKET).is_file()
    res = {"cihaz": cid, "degisti": degisti, "icerik": t["icerik"], "projeler": len(t["projeler"]),
           "yazilan": [], "kuru": kuru}
    if kuru:
        return res
    yazilan = []
    if degisti:
        sifreli = sifrele(tar_yap(t["uyeler"]), alici)
        hedef.mkdir(parents=True, exist_ok=True)
        tmp = hedef / f".{PAKET}.{os.getpid()}.tmp"
        tmp.write_bytes(sifreli)
        os.replace(tmp, hedef / PAKET)
        yazilan.append(f"{DIZIN}/{cid}/{PAKET}")
    from . import __version__
    ic = {"surum": SURUM, "cihaz": cid, "motor": __version__, "zaman": now if degisti else
          _eski_zaman(hedef / ICERIK, now), **{k: v for k, v in t["icerik"].items() if k != "surum"}}
    if _yaz_json_degisirse(hedef / ICERIK, ic):
        yazilan.append(f"{DIZIN}/{cid}/{ICERIK}")
    pj = {"cihaz": cid, "not": "Yalnız bilgi: proje içerikleri yedeklenmez (bağlı olanların gönderilmemiş işi "
          "şifreli pakettedir).", "projeler": t["projeler"]}
    if _yaz_json_degisirse(hedef / PROJELER, pj):
        yazilan.append(f"{DIZIN}/{cid}/{PROJELER}")
    _yaz_durum({"ozet": oz, "kasa": str(root.resolve()), "zaman": now, "son_deneme": now})
    res["yazilan"] = yazilan
    return res


def _eski_zaman(p: Path, default: str) -> str:
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("zaman") or default
    except (OSError, ValueError, AttributeError):
        return default


def otomatik(root: Path, now: str) -> dict:
    """Senkron öncesi sessiz tazeleme: kurulmamışsa, misafirse, age yoksa ya da son denemeden bu yana
    `OTO_ARALIK_SN` geçmediyse hiçbir şey yapmaz. Hata senkronu durdurmaz (çağıran yutar)."""
    if os.environ.get("BELLEK_CIHAZ_YEDEK") == "0" or not alici_oku(root) or not age_yolu()[0]:
        return {"atlandi": "kapalı ya da kurulmamış"}
    dur = _oku_durum()
    try:
        son = datetime.strptime(dur.get("son_deneme", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        simdi = datetime.strptime(now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        if (simdi - son).total_seconds() < OTO_ARALIK_SN:
            return {"atlandi": "yakın zamanda denendi"}
    except ValueError:
        pass
    try:
        return al(root, now)
    finally:
        d = _oku_durum()
        d["son_deneme"] = now
        try:
            _yaz_durum(d)
        except OSError:
            pass


# ---------------------------------------------------------------- geri yükle


def cihazlar(root: Path) -> list[str]:
    d = Path(root) / DIZIN
    return sorted(p.name for p in d.iterdir() if (p / PAKET).is_file()) if d.is_dir() else []


def paket_ac(root: Path, cid: str, kimlik: bytes) -> dict[str, tarfile.TarInfo | bytes]:
    data = (Path(root) / DIZIN / cid / PAKET).read_bytes()
    duz = coz(data, kimlik)
    out = {}
    with tarfile.open(fileobj=io.BytesIO(duz), mode="r:gz") as t:
        for m in t.getmembers():
            if not m.isfile() or m.name.startswith("/") or ".." in Path(m.name).parts:
                continue
            f = t.extractfile(m)
            out[m.name] = (f.read() if f else b"", m.mode & 0o777)
    return out


def _yedekle(p: Path, ts: str) -> Path:
    b = p.with_name(f"{p.name}.bak.cihaz-yedek-{ts}")
    shutil.copy2(p, b)
    return b


def _mcp_birlestir(host: str, parca: dict, ustune: bool, kuru: bool, ts: str) -> list[str]:
    f, anahtar = mcp_dosyalari()[host]
    try:
        d = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {}
    except (OSError, ValueError):
        return [f"{_goster(f)}: okunamadı, MCP kayıtları elle eklenmeli"]
    if not isinstance(d, dict):
        return [f"{_goster(f)}: beklenmeyen biçim, atlandı"]
    eklenen = []
    def bas(hedef: dict, kaynak: dict, on: str):
        for k, v in kaynak.items():
            if k not in hedef or (ustune and hedef[k] != v):
                hedef[k] = v
                eklenen.append(f"{on}{k}")
    if isinstance(parca.get(anahtar), dict):
        bas(d.setdefault(anahtar, {}), parca[anahtar], "")
    if host == "claude" and isinstance(parca.get("projects"), dict):
        pr = d.setdefault("projects", {})
        for yol, sv in parca["projects"].items():
            bas(pr.setdefault(yol, {}).setdefault("mcpServers", {}), sv, f"{yol}:")
    if not eklenen:
        return []
    if not kuru:
        if f.is_file():
            _yedekle(f, ts)
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        os.replace(tmp, f)
    return [f"MCP {host}: {', '.join(eklenen)}"]


def _proje_geri(ad: str, parca: dict[str, bytes], bilgi: dict, pdir: Path, kuru: bool) -> list[str]:
    hedef = pdir / ad
    sat = []
    yeni = not hedef.exists()
    if yeni:
        uzak = bilgi.get("uzak")
        if not uzak:
            return [f"proje {ad}: klasör yok ve uzak adresi bilinmiyor, elle kurulmalı"]
        sat.append(f"proje {ad}: {uzak} klonlanacak" if kuru else f"proje {ad}: klonlandı ({uzak})")
        if not kuru:
            pdir.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "-q", uzak, str(hedef)], capture_output=True, timeout=1200,
                               env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            if r.returncode != 0:
                return [f"proje {ad}: klonlanamadı ({uzak}); gönderilmemiş iş pakette duruyor"]
            dal = bilgi.get("dal")
            if dal and dal != "HEAD":
                _git(hedef, "checkout", "-q", dal)
    elif kuru:
        sat.append(f"proje {ad}: klasör var, gönderilmemiş commit'ler refs/cihaz-yedek/ altına alınacak")
    if kuru:
        return sat
    with tempfile.TemporaryDirectory(prefix="bellek-cy-") as td:
        if "is.bundle" in parca:
            b = Path(td) / "is.bundle"
            b.write_bytes(parca["is.bundle"])
            r = _git(hedef, "fetch", "-q", str(b), "+refs/*:refs/cihaz-yedek/*")
            if r.returncode != 0:
                sat.append(f"proje {ad}: gönderilmemiş commit'ler alınamadı")
            else:
                dal = bilgi.get("dal")
                if yeni and dal and _git(hedef, "rev-parse", "-q", "--verify",
                                         f"refs/cihaz-yedek/heads/{dal}").returncode == 0:
                    _git(hedef, "merge", "-q", "--ff-only", f"refs/cihaz-yedek/heads/{dal}")
                sat.append(f"proje {ad}: gönderilmemiş commit'ler refs/cihaz-yedek/ altında"
                           + (f", {dal} ileri alındı" if yeni else ""))
        if "degisiklik.diff" in parca:
            if yeni:
                d = Path(td) / "d.diff"
                d.write_bytes(parca["degisiklik.diff"])
                r = _git(hedef, "apply", "--binary", str(d))
                sat.append(f"proje {ad}: commit edilmemiş değişiklik " + ("uygulandı" if r.returncode == 0 else
                                                                           "uygulanamadı"))
            else:
                k = hedef / ".git" / "cihaz-yedek-degisiklik.diff"
                k.write_bytes(parca["degisiklik.diff"])
                sat.append(f"proje {ad}: commit edilmemiş değişiklik .git/cihaz-yedek-degisiklik.diff dosyasında")
    n = 0
    for k, v in parca.items():
        if k.startswith("izlenmeyen/"):
            q = hedef / k[len("izlenmeyen/"):]
            if not q.exists():
                q.parent.mkdir(parents=True, exist_ok=True)
                q.write_bytes(v)
                n += 1
    if n:
        sat.append(f"proje {ad}: {n} izlenmeyen dosya geri kondu")
    return sat


def geri(root: Path, kimlik: bytes, cid: str | None = None, kuru: bool = False, ustune: bool = False) -> dict:
    """Paketi açar, eksik dosyaları yerine koyar (var olan farklı dosya `--ustune` olmadan atlanır), MCP kayıtlarını
    birleştirir, bağlı projelerin gönderilmemiş işini geri getirir. Servis etkinleştirmez."""
    from .projects import projects_dir
    root = Path(root)
    var = cihazlar(root)
    if not var:
        raise YedekHata("kasada cihaz paketi yok")
    if cid is None:
        bu, _ = _cihaz_id(root)
        cid = bu if bu in var else (var[0] if len(var) == 1 else None)
        if cid is None:
            raise YedekHata(f"birden çok cihaz paketi var: --cihaz ile seç ({', '.join(var)})")
    elif cid not in var:
        raise YedekHata(f"{cid} için paket yok ({', '.join(var)})")
    uyeler = paket_ac(root, cid, kimlik)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    konan, ayni, atlanan, diger = [], 0, [], []
    for arc in sorted(uyeler):
        data, mode = uyeler[arc]
        if not arc.startswith("ev/"):
            continue
        p = Path.home() / arc[3:]
        if p.is_file() and not p.is_symlink():
            if p.read_bytes() == data:
                ayni += 1
                continue
            if not ustune:
                atlanan.append(_goster(p))
                continue
            if not kuru:
                _yedekle(p, ts)
        elif p.exists() or p.is_symlink():
            atlanan.append(_goster(p))
            continue
        konan.append(_goster(p))
        if not kuru:
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, mode or 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            os.chmod(tmp, mode or 0o600)
            os.replace(tmp, p)
    for arc in sorted(uyeler):
        if arc.startswith("mcp/") and arc.endswith(".json"):
            host = arc[4:-5]
            if host in mcp_dosyalari():
                diger += _mcp_birlestir(host, json.loads(uyeler[arc][0]), ustune, kuru, ts)
    meta = json.loads(uyeler.get("meta.json", (b"{}", 0))[0] or b"{}")
    for b in meta.get("baglar", []):
        p = _coz(b.get("yol", ""))
        hedef = b.get("hedef")
        if hedef and not (p.exists() or p.is_symlink()):
            hp = (p.parent / hedef) if not os.path.isabs(hedef) else Path(hedef)
            if hp.exists():
                diger.append(f"bağ {_goster(p)} → {hedef}")
                if not kuru:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    os.symlink(hedef, p)
            else:
                diger.append(f"bağ {_goster(p)} → {hedef}: hedef yok, kurulmadı")
    try:
        pdir = projects_dir(root)
    except (OSError, ValueError):
        pdir = root.parent / "bellek-projects"
    try:
        pj = json.loads((root / DIZIN / cid / PROJELER).read_text(encoding="utf-8"))
        pbilgi = {p["ad"]: p for p in pj.get("projeler", []) if isinstance(p, dict) and p.get("bagli")}
    except (OSError, ValueError):
        pbilgi = {}
    pp: dict[str, dict[str, bytes]] = {}
    for arc, (data, _) in uyeler.items():
        if arc.startswith("proje/"):
            _, ad, rest = arc.split("/", 2)
            pp.setdefault(ad, {})[rest] = data
    for ad in sorted(set(pbilgi) | set(pp)):
        diger += _proje_geri(ad, pp.get(ad, {}), pbilgi.get(ad, {}), pdir, kuru)
    birimler = [p for p in konan if "/systemd/user/" in p]
    return {"cihaz": cid, "kuru": kuru, "konan": konan, "ayni": ayni, "atlanan": atlanan, "diger": diger,
            "birimler": [Path(b).name for b in birimler]}


# ---------------------------------------------------------------- durum


def durum(root: Path) -> dict:
    root = Path(root)
    age, kg = age_yolu()
    cid, misafir = _cihaz_id(root)
    d = {"age": bool(age and kg), "alici": bool(alici_oku(root)), "anahtar": (root / ANAHTAR).is_file(),
         "cihaz": cid, "misafir": misafir, "cihaz_paketleri": cihazlar(root),
         "anahtar_cihazda": kimlik_onbellek().is_file()}
    try:
        ic = json.loads((root / DIZIN / cid / ICERIK).read_text(encoding="utf-8"))
        d["son_yedek"] = ic.get("zaman")
        d["dosya_sayisi"] = ic.get("dosya_sayisi")
        d["bagli_projeler"] = ic.get("bagli_projeler")
    except (OSError, ValueError):
        d["son_yedek"] = None
    dur = _oku_durum()
    d["son_deneme"] = dur.get("son_deneme")
    return d
