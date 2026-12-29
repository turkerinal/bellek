"""Cihazdaki ajan CLI'lerinin model, fiyat ve kota dökümü (S-208).

Döküm hiçbir MODEL ÇAĞIRMAZ (kota harcamaz) ve hiçbir aracın giriş belirtecini OKUMAZ: her CLI'ye yalnız kendi salt
okunur yolundan sorulur.
- Claude Code: `-p` akışının `initialize` (modeller, eforlar) ve `get_usage` (kota) yanıtları.
- Codex: `codex app-server` (`model/list`, `account/read`, `account/rateLimits/read`).
- agy: `agy models` ve `agy -p "/usage"` (agy'nin kendi yerleşik komutu).
- OpenCode: 2.x `opencode api GET /api/model`, 1.x `opencode models --verbose`.

Fiyat `https://models.dev/api.json` listesinden gelir (anonim GET, haftada en çok bir; OpenCode'un taze önbelleği varsa
ağa hiç çıkılmaz). Fiyat burada fatura değil, modelin ağırlık ölçüsüdür: ada bakmadan her üreticiyi aynı cetvele koyar.

Sonuç yalnız bu cihazda durur (`$XDG_STATE_HOME/bellek/model`). Kararı `model_secim` verir.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from calendar import timegm
from pathlib import Path

from .. import _proc, constants as C

CLILER = ("claude", "codex", "opencode", "agy")
EFORLAR = ("low", "medium", "high", "xhigh", "max")
HAZIR, GIRIS, HATA, YOK = "hazir", "giris", "hata", "yok"
URETICILER = ("anthropic", "openai", "google")  # fiyatı kimlikten bulunan genel katalog
KOTA_SURE = 20  # sn: iş başlamadan önceki anlık kota okuması
OC_BEKLE = (0, 3, 6, 10)  # sn: OpenCode 2 servisi yeni açıldıysa katalog önce boş gelir (ölçüm: yaklaşık 6 sn)
_SURUM_RE = re.compile(r"\d+\.\d+[\w.-]*")
_AGY_EFOR_RE = re.compile(r"-(low|medium|high|xhigh|max)$")


class TaramaHatasi(RuntimeError):
    pass


# ---------------------------------------------------------------- dosyalar


def dizin() -> Path:
    v = os.environ.get("XDG_STATE_HOME", "")
    return (Path(v) if v and os.path.isabs(v) else Path.home() / ".local" / "state") / "bellek" / "model"


def oku(ad: str) -> dict:
    try:
        d = json.loads((dizin() / f"{ad}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def yaz(ad: str, d: dict) -> None:
    from ..gece import _write_private
    _write_private(dizin() / f"{ad}.json", json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


# ---------------------------------------------------------------- süreçler


def _ortam(cli: str) -> dict:
    from . import devir
    env = devir.child_env("bellek", cli)
    env.update(BELLEK_KANCA="0", BELLEK_SKIP="1")  # döküm oturum değildir: kart, kayıt ve kapı çalışmaz
    return env


def _bos_klasor() -> Path:
    from ..llm import _cli_cwd
    return _cli_cwd()


def _servis_ortami() -> dict:
    """`opencode api` ortak arka plan servisini açabilir ve servis açıldığı ortamla yaşar: hafıza kancası kapalı ya da
    anahtarları ayıklanmış ortam sonraki sohbetlere de geçerdi. Yalnız çağıran ajanın oturum işaretleri atılır."""
    from .. import vcs
    from . import devir
    return {k: v for k, v in vcs.clean_environ().items() if k not in devir._STRIP_NAMES
            and not k.startswith(devir._STRIP_PREFIXES) and k not in (devir.DEPTH_ENV, devir.FROM_ENV)}


def _calistir(cli: str, args: list[str], sure: float, env: dict | None = None) -> subprocess.CompletedProcess:
    exe = shutil.which(cli) or cli
    return _proc.run_group(_proc.safe_argv(exe, args), _bos_klasor(), env or _ortam(cli), sure)


def _konus(cli: str, args: list[str], istekler: list[dict], kimlikler: set, sure: float) -> dict:
    """Satır başına bir JSON konuşan sürece istekleri yazar; `kimlikler` yanıtlanınca (ya da süre dolunca) süreci
    kapatır. Döner: {kimlik: yanıt nesnesi}."""
    exe = shutil.which(cli) or cli
    kw = {} if os.name == "nt" else {"start_new_session": True}
    p = subprocess.Popen(_proc.safe_argv(exe, args), cwd=str(_bos_klasor()), env=_ortam(cli), stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                         errors="replace", **kw)
    out: dict = {}

    def dinle() -> None:
        for ln in p.stdout:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if not isinstance(d, dict):
                continue
            r = d.get("response")
            k = r.get("request_id") if isinstance(r, dict) else d.get("id")
            if k in kimlikler and "method" not in d:
                out[k] = d
                if len(out) == len(kimlikler):
                    return

    # Ayrı iş parçacığı: ağaçtan kaçan bir torun boruyu tutarsa okuma hiç bitmez, tarama yine de biter.
    okuyan = threading.Thread(target=dinle, daemon=True)
    okuyan.start()
    try:
        p.stdin.write("".join(json.dumps(i) + "\n" for i in istekler))
        p.stdin.flush()
    except OSError:
        pass  # süreç hemen kapandıysa aşağıda boş yanıt olarak görünür
    okuyan.join(sure)
    try:  # Claude Code girdi kapanınca çıkıp oturum dosyasını siler, öldürülürse geride bırakır (canlı, 2.1.358)
        p.stdin.close()
        p.wait(timeout=5 if cli == "claude" else 0.5)
    except (OSError, subprocess.TimeoutExpired):
        pass
    _proc.kill_tree(p)
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    if not okuyan.is_alive():
        p.stdout.close()
    return dict(out)


def _kota(oku_) -> list[tuple]:
    """Kota çıktıları belgesizdir: okunamayan kota "bilinmiyor" (boş) sayılır, aracın modelleri onunla birlikte düşmez."""
    try:
        return oku_()
    except Exception:  # noqa: BLE001 — biçim değişmiş, süre dolmuş ya da uç yok
        return []


# ---------------------------------------------------------------- ortak biçimler


def _sayi(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None


def _an(v) -> int | None:
    """Epoch saniye, epoch milisaniye ya da ISO an → epoch saniye. 0 ve 1970 "bilinmiyor" demektir."""
    s = _sayi(v)
    if s is None:
        m = re.match(r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(:\d{2})?(?:\.\d+)?(?:([+-])(\d{2}):?(\d{2}))?", str(v or ""))
        if not m:
            return None
        s = timegm(time.strptime(f"{m[1]} {m[2]}{m[3] or ':00'}", "%Y-%m-%d %H:%M:%S"))
        s -= int(f"{m[4]}1") * (int(m[5]) * 3600 + int(m[6]) * 60) if m[4] else 0
    if s > 1e11:
        s /= 1000
    return int(s) if s > 86400 * 365 else None


def _eforlar(ham) -> list[str]:
    return [e for e in EFORLAR if e in {str(x) for x in ham or []}]


def aile(kimlik: str) -> str:
    """Sürümden bağımsız model ailesi: `gpt-6.2-sol` ve `gpt-6.1-sol` → `gpt-sol`, `glm-5.4` → `glm`. Boyut (`480b`) kalır."""
    ad = str(kimlik).rpartition("/")[2].lower()
    parca = [re.sub(r"[\d.]+$", "", p) for p in ad.split("-")
             if re.fullmatch(r"[\d.]+b", p) or not re.fullmatch(r"[a-z]?\d[\d.]*[a-z]?", p)]
    return "-".join(p for p in parca if p) or ad


def _model(cli: str, model: str, kimlik: str, ad: str, havuz: str, *, eforlar=(), fiyat=None, tarih: str | None = None,
           **ek) -> dict:
    g, c = fiyat if fiyat else (None, None)
    return {"cli": cli, "model": model, "id": kimlik, "ad": ad or model, "havuz": havuz, "aile": aile(kimlik),
            "eforlar": _eforlar(eforlar), "girdi": g, "cikti": c, "tarih": tarih, **ek}


def _pencere(dakika) -> str:
    return {300: "5s", 10080: "7g", 43200: "30g"}.get(dakika, f"{dakika}dk")


# ---------------------------------------------------------------- fiyat listesi


def fiyat_ayikla(ham: dict) -> dict:
    """models.dev dökümünden yalnız gereken alanlar: {kimlik: [girdi, çıktı, tarih]}."""
    out: dict = {}
    for u in URETICILER:
        for kimlik, m in ((ham.get(u) or {}).get("models") or {}).items():
            c = m.get("cost") or {}
            g, ck = _sayi(c.get("input")), _sayi(c.get("output"))
            if g is not None and ck:
                out[str(kimlik)] = [g, ck, str(m.get("release_date") or "") or None]
    return out


def _fiyat_indir() -> dict:
    from ..edge import fiyat_listesi
    onbellek = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "opencode" / "models.json"
    try:  # OpenCode 1.x aynı listeyi kendisi indirir
        if time.time() - onbellek.stat().st_mtime < C.get("model_fiyat_gun") * 86400:
            d = fiyat_ayikla(json.loads(onbellek.read_text(encoding="utf-8")))
            if d:
                return d
    except (OSError, ValueError, AttributeError):
        pass
    d = fiyat_ayikla(fiyat_listesi.indir())
    if not d:
        raise ValueError("fiyat listesi boş ya da biçimi değişmiş")
    return d


def fiyatlar(*, indir=None) -> tuple[dict, str]:
    """({kimlik: [girdi, çıktı, tarih]}, hata). İndirilemezse eldeki eski liste kullanılır."""
    d = oku("fiyat")
    eldeki = d.get("modeller") if isinstance(d.get("modeller"), dict) else {}
    yas = time.time() - (_sayi(d.get("an")) or 0)
    if eldeki and yas < C.get("model_fiyat_gun") * 86400:
        return eldeki, ""
    try:
        yeni = (indir or _fiyat_indir)()
    except Exception as e:  # noqa: BLE001 — ağ, sertifika ya da biçim: döküm fiyatsız sürer, neden görünür
        return eldeki, f"fiyat listesi alınamadı ({type(e).__name__})"
    yaz("fiyat", {"an": int(time.time()), "modeller": yeni})
    return yeni, ""


def fiyat_bul(liste: dict, kimlik: str) -> list | None:
    """Kimliğin fiyat satırı; tarih eki ve sağlayıcı öneki atılarak da aranır."""
    ad = str(kimlik).rpartition("/")[2]
    for k in (ad, re.sub(r"-\d{8}$", "", ad), re.sub(r"-thinking$", "", ad)):
        if k in liste:
            return liste[k]
    return None


def _fiyatli(liste: dict, kimlik: str) -> dict:
    f = fiyat_bul(liste, kimlik)
    return {"fiyat": (f[0], f[1]), "tarih": f[2]} if f else {}


# ---------------------------------------------------------------- Claude Code


def claude_modelleri(yanit: dict, liste: dict) -> list[dict]:
    """`initialize` yanıtındaki modeller. Takma adlar (haiku, sonnet, opus…) yeni sürüme kendiliğinden geçer."""
    out = []
    for m in yanit.get("models") or []:
        deger = str(m.get("value") or "")
        if not deger or deger == "default" or "[" in deger:
            continue
        kimlik = str(m.get("resolvedModel") or deger)
        out.append(_model("claude", deger, kimlik, str(m.get("displayName") or ""), "claude",
                          eforlar=m.get("supportedEffortLevels"), takma=not deger.startswith("claude-"),
                          **_fiyatli(liste, kimlik)))
    return out


def claude_kotasi(r: dict) -> list[tuple]:
    """`get_usage` yanıtı → [(pencere, 0-1, sıfırlanma)]. Biçim belgesizdir; bilinen iki dizilim de okunur."""
    r = r.get("rate_limits") if isinstance(r.get("rate_limits"), dict) else {}
    out = []
    for w in r.get("limits") or []:
        y = _sayi(w.get("percent")) if isinstance(w, dict) else None
        if y is None:
            continue
        pen = {"session": "5s", "weekly_all": "7g"}.get(w.get("kind"))
        if pen is None:
            model = ((w.get("scope") or {}).get("model") or {}).get("display_name")
            pen = f"7g-{str(model).lower().split()[0]}" if model else None
        if pen:
            out.append((pen, y / 100, _an(w.get("resets_at"))))
    for ad, pen in (("five_hour", "5s"), ("seven_day", "7g"), ("seven_day_opus", "7g-opus"),
                    ("seven_day_sonnet", "7g-sonnet")):
        w = r.get(ad)
        if isinstance(w, dict) and not any(o[0] == pen for o in out):
            y = _sayi(w.get("used_percentage", w.get("utilization")))
            if y is not None:
                out.append((pen, y / 100, _an(w.get("resets_at"))))
    return out


def _claude_sor(kimlikler: set, sure: float) -> dict:
    istek = [{"type": "control_request", "request_id": k, "request": {"subtype": s}}
             for k, s in (("m", "initialize"), ("k", "get_usage"))]
    ortak = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
             "--no-session-persistence"]
    for ek in (["--safe-mode"], []):  # eski sürüm `--safe-mode` tanımaz; kancalar ortamdan da kapalıdır
        r = _konus("claude", ortak + ek, istek, kimlikler, sure)
        if r:
            return {k: (v.get("response") or {}).get("response") or {} for k, v in r.items()}
    return {}


def _claude_kota(r: dict | None = None) -> list[tuple]:
    r = _claude_sor({"k"}, KOTA_SURE) if r is None else r
    return [("claude", *k) for k in claude_kotasi(r.get("k") or {})]


def _claude(liste: dict) -> dict:
    r = _claude_sor({"m", "k"}, 40)
    ac = r.get("m") or {}
    modeller = claude_modelleri(ac, liste)
    if not modeller:
        raise TaramaHatasi("model listesi alınamadı")
    g = _calistir("claude", ["auth", "status"], 20)
    try:
        oturum = json.loads(g.stdout)
        girisli = oturum.get("loggedIn") is not False
        for m in modeller:
            m["abonelik"] = (g.returncode == 0 and oturum.get("loggedIn") is True
                             and oturum.get("authMethod") == "claude.ai" and not oturum.get("apiKeySource"))
    except (ValueError, AttributeError):
        girisli = True  # eski sürümde komut yok: bilinmeyen giriş engel sayılmaz
    return {"durum": HAZIR if girisli else GIRIS, "surum": ac.get("claude_code_version"), "modeller": modeller,
            "kota": _kota(lambda: _claude_kota(r))}


# ---------------------------------------------------------------- Codex


def codex_modelleri(satirlar: list, liste: dict) -> list[dict]:
    return [_model("codex", str(m.get("model") or m["id"]), str(m.get("model") or m["id"]),
                   str(m.get("displayName") or ""), "openai",
                   eforlar=[e.get("reasoningEffort") for e in m.get("supportedReasoningEfforts") or []],
                   eski=bool(m.get("upgrade")), **_fiyatli(liste, m.get("model") or m["id"]))
            for m in satirlar if isinstance(m, dict) and m.get("id") and not m.get("hidden")]


def codex_kotasi(sonuc: dict) -> list[tuple]:
    r = sonuc.get("rateLimits") or {}
    out = []
    for k in ("primary", "secondary"):
        w = r.get(k) or {}
        y = _sayi(w.get("usedPercent"))
        if y is not None:
            out.append((_pencere(w.get("windowDurationMins")), y / 100, _an(w.get("resetsAt"))))
    return out


_CODEX_ISTEK = [{"id": 1, "method": "initialize", "params": {"clientInfo": {"name": "bellek", "title": "bellek",
                                                                            "version": "1"}}},
                {"method": "initialized"},
                {"id": 4, "method": "account/rateLimits/read"},
                {"id": 2, "method": "model/list", "params": {"limit": 100}},
                {"id": 3, "method": "account/read", "params": {}}]


def _codex_kota(r: dict | None = None) -> list[tuple]:
    r = _konus("codex", ["app-server"], _CODEX_ISTEK[:3], {4}, KOTA_SURE) if r is None else r
    return [("openai", *k) for k in codex_kotasi((r.get(4) or {}).get("result") or {})]


def _codex(liste: dict) -> dict:
    r = _konus("codex", ["app-server"], _CODEX_ISTEK, {1, 2, 3, 4}, 40)
    modeller = codex_modelleri(((r.get(2) or {}).get("result") or {}).get("data") or [], liste)
    if not modeller:
        raise TaramaHatasi("model listesi alınamadı")
    hesap = (r.get(3) or {}).get("result")
    girisli = not (isinstance(hesap, dict) and hesap.get("account") is None and hesap.get("requiresOpenaiAuth", True))
    hesap_turu = ((hesap or {}).get("account") or {}).get("type")
    for m in modeller:
        m["abonelik"] = hesap_turu == "chatgpt"
    surum = _SURUM_RE.search(str(((r.get(1) or {}).get("result") or {}).get("userAgent") or ""))
    return {"durum": HAZIR if girisli else GIRIS, "surum": surum.group() if surum else None, "modeller": modeller,
            "kota": _kota(lambda: _codex_kota(r))}


# ---------------------------------------------------------------- agy


def agy_havuzu(kimlik: str) -> str:
    return "agy-gemini" if kimlik.startswith(("gemini", "gemma")) else "agy-diger"


def agy_modelleri(metin: str, liste: dict) -> list[dict]:
    """`agy models`: `kimlik  Görünen Ad`. Efor kimliğin sonundadır; her efor ayrı satırdır, model olarak o yazılır."""
    out = []
    for ln in (metin or "").splitlines():
        m = re.match(r"\s*[*•]?\s*([a-z0-9][a-z0-9._-]*-[a-z0-9._-]+)(?:\s{2,}|\t+|$)(.*)", ln)
        if not m:
            continue
        slug, ad = m[1], m[2].strip()
        e = _AGY_EFOR_RE.search(slug)
        kimlik = slug[:e.start()] if e else slug
        out.append(_model("agy", slug, kimlik, ad, agy_havuzu(kimlik), efor_sabit=e[1] if e else None,
                          **_fiyatli(liste, kimlik)))
    return out


def agy_kotasi(metin: str) -> list[tuple]:
    """`/usage`: sekmeyle ayrılmış `grup  pencere  kalan%  sıfırlanma`."""
    out = []
    for ln in (metin or "").splitlines():
        p = [x.strip() for x in ln.split("\t")]
        y = re.search(r"(\d+(?:\.\d+)?)\s*%", p[2]) if len(p) >= 3 else None
        pen = "5s" if y and re.search(r"five|5", p[1], re.I) else "7g" if y and re.search(r"week", p[1], re.I) else None
        if pen:
            out.append((agy_havuzu("gemini" if "gemini" in p[0].lower() else "x"), pen,
                        round(1 - min(float(y[1]), 100) / 100, 4), _an(p[3]) if len(p) > 3 else None))
    return out


def _agy_kota(sure: float = KOTA_SURE) -> list[tuple]:
    return agy_kotasi(_calistir("agy", ["--sandbox", "-p", "/usage"], sure).stdout)


def _agy_girissiz() -> bool:
    """`agy login --status` kota harcamaz, tarayıcı açmaz. Ölçülemezse False: tarama engellenmez."""
    try:
        p = _calistir("agy", ["login", "--status"], 20)
    except (OSError, _proc.UnsafeCmdArgs, subprocess.SubprocessError):
        return False
    return p.returncode != 0 and "not signed in" in (p.stdout + p.stderr).lower()


def _agy(liste: dict) -> dict:
    if _agy_girissiz():
        return {"durum": GIRIS, "surum": None, "modeller": [], "kota": []}
    modeller = agy_modelleri(_calistir("agy", ["models"], 40).stdout, liste)
    if not modeller:
        raise TaramaHatasi("model listesi alınamadı")
    v = _SURUM_RE.search(_calistir("agy", ["--version"], 20).stdout or "")
    kota = _kota(lambda: _agy_kota(60))
    for m in modeller:
        m["abonelik"] = any(k[0] == m["havuz"] for k in kota)
    return {"durum": HAZIR, "surum": v.group() if v else None, "modeller": modeller,
            "kota": kota}


# ---------------------------------------------------------------- OpenCode


def _oc_v1_satirlari(metin: str) -> list[dict]:
    """1.x `models --verbose`: `sağlayıcı/model` satırı, ardından o modelin JSON'u."""
    out, coz, i = [], json.JSONDecoder(), 0
    while (i := metin.find("\n{", i)) >= 0:
        try:
            d, son = coz.raw_decode(metin, i + 1)
        except ValueError:
            i += 2
            continue
        out.append(d)
        i = son
    return out


