"""Cihaz yedeği (S-132, S-134): GitHub'ın getiremediği cihaz parçaları kasanın içinde, düz dosya olarak durur.

Laptop kurtarma sınaması (2026-12-12) yalnız GitHub'la 52 öğeden 25'inin geri geldiğini gösterdi: cihaz kimliği,
`~/.config/bellek` (LLM anahtarı, gece ayarı), Telegram belirteci/ayarı/eşleşmesi/kuyruğu, MCP girişleri ve
kayıtları, elle eklenen skill'ler ve proje klasöründe gönderilmemiş iş yalnız yerel yedekte vardı. Kullanıcının
kararı (S-134): ayrı yedek ya da parola yok; tek uzak depo gizli `bellek-vault`, onu klonlayan her cihaza her şey
gelir. Bu yüzden parçalar kasada `cihaz-yedek/` altında DÜZ durur ve kasa senkronuyla gider.

- `cihaz-yedek/<cihaz>/dosyalar/`: o cihazın parçaları, ev dizinine göre yollarıyla (`ev/…`, `mcp/<ajan>.json`,
  `proje/<ad>/…`, `meta.json`). `kipler.json`: dosya kipleri (git yalnız çalıştırma bitini tutar).
- `icerik.json`: özet (öğe adları, sayılar). `projeler.json`: proje klasörünün YALNIZ bilgi listesi (ad, yol,
  uzak, dal, son commit, kirli mi); içerik gitmez.
- Kasaya bağlı projeler (gömülü motorun kaynak klonu, servis birimlerinin gösterdiği proje, `bagli-projeler.txt`)
  için yalnız uzaklarda olmayan commit'ler (git bundle), commit edilmemiş değişiklik ve küçük izlenmeyen dosyalar
  girer; kod zaten kendi deposundadır. `PROJE_SINIR`ı aşan proje yalnız listede kalır.

Ayrı komut yok: `bellek sync` öncesinde toplanır (`otomatik`, en çok 30 dakikada bir; `BELLEK_CIHAZ_YEDEK=0`
kapatır), yeni klonda `bellek setup` geri kurar (`kurulumda_geri`). Yalnız içeriği değişen dosya yazılır, artık olan
silinir (kasa geçmişi şişmesin). Sır taraması `cihaz-yedek/`i
atlar (`vcs.SIR_SERBEST`); kasanın geri kalanı eskisi gibi taranır ve kasa yalnız gizli depoya gider.

Bu modül YAPMAZ: misafir cihazda yedek almaz ya da geri yüklemez, servis etkinleştirmez, var olan dosyanın üstüne
hiç yazmaz, ağa çıkmaz (geri yüklemede eksik proje klonu dışında).
"""

from __future__ import annotations

import fnmatch
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import _io

DIZIN = "cihaz-yedek"
BAGLI_LISTE = f"{DIZIN}/bagli-projeler.txt"
AGAC = "dosyalar"
KIPLER = "kipler.json"
ICERIK = "icerik.json"
PROJELER = "projeler.json"
SURUM = 2
OTO_ARALIK_SN = 30 * 60
DOSYA_SINIR = 2 * 1024 * 1024          # tek dosya: üstü atlanır (adıyla icerik.json'a)
TOPLAM_SINIR = 64 * 1024 * 1024        # cihazın toplamı: aşılırsa yedek alınmaz
ATLANAN_DIZIN = {"stt", "venv", ".venv", "__pycache__", "node_modules", ".cache", "cache", "Cache", "models",
                 "model", "vektor", "ses", ".git",
                 "uydu-onay", "kutu-anahtar"}  # S-200: imza anahtarları; kasa öteki cihazlara gider, yenisi üretilir
ATLANAN_DOSYA = ("*.pyc", "*.tmp", "*.lock", "*.sock", "*.bak.*")  # *.bak.*: kasanın .gitignore'u da atlar
BIRIM_ONEK = ("telegram-yonlendirici", "ema-tts", "hata-bildir")
BIRIM_UZANTI = (".service", ".timer", ".path", ".socket")
PROJE_SINIR = 16 * 1024 * 1024         # bağlı projenin pakete giren işi: aşılırsa proje yalnız listede kalır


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


