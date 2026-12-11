"""CLI'lar arası ortak MCP sunucuları ve skill'ler: OpenCode (OpenChamber), Claude Code ve agy aynı kullanıcı
eklentilerini görsün.

Her CLI MCP ve skill'i kendi ayar dosyasından okur; kullanıcı birine eklediğini ötekilerde bulamaz. Bu modül üç
tarafın birleşimini çıkarır ve EKSİK olanı ekler. Asla var olan bir girdinin üzerine yazmaz, silmez (yalnız kendi
kurduğu ve hedefi kaybolmuş skill bağlantılarını temizler); farkı bildirir.

MCP:
- OpenCode `~/.config/opencode/opencode.json` (`mcp.servers` V2 ya da düz V1), Claude Code `~/.claude.json`
  `mcpServers` (kullanıcı kapsamı), agy `~/.gemini/config/mcp_config.json` `mcpServers`.
- Claude'a `claude mcp add-json -s user` ile eklenir (çalışan Claude süreçleri `~/.claude.json`'ı sürekli yeniden
  yazar; doğrudan yazmak yarışır). OpenCode ve agy dosyası yedek alınıp atomik yazılır.
- Gizli değer düz metin olarak KOPYALANMAZ. Başlık `{file:~/.secrets/x}` / `{env:X}` başvurusuyla verilmişse
  (OpenCode biçimi) Claude'a `headersHelper` (`bellek mcp-baslik`), agy'ye stdio köprüsü (`bellek mcp-kopru`) olarak
  geçer; ikisi de anahtarı her bağlantıda dosyadan okur. Düz metin gizli değer taşıyan sunucu bildirilir, eşitlenmez.
- OAuth isteyen ve kapalı (disabled) sunucular eşitlenmez: OAuth her CLI'da ayrı giriş ister, kapalı olan
  kullanıcının bilinçli seçimidir.

Skill:
- Küresel: Claude Code `~/.claude/skills`, agy `~/.gemini/config/skills` okur; OpenCode `~/.claude/skills` ve
  `~/.agents/skills`'i de okuduğu için Claude'a eklenen OpenCode'a da gelir. Eksik olana kaynak dizine sembolik
  bağlantı kurulur (tek kopya; kaynak güncellenince her yerde güncel).
- Vault (proje kapsamı): Claude `.claude/skills`, agy `.agents/skills` okur; OpenCode üçünü de (`.opencode/skills`).
- Claude masaüstünün senkronladığı skill'lerden yalnız taşınabilir olanlar (tanımında başka bir host aracına,
  `mcp__`/bağlayıcıya dayanmayan) alınır; OpenCode'da yasaklanmış skill yayılmaz; `agy` skill'i agy'ye eklenmez.
- `bellek` önekli skill'leri bellek kurulumu yönetir: dokunulmaz.

Dışlama: `~/.config/bellek/ortak.json` → {"haric_mcp": [...], "haric_skill": [...]}.
Standart kütüphane dışı bağımlılık yoktur; ağa çıkmaz.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import _io, skillscan

HOSTLAR = ("opencode", "claude", "agy")
KORUNAN_ONEK = "bellek"
YABANCI_IZLER = ("mcp__", "connector")
# Başlık/ortam adı bunlardan birini içeriyorsa değeri gizli sayılır.
GIZLI_AD = re.compile(r"(authorization|token|secret|passw|api[-_]?key|apikey|cookie|credential|(^|[-_])key$)", re.I)
BASVURU = re.compile(r"\{(file|env):([^}]+)\}")
KOPRU_ALT = "mcp-kopru"
BASLIK_ALT = "mcp-baslik"
# Host kendi kendine skill olarak eklenmez (agy skill'i agy'yi başka CLI'dan çağırmak içindir).
HOST_OZEL_SKILL = {"agy": {"agy"}}


# ---------------------------------------------------------------- yollar

def _home(home: Path | None) -> Path:
    return home or Path.home()


def _cfg(cfg: Path | None) -> Path:
    return cfg or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def yollar(home: Path | None = None, cfg: Path | None = None) -> dict:
    h, c = _home(home), _cfg(cfg)
    return {"opencode": c / "opencode" / "opencode.json", "claude": h / ".claude.json",
            "agy": h / ".gemini" / "config" / "mcp_config.json", "ayar": c / "bellek" / "ortak.json"}


def _load(path: Path) -> dict | None:
    """None: dosya var ama okunamıyor/bozuk (dokunulmaz). {}: yok."""
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace") or "{}")
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def ayar(home: Path | None = None, cfg: Path | None = None) -> dict:
    d = _load(yollar(home, cfg)["ayar"]) or {}
    return {"haric_mcp": set(x for x in d.get("haric_mcp") or [] if isinstance(x, str)),
            "haric_skill": set(x for x in d.get("haric_skill") or [] if isinstance(x, str))}


# ---------------------------------------------------------------- MCP: okuma → ortak biçim
# Ortak biçim: {"tur": "stdio"|"http", "komut", "argumanlar", "ortam", "url", "basliklar", "oauth": bool,
#               "kapali": bool}

def _bos(tur: str) -> dict:
    return {"tur": tur, "komut": None, "argumanlar": [], "ortam": {}, "url": None, "basliklar": {},
            "oauth": False, "kapali": False}


def _str_dict(d) -> dict:
    return {str(k): str(v) for k, v in d.items()} if isinstance(d, dict) else {}


def _kopru_coz(args: list[str]) -> dict | None:
    """Bizim kurduğumuz agy köprüsü (… mcp-kopru --url U --header K=V) → ortak http biçimi."""
    if KOPRU_ALT not in args:
        return None
    rest = args[args.index(KOPRU_ALT) + 1:]
    s = _bos("http")
    i = 0
    while i < len(rest) - 1:
        if rest[i] == "--url":
            s["url"] = rest[i + 1]
        elif rest[i] == "--header" and "=" in rest[i + 1]:
            k, v = rest[i + 1].split("=", 1)
            s["basliklar"][k] = v
        i += 2
    return s if s["url"] else None


def _baslik_yardimci_coz(cmd: str) -> dict:
    try:
        parca = shlex.split(cmd)
    except ValueError:
        return {}
    out = {}
    for i, p in enumerate(parca[:-1]):
        if p == "--header" and "=" in parca[i + 1]:
            k, v = parca[i + 1].split("=", 1)
            out[k] = v
    return out


def _oc_kap(oc: dict) -> tuple[dict, str]:
    """OpenCode MCP kabı ve biçimi: V2 `mcp.servers` ya da V1 düz `mcp`."""
    m = oc.get("mcp")
    if isinstance(m, dict) and isinstance(m.get("servers"), dict):
        return m["servers"], "servers"
    return (m if isinstance(m, dict) else {}), "duz"


def oku_opencode(oc: dict) -> dict:
    out = {}
    for ad, v in _oc_kap(oc)[0].items():
        if not isinstance(v, dict):
            continue
        if v.get("type") == "local" and isinstance(v.get("command"), list) and v["command"]:
            s = _bos("stdio")
            s["komut"], s["argumanlar"] = str(v["command"][0]), [str(x) for x in v["command"][1:]]
            s["ortam"] = _str_dict(v.get("environment"))
        elif v.get("type") == "remote" and isinstance(v.get("url"), str):
            s = _bos("http")
            s["url"], s["basliklar"] = v["url"], _str_dict(v.get("headers"))
            s["oauth"] = isinstance(v.get("oauth"), dict)
        else:
            continue
        s["kapali"] = v.get("disabled") is True or v.get("enabled") is False
        out[ad] = s
    return out


def oku_claude(cl: dict) -> dict:
    out = {}
    for ad, v in (cl.get("mcpServers") or {}).items():
        if not isinstance(v, dict):
            continue
        tur = v.get("type") or ("stdio" if v.get("command") else "http")
        if tur == "stdio" and isinstance(v.get("command"), str):
            s = _bos("stdio")
            s["komut"], s["argumanlar"] = v["command"], [str(x) for x in v.get("args") or []]
            s["ortam"] = _str_dict(v.get("env"))
        elif tur in ("http", "sse") and isinstance(v.get("url"), str):
            s = _bos("http")
            s["url"], s["basliklar"] = v["url"], _str_dict(v.get("headers"))
            if isinstance(v.get("headersHelper"), str) and BASLIK_ALT in v["headersHelper"]:
                s["basliklar"].update(_baslik_yardimci_coz(v["headersHelper"]))
            s["oauth"] = isinstance(v.get("oauth"), dict)
        else:
            continue
        out[ad] = s
    return out


def oku_agy(ag: dict) -> dict:
    out = {}
    for ad, v in (ag.get("mcpServers") or {}).items():
        if not isinstance(v, dict):
            continue
        if isinstance(v.get("command"), str):
            args = [str(x) for x in v.get("args") or []]
            s = _kopru_coz(args)
            if s is None:
                s = _bos("stdio")
                s["komut"], s["argumanlar"], s["ortam"] = v["command"], args, _str_dict(v.get("env"))
        elif isinstance(v.get("url") or v.get("serverUrl"), str):
            s = _bos("http")
            s["url"], s["basliklar"] = v.get("url") or v.get("serverUrl"), _str_dict(v.get("headers"))
            s["oauth"] = isinstance(v.get("oauth"), dict)
        else:
            continue
        s["kapali"] = v.get("disabled") is True
        out[ad] = s
    return out


def duz_gizliler(s: dict) -> list[str]:
    """Başvurusuz (düz metin) gizli değer taşıyan başlık/ortam adları."""
    out = []
    for ad, deger in list(s["basliklar"].items()) + list(s["ortam"].items()):
        if GIZLI_AD.search(ad) and deger.strip() and not BASVURU.search(deger):
            out.append(ad)
    return out


def _imza(s: dict) -> tuple:
    return (s["tur"], s["komut"], tuple(s["argumanlar"])) if s["tur"] == "stdio" else ("http", (s["url"] or "").rstrip("/"))


# ---------------------------------------------------------------- MCP: ortak biçim → host biçimi

def launcher() -> list[str]:
    """Köprü/başlık komutlarını çalıştıracak bellek: bu motorun kendi giriş betiği."""
    motor = Path(__file__).resolve().parents[1] / "bin" / "bellek"
    return [sys.executable, str(motor)]


def _basvurulu(s: dict) -> bool:
    return any(BASVURU.search(v) for v in s["basliklar"].values())


def opencode_girdi(s: dict) -> dict:
    if s["tur"] == "stdio":
        g = {"type": "local", "command": [s["komut"], *s["argumanlar"]]}
        if s["ortam"]:
            g["environment"] = dict(s["ortam"])
        return g
    g = {"type": "remote", "url": s["url"]}
    if s["basliklar"]:
        g["headers"] = dict(s["basliklar"])
    return g


def claude_girdi(s: dict, lanc: list[str] | None = None) -> dict:
    if s["tur"] == "stdio":
        return {"type": "stdio", "command": s["komut"], "args": list(s["argumanlar"]), "env": dict(s["ortam"])}
    g = {"type": "http", "url": s["url"]}
    duz = {k: v for k, v in s["basliklar"].items() if not BASVURU.search(v)}
    ref = {k: v for k, v in s["basliklar"].items() if BASVURU.search(v)}
    if duz:
        g["headers"] = duz
    if ref:
        g["headersHelper"] = shlex.join([*(lanc or launcher()), BASLIK_ALT,
                                         *[a for k, v in ref.items() for a in ("--header", f"{k}={v}")]])
    return g


def agy_girdi(s: dict, lanc: list[str] | None = None) -> dict:
    if s["tur"] == "stdio":
        g = {"command": s["komut"], "args": list(s["argumanlar"])}
        if s["ortam"]:
            g["env"] = dict(s["ortam"])
        return g
    if _basvurulu(s):  # agy başlıkta dosya/ortam başvurusu çözmez: anahtarı dosyadan okuyan stdio köprüsü
        lc = lanc or launcher()
        return {"command": lc[0], "args": [*lc[1:], KOPRU_ALT, "--url", s["url"],
                                           *[a for k, v in s["basliklar"].items() for a in ("--header", f"{k}={v}")]]}
    g = {"url": s["url"]}
    if s["basliklar"]:
        g["headers"] = dict(s["basliklar"])
    return g


# ---------------------------------------------------------------- skill

def _skill_tasinabilir(dizin: Path) -> bool:
    """Skill'in dosyalarında başka bir hostun aracına (mcp__, bağlayıcı) dayanma izi yok mu?"""
    try:
        for f in dizin.rglob("*.md"):
            metin = f.read_text(encoding="utf-8", errors="replace").lower()
            if any(iz in metin for iz in YABANCI_IZLER):
                return False
    except OSError:
        return False
    return True


