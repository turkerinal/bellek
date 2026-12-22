"""İsteğe bağlı ek paketler (S-116): ayrı bir depodaki `katalog.json` vault'a çekilir.

Tasarım:
- Kaynak: `BELLEK_EXTRA_KAYNAK` (git URL'si ya da yerel klasör) ya da `VARSAYILAN_DEPO`.
- Klon önbelleği `<vault>/.bellek/extra/depo`; katalog notu `<vault>/.bellek/extra/katalog.json`
  (`guncellendi` alanıyla). İkisi de `.bellek/` altındadır: oturum kartına, recall indeksine ve vault
  git'ine girmez.
- Ağa `bellek extra` komutları, setup/update ve ayrık `update kontrol` çıkar. Tur başı keşif (`hint`) yalnız yerel katalog notunu
  okur; ağ yok.
- Paketten hiçbir şey çalıştırılmaz: `kur` yalnız dosyaları kopyalar ve ajanın sonraki adımını yazar.
- Tek istisna kendiliğinden kurulan `bellek-servis`tir: `servis_paketi.py` (S-182).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from . import _io
from . import textnorm

VARSAYILAN_DEPO = "https://github.com/turkerinal/bellek-extra.git"
RESMI = "turkerinal/bellek-extra"
AD_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TIMEOUT = 60
GOSTERILEN_SINIR = 200


class ExtraError(Exception):
    """Kullanıcıya kısa Türkçe mesajla gösterilecek hata. `code` çıkış kodudur."""

    def __init__(self, message: str, code: int = 1):
        super().__init__(message)
        self.code = code


def _dizin(root: Path) -> Path:
    return Path(root) / ".bellek" / "extra"


def _depo(root: Path) -> Path:
    return _dizin(root) / "depo"


def _katalog_yolu(root: Path) -> Path:
    return _dizin(root) / "katalog.json"


def _gosterilen_yolu(root: Path) -> Path:
    return _dizin(root) / "gosterilen.json"


def _kurulu_yolu(root: Path) -> Path:
    return _dizin(root) / "kurulu.json"


def kurulu_kayitlar(root: Path) -> dict:
    """`kur` kayıtları: {ad: {"hedef": str, "surum": str|None, "kaynak"?: str}}; `kaynak` yalnız resmi değilse. Eski biçim ({ad: hedef}) da okunur."""
    try:
        d = json.loads(_kurulu_yolu(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    for ad, v in d.items():
        if isinstance(v, str):
            out[ad] = {"hedef": v, "surum": None}
        elif isinstance(v, dict) and isinstance(v.get("hedef"), str):
            out[ad] = {"hedef": v["hedef"], "surum": v.get("surum") if isinstance(v.get("surum"), str) else None,
                       **({"kaynak": v["kaynak"]} if isinstance(v.get("kaynak"), str) else {})}
    return out


def kurulu(root: Path) -> dict:
    """`kur` ile kopyalanan paketler: {ad: hedef}. Yoksa/bozuksa boş."""
    return {ad: v["hedef"] for ad, v in kurulu_kayitlar(root).items()}


def _kurulu_mu(root: Path, ad: str, kayit: dict) -> bool:
    """Keşif ipucu kurulu pakete çıkmaz: `kur` kaydı (hedef hâlâ varsa) ya da varsayılan projeler
    klasöründe aynı adlı klasör (paket elle kurulmuş olabilir)."""
    from . import servis_paketi
    from .projects import projects_dir
    if ad == servis_paketi.AD:
        return True  # kendiliğinden kurulur (S-182); önerilmez
    h = kayit.get(ad)
    if isinstance(h, str) and Path(h).exists():
        return True
    return (projects_dir(root) / ad).exists()


def kaynak() -> str:
    return os.environ.get("BELLEK_EXTRA_KAYNAK", "").strip() or VARSAYILAN_DEPO


def resmi() -> bool:
    """Etkin kaynak resmi katalog mu? Değilse kurulum ve güncelleme kullanıcının onayını ister (S-184)."""
    from .guncelleme import resmi_mi
    return resmi_mi(kaynak(), RESMI)


def _git_url(kaynak_: str) -> str:
    """Yerel klasörü `file://` URL'sine çevirir; git URL'leri olduğu gibi kalır.
    `file://` yerel yolu mutlak yapar ve `--depth 1`in çalışmasını sağlar."""
    p = Path(kaynak_).expanduser()
    if p.is_dir():
        return "file://" + str(p.resolve())
    return kaynak_


def _git(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    from .vcs import clean_environ
    env = {**clean_environ(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    try:
        return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=TIMEOUT, stdin=subprocess.DEVNULL, env=env)
    except subprocess.TimeoutExpired:
        raise ExtraError(f"git zaman aşımına uğradı ({TIMEOUT} sn)", 1) from None
    except OSError as e:
        raise ExtraError(f"git çalıştırılamadı: {type(e).__name__}", 1) from None


def _git_ok(cmd: list[str], cwd: Path | None = None, why: str = "") -> None:
    r = _git(cmd, cwd)
    if r.returncode != 0:
        detay = (r.stderr or r.stdout or "").strip().splitlines()
        son = detay[-1][:200] if detay else f"çıkış {r.returncode}"
        raise ExtraError(why or f"git komutu başarısız: {son}", 1)


def _gecerli_yol(yol) -> bool:
    """Katalog `yol`u depo içinde göreli kalmalı; mutlak yol ve `..` reddedilir."""
    if not isinstance(yol, str) or not yol.strip() or "\\" in yol:
        return False
    p = PurePosixPath(yol)
    return not p.is_absolute() and ".." not in p.parts


def _gecerli_paket(p) -> tuple[bool, str]:
    if not isinstance(p, dict):
        return False, "paket nesne değil"
    ad = p.get("ad")
    if not isinstance(ad, str) or not AD_RE.match(ad):
        return False, f"geçersiz ad: {ad!r}"
    if not _gecerli_yol(p.get("yol")):
        return False, f"{ad}: geçersiz yol {p.get('yol')!r}"
    ozet = p.get("ozet")
    if not isinstance(ozet, dict) or not all(isinstance(ozet.get(k), str) and ozet.get(k).strip()
                                              for k in ("tr", "en")):
        return False, f"{ad}: ozet.tr ve ozet.en gerekli"
    anahtarlar = p.get("anahtarlar")
    if not isinstance(anahtarlar, list) or not all(isinstance(x, str) and x.strip() for x in anahtarlar):
        return False, f"{ad}: anahtarlar dize listesi olmalı"
    for alan in ("aciklama",):
        d = p.get(alan, {})
        if not isinstance(d, dict) or not all(isinstance(v, str) for v in d.values()):
            return False, f"{ad}: {alan} sözlük olmalı"
    ger = p.get("gerekenler", [])
    if not isinstance(ger, list) or not all(isinstance(x, str) for x in ger):
        return False, f"{ad}: gerekenler dize listesi olmalı"
    if "kurulum" in p and not isinstance(p["kurulum"], str):
        return False, f"{ad}: kurulum dize olmalı"
    return True, ""


def _dogrula(katalog) -> tuple[list[dict], list[str]]:
    """Katalogu doğrular; geçersiz paketleri uyarıyla atlar. `(paketler, uyarilar)`."""
    if not isinstance(katalog, dict):
        raise ExtraError("katalog.json bir nesne değil", 1)
    if katalog.get("surum") != 1:
        raise ExtraError(f"desteklenmeyen katalog sürümü: {katalog.get('surum')!r} (beklenen 1)", 1)
    paketler = katalog.get("paketler")
    if not isinstance(paketler, list):
        raise ExtraError("katalog.json içinde paketler listesi yok", 1)
    iyi, uyarilar, gorulen = [], [], set()
    for i, p in enumerate(paketler):
        ok, neden = _gecerli_paket(p)
        if ok and p["ad"] in gorulen:
            ok, neden = False, f"{p['ad']}: yinelenen ad"
        if not ok:
            uyarilar.append(f"paket {i + 1} atlandı: {neden}")
            continue
        gorulen.add(p["ad"])
        iyi.append(p)
    return iyi, uyarilar


def _klonla(root: Path) -> None:
    depo = _depo(root)
    kaynak_ = kaynak()
    url = _git_url(kaynak_)
    depo.parent.mkdir(parents=True, exist_ok=True)
    if not (depo / ".git").is_dir():
        if depo.exists():
            _io.rmtree(depo)
        _git_ok(["git", "clone", "--depth", "1", url, str(depo)],
                why=f"ek paket deposu klonlanamadı: {kaynak_}")
        return
    r = _git(["git", "-C", str(depo), "remote", "get-url", "origin"])
    if r.returncode == 0 and r.stdout.strip() != url:
        _git_ok(["git", "-C", str(depo), "remote", "set-url", "origin", url], why="depo adresi güncellenemedi")
    _git_ok(["git", "-C", str(depo), "fetch", "--depth", "1", "origin"],
            why=f"ek paket deposu güncellenemedi: {kaynak_}")
    _git_ok(["git", "-C", str(depo), "reset", "--hard", "FETCH_HEAD"], why="ek paket deposu güncellenemedi")


def guncelle(root: Path, now: str | None = None) -> dict:
    """Klonu klonlar/günceller, katalogu doğrulayıp vault notuna yazar. Ağ burada çıkar."""
    root = Path(root)
    _klonla(root)
    ham = _depo(root) / "katalog.json"
    try:
        katalog = json.loads(ham.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ExtraError("depoda katalog.json yok", 1) from None
    except (OSError, ValueError) as e:
        raise ExtraError(f"katalog.json okunamadı: {type(e).__name__}", 1) from None
    paketler, uyarilar = _dogrula(katalog)
    not_ = {**katalog, "paketler": paketler,
            "guncellendi": now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    _dizin(root).mkdir(parents=True, exist_ok=True)
    _yaz(_katalog_yolu(root), not_)
    try:  # mevcut vault'ların `.gitignore`una da `.bellek/extra/` eklensin (commit akışı da ekler)
        from . import vcs
        if vcs.is_repo(root):
            vcs.ensure_ignores(root)
    except Exception:  # noqa: BLE001 — ignore satırı yazılamazsa katalog notu yine yazıldı
        pass
    return {"kaynak": kaynak(), "paketler": paketler, "uyarilar": uyarilar,
            "katalog": not_}


def _yaz(yol: Path, obj) -> None:
    gecici = yol.with_name(f".{yol.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        gecici.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        os.replace(gecici, yol)
    finally:
        gecici.unlink(missing_ok=True)


def katalog(root: Path) -> dict | None:
    """Yerel katalog notu; yoksa/bozuksa None. Ağa çıkmaz."""
    try:
        d = json.loads(_katalog_yolu(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) and isinstance(d.get("paketler"), list) else None


def _yas_saat(guncellendi, now: str) -> float | None:
    try:
        g = datetime.strptime(str(guncellendi), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        n = datetime.strptime(str(now), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return (n - g).total_seconds() / 3600.0


def tazele_gerekirse(root: Path, now: str, max_yas_saat: float = 24) -> dict:
    """Katalog notu yoksa ya da `max_yas_saat`ten eskiyse günceller. Ağa çıkar; yalnız ayrık
    güncelleme kontrolünden çağrılır (kancada ASLA). Hata yutulur, kısa durum döner."""
    root = Path(root)
    k = katalog(root)
    if k is not None:
        yas = _yas_saat(k.get("guncellendi"), now)
        if yas is not None and 0 <= yas < max_yas_saat:
            return {"tazelendi": False, "neden": "taze"}
    neden = "yok" if k is None else "eski"
    try:
        guncelle(root, now)
    except ExtraError:
        return {"tazelendi": False, "neden": "ulaşılamadı"}
    except Exception:  # noqa: BLE001 — arka plan işi hiçbir zaman çağıranı düşürmez
        return {"tazelendi": False, "neden": "ulaşılamadı"}
    return {"tazelendi": True, "neden": neden}



ACIK_YAS_SAAT = 1  # açık komutlar (liste/ara/goster) katalog bundan eskiyse kendiliğinden tazeler


def hazirla(root: Path, now: str, max_yas_saat: float = ACIK_YAS_SAAT) -> dict:
    """Açık komutlar için kataloğu hazırlar (0.95.0): yok ya da `max_yas_saat`ten eskiyse tazeler. Ağ yoksa
    önbellekten çalışır ve bunu söyler. `BELLEK_EXTRA=0` tazelemeyi kapatır.
    Dönüş: {"tazelendi", "onbellekten", "neden", "yas_saat"?}; katalog hiç yoksa `onbellekten` False."""
    root = Path(root)
    k = katalog(root)
    yas = _yas_saat(k.get("guncellendi"), now) if k is not None else None
    if os.environ.get("BELLEK_EXTRA", "").strip() == "0":
        return {"tazelendi": False, "onbellekten": k is not None, "neden": "kapalı"}
    if k is not None and yas is not None and 0 <= yas < max_yas_saat:
        return {"tazelendi": False, "onbellekten": False, "neden": "taze"}
    try:
        guncelle(root, now)
    except Exception:  # noqa: BLE001 — ağ/depo hatası komutu düşürmez; önbellek varsa o kullanılır
        return {"tazelendi": False, "onbellekten": k is not None, "neden": "ulaşılamadı",
                **({"yas_saat": round(yas, 1)} if yas is not None else {})}
    return {"tazelendi": True, "onbellekten": False, "neden": "yok" if k is None else "eski"}


def onbellek_notu(durum: dict) -> str | None:
    if durum.get("onbellekten") and durum.get("neden") == "ulaşılamadı":
        yas = durum.get("yas_saat")
        return ("katalog kaynağına ulaşılamadı; önbellekten gösteriliyor"
                + (f" (yaş ~{yas} saat)" if yas is not None else ""))
    return None


def _katalog_gerekli(root: Path, now: str | None = None) -> dict:
    now = now or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    durum = hazirla(root, now)
    k = katalog(root)
    if k is None:
        raise ExtraError("ek paket kataloğu alınamadı (ağ ya da kaynak yok); ağ gelince kendiliğinden denenir",
                         1)
    nt = onbellek_notu(durum)
    if nt:
        print(f"bellek extra: {nt}", file=sys.stderr)
    return k


def dil() -> str:
    """Katalog metinlerinin dili: kurulumda seçilen dil (yapılandırma `dil`: tr/en) önce, yoksa LANG."""
    try:
        from .projects import _read_config
        sec = _read_config().get("dil")
    except Exception:  # noqa: BLE001 — bozuk yapılandırma dili bozmasın
        sec = None
    if sec in ("tr", "en"):
        return sec
    if isinstance(sec, str) and sec:
        return "en"  # başka dil: katalogda yalnız tr/en var, İngilizce daha geniş okunur
    return "tr" if os.environ.get("LANG", "").startswith("tr") else "en"


def ozet(p: dict, lang: str | None = None) -> str:
    lang = lang or dil()
    d = p.get("ozet") or {}
    return d.get(lang) or d.get("tr") or d.get("en") or ""


def aciklama(p: dict, lang: str | None = None) -> str:
    lang = lang or dil()
    d = p.get("aciklama") or {}
    return d.get(lang) or d.get("tr") or d.get("en") or ""


def ara(paketler: list[dict], sorgu: str) -> list[dict]:
    """Sorgu sözcüklerinin hepsi ad/anahtar/özet/açıklamada sözcük başında geçen paketler."""
    toks = [textnorm.fold_tr(t) for t in sorgu.split() if t.strip()]
    if not toks:
        return []
    out = []
    for p in paketler:
        hay = textnorm.fold_tr(" ".join([
            str(p.get("ad", "")), " ".join(p.get("anahtarlar") or []),
            " ".join((p.get("ozet") or {}).values()), " ".join((p.get("aciklama") or {}).values()),
        ]))
        if all(re.search(r"(?<![0-9a-z])" + re.escape(t), hay) for t in toks):
            out.append(p)
    return out


def bul(paketler: list[dict], ad: str) -> dict | None:
    return next((p for p in paketler if p.get("ad") == ad), None)


def kur(root: Path, ad: str, hedef: Path | None, *, guncelle_var: bool = False,
        proj_dir: Path | None = None, now: str | None = None, onay=None) -> dict:
    """Klonu günceller ve paketi hedef klasöre kopyalar. Paketten hiçbir şey çalıştırmaz.

    Kaynak resmi değilse önce `onay({"ad", "surum", "kaynak", "commit", "hedef"})` True dönmelidir (S-184); verilmezse RET."""
    root = Path(root)
    res = guncelle(root, now)
    p = bul(res["paketler"], ad)
    if p is None:
        raise ExtraError(f"bilinmeyen paket: {ad}", 2)
    kaynak_dizin = (_depo(root) / p["yol"]).resolve()
    depo = _depo(root).resolve()
    try:
        kaynak_dizin.relative_to(depo)
    except ValueError:
        raise ExtraError(f"{ad}: paket yolu depo dışında", 2) from None
    if not kaynak_dizin.is_dir():
        raise ExtraError(f"{ad}: paket klasörü depoda yok ({p['yol']})", 2)
    hedef = Path(hedef).expanduser() if hedef else Path(proj_dir or root.parent / "bellek-projects") / ad
    if hedef.exists() and not guncelle_var:
        raise ExtraError(f"hedef zaten var: {hedef} (üzerine yazmak için --guncelle)", 2)
    if not resmi():
        c = _git(["git", "-C", str(depo), "rev-parse", "HEAD"])
        if c.returncode or onay is None or not onay({"ad": ad, "surum": p.get("surum"), "kaynak": kaynak(),
                                                     "commit": c.stdout.strip(), "hedef": str(hedef)}):
            raise ExtraError(f"{ad} kurulmadı: kaynak resmi bellek-extra değil, kullanıcının onayı gerekir", 1)
    try:
        hedef.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(kaynak_dizin, hedef, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns(".git"))
    except OSError as e:
        raise ExtraError(f"kopyalanamadı ({hedef}): {type(e).__name__}", 1) from None
    try:
        k = kurulu_kayitlar(root)
        k[ad] = {"hedef": str(hedef.resolve()), "surum": p.get("surum"), **({} if resmi() else {"kaynak": kaynak()})}
        _yaz(_kurulu_yolu(root), k)
    except OSError:
        pass
    return {"ad": ad, "surum": p.get("surum"), "hedef": str(hedef),
            "kurulum": p.get("kurulum") or "", "paket": p}


# ---------------------------------------------------------------- keşif ipucu
def _gosterilen(root: Path) -> dict:
    try:
        d = json.loads(_gosterilen_yolu(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def hint(root: Path, prompt: str, session: str) -> tuple[str, list[str]]:
    """Tur başı keşif: yalnız yerel katalogu okur (ağ YOK). Eşleşen ve bu oturumda gösterilmemiş
    paketler için tek İngilizce blok döner. Her hata çağıranda yutulur (fail-open)."""
    k = katalog(root)
    if not k:
        return "", []
    folded = textnorm.fold_tr(prompt)
    gosterilen = _gosterilen(root)
    onceki = [x for x in gosterilen.get(session, []) if isinstance(x, str)] if session else []
    yeni = []
    kayit = kurulu(root)
    for p in k.get("paketler") or []:
        ad = p.get("ad")
        if not isinstance(ad, str) or ad in onceki or ad in yeni:
            continue
        if _kurulu_mu(root, ad, kayit):
            continue
        phrases = [textnorm.fold_tr(x) for x in (p.get("anahtarlar") or []) if isinstance(x, str)]
        if any(re.search(r"(?<![0-9a-z])" + re.escape(ph), folded) for ph in phrases if ph):
            yeni.append(ad)
    if not yeni:
        return "", []
    by_ad = {p.get("ad"): p for p in k.get("paketler") or []}
    lines = ["bellek extra: an optional package in the bellek extras repo may fit this request "
             "(not installed; offer it only if relevant and install only if the user asks" +
             ("; that request is the approval, do not ask twice):" if resmi() else "):")]
    for ad in yeni:
        lines.append(f"- {ad}: {ozet(by_ad[ad], 'en')} — details: `./bellek extra goster {ad}`, "
                     f"install: `./bellek extra kur {ad}`")
    if session:
        # Yalnız son GOSTERILEN_SINIR oturum tutulur; bu oturum sona taşınır (en yeni).
        gosterilen.pop(session, None)
        gosterilen[session] = onceki + yeni
        while len(gosterilen) > GOSTERILEN_SINIR:
            gosterilen.pop(next(iter(gosterilen)))
        try:
            _yaz(_gosterilen_yolu(root), gosterilen)
        except OSError:
            pass
    return "\n".join(lines), yeni