def opencode_modelleri(satirlar: list, liste: dict, havuz=None) -> list[dict]:
    """1.x ve 2.x satırları. Fiyatı 0 ya da boş olan modelde abonelik karşılığı üreticinin listesinden bulunur."""
    from ..istatistik import BILINEN
    havuz = havuz or (lambda s: BILINEN.get(s, s))
    out = []
    for m in satirlar:
        if not isinstance(m, dict) or m.get("enabled") is False or not m.get("providerID"):
            continue
        yet = m.get("capabilities") or {}
        cikis = yet.get("output")
        metin = ("text" in cikis if isinstance(cikis, list) else cikis.get("text") if isinstance(cikis, dict) else True)
        if not metin or yet.get("tools", yet.get("toolcall")) is False:
            continue
        saglayici, kimlik = str(m["providerID"]), str(m.get("modelID") or m.get("id") or "")
        c = m.get("cost")
        c = (c[0] if c else {}) if isinstance(c, list) else c or {}
        g, ck = _sayi(c.get("input")), _sayi(c.get("output"))
        yayin = m.get("release_date") or (m.get("time") or {}).get("released")
        an = _an(yayin) if not isinstance(yayin, str) else None
        tarih = time.strftime("%Y-%m-%d", time.gmtime(an)) if an else yayin if isinstance(yayin, str) else None
        v = m.get("variants")
        alan = {"fiyat": (g or 0.0, ck), "tarih": tarih} if ck else {"tarih": tarih}
        if not ck and saglayici in URETICILER:
            alan = {"tarih": tarih, **_fiyatli(liste, kimlik)}
        out.append(_model("opencode", f"{saglayici}/{kimlik}", kimlik, str(m.get("name") or ""), havuz(saglayici),
                          eforlar=[x.get("id") for x in v if isinstance(x, dict)] if isinstance(v, list) else v or {},
                          abonelik=saglayici == "opencode-go",
                          eski=str(m.get("status") or "active") != "active", **alan))
    return out