def _listele(kok: Path) -> dict[str, Path]:
    """Kökün hemen altındaki skill dizinleri (SKILL.md taşıyan), ad → gerçek yol değil bağlantının kendisi."""
    out = {}
    try:
        for d in sorted(kok.iterdir()):
            if d.name.startswith(".") or not d.is_dir():
                continue
            if (d / "SKILL.md").is_file():
                out[d.name] = d
    except OSError:
        pass
    return out


def skill_kokleri(home: Path | None = None, cfg: Path | None = None) -> dict:
    h, c = _home(home), _cfg(cfg)
    return {
        # host → okuduğu küresel kökler (ilki: eklemenin yapıldığı hedef)
        "claude": [h / ".claude" / "skills"],
        "agy": [h / ".gemini" / "config" / "skills", h / ".gemini" / "skills",
                h / ".gemini" / "antigravity-cli" / "skills"],
        "opencode": [h / ".claude" / "skills", h / ".agents" / "skills", c / "opencode" / "skills"],
    }


def _senkron_kokleri(home: Path | None = None) -> list[Path]:
    s = _home(home) / ".claude" / "skills" / "synced"
    try:
        return [d for d in sorted(s.iterdir()) if d.is_dir() and not d.name.startswith(".")]
    except OSError:
        return []


