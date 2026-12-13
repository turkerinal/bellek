"""Hata raporu (S-100): bellek'in kendi iç hatası kaydedilir, ajan önce çözmeyi dener, çözemezse kullanıcıya
kişisel bilgi taşımayan bir GitHub issue taslağı gösterir.

Akış:
1. Beklenmeyen istisna (CLI'nin yakalamadığı, kancanın fail-open yuttuğu) `kaydet` ile `.index/hatalar.json`a
   yazılır (git DIŞI, yerel; senkron edilmez). Aynı hata parmak iziyle (istisna türü + bellek çerçeveleri) tek
   kayıtta toplanır, sayısı artar.
2. Bağlam kirlenmez: kartta ya da AGENTS.md'de hata raporlama metni YOKTUR. Yalnız yeni bir hata olduysa bir
   sonraki tur bağlamına (tur bağlamı kurulduktan sonra) bir kez kısa bir not girer; oturum başı kartına
   girmez (kart kanca tavanına dayalıdır) (`bekleyen_not`); CLI çöküşünde not
   doğrudan stderr'dedir.
3. `bellek hata bildir <id>` taslağı (bağlantı ve aynı hata araması `github.py`'de: bu modül ağsızdır,
   kanca yolunda yüklenir) (başlık + gövde) ve önceden doldurulmuş issue bağlantısını basar. Gönderen
   KULLANICIDIR: bağlantıyı açıp kendisi "Submit" der. Motor issue açmaz, belirteç kullanmaz.

Temizlik (`temizle`): vault ve ev yolu, kullanıcı/makine adı, e-posta, sır desenleri, uzun tırnaklı metin
(not içeriği olabilir) çıkarılır; iz yalnız bellek paketinin çerçeveleridir (göreli yol, işlev, satır), kod
satırı ve yerel değişken taşınmaz. Taslak, gönderilmeden önce kullanıcıya olduğu gibi gösterilir.

Bu modül ASLA istisna fırlatmaz (`kaydet`/`bekleyen_not`): hata kaydı hatası, asıl hatayı gölgelemez.
"""

from __future__ import annotations

import getpass
import hashlib
import json
import os
import platform
import re
import sys
import traceback
from pathlib import Path

from . import __version__


class HataBulunamadi(LookupError):
    """Kimlik yok ya da belirsiz (kullanıcı hatası; genel `KeyError` yakalayıcısına karışmaz)."""

STORE = ".index/hatalar.json"
LOCK = ".index/hatalar.lock"
# Issue'ların açılacağı üst depo. Çatal (fork) dağıtanlar `BELLEK_HATA_DEPO=sahip/depo` ile değiştirir.
DEPO = "turkerinal/bellek"
MAX_KAYIT = 50           # en eski (son görülme) kayıt düşer
MAX_ILETI = 300
MAX_IZ = 12
PAKET = Path(__file__).resolve().parent
DURUMLAR = ("acik", "cozuldu")
KIMLIK = re.compile(r"H-[0-9a-f]{8}")

_SEP = r"(?:\\\\|[\\/])"  # `/`, `\` ya da repr'deki çift `\\`
# Ev dizini: Linux `/home/ad` (Silverblue `/var/home/ad`, WSL'e Windows'tan `\\\\wsl.localhost\\<dağıtım>\\home\\ad`),
# `/root`, macOS `/Users/ad`, Windows `C:\\Users\\ad` ve WSL'den Windows diski `/mnt/c/Users/ad`. macOS ve Windows
# kullanıcı adı boşluk içerebilir ("Ali Veli"): ardından ayırıcı geliyorsa üç sözcüğe kadar ad sayılır.
_UNIX_AD = r"[A-Za-z0-9._-]+"
_WIN_AD = r"(?:[^\\/\s'\":]+(?: [^\\/\s'\":]+){0,2}(?=[\\/])|[^\\/\s'\":]+)"
_ABS_HOME = re.compile(r"(?<![\w.-])(?:"
                       r"(?:" + _SEP + r"{2}wsl(?:\.localhost|\$)" + _SEP + r"[^\\/\s'\"]+)?(?:" + _SEP + r"var)?"
                       + _SEP + r"home" + _SEP + _UNIX_AD
                       + r"|/root"
                       + r"|(?:/mnt/[A-Za-z]|[A-Za-z]:)?" + _SEP + r"Users" + _SEP + _WIN_AD
                       + r")(?=[\\/]|\b|$)")
_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
# Çift tırnak: içte `'` serbest; tek tırnak: sözcük içi kesme işareti (don't, Ali'nin) açılış/kapanış sayılmaz.
_QUOTED = re.compile(r'"(?:\\.|[^"\\]){41,}"|(?:(?<!\w)|(?<=\bb))\'(?:\\.|(?<=\w)\'(?=\w)|[^\'\\]){41,}\'(?!\w)',
                     re.DOTALL)  # `b'…'` bayt repr'i de