def opencode_kotasi(veri: dict) -> list[tuple]:
    go = ((veri.get("data") or {}) if isinstance(veri, dict) else {}).get("go") or {}
    out = []
    for ad, pen in (("rolling", "5s"), ("weekly", "7g"), ("monthly", "30g")):
        w = go.get(ad) or {}
        y = _sayi(w.get("percent"))
        if y is not None:
            out.append((pen, y / 100, _an(w.get("resetsAt"))))
    return out


def _opencode_kota() -> list[tuple]:
    """Deneysel uç (yalnız 2.x): yoksa kota istatistikten bilinir."""
    y = _calistir("opencode", ["api", "GET", "/api/experimental/usage/limits"], KOTA_SURE, _servis_ortami()).stdout
    return [("opencode-go", *k) for k in opencode_kotasi(json.loads(y))]


def _opencode(liste: dict, havuz=None) -> dict:
    v = _SURUM_RE.search(_calistir("opencode", ["--version"], 30).stdout or "")
    surum = v.group() if v else ""
    if surum.startswith("1."):
        satirlar, kota = _oc_v1_satirlari("\n" + _calistir("opencode", ["models", "--verbose"], 60).stdout), []
    else:
        satirlar, env = [], _servis_ortami()
        # `--standalone` hep boş döndüğünden OpenCode'un kendi arka plan servisi kullanılır.
        for bekle in OC_BEKLE:
            time.sleep(bekle)
            try:
                d = json.loads(_calistir("opencode", ["api", "GET", "/api/model"], 40, env).stdout)
            except ValueError:
                continue
            satirlar = (d.get("data") if isinstance(d, dict) else d) or []
            if satirlar:
                break
        kota = _kota(_opencode_kota) if satirlar else []
    modeller = opencode_modelleri(satirlar, liste, havuz)
    if not modeller:
        raise TaramaHatasi("model listesi boş (giriş yapılmış sağlayıcı yok ya da servis yanıt vermedi)")
    return {"durum": HAZIR, "surum": surum or None, "modeller": modeller, "kota": kota}