def skill_plani(home: Path | None = None, cfg: Path | None = None, vault: Path | None = None) -> dict:
    """{"ekle": [{ad, kaynak, hedef, host, kapsam}], "atla": [{ad, neden}], "sarkan": [bağlantı yolları]}."""
    a = ayar(home, cfg)
    yasak = skillscan.yasakli_kimlikler(cfg)
    plan = {"ekle": [], "atla": [], "sarkan": []}
    kapsamlar = [("kuresel", skill_kokleri(home, cfg))]
    if vault:
        v = Path(vault)
        kapsamlar.append(("vault", {"claude": [v / ".claude" / "skills"], "agy": [v / ".agents" / "skills"],
                                    "opencode": [v / ".claude" / "skills", v / ".agents" / "skills",
                                                 v / ".opencode" / "skills"]}))
    for kapsam, kokler in kapsamlar:
        tum_kokler = sorted({k for ks in kokler.values() for k in ks}, key=str)
        kaynaklar: dict[str, Path] = {}
        for kok in tum_kokler:
            for ad, d in _listele(kok).items():
                kaynaklar.setdefault(ad, d.resolve())
        if kapsam == "kuresel":
            for sk in _senkron_kokleri(home):
                for ad, d in _listele(sk).items():
                    if ad in kaynaklar:
                        continue
                    if _skill_tasinabilir(d):
                        kaynaklar[ad] = d.resolve()
                    elif ad not in yasak:
                        plan["atla"].append({"ad": ad, "neden": "Claude masaüstü skill'i başka hostun aracına dayanıyor"})
        for kok in tum_kokler:  # bizim kurduğumuz, hedefi kaybolmuş bağlantılar
            try:
                for d in kok.iterdir():
                    if d.is_symlink() and not d.exists():
                        plan["sarkan"].append(str(d))
            except OSError:
                pass
        for ad, kaynak in sorted(kaynaklar.items()):
            if ad.startswith(KORUNAN_ONEK):
                continue
            if ad in a["haric_skill"]:
                plan["atla"].append({"ad": ad, "neden": "ortak.json dışlama"})
                continue
            if ad in yasak:
                plan["atla"].append({"ad": ad, "neden": "OpenCode'da yasaklı (skill.use deny)"})
                continue
            for host in ("claude", "agy"):
                if ad in HOST_OZEL_SKILL.get(host, set()):
                    continue
                if any((k / ad / "SKILL.md").is_file() for k in kokler[host]):
                    continue
                plan["ekle"].append({"ad": ad, "kaynak": str(kaynak), "hedef": str(kokler[host][0] / ad),
                                     "host": host, "kapsam": kapsam})
    return plan