def durum_dosyasi() -> Path:
    return state_home() / "bellek" / "cihaz-yedek.json"


def _goster(p: Path) -> str:
    """Kasaya yazılan yol: ev dizinine göre (`~/…`); mutlak ev yolu kasaya girmez."""
    try:
        return "~/" + Path(p).relative_to(Path.home()).as_posix()
    except ValueError:
        return Path(p).as_posix()


def _ev_ici(s) -> Path | None:
    """Paketten gelen `~/…` yolu bu cihazın ev dizininde bir yola; ev dışı, mutlak ya da `..` içeren yol None.
    Paket başka bir cihazdan (ortak kasa) gelir: geri kurulum ev dizini dışına bağ ya da dosya koymaz."""
    if not isinstance(s, str) or not s.startswith("~/"):
        return None
    rel = Path(s[2:])
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        return None
    return Path.home() / rel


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
    from .isler import izin_yolu
    # S-135: cihazlar arası komut izni yerel kalır; kasadaki kopyası yeni kurulumda geri konup izni genişletemesin.
    haric = {durum_dosyasi().resolve(), izin_yolu().resolve()}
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
            if f.suffix in BIRIM_UZANTI and st.st_size < 256 * 1024:
                # bağlı proje yalnız servis birimlerinden okunur: günlükler, kuyruklar ve MCP kayıtları her
                # projenin yolunu anabilir (0.83.0'da 20 proje ve 296 MB)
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
                boy = sum(len(v) for v in parcalar.values())
                if boy > PROJE_SINIR:
                    atlanan.append({"yol": _goster(q), "neden": f"bağlı proje çok büyük ({boy // (1024 * 1024)} MB)",
                                    "boyut": boy})
                    bilgi["not"] = "pakete alınmadı: çok büyük (uzağı yoksa bütün geçmiş bundle'a girer)"
                    parcalar = {}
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
        buyuk = sorted(uyeler.items(), key=lambda kv: -len(kv[1][0]))[:3]
        raise YedekHata(f"paket çok büyük ({toplam // (1024 * 1024)} MB > {TOPLAM_SINIR // (1024 * 1024)} MB); "
                        "en büyükler: " + ", ".join(f"{a} ({len(v[0]) // (1024 * 1024)} MB)" for a, v in buyuk))
    icerik = {"surum": SURUM, "ogeler": ogeler, "mcp": mcp_ozet, "skill": skill_ozet, "bagli_projeler": bagli_ozet,
              "sembolik_bag": baglar, "atlanan": atlanan, "yeniden_kurulur": yeniden,
              "dosya_sayisi": len(uyeler), "boyut": toplam}
    meta = json.dumps({"icerik": icerik, "baglar": baglar}, ensure_ascii=False, sort_keys=True, indent=1)
    uyeler["meta.json"] = (meta.encode(), 0o600)
    return {"uyeler": uyeler, "icerik": icerik, "projeler": projeler}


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
    (ör. bulut oturumu); misafir yedek almaz, geri yükleme yapmaz."""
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
    """Misafir cihazda cihaz parçalarını eve yazan işleri durdurur."""
    cid, misafir = _cihaz_id(root)
    if misafir:
        raise MisafirCihaz(f"{cid} misafir (geçici) cihaz: {is_} burada yapılmaz; cihaz parçaları misafire kurulmaz")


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


def kok(root: Path) -> Path:
    """Cihaz paketlerinin durduğu klasör (her cihaz bir alt klasör)."""
    return Path(root) / DIZIN


def _rel(root: Path, p: Path) -> str:
    try:
        return p.relative_to(Path(root)).as_posix()
    except ValueError:
        return p.relative_to(kok(root)).as_posix()


def etkin(root: Path) -> bool:
    return kok(root).is_dir()


def _agac_yaz(hedef: Path, uyeler: dict[str, tuple[bytes, int]]) -> tuple[list[Path], list[Path]]:
    """Paketi düz dosya ağacı olarak yazar: yalnız değişen dosyaya dokunur, artık olanı siler."""
    d = hedef / AGAC
    yazilan, silinen = [], []
    for arc, (data, _) in uyeler.items():
        f = d / arc
        try:
            if f.is_file() and not f.is_symlink() and f.read_bytes() == data:
                continue
        except OSError:
            pass
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f".{f.name}.{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o600)
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, f)
        yazilan.append(f)
    if d.is_dir():
        for f in sorted(d.rglob("*"), reverse=True):
            rel = f.relative_to(d).as_posix()
            if f.is_file() or f.is_symlink():
                if rel not in uyeler:
                    f.unlink()
                    silinen.append(f)
            elif f.is_dir() and not any(f.iterdir()):
                f.rmdir()
    return yazilan, silinen


def kipleri_sikilastir(root: Path) -> int:
    """`cihaz-yedek/` altındaki dosyaları yalnız sahibi okur (0600). Git kip tutmaz: klondan 0644 gelir, içlerinde
    belirteç var. Windows'ta bir şey yapmaz."""
    if os.name == "nt" or not kok(root).is_dir():
        return 0
    n = 0
    for f in kok(root).rglob("*"):
        try:
            if f.is_file() and not f.is_symlink() and f.stat().st_mode & 0o077:
                os.chmod(f, 0o600)
                n += 1
        except OSError:
            pass
    return n