_URL_CRED = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]{1,15}://)[^/\s@]+@")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)")
_AUTH = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{8,}")
_KEYVAL = re.compile(r"(?i)(?<![A-Za-z0-9])(password|passwd|parola|şifre|sifre|api[_-]?key|secret(?:[_-]?key)?|token|"
                     r"authorization)([\"']?\s*[:=]\s*)(\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*'|\S+)")
_NOT_YOLU = re.compile(r"notes" + _SEP + r"\d{4}" + _SEP + r"\d{2}" + _SEP + r"[^\s'\"/\\]+\.md")


def depo() -> str:
    v = os.environ.get("BELLEK_HATA_DEPO", "").strip()
    return v if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", v) else DEPO


def _yerel_adlar_ham() -> list[str]:
    out = []
    for f in (getpass.getuser, platform.node):
        try:
            out.append(f() or "")
        except Exception:  # noqa: BLE001
            pass
    return out


def _yerel_adlar() -> list[str]:
    """Kullanıcı adı, makine adı ve kısa makine adı (FQDN'in ilk parçası); uzundan kısaya (iç içe adlar)."""
    adlar: set[str] = set()
    for v in _yerel_adlar_ham():
        for x in (v, v.split(".", 1)[0]):
            if len(x) >= 3:
                adlar.add(x)
    return sorted(adlar, key=lambda x: (-len(x), x))


def temizle(text: str, root: Path | None = None) -> str:
    """Metinden kişisel/yerel bilgiyi çıkarır (en iyi çaba; taslak kullanıcıya gönderim öncesi gösterilir).
    Sıra önemli: önce sırlar (bir yol ya da tırnak deseni bir sırrı bölmesin), sonra özgül yollar, genel desenler."""
    from . import secretscan
    s = str(text)
    s = _PEM.sub("<gizli>", s)
    s = _URL_CRED.sub(r"\1<kimlik>@", s)
    s = _AUTH.sub(lambda m: f"{m.group(1)} <gizli>", s)
    s = _KEYVAL.sub(lambda m: f"{m.group(1)}{m.group(2)}<gizli>", s)
    for _name, rx in secretscan.PATTERNS:
        s = rx.sub("<gizli>", s)
    s = _parola_ifadesi(s)
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        v = os.environ.get(k, "")
        if len(v) >= 8:
            s = s.replace(v, "<gizli>")
    reps: list[tuple[str, str]] = []
    if root is not None:
        try:
            reps.append((str(Path(root).resolve()), "<vault>"))
        except OSError:
            pass
        reps.append((str(root), "<vault>"))
    reps.append((str(PAKET.parent), "<bellek>"))
    try:
        reps.append((str(Path.home()), "~"))
    except (RuntimeError, OSError):
        pass
    reps += [(old.replace("\\", "\\\\"), new) for old, new in reps if "\\" in old]
    for old, new in sorted(reps, key=lambda x: -len(x[0])):
        if old and len(old) > 1:
            s = s.replace(old, new)
    s = _ABS_HOME.sub("~", s)
    s = _EMAIL.sub("<e-posta>", s)
    s = _NOT_YOLU.sub("notes/<not>.md", s)  # not dosya adı not metninden türetilir
    for v in _yerel_adlar():
        s = re.sub(rf"(?<![A-Za-z0-9]){re.escape(v)}(?![A-Za-z0-9])", "<yerel>", s, flags=re.IGNORECASE)
    s = _QUOTED.sub(lambda m: f"{m.group(0)[0]}<metin {len(m.group(0)) - 2} karakter>{m.group(0)[0]}", s)
    return s


def _parola_ifadesi(s: str) -> str:
    """`password is hunter2abc`, `şifrem 'xxx'` gibi doğal dil parola ifadeleri (secretscan ile aynı ölçüt)."""
    from . import secretscan
    out, son = [], 0
    for m in secretscan._PW_WORD.finditer(s):
        if secretscan._MEANS_AFTER.match(s, m.end()):
            continue
        if secretscan._looks_like_password(m.group("v"), m.group("sfx") or ""):
            out.append(s[son:m.start("v")] + "<gizli>")
            son = m.end("v")
    return "".join(out) + s[son:]