# ---------------------------------------------------------------- plan

def mcp_plani(home: Path | None = None, cfg: Path | None = None) -> dict:
    """{"ekle": [{ad, host, girdi_ortak, kaynak}], "rapor": [{ad, host?, durum, neden}], "okunamayan": [host]}."""
    y, a = yollar(home, cfg), ayar(home, cfg)
    ham = {h: _load(y[h]) for h in HOSTLAR}
    okunamayan = [h for h, d in ham.items() if d is None]
    okuyucu = {"opencode": oku_opencode, "claude": oku_claude, "agy": oku_agy}
    var = {h: (okuyucu[h](d) if d is not None else {}) for h, d in ham.items()}
    plan = {"ekle": [], "rapor": [], "okunamayan": okunamayan}
    adlar = sorted({ad for d in var.values() for ad in d})
    for ad in adlar:
        if ad in a["haric_mcp"]:
            plan["rapor"].append({"ad": ad, "durum": "haric", "neden": "ortak.json dışlama"})
            continue
        kaynak_host = next(h for h in HOSTLAR if ad in var[h])
        s = var[kaynak_host][ad]
        if s["kapali"]:
            plan["rapor"].append({"ad": ad, "durum": "kapali", "neden": f"{kaynak_host}'ta kapalı; eşitlenmedi"})
            continue
        if s["oauth"]:
            plan["rapor"].append({"ad": ad, "durum": "elle", "neden": "OAuth girişi her CLI'da ayrı yapılır"})
            continue
        gizli = duz_gizliler(s)
        for h in HOSTLAR:
            if h in okunamayan:
                continue
            if ad in var[h]:
                if _imza(var[h][ad]) != _imza(s):
                    plan["rapor"].append({"ad": ad, "host": h, "durum": "farkli",
                                          "neden": f"{h}'taki tanım {kaynak_host}'takinden farklı; dokunulmadı"})
                continue
            if gizli:
                plan["rapor"].append({"ad": ad, "host": h, "durum": "gizli-duz",
                                      "neden": f"{', '.join(gizli)} düz metin; önce {{file:~/.secrets/…}} başvurusuna taşıyın"})
                continue
            plan["ekle"].append({"ad": ad, "host": h, "ortak": s, "kaynak": kaynak_host})
    return plan