def al(root: Path, now: str | None = None, kuru: bool = False, zorla: bool = False) -> dict:
    """Bu cihazın parçalarını düz dosya olarak yazar (değişmeyen dosyaya dokunmaz). Commit'i çağıran atar."""
    root = Path(root)
    now = now or _now()
    cid, misafir = _cihaz_id(root)
    if misafir:
        return {"atlandi": "misafir (geçici) ortam: cihaz yedeği tutulmaz", "yazilan": []}
    if not cid.startswith("c-"):
        return {"atlandi": "cihaz tanıtılmamış (`bellek cihaz tanit`)", "yazilan": []}
    t = topla(root)
    hedef = kok(root) / cid
    kipler = {a: m for a, (_, m) in t["uyeler"].items()}
    res = {"cihaz": cid, "icerik": t["icerik"], "projeler": len(t["projeler"]), "yazilan": [], "kuru": kuru}
    if kuru:
        eski = paket_ac(root, cid) if (hedef / AGAC).is_dir() else {}
        res["degisti"] = {a: v[0] for a, v in eski.items()} != {a: v[0] for a, v in t["uyeler"].items()}
        return res
    yaz, sil = _agac_yaz(hedef, t["uyeler"])
    kipleri_sikilastir(root)
    yazilan = [_rel(root, f) for f in yaz + sil]
    if _yaz_json_degisirse(hedef / KIPLER, kipler, haric=()):
        yazilan.append(_rel(root, hedef / KIPLER))
    degisti = bool(yazilan) or zorla
    from . import __version__
    ic = {"surum": SURUM, "cihaz": cid, "motor": __version__, "zaman": now if degisti else
          _eski_zaman(hedef / ICERIK, now), **{k: v for k, v in t["icerik"].items() if k != "surum"}}
    if _yaz_json_degisirse(hedef / ICERIK, ic):
        yazilan.append(_rel(root, hedef / ICERIK))
    pj = {"cihaz": cid, "not": "Yalnız bilgi: proje içerikleri yedeklenmez (bağlı olanların gönderilmemiş işi "
          f"{AGAC}/proje/ altındadır).", "projeler": t["projeler"]}
    if _yaz_json_degisirse(hedef / PROJELER, pj):
        yazilan.append(_rel(root, hedef / PROJELER))
    _yaz_durum({"zaman": now, "son_deneme": now})
    res["degisti"] = degisti
    res["yazilan"] = yazilan
    return res


def _eski_zaman(p: Path, default: str) -> str:
    try:
        return json.loads(p.read_text(encoding="utf-8")).get("zaman") or default
    except (OSError, ValueError, AttributeError):
        return default