# ---------------------------------------------------------------- tarama


_OKUYUCU = {"claude": _claude, "codex": _codex, "opencode": _opencode, "agy": _agy}
_KOTA_OKUYUCU = {"claude": _claude_kota, "codex": _codex_kota, "opencode": _opencode_kota, "agy": _agy_kota}


def _kota_satirlari(kotalar) -> list[dict]:
    return [{"havuz": h, "pencere": p, "kullanim": round(max(0.0, y), 3), "sifirlanma": s} for h, p, y, s in kotalar]


def kota_oku() -> dict[str, dict]:
    """`kota.json`, araç başına {bakis, an, kota}; bozuk alan düşer (sonraki iş kotayı yeniden okur)."""
    out = {}
    for cli, k in oku("kota").items():
        if cli in CLILER and isinstance(k, dict):
            kota = k.get("kota") if isinstance(k.get("kota"), list) and _sayi(k.get("an")) is not None else []
            kota = [x for x in kota if isinstance(x, dict) and isinstance(x.get("havuz"), str) and isinstance(x.get("pencere"), str)
                    and _sayi(x.get("kullanim")) is not None and (x.get("sifirlanma") is None or _sayi(x["sifirlanma"]) is not None)]
            kota = [{**x, "sifirlanma": x.get("sifirlanma")} for x in kota]
            out[cli] = {"bakis": k["bakis"] if _sayi(k.get("bakis")) is not None else 0, **({"an": k["an"], "kota": kota} if kota else {})}
    return out