def durum(home: Path | None = None, cfg: Path | None = None, vault: Path | None = None) -> dict:
    return {"mcp": mcp_plani(home, cfg), "skill": skill_plani(home, cfg, vault)}


# ---------------------------------------------------------------- uygulama

def _yedekle(path: Path) -> str | None:
    if not path.is_file():
        return None
    bak = path.with_name(f"{path.name}.bellek-yedek-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, bak)
    for old in sorted(path.parent.glob(f"{path.name}.bellek-yedek-*"))[:-3]:
        old.unlink(missing_ok=True)
    return str(bak)


def _json_yaz(path: Path, data: dict, mod: int = 0o600) -> None:
    target = path.resolve() if path.is_symlink() else path
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, mod)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        if target.is_file():
            os.chmod(tmp, target.stat().st_mode & 0o777)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _claude_ekle(ad: str, girdi: dict, run) -> str | None:
    exe = shutil.which("claude")
    if not exe:
        return "claude bulunamadı (PATH'te yok)"
    r = run([exe, "mcp", "add-json", "-s", "user", ad, json.dumps(girdi, ensure_ascii=False)])
    return None if r.returncode == 0 else (r.stderr or r.stdout or f"çıkış {r.returncode}").strip()[:200]


def _run(argv: list[str]):
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)