def otomatik(root: Path, now: str) -> dict:
    """Senkron öncesi sessiz toplama (ayrı komut yok, S-134): kapalıysa, misafirse, cihaz tanıtılmamışsa ya da son
    denemeden bu yana `OTO_ARALIK_SN` geçmediyse hiçbir şey yapmaz. Hata senkronu durdurmaz (çağıran yutar)."""
    if os.environ.get("BELLEK_CIHAZ_YEDEK") == "0":
        return {"atlandi": "kapalı (BELLEK_CIHAZ_YEDEK=0)"}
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
    d = kok(root)
    return sorted(p.name for p in d.iterdir() if (p / AGAC).is_dir()) if d.is_dir() else []


def paket_ac(root: Path, cid: str) -> dict[str, tuple[bytes, int]]:
    hedef = kok(root) / cid
    d = hedef / AGAC
    try:
        kipler = json.loads((hedef / KIPLER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        kipler = {}
    out = {}
    for f in sorted(d.rglob("*")):
        if f.is_file() and not f.is_symlink():
            rel = f.relative_to(d).as_posix()
            if rel.startswith("/") or ".." in Path(rel).parts:
                continue
            out[rel] = (f.read_bytes(), int(kipler.get(rel, 0o600)) & 0o777)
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
        # Paket kasadan (başka cihazdan) gelir: `-` ile başlayan "adres" git'e seçenek olarak geçerdi
        # (`--upload-pack=<komut>`, `--template=<dizin>`); dal adı da öyle.
        dal = bilgi.get("dal")
        if not isinstance(uzak, str) or uzak.startswith("-") or any(c in uzak for c in "\0\n\r") \
                or (dal is not None and (not isinstance(dal, str) or dal.startswith("-"))):
            return [f"proje {ad}: paketteki uzak adresi ya da dal adı geçersiz, klonlanmadı (elle kurulmalı)"]
        sat.append(f"proje {ad}: {uzak} klonlanacak" if kuru else f"proje {ad}: klonlandı ({uzak})")
        if not kuru:
            pdir.mkdir(parents=True, exist_ok=True)
            r = subprocess.run(["git", "clone", "-q", "--", uzak, str(hedef)], capture_output=True, timeout=1200,
                               env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
            if r.returncode != 0:
                return [f"proje {ad}: klonlanamadı ({uzak}); gönderilmemiş iş pakette duruyor"]
            if dal and dal != "HEAD":
                _git(hedef, "checkout", "-q", dal, "--")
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
            # Klonlanan depoda izlenen bir sembolik bağlantı (`a -> ~/.ssh`) yazımı proje dışına taşımasın.
            try:
                icinde = q.parent.resolve().is_relative_to(hedef.resolve())
            except OSError:
                icinde = False
            if not icinde or q.is_symlink():
                sat.append(f"proje {ad}: {k[len('izlenmeyen/'):]} proje klasörü dışını gösteriyor, konmadı")
                continue
            if not q.exists():
                q.parent.mkdir(parents=True, exist_ok=True)
                q.write_bytes(v)
                n += 1
    if n:
        sat.append(f"proje {ad}: {n} izlenmeyen dosya geri kondu")
    return sat


def geri(root: Path, cid: str | None = None, kuru: bool = False, ustune: bool = False) -> dict:
    """Paketi açar, eksik dosyaları yerine koyar (var olan farklı dosya `ustune` olmadan atlanır), MCP kayıtlarını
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
    uyeler = paket_ac(root, cid)
    from . import cihaz
    kimlik_yolu = config_home() / "bellek" / cihaz.KIMLIK_DOSYA
    if not kuru:
        kipleri_sikilastir(root)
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
            if not ustune or p == kimlik_yolu:  # başka cihazın kimliği bu cihazınkinin üstüne hiç yazılmaz
                if p == kimlik_yolu:
                    diger.append(f"cihaz kimliği {_goster(p)}: bu cihazın kendi kimliği var, korundu")
                    continue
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
    for b in meta.get("baglar", []) if isinstance(meta, dict) else []:
        p = _ev_ici(b.get("yol")) if isinstance(b, dict) else None
        if p is None:
            diger.append(f"bağ {b.get('yol') if isinstance(b, dict) else b!r}: ev dizini dışında, kurulmadı")
            continue
        hedef = b.get("hedef")
        if isinstance(hedef, str) and hedef and not (p.exists() or p.is_symlink()):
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
        pj = json.loads((kok(root) / cid / PROJELER).read_text(encoding="utf-8"))
        pbilgi = {p["ad"]: p for p in pj.get("projeler", []) if isinstance(p, dict) and p.get("bagli")}
    except (OSError, ValueError):
        pbilgi = {}
    pp: dict[str, dict[str, bytes]] = {}
    for arc, (data, _) in uyeler.items():
        if arc.startswith("proje/") and arc.count("/") >= 2:
            _, ad, rest = arc.split("/", 2)
            pp.setdefault(ad, {})[rest] = data
    for ad in sorted(set(pbilgi) | set(pp)):
        diger += _proje_geri(ad, pp.get(ad, {}), pbilgi.get(ad, {}), pdir, kuru)
    birimler = [p for p in konan if "/systemd/user/" in p]
    return {"cihaz": cid, "kuru": kuru, "konan": konan, "ayni": ayni, "atlanan": atlanan, "diger": diger,
            "birimler": [Path(b).name for b in birimler]}


def kurulumda_geri(root: Path, tanitildi: bool, secim: str | None = None) -> dict:
    """`bellek setup` sırasında cihaz parçalarını geri kurar (ayrı komut yok, S-134).

    Yalnız tanıtılmamış cihazda (kimlik dosyası yok: yeni klon) kasadaki TEK cihazın parçaları kendiliğinden kurulur;
    kasada birden çok cihaz varsa ya da cihaz zaten tanıtılmışsa yalnız `secim` (`setup --cihazdan <id>`) ile.
    Tanıtılmış cihazda kendiliğinden kurulmaz: kullanıcının sildiği bir parça kasadan geri gelmesin. Var olan farklı
    dosyaya dokunmaz; servisleri etkinleştirmez."""
    root = Path(root)
    _, misafir = _cihaz_id(root)
    if misafir:
        return {"atlandi": "misafir (geçici) ortam: cihaz parçaları kurulmaz"}
    var = cihazlar(root)
    if not var:
        return {"atlandi": "kasada cihaz parçası yok", "sessiz": True}
    if secim:
        if secim not in var:
            return {"atlandi": f"{secim} için parça yok (kasada: {', '.join(var)})"}
        return geri(root, cid=secim)
    if tanitildi:
        if set(var) <= {_cihaz_id(root)[0]}:
            return {"atlandi": "bu cihazın kendi parçaları zaten burada", "sessiz": True}
        return {"atlandi": "bu cihaz zaten kurulu; başka bir cihazın parçaları için setup --cihazdan <id> "
                           f"(kasada: {', '.join(var)})"}
    if len(var) > 1:
        return {"atlandi": f"kasada birden çok cihaz var; hangisinin parçaları gelsin: setup --cihazdan <id> "
                           f"({', '.join(var)})"}
    return geri(root, cid=var[0])


# ---------------------------------------------------------------- durum


def durum(root: Path) -> dict:
    root = Path(root)
    cid, misafir = _cihaz_id(root)
    d = {"etkin": etkin(root), "cihaz": cid, "misafir": misafir, "cihaz_paketleri": cihazlar(root)}
    try:
        ic = json.loads((kok(root) / cid / ICERIK).read_text(encoding="utf-8"))
        d["son_yedek"] = ic.get("zaman")
        d["dosya_sayisi"] = ic.get("dosya_sayisi")
        d["bagli_projeler"] = ic.get("bagli_projeler")
    except (OSError, ValueError):
        d["son_yedek"] = None
    dur = _oku_durum()
    d["son_deneme"] = dur.get("son_deneme")
    return d