def _kota_sakla(okunan: dict[str, list[dict]], simdi: int) -> None:
    """`kota.json`: araç → {bakis, an, kota}. `an` en son okunabilen kotanındır; okunamayan bakış eskisini silmez."""
    d = kota_oku()
    for cli, k in okunan.items():
        d[cli] = {**d.get(cli, {}), "bakis": simdi, **({"an": simdi, "kota": k} if k else {})}
    yaz("kota", d)


def kota_bak(cliler: list[str], simdi: int) -> dict[str, list[dict]]:
    """Araçların anlık kotası, aynı anda; model çağırmaz. Okunamayan araç boş listedir."""
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(CLILER)) as ex:
        okunan = dict(zip(cliler, ex.map(lambda c: _kota_satirlari(_kota(_KOTA_OKUYUCU[c])), cliler)))
    _kota_sakla(okunan, simdi)
    return okunan


def tara(now: str, *, havuz=None, okuyucular: dict | None = None, indir=None) -> dict:
    """Kurulu bütün CLI'leri aynı anda sorar ve dökümü yazar. Yanıt vermeyen CLI'nin önceki modelleri korunur: geçici bir
    hata "model kalktı" sayılmasın."""
    from concurrent.futures import ThreadPoolExecutor
    liste, fiyat_hatasi = fiyatlar(indir=indir)
    onceki = (oku("envanter").get("araclar") or {})
    okuyucular = okuyucular or _OKUYUCU

    def bir(cli: str) -> dict:
        if not shutil.which(cli):
            return {"durum": YOK, "surum": None, "modeller": [], "kota": []}
        try:
            return okuyucular[cli](liste, havuz) if cli == "opencode" else okuyucular[cli](liste)
        except Exception as e:  # noqa: BLE001 — bir CLI'nin arızası ötekileri durdurmaz, durumda görünür
            ne = str(e) if isinstance(e, TaramaHatasi) else type(e).__name__
            return {"durum": HATA, "surum": None, "hata": ne[:160], "kota": [],
                    "modeller": (onceki.get(cli) or {}).get("modeller") or []}

    with ThreadPoolExecutor(max_workers=len(CLILER)) as ex:
        araclar = dict(zip(CLILER, ex.map(bir, CLILER)))
    for cli, a in araclar.items():
        if a["durum"] == HAZIR:  # OpenCode açılışta eksik liste verebilir: model iki taramada da yoksa kalkmış sayılır
            var = {m["model"] for m in a["modeller"]}
            a["modeller"] += [{**m, "kayip": True} for m in (onceki.get(cli) or {}).get("modeller") or []
                              if m["model"] not in var and not m.get("kayip")]
        a["kota"] = _kota_satirlari(a["kota"])
    d = {"surum": 1, "zaman": now, "araclar": araclar, "fiyat_hatasi": fiyat_hatasi}
    yaz("envanter", d)
    _kota_sakla({c: a["kota"] for c, a in araclar.items() if a["durum"] == HAZIR}, _an(now) or int(time.time()))
    return d
