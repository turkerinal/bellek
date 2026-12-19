"""OpenCode, Claude Code, agy, Codex ve yapılandırılmış Hermes arasında ortak MCP ve skill.

Eksik kullanıcı tanımları eklenir. Yerel açma/kapama, açık dışlamalar ve farklı tanımlar
korunur. Claude kapalı sunucuları yalnız kasa kapsamında alır. OAuth hesabı ve düz
gizli değerler paylaşılmaz. Taşınabilir skill'ler kopyalanmadan bağlanır.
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

from . import ortak_dosya as dosya

HOSTLAR = ("opencode", "claude", "agy", "codex", "hermes")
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
    return {"codex": dosya.kok(home, "codex") / "config.toml",
            "hermes": dosya.kok(home, "hermes") / "config.yaml",
            "opencode": c / "opencode" / "opencode.json", "claude": h / ".claude.json",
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
    if re.search(r"://[^/]*@|[?&](?:[^=&]*(?:key|token|secret|password|signature))=", s["url"] or "", re.I):
        out.append("url")
    if any(re.match(r"^--?(.*(token|password|api[-_]?key|secret|authorization))($|=)", x, re.I)
           for x in s["argumanlar"]):
        out.append("args")
    return out


def _imza(s: dict) -> tuple:
    if s["tur"] == "stdio":
        return s["tur"], s["komut"], tuple(s["argumanlar"]), s["ortam"]
    return "http", (s["url"] or "").rstrip("/"), s["basliklar"]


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
        "codex": [h / ".agents" / "skills", dosya.kok(home, "codex") / "skills"],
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
    plan = {"ekle": [], "atla": [], "sarkan": []}
    kapsamlar = [("kuresel", skill_kokleri(home, cfg))]
    hermes = dosya.kok(home, "hermes")
    if hermes.is_dir():
        kapsamlar[0][1]["hermes"] = [hermes / "skills"]
    if vault:
        v = Path(vault)
        ortak = v / ".agents" / "skills"
        claude = v / ".claude" / "skills"
        kapsamlar.append(("vault", {
            "codex": [ortak], "claude": [claude], "agy": [ortak],
            "hermes": [ortak, v / ".hermes" / "skills"],
            "opencode": [claude, ortak, v / ".opencode" / "skills"],
        }))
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
                    else:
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
            hedefler = set()
            for host in kokler:
                if host == "opencode":  # Claude dizinini zaten okur
                    continue
                if ad in HOST_OZEL_SKILL.get(host, set()):
                    continue
                if any((k / ad / "SKILL.md").is_file() for k in kokler[host]):
                    continue
                hedef = kokler[host][0] / ad
                if hedef in hedefler:
                    continue
                if hedef.exists():
                    plan["atla"].append({"ad": ad, "neden": f"{host} hedefi dolu"})
                    continue
                hedefler.add(hedef)
                plan["ekle"].append({"ad": ad, "kaynak": str(kaynak), "hedef": str(kokler[host][0] / ad),
                                     "host": host, "kapsam": kapsam})
    return plan


# ---------------------------------------------------------------- plan

def _kap(host: str, veri: dict, vault: Path | None) -> dict:
    if host == "opencode":
        return _oc_kap(veri)[0]
    if host in ("codex", "hermes"):
        return veri.get("mcp_servers", {})
    kap = veri.get("mcpServers", {})
    if host == "claude" and vault:
        yerel = veri.get("projects", {}).get(str(vault.resolve()), {})
        kap = {**kap, **yerel.get("mcpServers", {})}
    return kap


def _oku(host: str, veri: dict, vault: Path | None) -> tuple[dict, dict]:
    kap = _kap(host, veri, vault)
    if not isinstance(kap, dict) or not all(isinstance(k, str) for k in kap):
        raise ValueError("MCP listesi geçersiz")
    if host == "opencode":
        if "mcp" in veri and not isinstance(veri["mcp"], dict):
            raise ValueError("MCP listesi geçersiz")
        out = oku_opencode(veri)
        for ad, s in out.items():
            if any(k in kap[ad] for k in ("tools", "includeTools", "excludeTools", "cwd")):
                s["ozel"] = True
        return kap, out
    kapali = set(veri.get("disabledMcpServers") or [])
    if host == "claude" and vault:
        yerel = veri.get("projects", {}).get(str(vault.resolve()), {})
        kapali.update(yerel.get("disabledMcpServers") or [])
    out = {}
    for ad, g in kap.items():
        if not isinstance(g, dict):
            continue
        if host == "codex":
            g = {**g, "headers": g.get("http_headers", {})}
        oku = oku_claude if host == "claude" else oku_agy
        s = oku({"mcpServers": {ad: g}}).get(ad)
        if not s:
            continue
        s["kapali"] = (ad in kapali or g.get("disabled") is True or
                       str(g.get("enabled", True)).lower() in ("false", "no", "off", "0"))
        # Host'a özgü kimlik, izin veya çalışma dizinini düşürerek yetkiyi genişletme.
        ozel = ("env_vars", "bearer_token_env_var", "env_http_headers", "cwd",
                "enabled_tools", "disabled_tools", "includeTools", "excludeTools", "tools", "auth")
        if (any(k in g for k in ozel) or
                (g.get("headersHelper") and BASLIK_ALT not in str(g["headersHelper"]))):
            s["ozel"] = True
        out[ad] = s
    return kap, out


def mcp_plani(home: Path | None = None, cfg: Path | None = None, vault: Path | None = None) -> dict:
    y, a = yollar(home, cfg), ayar(home, cfg)
    hosts = [h for h in HOSTLAR if h != "hermes" or y[h].parent.is_dir()]
    var, ham = {}, {}
    plan = {"ekle": [], "rapor": [], "okunamayan": [], "hostlar": hosts}
    for h in hosts:
        try:
            veri = dosya.oku(h, y[h])
            if veri is None:
                raise ValueError
            ham[h], var[h] = _oku(h, veri, vault)
        except (ValueError, TypeError, AttributeError):
            plan["okunamayan"].append(h)
    for ad in sorted({str(ad) for d in ham.values() for ad in d}):
        def bildir(durum, neden, host=None):
            plan["rapor"].append({"ad": ad, "durum": durum, "neden": neden, "host": host})

        if ad in a["haric_mcp"]:
            bildir("haric", "ortak.json dışlama")
            continue
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", ad):
            bildir("elle", "taşınamayan sunucu adı")
            continue
        kaynak = next((h for h in var if ad in var[h]), None)
        if not kaynak:
            bildir("elle", "tanım okunamadı")
            continue
        s = var[kaynak][ad]
        gizli = duz_gizliler(s)
        if s["oauth"]:
            bildir("elle", "yalnız uç adresi paylaşılır, OAuth girişi her CLI'da ayrı")
        for h in var:
            if ad in ham[h]:
                if ad not in var[h] or _imza(var[h][ad]) != _imza(s):
                    bildir("farkli", f"{h} tanımı {kaynak} ile farklı, korundu", h)
                elif var[h][ad]["kapali"] != s["kapali"]:
                    bildir("durum", "yerel açma/kapama tercihi korundu", h)
                continue
            if gizli:
                bildir("gizli-duz", "düz metin gizli değer paylaşılmadı", h)
                continue
            if s.get("ozel") or (s["oauth"] and s["tur"] != "http"):
                bildir("elle", "hosta özgü ayar, elle ekleyin", h)
                continue
            # OAuth hesabı taşınamaz. Bağlantı kurulmadan önce hedefte giriş yapılmalı.
            girdi = dict(s, kapali=s["kapali"] or s["oauth"])
            if s["oauth"]:
                girdi["basliklar"] = {}
            if h == "claude" and girdi["kapali"] and not vault:
                bildir("elle", "kapalı Claude tanımı için kasa gerekli", h)
                continue
            plan["ekle"].append({"ad": ad, "host": h, "ortak": girdi, "kaynak": kaynak})
    return plan


def durum(home: Path | None = None, cfg: Path | None = None, vault: Path | None = None) -> dict:
    return {"mcp": mcp_plani(home, cfg, vault), "skill": skill_plani(home, cfg, vault)}


# ---------------------------------------------------------------- uygulama

def _yedekle(path: Path) -> str | None:
    if not path.is_file():
        return None
    bak = path.with_name(f"{path.name}.bellek-yedek-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, bak)
    for old in sorted(path.parent.glob(f"{path.name}.bellek-yedek-*"))[:-3]:
        old.unlink(missing_ok=True)
    return str(bak)


def _girdi(host, s, lanc, bicim):
    if host == "opencode":
        g = opencode_girdi(s)
        if s["kapali"]:
            if bicim == "servers":
                g["disabled"] = True
            else:
                g["enabled"] = False
        return g
    if host == "claude":
        return claude_girdi(s, lanc)
    g = agy_girdi(s, lanc)
    if host == "codex" and "headers" in g:
        g["http_headers"] = g.pop("headers")
    if s["kapali"]:
        if host == "agy":
            g["disabled"] = True
        else:
            g["enabled"] = False
    return g


def _dosyaya_ekle(host, yol, ekler, vault, lanc, res):
    once = yol.read_bytes() if yol.exists() else None
    metin = (once or b"").decode("utf-8")
    veri = dosya.coz(host, metin)
    kap = _kap(host, veri, vault)
    bicim = _oc_kap(veri)[1]
    yeni = {e["ad"]: _girdi(host, e["ortak"], lanc, bicim) for e in ekler}
    if yeni.keys() & kap.keys():
        raise ValueError("ayar değişti")
    if host in ("codex", "hermes"):
        sonuc = dosya.genislet(host, metin, yeni)
    else:
        if host == "claude":
            # Claude yalnız proje düzeyinde kapatır. Tanım ile engeli aynı anda yaz.
            yerel = veri.setdefault("projects", {}).setdefault(str(vault.resolve()), {})
            liste = yerel.setdefault("disabledMcpServers", [])
            liste.extend(ad for ad in yeni if ad not in liste)
            yerel.setdefault("mcpServers", {}).update(yeni)
        elif host == "opencode":
            m = veri.setdefault("mcp", {})
            (m["servers"] if bicim == "servers" else m).update(yeni)
        else:
            veri.setdefault("mcpServers", {}).update(yeni)
        sonuc = json.dumps(veri, ensure_ascii=False, indent=2) + "\n"
    if (b := _yedekle(yol)):
        res["yedekler"].append(b)
    dosya.kaydet(yol, once, sonuc)
    for e in ekler:
        ek = " (kapalı)" if e["ortak"]["kapali"] else ""
        res["eklenen"].append(f"mcp {e['ad']} → {host}{ek}")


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
    res = {"ok": True, "eklenen": [], "izin": [], "hatalar": [], "yedekler": [], "temizlenen": [], "plan": d}
    by_host: dict[str, list] = {h: [] for h in HOSTLAR}
    for e in d["mcp"]["ekle"]:
        by_host[e["host"]].append(e)
    for host, ekler in by_host.items():
        if host == "claude":
            for e in ekler:
                if e["ortak"]["kapali"]:
                    continue
                hata = _claude_ekle(e["ad"], claude_girdi(e["ortak"], lanc), run)
                if hata:
                    res["hatalar"].append(f"claude: {e['ad']}: {hata}")
                else:
                    res["eklenen"].append(f"mcp {e['ad']} → claude")
            ekler = [e for e in ekler if e["ortak"]["kapali"]]
        if ekler:
            try:
                _dosyaya_ekle(host, y[host], ekler, vault, lanc, res)
            except (OSError, ValueError, AttributeError, TypeError) as exc:
                res["hatalar"].append(f"{host}: ayarlar yazılamadı ({type(exc).__name__})")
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
    _gonderim_sor(y["opencode"], res)
    res["ok"] = not res["hatalar"] and not d["mcp"]["okunamayan"]
    return res


def _gonderim_sor(yol: Path, res: dict) -> None:
    """S-178: OpenCode'da dışarı gönderen MCP araçları kullanıcıya sorulsun (`gonderim.opencode_ekle`). MCP eklemeden
    SONRA çalışır: az önce eklenen sunucu da kapsanır. Okunamayan/bozuk dosyaya dokunulmaz."""
    from . import gonderim
    if not yol.is_file():
        return
    try:
        once = yol.read_bytes()
        veri = dosya.coz("opencode", once.decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return  # okunamayan dosya `durum`da zaten rapor edilir
    degisti, hata = gonderim.opencode_ekle(veri)
    if hata:
        res["hatalar"].append(f"opencode: {hata}")
    if not degisti:
        return
    try:
        if (b := _yedekle(yol)):
            res["yedekler"].append(b)
        dosya.kaydet(yol, once, json.dumps(veri, ensure_ascii=False, indent=2) + "\n")
    except (OSError, ValueError) as exc:
        res["hatalar"].append(f"opencode: MCP gönderim sorma kuralları yazılamadı ({type(exc).__name__})")
        return
    res["izin"] = ["dışarı gönderen MCP araçları sorulur → opencode"]


def ozet(d: dict) -> list[str]:
    """İnsan okunur satırlar (durum ya da uygula sonucu)."""
    plan = d.get("plan", d)
    out = []
    for e in d.get("eklenen", []):
        out.append(f"  + {e}")
    for e in d.get("izin", []):
        out.append(f"  + izin: {e}")
    if "eklenen" not in d:
        for e in plan["mcp"]["ekle"]:
            out.append(f"  eksik: mcp {e['ad']} → {e['host']} (kaynak {e['kaynak']})")
        for e in plan["skill"]["ekle"]:
            out.append(f"  eksik: skill {e['ad']} → {e['host']} ({e['kapsam']})")
        for s in plan["skill"]["sarkan"]:
            out.append(f"  sarkan bağlantı: {s}")
    for r in plan["mcp"]["rapor"]:
        out.append(f"  ! mcp {r['ad']}{' → ' + r['host'] if r.get('host') else ''}: {r['neden']}")
    for r in plan["skill"]["atla"]:
        out.append(f"  ! skill {r['ad']}: {r['neden']}")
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