def _iz(tb) -> list[str]:
    """Yalnız bellek paketinin çerçeveleri: `bellek/cli.py:123 cmd_write`. Dış çerçeveler tek `…` olur
    (`site-packages` komşuları, testler, `<string>` gibi sanal adlar dahil)."""
    out: list[str] = []
    for fr in traceback.extract_tb(tb):
        rel = None
        try:
            p = Path(fr.filename)
            if p.is_absolute():
                rp = p.resolve()
                if rp == PAKET or PAKET in rp.parents:
                    rel = rp.relative_to(PAKET.parent).as_posix()
        except (ValueError, OSError):
            rel = None
        if rel:
            out.append(f"{rel}:{fr.lineno} {fr.name}")
        elif not out or out[-1] != "…":
            out.append("…")
    return out[-MAX_IZ:]


def parmak_izi(tur: str, iz: list[str]) -> str:
    """Satır numarası İÇERMEZ: küçük düzenlemelerle aynı hata yeni kimlik almasın."""
    cerceve = [x.split(":", 1)[0] + ":" + x.rsplit(" ", 1)[-1] for x in iz if x != "…"]
    h = hashlib.sha1((tur + "|" + "|".join(cerceve)).encode("utf-8")).hexdigest()
    return "H-" + h[:8]


def _sayi(v) -> int:
    try:
        return max(0, int(v))
    except (TypeError, ValueError, OverflowError):
        return 0