def uygula(home: Path | None = None, cfg: Path | None = None, vault: Path | None = None,
           run=None, lanc: list[str] | None = None) -> dict:
    """Planı uygular. Döner: {"ok", "eklenen": [...], "hatalar": [...], "yedekler": [...], "plan": durum}."""
    run = run or _run
    y = yollar(home, cfg)
    d = durum(home, cfg, vault)
    res = {"ok": True, "eklenen": [], "hatalar": [], "yedekler": [], "temizlenen": [], "plan": d}
    by_host: dict[str, list] = {h: [] for h in HOSTLAR}
    for e in d["mcp"]["ekle"]:
        by_host[e["host"]].append(e)
    for host, yol in (("opencode", y["opencode"]), ("agy", y["agy"])):
        if not by_host[host]:
            continue
        data = _load(yol)
        if data is None:
            res["hatalar"].append(f"{host}: {yol.name} okunamadı; dokunulmadı")
            continue
        if (b := _yedekle(yol)):
            res["yedekler"].append(b)
        if host == "opencode":
            if not isinstance(data.get("mcp"), dict):
                data["mcp"] = {}
            m = data["mcp"]
            kap_d = m["servers"] if isinstance(m.get("servers"), dict) else m  # var olan biçim korunur
            for e in by_host[host]:
                kap_d[e["ad"]] = opencode_girdi(e["ortak"])
                res["eklenen"].append(f"mcp {e['ad']} → opencode")
        else:
            sunucular = data.setdefault("mcpServers", {})
            for e in by_host[host]:
                sunucular[e["ad"]] = agy_girdi(e["ortak"], lanc)
                res["eklenen"].append(f"mcp {e['ad']} → agy")
        _json_yaz(yol, data)
    for e in by_host["claude"]:
        hata = _claude_ekle(e["ad"], claude_girdi(e["ortak"], lanc), run)
        if hata:
            res["hatalar"].append(f"claude: {e['ad']}: {hata}")
        else:
            res["eklenen"].append(f"mcp {e['ad']} → claude")
    for s in d["skill"]["sarkan"]:
        try:
            os.unlink(s)
            res["temizlenen"].append(s)
        except OSError as ex:
            res["hatalar"].append(f"skill bağlantısı silinemedi: {s}: {type(ex).__name__}")
    for e in d["skill"]["ekle"]:
        hedef = Path(e["hedef"])
        try:
            hedef.parent.mkdir(parents=True, exist_ok=True)
            if hedef.exists() or hedef.is_symlink():
                continue
            os.symlink(e["kaynak"], hedef, target_is_directory=True)
            res["eklenen"].append(f"skill {e['ad']} → {e['host']} ({e['kapsam']})")
        except OSError as ex:
            res["hatalar"].append(f"skill {e['ad']} → {e['host']}: {type(ex).__name__}: {ex}")
    res["ok"] = not res["hatalar"]
    return res


