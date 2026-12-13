"""Kasa (vault) klasörünün adı ve taşınması (S-129, S-130).

Yeni kurulumların varsayılan kasa yeri `~/bellek-vault`'tur (0.79.0). Eski `~/bellek` kasaları 0.80.0'dan
itibaren kurulum (`bellek setup`) ve güncelleme (`bellek update`, `bellek guncelleme uygula`) akışında
kullanıcıya sorulmadan, insan onayı istemeden kendiliğinden `~/bellek-vault`'a taşınır (`otomatik_tasi`).
Yalnız eski varsayılan yoldaki (`~/bellek`), taşınmamış ve kullanıcı tarafından geri alınmamış kasalar
kendiliğinden taşınır; `BELLEK_KASA_OTO=0` otomatik geçişi kapatır.

Taşıma SEÇİCİDİR; eski klasör yalnız taşıma doğrulandıktan sonra silinir (S-131, `eski_sil`):
- Git'in izlediği her şey (notlar, kurallar, günlükler, gömülü motor …) ve tüm dallar, etiketler, uzak izleme
  dalları ile depo yerel ayarı yeni klasöre geçer. Hafıza eklenerek tutulur (append-only); taşımada ayıklanmaz.
- `TASINAN_DURUM` listesindeki türetilmiş durum dosyaları da taşınır: açık kurcalama kayıtları, gizlilik
  doğrulaması, gece/bakım durumu, ücretli LLM kararlarının önbelleği, vektör önbelleği, extra kurulum kaydı.
- Geri kalan her şey ESKİ klasörde olduğu gibi kalır (yeniden üretilen indeks, eski oturum dosyaları, iç hata
  günlüğü, kilitler, eski motor kopyaları, önbellekler, git reflog/stash/ulaşılamayan nesneler, git kancaları).
  Kuru koşu (`--kuru`) bu listeyi boyutlarıyla gösterir. 0.81.0'dan beri taşıma bitip `denetle` geçince, eski
  klasörde yeni kasada olmayan hiçbir veri kalmadığı doğrulanırsa eski klasör silinir; en küçük kuşkuda silme
  ertelenir ve eski klasör olduğu gibi kalır. `BELLEK_KASA_ESKI_KALSIN=1` silmeyi kapatır.
- Otomatik geçişte veri kaybı riski taşıyan bir engel varsa (commit edilmemiş değişiklik, git'in izlemediği dosya,
  git dışı kasa, korumalı kurcalama uyarısı, dolu hedef) taşıma sessizce zorlanmaz: eski klasöre dokunulmadan
  ertelenir (`durum="ertelendi"`).

Taşımadan sonra eski klasörde `.bellek-tasindi.json` işareti durur: motor orada komut çalıştırmaz, yeni yeri
söyler; ajan kancaları orada susar (PreToolUse kapısı açık kalır). Kasayı gösteren ayar dosyaları (config.json,
gece/senkron zamanlayıcıları, global ajan kancaları, Telegram/güvenlik ayarı) yedeklenip yeni yola çevrilir;
her yazılan dosya günlüğe (`~/.config/bellek/tasima.json`) yedeğiyle birlikte kaydedilir. `bellek kasa geri`
bu yedekleri geri koyar (ve bir sonraki güncellemede yeniden kendiliğinden taşınmasını engeller);
`bellek kasa denetle` her şeyin yeni yolu gösterdiğini doğrular.

Aynı modülde iki koruma da var: kasanın uzak deposu bellek motorunun kendi (herkese açık) deposu olamaz
(`motor_deposu_mu`), kasa izi taşıyan bir depo herkese açık uzağa gönderilmez (`kasa_izi`)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from . import vcs
from .vault import is_vault

KASA_ADI = "bellek-vault"
ESKI_KASA_ADI = "bellek"
TASINDI = ".bellek-tasindi.json"
GUNLUK = "tasima.json"
YEDEK_DIZIN = "tasima-yedek"

# Taşınan türetilmiş durum (git izlemez). Her biri ya güvenlik kaydı ya da yeniden üretmesi pahalı/ücretli.
TASINAN_DURUM = (
    ".index/git-taban.json",       # motor dışı commit denetiminin tabanı + AÇIK kurcalama kayıtları (güvenlik)
    ".index/senkron-durum.json",   # uzak deponun gizli olduğunun son doğrulaması, son başarılı senkron
    ".index/dikkat.json",          # durum satırındaki açık uyarılar
    ".index/gece-durum.json",      # son gece turunun sonucu
    ".index/bakim-durum.json",     # son bakım turunun sonucu
    ".index/gece-zincir.json",     # LLM halkalarının sağlık geçmişi
    ".index/ders-baseline.json",   # kullanıcının kaydettiği ders denetimi temel çizgisi
    ".index/llm_verdicts.json",    # gece LLM kararları (ücretli; yeniden sorulmasın)
    ".index/kart_kararlari.json",  # kart LLM kararları (ücretli)
    ".index/doktor_bakim.json",    # doktor bakım LLM kararları (ücretli)
    ".index/vektor.db",            # vektör önbelleği (yeniden hesaplaması uzun)
    ".bellek/extra/kurulu.json",   # kurulu extra paketlerin kaydı
    ".bellek/extra/katalog.json",
    ".bellek/extra/gosterilen.json",
)
SQLITE = (".index/vektor.db",)

# Geride kalanların kısa açıklaması (kuru koşu çıktısı ve plan belgesi bununla aynıdır).
GERIDE_ACIKLAMA = {
    ".index/index.db": "arama indeksi (yeni yerde baştan kurulur)",
    ".index/sessions": "eski ajan oturumlarının geçici durumu",
    ".index/hatalar.json": "eski iç hata günlüğü",
    ".index/vektor-sunucu.log": "vektör sunucusu günlüğü",
    ".index/sistem.json": "donanım taraması önbelleği (kendiliğinden yenilenir)",
    ".locks": "kilit dosyaları",
    ".bellek/kaynak": "eski düzenin motor kaynak kopyası",
    ".bellek/motor.prev": "bir önceki motor sürümü (geri alma kopyası)",
    ".bellek/motor.bad": "başarısız güncellemeden kalan motor kopyası",
    ".bellek/motor.new": "yarım kalmış güncelleme kopyası",
    ".bellek/serve-token": "yerel sunucu anahtarı (yeni yerde yeniden üretilir)",
    ".bellek/live.json": "canlı durum özeti (türetilmiş)",
    ".bellek/extra/depo": "extra paket deposunun önbellek kopyası (gerekirse yeniden indirilir)",
}
GIT_GERIDE = ("git reflog geçmişi", "git stash kayıtları", "ulaşılamayan git nesneleri",
              "git kancaları (.git/hooks)", ".git/info/exclude")


class KasaError(RuntimeError):
    pass


# ---------------------------------------------------------------- yardımcılar


def config_dir() -> Path:
    from .projects import _config_file
    return _config_file().parent


def gunluk_yolu() -> Path:
    return config_dir() / GUNLUK


def _xdg_config() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _git(root: Path, *args: str, timeout: float = 600) -> subprocess.CompletedProcess:
    return vcs._git(Path(root), *args, timeout=timeout)


def _git_ok(root: Path, *args: str, timeout: float = 600) -> str:
    r = _git(root, *args, timeout=timeout)
    if r.returncode != 0:
        raise KasaError(f"git {' '.join(args[:2])} başarısız: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def _sha(p: Path) -> str | None:
    try:
        return hashlib.sha256(Path(p).read_bytes()).hexdigest()
    except OSError:
        return None


def _boyut(p: Path) -> int:
    try:
        if p.is_symlink() or p.is_file():
            return p.lstat().st_size
        return sum(f.lstat().st_size for f in p.rglob("*") if f.is_file() and not f.is_symlink())
    except OSError:
        return 0


def insan_boyut(n: int) -> str:
    for birim in ("B", "KB", "MB", "GB"):
        if n < 1024 or birim == "GB":
            return f"{n:.0f} {birim}" if birim == "B" else f"{n:.1f} {birim}"
        n /= 1024
    return f"{n:.1f} GB"


def eski_varsayilan_yol() -> Path:
    return (Path.home() / ESKI_KASA_ADI).resolve()


def yeni_varsayilan_yol() -> Path:
    return (Path.home() / KASA_ADI).resolve()


def otomatik_kapali() -> bool:
    return os.environ.get("BELLEK_KASA_OTO", "").strip() == "0"


def geri_alinmis_mi(kaynak: Path) -> bool:
    """Bu klasörün önceki taşınması `bellek kasa geri` ile geri alındı mı? Öyleyse otomatik geçiş yinelenmez."""
    g = _gunluk_oku()
    if not g or g.get("durum") != "geri_alindi":
        return False
    eski = g.get("eski")
    if not isinstance(eski, str) or not eski:
        return False
    try:
        return Path(eski).expanduser().resolve() == Path(kaynak).expanduser().resolve()
    except OSError:
        return False


def tasindi(root: Path) -> dict | None:
    """Bu klasör başka yere taşınmış bir kasa mı? İşaret dosyası `{"yeni": <yol>, ...}`; yoksa/bozuksa None."""
    try:
        d = json.loads((Path(root) / TASINDI).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("yeni"), str) and d["yeni"] else None


def tasindi_iletisi(root: Path, d: dict) -> str:
    return (f"bellek: bu kasa taşındı → {d['yeni']}. Eski klasör ({root}) yalnız yedek olarak duruyor; orada "
            f"çalışma. Yeni klasörde aç ya da `bellek kasa denetle`.")


# ---------------------------------------------------------------- koruma: motor deposu, kasa izi


def motor_depolari() -> set[str]:
    """bellek motorunun ve eklerinin herkese açık depoları (`sahip/depo`, küçük harf)."""
    from . import extra, github, guncelleme, hatarapor
    s = {hatarapor.DEPO.lower()}
    urls = [guncelleme.VARSAYILAN_DEPO, extra.VARSAYILAN_DEPO]
    try:
        urls.append(guncelleme.ayar()["depo"])
    except Exception:  # noqa: BLE001 — ayar okunamadı: yerleşik liste yeter
        pass
    for u in urls:
        sl = github.remote_slug(u)
        if sl:
            s.add(sl.lower())
    return s


def motor_deposu_mu(url: str | None) -> bool:
    from . import github
    sl = github.remote_slug(url)
    return bool(sl) and sl.lower() in motor_depolari()


def uzaklar(root: Path) -> dict[str, list[str]]:
    """{uzak adı: [fetch/push adresleri]} (ağa çıkmaz)."""
    r = _git(root, "remote", "-v", timeout=30)
    out: dict[str, list[str]] = {}
    if r.returncode != 0:
        return out
    for line in r.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] not in out.get(parts[0], []):
            out.setdefault(parts[0], []).append(parts[1])
    return out


def uzak_motor_hatalari(root: Path) -> list[str]:
    """Kasanın bir uzağı motorun kendi deposunu gösteriyorsa HATA iletileri (çevrimdışı denetim)."""
    if not vcs.is_repo(root):
        return []
    hatalar = []
    for ad, urls in uzaklar(root).items():
        if any(motor_deposu_mu(u) for u in urls):
            hatalar.append(f"kasanın uzağı '{ad}' bellek motorunun kendi (herkese açık) deposunu gösteriyor — "
                           "notlar oraya gönderilmez, senkron durduruldu. Kişisel kasa için private bir depo kullan: "
                           f"`git remote set-url {ad} <private depo adresi>`")
    return hatalar


_YIL = re.compile(r"^\d{4}$")


def kasa_izi(top: Path, ref: str = "HEAD") -> str | None:
    """Bu depo bir bellek kasası gibi görünüyor mu? (`ref` ağacında kökte `.bellek-vault`, ya da kökte
    `policy.json` ile `notes/<yıl>/`.) Gerekçe metni ya da None. Okunamazsa None (karar çağırana kalır)."""
    r = _git(top, "ls-tree", "--name-only", ref, timeout=30)
    if r.returncode != 0:
        return None
    adlar = set(r.stdout.splitlines())
    if ".bellek-vault" in adlar:
        return "kökte .bellek-vault işareti var"
    if "policy.json" in adlar and "notes" in adlar:
        n = _git(top, "ls-tree", "--name-only", f"{ref}:notes", timeout=30)
        if n.returncode == 0 and any(_YIL.match(x) for x in n.stdout.splitlines()):
            return "kökte policy.json ve notes/<yıl>/ var"
    return None


# ---------------------------------------------------------------- eski yolun geçtiği metinler


def _bicim_ciftleri(eski: Path, yeni: Path) -> list[tuple[str, str]]:
    """Eski kasa yolunun metinlerde görülebilecek biçimleri ve yeni karşılıkları."""
    es, ys = str(eski), str(yeni)
    out = [(es, ys)]
    je, jy = json.dumps(es)[1:-1], json.dumps(ys)[1:-1]
    if je != es:
        out.append((je, jy))
    if os.sep != "/":
        out.append((es.replace(os.sep, "/"), ys.replace(os.sep, "/")))
    h = str(Path.home())
    if es.startswith(h + os.sep):
        rel_e = es[len(h) + 1:].replace(os.sep, "/")
        rel_y = ys[len(h) + 1:].replace(os.sep, "/") if ys.startswith(h + os.sep) else None
        for on in ("~/", "$HOME/", "${HOME}/", "%h/"):
            out.append((on + rel_e, (on + rel_y) if rel_y else ys))
    return out


def _desen(bicim: str) -> re.Pattern:
    # Önünde yol/sözcük karakteri, ardında ad devamı (`bellek-projects`, `bellek.json`) olmamalı.
    return re.compile(r"(?<![\w.~/$%{-])" + re.escape(bicim) + r"(?![\w.-])")


def yol_degistir(metin: str, eski: Path, yeni: Path) -> tuple[str, int]:
    toplam = 0
    for b_e, b_y in _bicim_ciftleri(eski, yeni):
        metin, n = _desen(b_e).subn(lambda _m, y=b_y: y, metin)
        toplam += n
    return metin, toplam


def eski_satirlar(metin: str, eski: Path) -> list[tuple[int, str]]:
    desenler = [_desen(b) for b, _ in _bicim_ciftleri(eski, eski)]
    return [(n, s.strip()[:200]) for n, s in enumerate(metin.splitlines(), 1) if any(d.search(s) for d in desenler)]


def isaretci_adaylari() -> list[tuple[Path, str, str]]:
    """Kasa yolunu tutabilen kullanıcı dosyaları: (yol, tür, açıklama). tür "yaz" → taşımada yedeklenip yeni yola
    çevrilir; "bildir" → dokunulmaz, eski yol geçiyorsa satırları gösterilir (kabuk ayarı, ajanların kendi ayarı)."""
    from . import gece
    h, c = Path.home(), _xdg_config()
    out: list[tuple[Path, str, str]] = []
    cd = config_dir()
    try:
        for f in sorted(cd.iterdir()) if cd.is_dir() else []:
            if f.is_file() and f.suffix in (".json", ".env", ".toml") and f.name not in (GUNLUK, "config.json"):
                out.append((f, "yaz", "bellek ayarı"))
    except OSError:
        pass
    sd = gece.systemd_user_dir()
    try:
        birimler = sorted(sd.glob("bellek*")) + [sd / "hata-bildir@.service"] + sorted(sd.glob("telegram-yonlendirici*"))
    except OSError:
        birimler = []
    out += [(f, "yaz", "systemd zamanlayıcısı") for f in birimler if f.is_file()]
    la = h / "Library" / "LaunchAgents"
    try:
        out += [(f, "yaz", "macOS zamanlayıcısı") for f in sorted(la.glob("com.bellek*.plist")) if f.is_file()]
    except OSError:
        pass
    for f, ne in ((h / ".claude" / "settings.json", "Claude Code global kancası"),
                  (h / ".codex" / "hooks.json", "Codex global kancası"),
                  (h / ".codex" / "config.toml", "Codex ayarı"),
                  (c / "opencode" / "plugins" / "bellek.js", "OpenCode global eklentisi"),
                  (c / "opencode" / "agents" / "asistan.md", "Telegram asistanı tanımı"),
                  (h / ".gemini" / "config" / "hooks.json", "agy global kancası"),
                  (Path(os.environ.get("YONLENDIRICI_AYAR_DIZINI") or c / "telegram-yonlendirici") / "ayar.json",
                   "Telegram yönlendirici ayarı"),
                  (Path(os.environ.get("BELLEK_SERVIS_AYAR") or c / "bellek-servis") / "ayar.json",
                   "bellek servisi ayarı"),
                  (c / "guvenlik" / "ayar.json", "güvenlik ayarı")):
        if f.is_file():
            out.append((f, "yaz", ne))
    for f, ne in ((h / ".bashrc", "kabuk ayarı"), (h / ".zshrc", "kabuk ayarı"), (h / ".profile", "kabuk ayarı"),
                  (h / ".bash_profile", "kabuk ayarı"), (h / ".zprofile", "kabuk ayarı"),
                  (c / "fish" / "config.fish", "kabuk ayarı"),
                  (h / ".claude.json", "Claude Code ayarı (MCP, proje geçmişi)"),
                  (c / "opencode" / "opencode.json", "OpenCode ayarı"), (c / "opencode" / "opencode.jsonc", "OpenCode ayarı"),
                  (h / ".gemini" / "config" / "mcp_config.json", "agy MCP ayarı"),
                  (h / ".gemini" / "settings.json", "Gemini ayarı")):
        if f.is_file():
            out.append((f, "bildir", ne))
    oc = c / "openchamber"
    try:
        out += [(f, "bildir", "OpenChamber ayarı") for f in sorted(oc.glob("*.json")) if f.is_file()]
    except OSError:
        pass
    seen, uniq = set(), []
    for f, t, ne in out:
        if f not in seen:
            seen.add(f)
            uniq.append((f, t, ne))
    return uniq


def _oku(p: Path) -> str | None:
    try:
        return p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def isaretci_tara(eski: Path) -> list[dict]:
    """Eski kasa yolunu içeren aday dosyalar (config.json ayrıca ele alınır)."""
    out = []
    for f, tur, ne in isaretci_adaylari():
        txt = _oku(f)
        if txt is None:
            continue
        satirlar = eski_satirlar(txt, eski)
        if satirlar:
            out.append({"yol": str(f), "tur": tur, "ne": ne, "satirlar": satirlar if tur == "bildir" else [],
                        "adet": len(satirlar)})
    return out


# ---------------------------------------------------------------- plan (kuru koşu)


def _ignored_files(root: Path) -> list[str]:
    r = _git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", timeout=120)
    return [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else []


def _grup(rel: str) -> str:
    parts = rel.split("/")
    if parts[0] == ".bellek" and len(parts) >= 3 and parts[1] == "extra":
        return "/".join(parts[:3])
    if parts[0] in (".index", ".bellek") and len(parts) >= 2:
        anah = "/".join(parts[:2])
        return re.sub(r"(index\.db)-(wal|shm)$", r"\1", anah)
    if "__pycache__" in parts:
        return "__pycache__"
    return parts[0] if len(parts) > 1 else rel


def geride_kalanlar(root: Path, tasinan: set[str], izlenmeyen: list[str]) -> list[dict]:
    """Eski klasörde kalacakların gruplu listesi: {"yol", "adet", "boyut", "ne"}."""
    gruplar: dict[str, dict] = {}
    for rel in _ignored_files(root):
        if rel in tasinan or rel == TASINDI:
            continue
        g = _grup(rel)
        e = gruplar.setdefault(g, {"yol": g, "adet": 0, "boyut": 0, "ne": GERIDE_ACIKLAMA.get(g, "")})
        e["adet"] += 1
        e["boyut"] += _boyut(root / rel)
    for rel in izlenmeyen:
        g = rel.rstrip("/")
        gruplar[g] = {"yol": g, "adet": 1, "boyut": _boyut(root / g), "ne": "git'in izlemediği dosya (taşınmaz)",
                      "izlenmeyen": True}
    for e in gruplar.values():
        if not e["ne"]:
            e["ne"] = "önbellek/geçici dosya" if e["yol"] in ("__pycache__",) or e["yol"].endswith((".tmp",)) \
                else "türetilmiş ya da geçici dosya"
    return sorted(gruplar.values(), key=lambda e: e["yol"])


def _status(root: Path) -> tuple[list[str], list[str]]:
    """(değişen izlenen yollar, izlenmeyen yollar)."""
    out = _git_ok(root, "status", "--porcelain=v1", "-z", "--untracked-files=normal", timeout=120)
    degisen, izlenmeyen = [], []
    for e in [x for x in out.split("\0") if x]:
        if len(e) < 4:
            continue
        (izlenmeyen if e[:2] == "??" else degisen).append(e[3:])
    return degisen, [x for x in izlenmeyen if x != TASINDI]


def plan(kaynak: Path, hedef: Path | None = None, *, izlenmeyen_kalsin: bool = False) -> dict:
    """Taşıma planı. `engeller` boş değilse uygulanmaz. Hiçbir şeye yazmaz."""
    kaynak = Path(kaynak).expanduser().resolve()
    hedef = Path(hedef).expanduser() if hedef else Path.home() / KASA_ADI
    hedef = hedef.parent.resolve() / hedef.name
    p: dict = {"kaynak": str(kaynak), "hedef": str(hedef), "engeller": [], "uyarilar": [], "tasinan_durum": [],
               "geride": [], "git_geride": list(GIT_GERIDE), "isaretciler": [], "izlenmeyen": []}
    eng = p["engeller"]
    if not is_vault(kaynak):
        eng.append(f"{kaynak} bir bellek kasası değil (.bellek-vault yok)")
        return p
    t = tasindi(kaynak)
    if t:
        eng.append(f"bu kasa zaten taşınmış → {t['yeni']}")
        return p
    if hedef == kaynak or kaynak in hedef.parents or hedef in kaynak.parents:
        eng.append("hedef kaynağın içinde ya da kaynak hedefin içinde olamaz")
    if hedef.is_symlink() or (hedef.exists() and (not hedef.is_dir() or any(hedef.iterdir()))):
        eng.append(f"hedef {hedef} zaten var ve boş değil (üzerine yazılmaz)")
    if not hedef.parent.is_dir():
        eng.append(f"hedefin üst klasörü yok: {hedef.parent}")
    if not vcs.available():
        eng.append("git kurulu değil")
        return p
    if not vcs.is_repo(kaynak):
        eng.append("kasa bir git deposu değil: taşıma git ile doğrulanır (`bellek git init` sonra yeniden dene)")
        return p
    if _git(kaynak, "symbolic-ref", "-q", "HEAD", timeout=30).returncode != 0:
        eng.append("HEAD bir dalda değil (ayrık HEAD); önce dala geç")
    if _git(kaynak, "rev-parse", "-q", "--verify", "HEAD", timeout=30).returncode != 0:
        eng.append("kasada henüz commit yok (`bellek commit`)")
        return p
    try:
        degisen, izlenmeyen = _status(kaynak)
    except KasaError as e:
        eng.append(str(e))
        return p
    if degisen:
        eng.append(f"commit edilmemiş {len(degisen)} değişiklik var ({', '.join(degisen[:3])}…): önce `bellek commit`")
    p["izlenmeyen"] = izlenmeyen
    if izlenmeyen and not izlenmeyen_kalsin:
        eng.append(f"git'in izlemediği {len(izlenmeyen)} dosya var ({', '.join(izlenmeyen[:3])}): bunlar taşınmaz. "
                   "Önemliyse önce commit et; eski klasörde kalabilirlerse `--izlenmeyen-kalsin` ver")
    try:
        susp = vcs.guarded(kaynak)
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        susp = [("?", str(e))]
    if susp:
        eng.append("korumalı yapılandırmada açıklanmamış değişiklik var (`bellek doctor`): "
                   + ", ".join(x for x, _ in susp[:3]))
    p["tasinan_durum"] = [{"yol": rel, "boyut": _boyut(kaynak / rel)} for rel in TASINAN_DURUM
                          if (kaynak / rel).is_file()]
    p["geride"] = geride_kalanlar(kaynak, {d["yol"] for d in p["tasinan_durum"]}, izlenmeyen)
    p["isaretciler"] = isaretci_tara(kaynak)
    from .projects import _read_config
    cv = _read_config().get("vault")
    p["config_kasa"] = cv if isinstance(cv, str) else None
    if p["config_kasa"] and Path(p["config_kasa"]).expanduser().resolve() != kaynak:
        p["uyarilar"].append(f"config.json başka bir kasayı gösteriyor ({p['config_kasa']}); ona dokunulmaz")
    if sys.platform == "win32":
        p["uyarilar"].append("Windows Görev Zamanlayıcısı görevleri yeni yola çevrilmez: taşımadan sonra "
                             "`bellek gece kur` ve `bellek senkron otomatik --ac` ile yeniden kur")
    for i in p["isaretciler"]:
        if i["tur"] == "bildir":
            p["uyarilar"].append(f"{i['yol']} eski yolu içeriyor ({i['ne']}); dokunulmaz, taşımadan sonra elle düzelt")
    return p


def plan_metni(p: dict) -> str:
    L = [f"Kasa taşıma planı: {p['kaynak']} → {p['hedef']}", ""]
    L.append("Yeni klasöre geçecekler:")
    L.append("  - git'in izlediği her şey (notlar, kurallar, günlükler, gömülü motor), tüm dallar, etiketler, "
             "uzaklar ve depo ayarı")
    for d in p["tasinan_durum"]:
        L.append(f"  - {d['yol']} ({insan_boyut(d['boyut'])})")
    L += ["", "Eski klasörde olduğu gibi kalacaklar (silinmez):"]
    for e in p["geride"]:
        L.append(f"  - {e['yol']} — {e['ne']} ({e['adet']} dosya, {insan_boyut(e['boyut'])})")
    for g in p["git_geride"]:
        L.append(f"  - {g}")
    L += ["", "Yeni yola çevrilecek ayar dosyaları (önce yedeklenir):"]
    if p.get("config_kasa"):
        L.append("  - ~/.config/bellek/config.json (kasa yolu)")
    for i in p["isaretciler"]:
        if i["tur"] == "yaz":
            L.append(f"  - {i['yol']} — {i['ne']} ({i['adet']} yer)")
    bildir = [i for i in p["isaretciler"] if i["tur"] == "bildir"]
    if bildir:
        L += ["", "Eski yolu içeren ama DOKUNULMAYACAK dosyalar (elle düzelt):"]
        for i in bildir:
            L.append(f"  - {i['yol']} — {i['ne']}")
            for n, s in i["satirlar"][:5]:
                L.append(f"      {n}: {s}")
    if p["uyarilar"]:
        L += ["", "Uyarılar:"] + [f"  - {u}" for u in p["uyarilar"] if "dokunulmaz, taşımadan" not in u]
    if p["engeller"]:
        L += ["", "TAŞIMA YAPILAMAZ:"] + [f"  - {e}" for e in p["engeller"]]
    else:
        L += ["", "Taşımadan önce açık ajan oturumlarını kapat. Taşıma geri alınabilir: `bellek kasa geri`."]
    return "\n".join(L)


# ---------------------------------------------------------------- uygulama


def _yerel_ayar(root: Path) -> list[tuple[str, str]]:
    out = _git_ok(root, "config", "--local", "--list", "-z", timeout=30)
    pairs = []
    for e in [x for x in out.split("\0") if x]:
        k, _, v = e.partition("\n")
        pairs.append((k, v))
    return pairs


_ATLANAN_AYAR = ("core.repositoryformatversion", "core.bare", "core.logallrefupdates", "core.worktree")


def _git_kopyala(kaynak: Path, gecici: Path, eski: Path, yeni: Path) -> None:
    gecici_uzak = "bellek-tasima-kaynak"
    _git_ok(gecici.parent, "clone", "-q", "--no-local", "--no-checkout", "--origin", gecici_uzak,
            str(kaynak), str(gecici))
    _git_ok(gecici, "fetch", "-q", "--no-tags", "--update-head-ok", gecici_uzak,
            "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*", "+refs/remotes/*:refs/remotes/*")
    _git_ok(gecici, "remote", "remove", gecici_uzak, timeout=30)
    ayarlar = [(k, v) for k, v in _yerel_ayar(kaynak)
               if k not in _ATLANAN_AYAR and not k.startswith(f"remote.{gecici_uzak}.")
               and not (k.startswith("branch.") and k.endswith(".remote") and v == gecici_uzak)]
    temizlenen: set[str] = set()
    for k, v in ayarlar:
        if k not in temizlenen:
            _git(gecici, "config", "--unset-all", k, timeout=30)
            temizlenen.add(k)
        v2, _ = yol_degistir(v, eski, yeni)
        _git_ok(gecici, "config", "--add", k, v2, timeout=30)
    _git_ok(gecici, "reset", "-q", "--hard", "HEAD")
    if (kaynak / ".git" / "info" / "exclude").is_file():
        pass  # bilerek taşınmaz (GIT_GERIDE); yalnız izlenmeyen dosyaları etkiler


def _sqlite_kopyala(src: Path, dst: Path) -> None:
    s = sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)
    try:
        d = sqlite3.connect(str(dst))
        try:
            s.backup(d)
            ok = d.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            d.close()
    finally:
        s.close()
    if ok != "ok":
        raise KasaError(f"{src.name} kopyası bozuk çıktı: {ok}")


def _durum_kopyala(kaynak: Path, gecici: Path, tasinan: list[str]) -> list[dict]:
    out = []
    for rel in tasinan:
        src, dst = kaynak / rel, gecici / rel
        dst.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if rel in SQLITE:
            _sqlite_kopyala(src, dst)
            out.append({"yol": rel, "sqlite": True})
            continue
        shutil.copy2(src, dst)
        if _sha(src) != _sha(dst):
            raise KasaError(f"{rel} kopyası kaynakla aynı değil")
        out.append({"yol": rel, "sha": _sha(dst)})
    return out


def _dogrula(kaynak: Path, gecici: Path) -> None:
    for args in (("rev-parse", "HEAD"), ("ls-files", "-s"), ("for-each-ref", "--format=%(refname) %(objectname)",
                                                             "refs/heads", "refs/tags", "refs/remotes")):
        a, b = _git_ok(kaynak, *args), _git_ok(gecici, *args)
        if a != b:
            raise KasaError(f"doğrulama başarısız: `git {' '.join(args[:2])}` kaynakla yeni kopyada farklı")
    deg, izl = _status(gecici)
    if deg or izl:
        raise KasaError(f"doğrulama başarısız: yeni kopyanın çalışma ağacı temiz değil ({(deg + izl)[:3]})")
    if _git(gecici, "fsck", "--no-progress", "--connectivity-only", timeout=600).returncode != 0:
        raise KasaError("doğrulama başarısız: yeni kopyada git fsck hata verdi")
    if not is_vault(gecici):
        raise KasaError("doğrulama başarısız: yeni kopyada .bellek-vault yok")


def _yaz_atomik(p: Path, metin: str) -> None:
    tmp = p.with_name(f".{p.name}.tasima-{secrets.token_hex(4)}")
    tmp.write_text(metin, encoding="utf-8", newline="")
    try:
        shutil.copymode(p, tmp)
    except OSError:
        pass
    os.replace(tmp, p)


def _yedekle(p: Path, yedek_dir: Path, n: int) -> Path:
    yedek_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(yedek_dir, 0o700)
    except OSError:
        pass
    b = yedek_dir / f"{n:02d}-{p.name}"
    shutil.copy2(p, b)
    try:
        os.chmod(b, 0o600)
    except OSError:
        pass
    return b


def _config_cevir(eski: Path, yeni: Path, yedek_dir: Path, kayit: list) -> None:
    from .projects import _config_file, _read_config
    f = _config_file()
    cfg = _read_config()
    cv = cfg.get("vault")
    if isinstance(cv, str) and cv and Path(cv).expanduser().resolve() != eski:
        return  # başka kasayı gösteriyor: kullanıcının seçimi
    yedek = str(_yedekle(f, yedek_dir, len(kayit))) if f.is_file() else None
    cfg["vault"] = str(yeni)
    cfg["vault_eski"] = str(eski)
    pr = cfg.get("projects")
    if isinstance(pr, str) and pr:
        cfg["projects"], _ = yol_degistir(pr, eski, yeni)
    f.parent.mkdir(parents=True, exist_ok=True)
    metin = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    if f.is_file():
        _yaz_atomik(f, metin)
    else:
        f.write_text(metin, encoding="utf-8", newline="")
    kayit.append({"yol": str(f), "yedek": yedek, "sha_yazilan": _sha(f), "ne": "bellek ayarı (config.json)"})


def _isaretci_cevir(eski: Path, yeni: Path, yedek_dir: Path, kayit: list) -> None:
    for f, tur, ne in isaretci_adaylari():
        if tur != "yaz":
            continue
        txt = _oku(f)
        if txt is None:
            continue
        yeni_txt, n = yol_degistir(txt, eski, yeni)
        if not n:
            continue
        b = _yedekle(f, yedek_dir, len(kayit))
        _yaz_atomik(f, yeni_txt)
        kayit.append({"yol": str(f), "yedek": str(b), "sha_yazilan": _sha(f), "ne": ne, "adet": n})


def _servisleri_tazele(kayit: list) -> list[str]:
    """Değişen systemd birimleri için `daemon-reload`; Telegram ayarı değiştiyse yönlendiriciyi yeniden başlat."""
    from . import gece
    notlar = []
    sd = str(gece.systemd_user_dir())
    # BELLEK_SYSTEMCTL=0: gerçek kullanıcı systemd'sine dokunma (testler geçici HOME'da çalışır ama
    # `systemctl --user` gerçek oturum yöneticisine gider; aksi halde canlı Telegram servisi art arda
    # yeniden başlar ve start-limit-hit ile durur).
    systemctl = None if os.environ.get("BELLEK_SYSTEMCTL") == "0" else shutil.which("systemctl")
    birim = any(k["yol"].startswith(sd) for k in kayit)
    tele = any(k["ne"] == "Telegram yönlendirici ayarı" for k in kayit)
    if not systemctl or not (birim or tele):
        if any(k["ne"] == "macOS zamanlayıcısı" for k in kayit):
            notlar.append("macOS zamanlayıcıları yeni yola çevrildi; yeniden yüklemek için `bellek gece kur` çalıştır")
        return notlar
    if birim:
        r = subprocess.run([systemctl, "--user", "daemon-reload"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
        notlar.append("systemd birimleri yeniden yüklendi" if r.returncode == 0 else
                      "systemd yeniden yüklenemedi: `systemctl --user daemon-reload` çalıştır")
    if tele:
        r = subprocess.run([systemctl, "--user", "try-restart", "telegram-yonlendirici.service"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        notlar.append("Telegram yönlendirici yeniden başlatıldı" if r.returncode == 0 else
                      "Telegram yönlendiriciyi yeniden başlat: `systemctl --user restart telegram-yonlendirici`")
    return notlar


def _gunluk_oku() -> dict | None:
    try:
        d = json.loads(gunluk_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _gunluk_yaz(d: dict) -> None:
    f = gunluk_yolu()
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_name(f".{f.name}.{secrets.token_hex(4)}")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, f)


def _kilitler(root: Path):
    from contextlib import ExitStack
    from .locking import WaitLock, WriteLock
    st = ExitStack()
    try:
        st.enter_context(WriteLock(root / ".locks" / "write.lock"))
        for ad in ("git.lock", "senkron-calisma.lock", "gece-llm.lock"):
            st.enter_context(WaitLock(root / ".locks" / ad, timeout=30.0))
    except BaseException:
        st.close()
        raise
    return st


def _damga(now: str) -> str:
    return re.sub(r"[^0-9A-Za-z]", "", now)


def uygula(kaynak: Path, hedef: Path | None, now: str, *, izlenmeyen_kalsin: bool = False,
           otomatik: bool = False) -> dict:
    """Seçici, doğrulanmış ve geri alınabilir taşımayı yapar. Hiçbir şey silinmez."""
    from . import __version__
    kaynak = Path(kaynak).expanduser().resolve()
    with _kilitler(kaynak):
        p = plan(kaynak, hedef, izlenmeyen_kalsin=izlenmeyen_kalsin)  # kilit altında yeniden: arada değişmiş olabilir
        if p["engeller"]:
            raise KasaError("taşıma yapılamaz: " + "; ".join(p["engeller"]))
        eski, yeni = Path(p["kaynak"]), Path(p["hedef"])
        gecici = yeni.parent / f".{yeni.name}.tasiniyor-{secrets.token_hex(4)}"
        try:
            _git_kopyala(eski, gecici, eski, yeni)
            if not is_vault(gecici) and is_vault(eski):
                shutil.copy2(eski / ".bellek-vault", gecici / ".bellek-vault")
            kopyalar = _durum_kopyala(eski, gecici, [d["yol"] for d in p["tasinan_durum"]])
            _dogrula(eski, gecici)
            if yeni.is_dir():
                yeni.rmdir()  # plan boş olduğunu doğruladı
            os.rename(gecici, yeni)
        except BaseException:
            from . import _io
            if gecici.exists():
                _io.rmtree(gecici, ignore_errors=True)  # yalnız bu çağrının kendi yarım kopyası
            raise
        isaret = {"yeni": str(yeni), "ts": now, "surum": __version__}
        if otomatik:
            isaret["otomatik"] = True
        (eski / TASINDI).write_text(json.dumps(isaret, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8", newline="")
        yedek_dir = config_dir() / YEDEK_DIZIN / _damga(now)
        onceki = _gunluk_oku()
        gunluk = {"eski": str(eski), "yeni": str(yeni), "ts": now, "surum": __version__, "durum": "yaziliyor",
                  "otomatik": bool(otomatik), "dosyalar": [], "tasinan_durum": kopyalar,
                  "geride": [e["yol"] for e in p["geride"]], "yedek_dizin": str(yedek_dir)}
        if onceki:
            gunluk["onceki"] = [{k: onceki.get(k) for k in ("eski", "yeni", "ts", "durum")}] + list(onceki.get("onceki") or [])[:4]
        _gunluk_yaz(gunluk)
        try:
            _config_cevir(eski, yeni, yedek_dir, gunluk["dosyalar"])
            _isaretci_cevir(eski, yeni, yedek_dir, gunluk["dosyalar"])
        finally:
            _gunluk_yaz(gunluk)
    notlar = _servisleri_tazele(gunluk["dosyalar"])
    try:
        from . import index
        index.rebuild(yeni, now)
        notlar.append("arama indeksi yeni klasörde kuruldu")
    except Exception as e:  # noqa: BLE001 — indeks türetilmiştir; ilk komutta yeniden kurulur
        notlar.append(f"arama indeksi kurulamadı ({type(e).__name__}); ilk komutta yeniden kurulur")
    gunluk["durum"] = "tamam"
    gunluk["notlar"] = notlar
    _gunluk_yaz(gunluk)
    return {"eski": str(eski), "yeni": str(yeni), "dosyalar": gunluk["dosyalar"], "notlar": notlar,
            "uyarilar": p["uyarilar"], "geride": p["geride"], "tasinan_durum": kopyalar,
            "otomatik": bool(otomatik)}


def otomatik_aday(kaynak: Path) -> tuple[bool, str]:
    """Bu kasa güncelleme/kurulumda kendiliğinden `~/bellek-vault`'a taşınmaya aday mı?
    Yalnız eski varsayılan yoldaki (`~/bellek`), taşınmamış, geri alınmamış ve `config.json` ile
    çelişmeyen kasalar adaydır."""
    if otomatik_kapali():
        return False, "BELLEK_KASA_OTO=0 ile kapalı"
    kaynak = Path(kaynak).expanduser().resolve()
    if kaynak != eski_varsayilan_yol():
        return False, f"eski varsayılan ~/{ESKI_KASA_ADI} klasörü değil"
    if not is_vault(kaynak):
        return False, "bir bellek kasası değil"
    if tasindi(kaynak):
        return False, "zaten taşınmış"
    if geri_alinmis_mi(kaynak):
        return False, "önceki taşıma kullanıcı tarafından geri alınmış"
    from .projects import _read_config
    cv = _read_config().get("vault")
    if isinstance(cv, str) and cv:
        try:
            if Path(cv).expanduser().resolve() != kaynak:
                return False, f"config.json başka bir kasayı gösteriyor ({cv})"
        except OSError:
            pass
    return True, ""


def otomatik_tasi(kaynak: Path, now: str, *, hedef: Path | None = None) -> dict:
    """Mevcut `~/bellek` kasasını kullanıcıya sormadan, güvenli biçimde `~/bellek-vault`'a taşır.

    - Aday değilse dokunmaz (`durum="gerek_yok"`).
    - Güvenlik engeli varsa (commit edilmemiş değişiklik, izlenmeyen dosya, git yok, korumalı kurcalama
      uyarısı, dolu hedef) veri kaybı riskine girmez, eski klasöre dokunmadan erteler (`durum="ertelendi"`).
    - İşaret konduktan sonra yarıda kesilirse (`durum="yarida"`) açıkça bildirir (`bellek kasa geri`)."""
    kaynak = Path(kaynak).expanduser().resolve()
    aday, neden = otomatik_aday(kaynak)
    if not aday:
        return {"durum": "gerek_yok", "kaynak": str(kaynak), "neden": neden}
    p = plan(kaynak, hedef, izlenmeyen_kalsin=False)
    if p["engeller"]:
        return {"durum": "ertelendi", "kaynak": str(kaynak), "hedef": p["hedef"],
                "engeller": p["engeller"], "neden": "; ".join(p["engeller"])}
    from .locking import LockBusy, LockTimeout
    try:
        r = uygula(kaynak, hedef, now, izlenmeyen_kalsin=False, otomatik=True)
    except (KasaError, LockBusy, LockTimeout, OSError) as e:
        t = tasindi(kaynak)
        if t:
            return {"durum": "yarida", "kaynak": str(kaynak), "yeni": t["yeni"], "neden": str(e)}
        return {"durum": "ertelendi", "kaynak": str(kaynak), "hedef": p["hedef"],
                "engeller": [str(e)], "neden": str(e)}
    return {"durum": "tasindi", "eski": r["eski"], "yeni": r["yeni"], "dosyalar": r["dosyalar"],
            "notlar": r["notlar"], "uyarilar": r["uyarilar"], "geride": r["geride"],
            "tasinan_durum": r["tasinan_durum"]}


def otomatik_ozet(res: dict) -> list[str]:
    """`otomatik_tasi` sonucunu kullanıcıya okunur satırlar hâlinde özetler (`gerek_yok` → boş)."""
    d = res.get("durum")
    if d == "tasindi":
        n = len(res.get("dosyalar") or [])
        out = [f"kasa: otomatik taşındı {res['eski']} → {res['yeni']} ({n} ayar dosyası yedeklenip çevrildi; "
               "eski klasör doğrulanınca silinir)"]
        out += [f"kasa uyarısı: {u}" for u in res.get("uyarilar") or []]
        return out
    if d == "ertelendi":
        return [f"kasa: otomatik taşıma ertelendi ({res.get('neden', '?')}) — eski klasöre dokunulmadı; "
                "hazır olunca: `bellek kasa tasi`"]
    if d == "yarida":
        return [f"kasa: UYARI — otomatik taşıma yarıda kaldı ({res.get('neden', '?')}); "
                "`bellek kasa denetle` ya da `bellek kasa geri`"]
    return []


# ---------------------------------------------------------------- eski klasörün silinmesi (S-131)

ESKI_KALSIN_ENV = "BELLEK_KASA_ESKI_KALSIN"
COP_ON = ".siliniyor-"
# Eski klasörde silinmesi veri kaybı olmayan, git'in yok saydığı yerler: türetilmiş durum, kilitler, eski motor
# kopyaları, önbellekler ve motorun geçici/yedek dosyaları. Kullanıcının kendi `.gitignore` kalıbıyla yok sayılan başka
# bir şey varsa silme durur (o dosya hiçbir yere taşınmamıştır).
SILINEBILIR_ONEK = (".index/", ".locks/", ".bellek/")


def eski_kalsin() -> bool:
    return os.environ.get(ESKI_KALSIN_ENV, "").strip() == "1" or otomatik_kapali()


def _silinebilir(rel: str) -> bool:
    ad = rel.rsplit("/", 1)[-1]
    return (rel.startswith(SILINEBILIR_ONEK) or "/__pycache__/" in f"/{rel}" or ad.endswith((".pyc", ".tmp", ".swp", "~"))
            or ".bak." in ad or ad in (".DS_Store", "Thumbs.db", "desktop.ini") or rel == TASINDI)


def _ppid(pid: int) -> int | None:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        return int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def _ust_surecler() -> set[int]:
    """Bu süreç ve onu başlatan süreç zinciri (kabuk, ajan oturumu, `guncelleme uygula`): bunların çalışma dizininin
    eski klasör olması silmeyi durdurmaz (Linux'ta silinmiş dizinde kalırlar; çıktı yeni yeri söyler)."""
    out, pid = set(), os.getpid()
    for _ in range(64):
        if pid is None or pid <= 1 or pid in out:
            break
        out.add(pid)
        pid = _ppid(pid)
    return out


def kullanan_surecler(klasor: Path) -> list[str]:
    """Çalışma dizini klasörün içinde olan başka süreçler (yalnız Linux /proc; başka sistemde boş). Açık bir ajan
    oturumu ya da servis eski klasördeyse silme ertelenir."""
    proc = Path("/proc")
    if not proc.is_dir():
        return []
    klasor = Path(klasor).resolve()
    kendi = _ust_surecler()
    out = []
    try:
        girdiler = list(proc.iterdir())
    except OSError:
        return []
    for d in girdiler:
        if not d.name.isdigit() or int(d.name) in kendi or _ppid(int(d.name)) in kendi:
            continue  # kendisi, başlatanları ve aynı komut hattındaki kardeşleri (`./bellek update | tail`)
        try:
            cwd = Path(os.readlink(d / "cwd"))
        except OSError:
            continue
        if cwd == klasor or klasor in cwd.parents:
            try:
                ad = (d / "comm").read_text(encoding="utf-8", errors="replace").strip()
            except OSError:
                ad = "?"
            out.append(f"{ad} (pid {d.name})")
    return out


def _refler(root: Path) -> list[tuple[str, str]]:
    out = _git_ok(root, "for-each-ref", "--format=%(refname) %(objectname) %(*objectname)",
                  "refs/heads", "refs/tags", "refs/remotes", timeout=60)
    pairs = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            pairs.append((parts[0], parts[-1]))  # açıklamalı etiket: işaret ettiği nesne
    return pairs


def silme_engelleri(g: dict | None = None) -> dict:
    """Son taşımanın eski klasörü silinebilir mi? {"eski", "yeni", "cop", "engeller", "silinecek"}.
    Hiçbir şeye yazmaz. Engel yoksa eski klasördeki her şey ya yeni kasada vardır ya da silinmesi veri kaybı değildir."""
    g = g if g is not None else _gunluk_oku()
    r: dict = {"eski": None, "yeni": None, "cop": None, "engeller": [], "silinecek": []}
    if not g or g.get("durum") != "tamam":
        r["engeller"].append("tamamlanmış bir kasa taşıması yok")
        return r
    eski, yeni = Path(g["eski"]), Path(g["yeni"])
    r["eski"], r["yeni"] = str(eski), str(yeni)
    cop = g.get("eski_cop")
    if isinstance(cop, str) and cop and Path(cop).exists():
        tc = tasindi(Path(cop))
        if Path(cop).is_symlink() or not tc or Path(tc["yeni"]).resolve() != yeni.resolve():
            r["engeller"].append(f"yarım silme kopyası {cop} beklenen kopya değil; dokunulmaz")
            return r
        r["cop"] = cop  # yarıda kalmış silme: yeniden ad verilmiş kopya, sürdürülür
    eng = r["engeller"]
    if not eski.exists() and not eski.is_symlink():
        return r
    if eski.is_symlink() or not eski.is_dir():
        eng.append(f"{eski} gerçek bir klasör değil (bağlantı ya da dosya); dokunulmaz")
        return r
    try:
        eski_r, yeni_r, ev = eski.resolve(), yeni.resolve(), Path.home().resolve()
    except OSError as e:
        eng.append(f"yol çözülemedi: {e}")
        return r
    if eski_r in (ev, Path(eski_r.anchor)) or eski_r in ev.parents or eski_r == yeni_r \
            or eski_r in yeni_r.parents or yeni_r in eski_r.parents:
        eng.append(f"{eski} silinmesi güvenli bir klasör değil (ev dizini, kök ya da yeni kasayla iç içe)")
        return r
    t = tasindi(eski)
    if not t or Path(t["yeni"]).resolve() != yeni_r:
        eng.append(f"{eski} klasöründe {yeni} yerini gösteren taşındı işareti yok")
        return r
    if not is_vault(eski):
        eng.append(f"{eski} bir bellek kasası değil (.bellek-vault yok)")
        return r
    if not is_vault(yeni) or tasindi(yeni):
        eng.append(f"yeni kasa {yeni} sağlıklı değil (kasa değil ya da taşındı olarak işaretli)")
        return r
    d = denetle()
    if not d["ok"]:
        eng += [f"denetim: {x}" for x in d["sorunlar"]]
        return r
    if not vcs.available() or not vcs.is_repo(eski) or not vcs.is_repo(yeni):
        eng.append("git yok ya da klasörlerden biri git deposu değil: içerik doğrulanamaz")
        return r
    try:
        degisen, izlenmeyen = _status(eski)
        if degisen:
            eng.append(f"eski klasörde taşımadan sonra değişen {len(degisen)} izlenen dosya var ({', '.join(degisen[:3])})")
        if izlenmeyen:
            eng.append(f"eski klasörde git'in izlemediği {len(izlenmeyen)} dosya var, taşınmadılar "
                       f"({', '.join(izlenmeyen[:3])}): önemliyse yeni kasaya al, değilse elle sil")
        if _git(eski, "rev-parse", "-q", "--verify", "refs/stash", timeout=30).returncode == 0:
            eng.append("eski klasörde git stash kaydı var (taşınmaz): `git stash list` ile bak")
        for ref, sha in _refler(eski):
            if _git(yeni, "cat-file", "-e", sha, timeout=30).returncode != 0:
                eng.append(f"eski klasördeki {ref} yeni kasada yok")
                continue
            if _git(yeni, "cat-file", "-t", sha, timeout=30).stdout.strip() == "commit":
                c = _git(yeni, "for-each-ref", "--count=1", "--contains", sha, "--format=%(refname)",
                         "refs/heads", "refs/tags", "refs/remotes", timeout=60)
                if c.returncode != 0 or not c.stdout.strip():
                    eng.append(f"eski klasördeki {ref} commit'i yeni kasanın hiçbir dalında yok")
        yoksayilan = [x for x in _ignored_files(eski) if not _silinebilir(x)]
        if yoksayilan:
            eng.append(f"eski klasörde .gitignore ile yok sayılan {len(yoksayilan)} dosya taşınmadı "
                       f"({', '.join(yoksayilan[:3])}): önemliyse yeni kasaya al")
    except KasaError as e:
        eng.append(str(e))
        return r
    kullanan = kullanan_surecler(eski)
    if kullanan:
        eng.append("eski klasörde çalışan süreç var: " + ", ".join(kullanan[:4])
                   + " — oturumu kapat ya da yeni klasörde yeniden aç")
    if not eng:
        r["silinecek"] = [e["yol"] for e in geride_kalanlar(eski, set(TASINAN_DURUM), [])]
    return r


def _erteleme_kaydet(g: dict, now: str, neden: str) -> None:
    """Ertelenen silmenin nedenini günlüğe yazar (0.81.1): silmeyi eski motordan çalışan bir `update` başlattıysa
    alt sürecin çıktısı görünmez; `kasa denetle` ve `doctor` nedeni buradan gösterir. Yazılamazsa sessiz geçer."""
    try:
        once = g.get("eski_silme") if isinstance(g.get("eski_silme"), dict) else {}
        g["eski_silme"] = {"durum": "ertelendi", "ts": now, "neden": neden,
                           **({"silinecek": once["silinecek"]} if once.get("silinecek") else {})}
        _gunluk_yaz(g)
    except OSError:
        pass


def erteleme_nedeni(g: dict | None) -> str:
    """Son ertelenen silmenin nedeni ve zamanı (günlükte yoksa boş)."""
    s = (g or {}).get("eski_silme")
    if isinstance(s, dict) and s.get("durum") == "ertelendi" and s.get("neden"):
        return f"son deneme ({s.get('ts', '?')}): {s['neden']}"
    return ""


def eski_sil(now: str) -> dict:
    """Doğrulanmış taşımanın eski klasörünü siler (S-131). Sıra: engeller → günlüğe niyet → eski klasöre aynı üst
    dizinde yeni ad (tek adım; olmazsa hiçbir şey değişmez) → yeniden adlandırılan kopyanın silinmesi → günlük.
    Dönen `durum`: silindi | ertelendi | gerek_yok | yarida."""
    g = _gunluk_oku()
    if eski_kalsin():
        return {"durum": "gerek_yok", "neden": f"{ESKI_KALSIN_ENV}=1 ya da BELLEK_KASA_OTO=0: eski klasör kalır"}
    if not g or g.get("durum") != "tamam":
        return {"durum": "gerek_yok", "neden": "tamamlanmış bir kasa taşıması yok"}
    from . import _io
    e = silme_engelleri(g)
    eski = Path(g["eski"])
    cop = Path(e["cop"]) if e.get("cop") else None
    if e["engeller"] and not eski.exists() and not eski.is_symlink():
        _erteleme_kaydet(g, now, "; ".join(e["engeller"]))
        return {"durum": "ertelendi", "eski": str(eski), "yeni": g["yeni"], "engeller": e["engeller"],
                "neden": "; ".join(e["engeller"])}
    if cop is None and not eski.exists() and not eski.is_symlink():
        return {"durum": "gerek_yok", "eski": str(eski), "neden": "eski klasör zaten yok"}
    if eski.exists() or eski.is_symlink():
        if e["engeller"]:
            _erteleme_kaydet(g, now, "; ".join(e["engeller"]))
            return {"durum": "ertelendi", "eski": str(eski), "yeni": g["yeni"], "engeller": e["engeller"],
                    "neden": "; ".join(e["engeller"])}
        # Kilit alınmaz: taşınmış klasörde motor komut çalıştırmaz, kancalar susar; açık kilit dosyası Windows'ta
        # yeniden adlandırmayı da engellerdi.
        if cop is not None:
            _io.rmtree(cop, ignore_errors=True)  # önceki yarım silmenin kopyası (taşındı işareti doğrulandı)
        cop = eski.parent / f".{eski.name}{COP_ON}{secrets.token_hex(4)}"
        g["eski_cop"] = str(cop)
        g["eski_silme"] = {"durum": "siliniyor", "ts": now, "silinecek": e["silinecek"]}
        _gunluk_yaz(g)
        try:
            os.rename(eski, cop)
        except OSError as ex:
            g.pop("eski_cop", None)
            g["eski_silme"] = {"durum": "ertelendi", "ts": now, "neden": str(ex)}
            _gunluk_yaz(g)
            return {"durum": "ertelendi", "eski": str(eski), "yeni": g["yeni"],
                    "neden": f"eski klasör kullanımda, yeniden adlandırılamadı ({ex.__class__.__name__}); "
                             "bir sonraki güncellemede ya da `bellek kasa temizle` ile yeniden denenir"}
    tasindi_cop = tasindi(cop) if cop else None
    if not cop or not tasindi_cop or Path(tasindi_cop["yeni"]).resolve() != Path(g["yeni"]).resolve():
        return {"durum": "ertelendi", "eski": str(eski), "neden": f"silinecek kopya {cop} beklenen kopya değil"}
    _io.rmtree(cop, ignore_errors=True)
    if cop.exists():
        g["eski_silme"] = {"durum": "yarida", "ts": now}
        _gunluk_yaz(g)
        return {"durum": "yarida", "eski": str(eski), "cop": str(cop),
                "neden": f"{cop} tümüyle silinemedi; yeni kasa etkilenmez, bir sonraki güncellemede yeniden denenir"}
    g.pop("eski_cop", None)
    g["eski_silindi"] = now
    g["eski_silme"] = {"durum": "silindi", "ts": now, "silinen": (g.get("eski_silme") or {}).get("silinecek") or []}
    _gunluk_yaz(g)
    return {"durum": "silindi", "eski": str(eski), "yeni": g["yeni"], "silinen": g["eski_silme"]["silinen"]}


def temizlik_gerekli() -> bool:
    """Silinmeyi bekleyen eski kasa klasörü (ya da yarım kalmış silme kopyası) var mı? Ağsız, ucuz denetim."""
    if eski_kalsin():
        return False
    g = _gunluk_oku()
    if not g or g.get("durum") != "tamam":
        return False
    cop = g.get("eski_cop")
    return Path(g["eski"]).exists() or (isinstance(cop, str) and bool(cop) and Path(cop).exists())


def eski_sil_calistir(yeni: Path, now: str) -> dict:
    """`eski_sil`'i yeni kasanın motoruyla alt süreçte çalıştırır: çağıran süreç eski klasördeki motordan çalışıyor
    olabilir, kendi kodunu silmesin. Yeni kasada motor yoksa (testler, motorsuz kasa) bu süreçte çalışır."""
    yeni = Path(yeni)
    motor = yeni / ".bellek" / "motor" / "bin" / "bellek"
    if not motor.is_file():
        try:
            return eski_sil(now)
        except Exception as e:  # noqa: BLE001 — silme ertelenir, hiçbir akışı bozmaz
            return {"durum": "ertelendi", "neden": f"{type(e).__name__}: {e}"}
    try:
        r = subprocess.run([sys.executable, str(motor), "kasa", "temizle", "--json"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=900, stdin=subprocess.DEVNULL, cwd=str(yeni))
        d = json.loads(r.stdout)
        return d if isinstance(d, dict) else {"durum": "ertelendi", "neden": "geçersiz yanıt"}
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"durum": "ertelendi", "neden": f"çalıştırılamadı ({type(e).__name__}); elle: bellek kasa temizle"}


def silme_ozet(res: dict) -> list[str]:
    d = res.get("durum")
    if d == "silindi":
        return [f"kasa: eski klasör {res['eski']} doğrulandıktan sonra silindi (hafıza {res['yeni']} içinde; "
                "geride kalan yalnız yeniden üretilen indeks, geçici dosyalar ve eski motor kopyalarıydı)"]
    if d == "ertelendi":
        return [f"kasa: eski klasör {res.get('eski', '')} silinmedi ({res.get('neden', '?')}); engel kalkınca "
                "bir sonraki güncellemede ya da `bellek kasa temizle` ile silinir"]
    if d == "yarida":
        return [f"kasa: UYARI — eski klasörün silinmesi yarıda kaldı ({res.get('neden', '?')})"]
    return []


def yeni_yer(root: Path) -> Path | None:
    """`root` taşındıysa yeni kasa yolu: işaret dosyasından, işaret (eski klasörle birlikte) silindiyse günlükten."""
    t = tasindi(root)
    if t:
        return Path(t["yeni"])
    g = _gunluk_oku()
    if g and g.get("durum") == "tamam":
        try:
            if Path(g["eski"]).expanduser().resolve() == Path(root).expanduser().resolve():
                return Path(g["yeni"])
        except (OSError, KeyError, TypeError):
            return None
    return None


# ---------------------------------------------------------------- denetim ve geri dönüş


def denetle() -> dict:
    """Son taşımanın sağlığı: yeni kasa, eski işaret, ayar dosyaları ve kalan eski yol izleri."""
    g = _gunluk_oku()
    if not g:
        return {"ok": True, "tasima": None, "sorunlar": [], "bilgiler": ["kayıtlı bir kasa taşıması yok"]}
    eski, yeni = Path(g["eski"]), Path(g["yeni"])
    sorun, bilgi = [], []
    if g.get("durum") == "geri_alindi":
        hedef_kasa, bos = eski, yeni
        bilgi.append(f"son taşıma geri alındı ({g.get('geri_ts')}); kasa yine {eski}")
    else:
        hedef_kasa, bos = yeni, eski
        if g.get("durum") != "tamam":
            sorun.append("taşıma yarıda kalmış görünüyor (günlük 'tamam' değil): `bellek kasa geri` ile geri al")
    if not is_vault(hedef_kasa):
        sorun.append(f"{hedef_kasa} bir kasa değil")
    elif tasindi(hedef_kasa):
        sorun.append(f"{hedef_kasa} taşınmış olarak işaretli")
    t = tasindi(bos)
    if bos.exists() and (not t or Path(t["yeni"]) != hedef_kasa):
        sorun.append(f"{bos} klasöründe taşındı işareti yok ya da başka yeri gösteriyor")
    from .projects import _read_config
    cv = _read_config().get("vault")
    if not isinstance(cv, str) or Path(cv).expanduser().resolve() != hedef_kasa:
        sorun.append(f"config.json kasa olarak {cv!r} gösteriyor, beklenen {hedef_kasa}")
    if g.get("durum") != "geri_alindi":
        for i in isaretci_tara(eski):
            (sorun if i["tur"] == "yaz" else bilgi).append(
                f"{i['yol']} hâlâ eski yolu içeriyor ({i['ne']}, {i['adet']} yer)"
                + ("" if i["tur"] == "yaz" else " — elle düzelt"))
        if vcs.is_repo(eski) and vcs.is_repo(yeni):
            a = _git(eski, "rev-parse", "HEAD", timeout=30).stdout.strip()
            b = _git(yeni, "rev-parse", "HEAD", timeout=30).stdout.strip()
            if a != b:
                bilgi.append("yeni kasada taşımadan sonra commit var (olağan); eski klasör o ana kadarki kopyadır")
        for k in g.get("dosyalar") or []:
            if _sha(Path(k["yol"])) != k.get("sha_yazilan"):
                bilgi.append(f"{k['yol']} taşımadan sonra değişmiş (geri almada elle bakılır)")
    if g.get("durum") == "tamam":
        if eski.exists():
            neden = erteleme_nedeni(g)
            bilgi.append(f"eski klasör {eski} henüz duruyor; doğrulanınca silinir (`bellek kasa temizle`, "
                         "bir sonraki `bellek update`)" + (f" — silinmedi, {neden}" if neden else ""))
        elif g.get("eski_silindi"):
            bilgi.append(f"eski klasör {eski} doğrulandıktan sonra silindi ({g['eski_silindi']})")
    return {"ok": not sorun, "tasima": {k: g.get(k) for k in ("eski", "yeni", "ts", "durum", "surum", "otomatik",
                                                              "eski_silindi")},
            "sorunlar": sorun, "bilgiler": bilgi}


def denetim_metni(d: dict) -> str:
    L = []
    t = d.get("tasima")
    if t:
        L.append(f"Kasa taşıması: {t['eski']} → {t['yeni']} ({t['ts']}, durum: {t['durum']})")
    L += [f"SORUN: {s}" for s in d["sorunlar"]] + [f"bilgi: {b}" for b in d["bilgiler"]]
    L.append("TAMAM" if d["ok"] else "SORUNLU")
    return "\n".join(L)


def geri(now: str) -> dict:
    """Son taşımayı geri alır: yeni kasadaki commit'ler eskiye ileri sarılır, ayar dosyaları yedeklerinden geri konur,
    eski klasörün işareti kaldırılır ve yeni klasör taşındı olarak işaretlenir. Hiçbir klasör silinmez."""
    g = _gunluk_oku()
    if not g or g.get("durum") not in ("tamam", "yaziliyor"):
        raise KasaError("geri alınacak bir kasa taşıması yok")
    eski, yeni = Path(g["eski"]), Path(g["yeni"])
    if g.get("eski_silindi") or g.get("eski_cop"):
        raise KasaError(f"eski klasör {eski} taşıma doğrulandıktan sonra silindi; geri alınacak kopya yok. "
                        f"Kasan {yeni}; ayar dosyalarının taşıma öncesi yedekleri {g.get('yedek_dizin')} içinde")
    if not is_vault(eski):
        raise KasaError(f"eski kasa {eski} yerinde değil; geri alınamaz")
    notlar: list[str] = []
    with _kilitler(eski):
        if is_vault(yeni) and vcs.is_repo(yeni) and vcs.is_repo(eski):
            dal = _git_ok(eski, "symbolic-ref", "--short", "HEAD", timeout=30).strip()
            ydal = _git(yeni, "symbolic-ref", "--short", "HEAD", timeout=30).stdout.strip()
            deg, _ = _status(yeni)
            if deg:
                raise KasaError(f"yeni kasada commit edilmemiş değişiklik var: önce `bellek commit` ({deg[:3]})")
            a = _git_ok(eski, "rev-parse", "HEAD", timeout=30).strip()
            with _kilitler(yeni):
                b = _git_ok(yeni, "rev-parse", "HEAD", timeout=30).strip()
                if a != b:
                    _git_ok(eski, "fetch", "-q", "--no-tags", str(yeni), f"+refs/heads/{ydal}:refs/bellek-geri/{ydal}")
                    if _git(eski, "merge-base", "--is-ancestor", a, b, timeout=60).returncode != 0:
                        raise KasaError("eski kasa yeni kasanın atası değil (geçmiş yeniden yazılmış); "
                                        "geri alma durdu, hiçbir şey değişmedi")
                    _git_ok(eski, "merge", "-q", "--ff-only", b)
                    _git(eski, "update-ref", "-d", f"refs/bellek-geri/{ydal}", timeout=30)
                    notlar.append(f"yeni kasadaki commit'ler eski kasaya alındı ({dal})")
                (yeni / TASINDI).write_text(json.dumps({"yeni": str(eski), "ts": now, "geri_alindi": True},
                                                       ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8", newline="")
        geri_konan, elle = [], []
        for k in reversed(g.get("dosyalar") or []):
            f = Path(k["yol"])
            if not k.get("yedek"):
                elle.append(f"{f}: taşımadan önce yoktu; elle bak")
                continue
            if _sha(f) != k.get("sha_yazilan"):
                elle.append(f"{f}: taşımadan sonra değişmiş, yedek {k['yedek']} ile elle karşılaştır")
                continue
            _yaz_atomik(f, Path(k["yedek"]).read_text(encoding="utf-8"))
            geri_konan.append({"yol": str(f), "ne": k.get("ne")})
        try:
            (eski / TASINDI).unlink()
        except FileNotFoundError:
            pass
    notlar += _servisleri_tazele([{"yol": x["yol"], "ne": x["ne"]} for x in geri_konan])
    try:
        from . import index
        index.rebuild(eski, now)
    except Exception:  # noqa: BLE001
        notlar.append("arama indeksi ilk komutta yeniden kurulur")
    g["durum"] = "geri_alindi"
    g["geri_ts"] = now
    _gunluk_yaz(g)
    return {"kasa": str(eski), "geri_konan": geri_konan, "elle": elle, "notlar": notlar,
            "yeni_klasor": str(yeni) if yeni.exists() else None}


# ---------------------------------------------------------------- doctor ve indeks yardımcıları


def eski_kasa(cfg: dict | None = None) -> Path | None:
    if cfg is None:
        from .projects import _read_config
        cfg = _read_config()
    v = cfg.get("vault_eski")
    return Path(v).expanduser() if isinstance(v, str) and v else None


def doktor(root: Path, report: dict) -> None:
    root = Path(root)
    t = tasindi(root)
    if t:
        report["errors"].append(f"bu kasa taşındı → {t['yeni']}; eski klasörde çalışma")
        return
    for h in uzak_motor_hatalari(root):
        report["errors"].append(h)
    g0 = _gunluk_oku() or {}
    if g0.get("eski_silindi") and str(g0.get("yeni")) == str(root.resolve()):
        report["info"]["eski_kasa"] = f"eski kasa klasörü {g0.get('eski')} doğrulanıp silindi ({g0['eski_silindi']})"
    if temizlik_gerekli():
        g = _gunluk_oku() or {}
        if Path(g.get("yeni", "")).resolve() == root.resolve():
            neden = erteleme_nedeni(g)
            report["info"]["eski_kasa"] = (f"eski kasa klasörü {g.get('eski')} silinmeyi bekliyor; bir sonraki "
                                           "`bellek update` ya da `bellek kasa temizle` doğrulayıp siler"
                                           + (f" — silinmedi, {neden}" if neden else ""))
    if root.name == ESKI_KASA_ADI:
        report["info"]["kasa_adi"] = (f"kasa eski varsayılan adla duruyor ({ESKI_KASA_ADI}); `bellek update` ya da "
                                      f"`bellek kasa tasi` ile ~/{KASA_ADI}'ya taşınır (`--kuru` planı gösterir)")
    ek = eski_kasa()
    if ek and ek.resolve() != root.resolve():
        kalan = [i for i in isaretci_tara(ek) if i["tur"] == "yaz"]
        if kalan:
            report["warnings"].append("eski kasa yolu şu ayar dosyalarında kaldı: "
                                      + ", ".join(i["yol"] for i in kalan[:4]) + " — `bellek kasa denetle`")