def _yukle(root: Path) -> dict:
    """Bozuk girdiler (dict olmayan, kimliksiz, tip dışı alan) ayıklanır/normalleştirilir; asla fırlatmaz."""
    try:
        v = json.loads((Path(root) / STORE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(v, dict):
        return {}
    out = {}
    for k, r in v.items():
        if isinstance(k, str) and isinstance(r, dict):
            r = dict(r)
            r["id"] = str(r.get("id") or k)
            r["son"] = str(r.get("son") or "")
            r["sayi"] = _sayi(r.get("sayi"))
            if r.get("durum") not in DURUMLAR:
                r["durum"] = "acik"
            out[k] = r
    return out


def _kaydet_dosya(root: Path, data: dict) -> None:
    from . import bakim
    p = Path(root) / STORE
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if len(data) > MAX_KAYIT:
        for k in sorted(data, key=lambda k: str(data[k].get("son") or ""))[: len(data) - MAX_KAYIT]:
            data.pop(k, None)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _kilit(root: Path):
    from .locking import WaitLock
    p = Path(root) / LOCK
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    return WaitLock(p, timeout=1.0)


def kaydet(root: Path | None, now: str, yer: str, exc: BaseException, host: str | None = None) -> str | None:
    """Hatayı kaydeder, kimliği döner. Vault yoksa ya da yazılamazsa None (asla fırlatmaz)."""
    try:
        from . import vault
        if root is None or not vault.is_vault(Path(root)):
            return None
        tur = type(exc).__name__
        iz = _iz(exc.__traceback__)
        hid = parmak_izi(tur, iz)
        try:
            ileti = temizle(str(exc), root)[:MAX_ILETI]
        except Exception:  # noqa: BLE001 — __str__ bile bozuk olabilir
            ileti = "(ileti okunamadı)"
        with _kilit(root):
            data = _yukle(root)
            r = data.get(hid) or {"id": hid, "ilk": now, "sayi": 0}
            if r.get("durum") == "cozuldu":
                r["ajana_bildirildi"] = False  # çözüldü sanılan hata yeniden çıktı: ajan yeniden duysun
            r.update({
                "id": hid,
                "tur": tur,
                "ileti": ileti,
                "iz": iz,
                "yer": temizle(yer, root)[:80],
                "host": host or r.get("host") or "",
                "surum": __version__,
                "python": platform.python_version(),
                "sistem": f"{platform.system()} {platform.machine()}".strip(),
                "son": now,
                "sayi": _sayi(r.get("sayi")) + 1,
                "durum": "acik",
            })
            r.setdefault("ajana_bildirildi", False)
            data[hid] = r
            _kaydet_dosya(root, data)
        return hid
    except Exception as e:  # noqa: BLE001 — hata kaydı asıl hatayı gölgelemez
        try:
            print(f"bellek: hata kaydı yazılamadı: {type(e).__name__}", file=sys.stderr)
        except Exception:  # noqa: BLE001
            pass
        return None


def ajan_notu(hid: str) -> str:
    """Ajana giden kısa talimat (İngilizce: kanca metinleri gibi; kullanıcıya Türkçe yanıt kuralı değişmez)."""
    return (f"bellek internal error {hid} was recorded. First try to fix the cause yourself: read "
            f"`./bellek hata goster {hid}`, run `./bellek doctor`; if it was local (corrupt file, permission, "
            f"missing dependency) fix it and run `./bellek hata cozuldu {hid}`. If it looks like a bug in bellek "
            f"itself, tell the user and show the output of `./bellek hata bildir {hid}`: a GitHub issue draft "
            "without personal data and a prefilled link. Only the user opens the link and submits; never post it yourself.")


def bekleyen_not(root: Path) -> str:
    """Ajana henüz duyurulmamış açık hatalar için tek seferlik not; yoksa "" (dosya yoksa yalnız stat).
    Metin, duyuruldu işareti yazılmadan ÖNCE kurulur; işaret yalnız metin hazırsa yazılır."""
    try:
        if not (Path(root) / STORE).exists():
            return ""
        with _kilit(root):
            data = _yukle(root)
            yeni = [r for r in data.values() if r.get("durum") == "acik" and not r.get("ajana_bildirildi")]
            if not yeni:
                return ""
            yeni.sort(key=lambda r: r["son"], reverse=True)
            bas = "; ".join(f"{r['id']} ({r.get('tur')} at {r.get('yer')}, {r['sayi']}x)" for r in yeni[:3])
            ek = f" (+{len(yeni) - 3} more: `./bellek hata`)" if len(yeni) > 3 else ""
            metin = f"bellek: new internal error(s): {bas}{ek}. " + ajan_notu(yeni[0]["id"])
            for r in yeni:
                r["ajana_bildirildi"] = True
            _kaydet_dosya(root, data)
        return metin
    except Exception:  # noqa: BLE001 — not üretilemedi: tur bozulmaz (işaret yazılmadıysa sonraki tur yeniden dener)
        return ""


def liste(root: Path) -> list[dict]:
    return sorted(_yukle(root).values(), key=lambda r: r["son"], reverse=True)


def _coz(data: dict, hid: str) -> str:
    hid = str(hid).strip()
    if not hid.upper().startswith("H-"):
        hid = "H-" + hid
    hid = "H-" + hid[2:].lower()
    if hid in data:
        return hid
    if len(hid) < 4:
        raise HataBulunamadi(f"kimlik çok kısa: {hid} (en az 2 karakter; `bellek hata` listeler)")
    aday = sorted(k for k in data if k.startswith(hid))
    if len(aday) == 1:
        return aday[0]
    raise HataBulunamadi(f"hata kaydı yok: {hid}" if not aday else f"belirsiz kimlik: {hid} ({', '.join(aday)})")


def al(root: Path, hid: str) -> dict:
    data = _yukle(root)
    return data[_coz(data, hid)]


def _guncelle(root: Path, hid: str, **alanlar) -> dict:
    with _kilit(root):
        data = _yukle(root)
        k = _coz(data, hid)
        data[k].update(alanlar)
        _kaydet_dosya(root, data)
        return data[k]


def durum_ata(root: Path, hid: str, durum: str) -> dict:
    if durum not in DURUMLAR:
        raise ValueError(f"geçersiz durum: {durum}")
    return _guncelle(root, hid, durum=durum)


def goruldu(root: Path, hid: str) -> dict:
    """Ajan/kullanıcı kaydı açtı (`goster`/`bildir`): sonraki tura aynı not yeniden girmez."""
    return _guncelle(root, hid, ajana_bildirildi=True)


def taslak(r: dict, root: Path | None = None) -> tuple[str, str]:
    """Issue başlığı ve gövdesi (genel depo İngilizce). Kayıt yazılırken temizlenmiştir; yine de bir kez daha
    (vault köküyle) temizlenir: eski sürümün yazdığı ya da elle değişmiş kayıt."""
    t = lambda x: temizle(str(x), root)  # noqa: E731
    baslik = f"[{t(r.get('id'))}] {t(r.get('tur'))} in {t(r.get('yer'))} (bellek {t(r.get('surum'))})"
    iz = r.get("iz") if isinstance(r.get("iz"), list) else []
    iz = "\n".join(t(x) for x in iz) or "(no bellek frames)"
    govde = "\n".join([
        "<!-- Reported with `bellek hata bildir`. Review before submitting: no personal data should be below. -->",
        f"**Fingerprint:** `{t(r.get('id'))}`",
        "",
        "| | |",
        "|---|---|",
        f"| bellek | {t(r.get('surum'))} |",
        f"| Python | {t(r.get('python'))} |",
        f"| OS | {t(r.get('sistem'))} |",
        f"| Host | {t(r.get('host') or '-')} |",
        f"| Where | `{t(r.get('yer'))}` |",
        f"| Seen | {_sayi(r.get('sayi')) or 1}x |",
        "",
        "**Error**",
        "```",
        f"{t(r.get('tur'))}: {t(r.get('ileti'))}",
        "```",
        "**Trace (bellek frames only)**",
        "```",
        iz,
        "```",
        "**What I was doing** (optional, no personal data):",
        "",
    ])
    return baslik, govde