def ozet(d: dict) -> list[str]:
    """İnsan okunur satırlar (durum ya da uygula sonucu)."""
    plan = d.get("plan", d)
    out = []
    for e in d.get("eklenen", []):
        out.append(f"  + {e}")
    if "eklenen" not in d:
        for e in plan["mcp"]["ekle"]:
            out.append(f"  eksik: mcp {e['ad']} → {e['host']} (kaynak {e['kaynak']})")
        for e in plan["skill"]["ekle"]:
            out.append(f"  eksik: skill {e['ad']} → {e['host']} ({e['kapsam']})")
        for s in plan["skill"]["sarkan"]:
            out.append(f"  sarkan bağlantı: {s}")
    for r in plan["mcp"]["rapor"]:
        out.append(f"  ! mcp {r['ad']}{' → ' + r['host'] if r.get('host') else ''}: {r['neden']}")
    for h in plan["mcp"]["okunamayan"]:
        out.append(f"  ! {h} ayar dosyası okunamadı; dokunulmadı")
    for s in d.get("temizlenen", []):
        out.append(f"  - sarkan bağlantı silindi: {s}")
    for hata in d.get("hatalar", []):
        out.append(f"  HATA: {hata}")
    return out


# ---------------------------------------------------------------- başvuru çözme (köprü ve başlık yardımcısı)

SIR_DOSYA_MAX = 16 * 1024


def _sir_klasorleri() -> list[Path]:
    """G-08: `{file:…}` yalnız bu klasörlerden okur (gerçek yola çözülmüş): `~/.secrets`, `~/.config/bellek`,
    `/run/secrets` ve `BELLEK_SECRET_DIRS` (işletim sistemi yol ayracıyla ayrılmış ek klasörler)."""
    kok = [Path.home() / ".secrets", _xdg_config() / "bellek", Path("/run/secrets")]
    ek = [Path(x).expanduser() for x in os.environ.get("BELLEK_SECRET_DIRS", "").split(os.pathsep) if x.strip()]
    out = []
    for d in (*kok, *ek):
        try:
            out.append(d.resolve())
        except (OSError, RuntimeError):
            continue
    return out


def _xdg_config() -> Path:
    x = os.environ.get("XDG_CONFIG_HOME", "").strip()
    return Path(x) if x and Path(x).is_absolute() else Path.home() / ".config"


def _sir_oku(arg: str) -> str:
    """Sır dosyasını okur; `{file:…}` her dosyayı okuyan bir okuma ilkelidir (MCP başlığına konup uzak uca gidebilir),
    bu yüzden gerçek yol (sembolik bağ ve `..` çözülmüş) izinli klasörlerden birinde, düzenli dosya ve küçük olmalı."""
    p = Path(arg).expanduser()
    try:
        gercek = p.resolve()
    except (OSError, RuntimeError):
        raise ValueError(f"{{file:{arg}}} yolu çözülemedi") from None
    if not any(gercek == d or d in gercek.parents for d in _sir_klasorleri()):
        raise ValueError(f"{{file:{arg}}} izinli sır klasörlerinde değil (~/.secrets, ~/.config/bellek, /run/secrets "
                         "ya da BELLEK_SECRET_DIRS)")
    if not gercek.is_file() or gercek.stat().st_size > SIR_DOSYA_MAX:
        raise ValueError(f"{{file:{arg}}} düzenli ve en çok {SIR_DOSYA_MAX // 1024} KiB bir dosya olmalı")
    return gercek.read_text(encoding="utf-8").rstrip("\r\n")


def coz(deger: str) -> str:
    """`{file:~/.secrets/x}` → dosyanın içeriği (sondaki satır sonu atılır; yalnız izinli sır klasörleri, G-08),
    `{env:X}` → ortam değişkeni. OpenCode biçimi."""
    def bir(m: re.Match) -> str:
        tur, arg = m.group(1), m.group(2).strip()
        if tur == "env":
            return os.environ.get(arg, "")
        return _sir_oku(arg)
    return BASVURU.sub(bir, deger)


def basliklar(ciftler: list[str]) -> dict:
    out = {}
    for c in ciftler:
        if "=" not in c:
            raise ValueError(f"başlık K=V biçiminde olmalı: {c!r}")
        k, v = c.split("=", 1)
        out[k] = coz(v)
    return out
