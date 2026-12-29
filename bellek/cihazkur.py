"""`bellek cihaz kur <kullanıcı@adres>` (S-200): yeni bir Linux cihazı tek SSH bağlantısı ve TEK insan onayıyla kurar.

Sıra: salt okunur keşif → yapılacakların ve atlanacakların tam listesi → kullanıcının PIN'i → adımlar → doğrulama.
Bütün iş ana cihazdan yürür; yeni cihazda kimse bir şey çalıştırmaz. Yönetici yetkisi istemez ve kullanmaz.

- Host anahtarı onayda gösterilir ve sabitlenir; önceden tanınan anahtar değişmişse durur.
- Onay, onay anahtarıyla imzalı tutulur: yarıda kalan kurulum süre içinde yeni PIN istemeden sürer. Plan büyür ya da
  host değişirse yeniden sorulur. İmza anahtarını ajan kullanamaz (kapı: `kabuksinif`).
- Belirteç, çerez, bot anahtarı ve özel anahtar KOPYALANMAZ. Kasa için yeni cihazda anahtar üretilir ve yalnız kasa
  deposuna eklenir; CLI hesaplarına her cihazda resmî girişle girilir (`cihazgiris`).
- Varsayılan kapsam ana cihazla aynı yetenektir (S-201): dört ajan, projesiz işte yazma ve komut, tehlikeli işte Telegram onayı,
  uzak deposu olan projeler. Her gizli proje deposuna yalnız o depoya yetkili ayrı anahtar eklenir. `--dar` hepsini kapatır.
- Her adım yinelenebilir: zaten kurulu olan atlanır. Yarım kalan kurulum geri alınabilir (`--geri-al`, `cihazgeri`)."""

from __future__ import annotations

import contextlib
import hashlib
import inspect
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import _io, cihaz, cihazgeri, esleme, isler, kutu, uyduonay

KLI = ("claude", "codex", "opencode", "agy")
ONAY_OMRU_SN = 2 * 3600
AMAC = "bellek-cihaz-kur-v1"
KLASOR = "bellek-vault"

# Codex 0.180+ komutları yanındaki `codex-code-mode-host` ile çalıştırır; bizim kurduğumuz tek dosya yetmez.
# Korumalı alan için bwrap da gerekir: önce sistemdekine, yoksa yanındaki `codex-resources/bwrap`a bakar.
def codex_eksik():
    """Codex'in eksik ya da elle güncellemede eski kalmış yardımcıları. Uzakta da tek başına çalışır (paket yok)."""
    import json, os, shutil
    b = os.path.expanduser("~/.local/bin/"); p = shutil.which("codex")
    if not p or os.path.islink(b + "codex") or os.path.realpath(p) != os.path.realpath(b + "codex"):
        return []  # başka kurucunun düzeni
    try:
        with open(b + "codex-resources/bellek-kurulum.json", encoding="utf-8") as f: d = dict(json.load(f))
    except (OSError, ValueError, TypeError): d = {}
    def ayni(x):
        s = os.stat(b + x); return d.get(x) == [s.st_size, s.st_mtime_ns]
    yeni = "codex" in d and not ayni("codex"); out = []
    for x in ("codex-code-mode-host", "codex-resources/bwrap"):
        if x.endswith("bwrap") and shutil.which("bwrap"): continue  # Codex önce sistemdekini kullanır
        if not os.access(b + x, os.X_OK) or yeni and ayni(x): out.append(x.split("/")[-1])
    return out


def codex_tam():
    import shutil
    return bool(shutil.which("codex")) and not codex_eksik()


CODEX_TAM = "\n" + inspect.getsource(codex_eksik) + "\n" + inspect.getsource(codex_tam)
# Kurulumdaki boyut ve zaman: sonra yalnız `codex` değişirse yardımcılar eski kalmıştır.
CODEX_DAMGA = r'''
import json, os
b = os.path.expanduser("~/.local/bin/"); d = {}
for x in ("codex", "codex-code-mode-host", "codex-resources/bwrap"):
    s = os.stat(b + x); d[x] = [s.st_size, s.st_mtime_ns]
with open(b + "codex-resources/bellek-kurulum.json", "w", encoding="utf-8") as f: json.dump(d, f)
'''

KESIF = CODEX_TAM + r'''
import json, os, platform, pwd, shutil, subprocess, sys
ev = os.path.expanduser("~"); k = os.path.join(ev, "bellek-vault")
os.environ["PATH"] = ev + "/.local/bin:" + ev + "/.opencode/bin:" + os.environ.get("PATH", "")
def c(*a, env=None):
    try: return subprocess.run(a, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL, env=env)
    except Exception: return None  # noqa: BLE001 - uzak keşif: yok sayılır
def oku(p):
    try: return open(p).read()
    except OSError: return ""
def j(p):
    try: return json.loads(oku(p))
    except ValueError: return {}
g = {}
for ad, a in (("claude", ("claude", "auth", "status")), ("codex", ("codex", "login", "status")),
              ("opencode", ("opencode", "auth", "list")), ("agy", ("agy", "login", "--status"))):
    if ad == "agy":  # bwrap yoksa hiç başlatılmaz; giriş ölçümü yalıtılmış ortam ve boş klasörde yapılır
        if not (shutil.which("agy") and shutil.which("bwrap")): r = None
        else:
            o = {x: y for x, y in os.environ.items() if not x.startswith("SSH_")}; o["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=/nonexistent"
            h = ev + "/.gemini/antigravity-cli"  # her yer salt okunur, boş çalışma klasörü: proje eklentisi yüklenemez
            ek = ("settings.json", "settings.local.json", "hooks.json", "mcp_config.json", "plugins.json")
            yoktu = [h + "/" + f for f in ek if not os.path.lexists(h + "/" + f)]
            sabit = [y for f in ek
                     for y in ("--ro-bind-try", h + "/" + f, h + "/" + f)]
            kafes = ("bwrap", "--die-with-parent", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
                     "--bind-try", h, h, *sabit, "--tmpfs", "/var/tmp", "--chdir", "/var/tmp", "--")
            r = next((q for q in (c(*kafes, *a, env=o), c(*kafes, *a, env={**o, "SSH_TTY": "bellek"})) if q and q.returncode == 0), None)
            for y in yoktu:  # ölçüm sırasında açılan ayar etkisiz kalsın
                if os.path.lexists(y): os.rename(y, y + ".agy-karantina")
    else:
        r = c(*a) if shutil.which(ad) else None
    g[ad] = bool(r and r.returncode == 0 and (ad != "opencode" or "opencode" in r.stdout.lower()))
b = ev + "/.config/bellek/"
print(json.dumps({"sistem": platform.system(), "makine": platform.machine(), "python": list(sys.version_info[:3]), "ev": ev,
  "dagitim": oku("/etc/os-release").split('PRETTY_NAME="')[-1].split('"')[0], "ad": platform.node(),
  "root": os.getuid() == 0, "disk_gb": shutil.disk_usage(ev).free // 2**30,
  "ram_gb": os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // 2**30,
  "ekran": bool(c("sh", "-c", "ls /tmp/.X11-unix/X* /run/user/$(id -u)/wayland-*") and c("sh", "-c", "ls /tmp/.X11-unix/X* /run/user/$(id -u)/wayland-* 2>/dev/null").stdout),
  "nvidia": os.path.exists("/proc/driver/nvidia/version"),
  "arac": {x: codex_tam() if x == "codex" else bool(shutil.which(x)) for x in ("git", "curl", "tar", "apt-get", "dpkg-deb", "ssh-keygen", "systemctl", "crontab", "rg", "jq", "gh", "node", *g)},
  "giris": g, "kasa": os.path.exists(k + "/.bellek-vault"), "kasa_dolu": os.path.isdir(k) and bool(os.listdir(k)),
  "motor": oku(k + "/.bellek/motor/VERSION").strip(), "cihaz": j(b + "cihaz.json"), "kutu": j(b + "kutu.json"), "is": j(b + "isler.json"),
  "kutu_cron": "kutu calis" in ((c("crontab", "-l") or type("", (), {"stdout": ""})).stdout)}))
'''

GIT_KUR = r'''
D=$HOME/.local/share/bellek/git; T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; cd "$T"
mkdir -p s/lists/partial c/archives/partial
A="-o Dir::State=$T/s -o Dir::State::status=/var/lib/dpkg/status -o Dir::Cache=$T/c -o Debug::NoLocking=1 -qq"
apt-get $A update
P=$(apt-get $A -s --no-install-recommends install git | awk '/^Inst /{print $2}')
apt-get $A download $P
rm -rf "$D"; mkdir -p "$D" "$HOME/.local/bin"
for x in *.deb; do dpkg-deb -x "$x" "$D"; done
L=$(find "$D" -name '*.so*' -printf '%h\n' | sort -u | paste -sd:)
cat > "$HOME/.local/bin/git" <<W
#!/bin/sh
export GIT_EXEC_PATH="$D/usr/lib/git-core" GIT_TEMPLATE_DIR="$D/usr/share/git-core/templates" PERL5LIB="$D/usr/share/perl5"
export LD_LIBRARY_PATH="$L\${LD_LIBRARY_PATH:+:\$LD_LIBRARY_PATH}"
exec "$D/usr/bin/git" "\$@"
W
chmod 755 "$HOME/.local/bin/git"; git --version
'''

KLI_KUR = {
    "claude": "T=$(mktemp); curl -fsSL https://claude.ai/install.sh -o $T; bash $T </dev/null; rm -f $T",
    "opencode": ("T=$(mktemp); curl -fsSL https://opencode.ai/install -o $T; bash $T --no-modify-path </dev/null; rm -f $T\n"
                 '[ -e "$HOME/.local/bin/opencode" ] || ln -s "$HOME/.opencode/bin/opencode" "$HOME/.local/bin/opencode"'),
    # Sürümün özetini GitHub'ın yayın kaydı verir (ayrı kanal: api.github.com).
    "codex": r'''python3 - <<'PY'
import hashlib, io, json, os, platform, tarfile, urllib.request as u
m = {"x86_64": "x86_64", "aarch64": "aarch64"}[platform.machine()]
y = json.load(u.urlopen("https://api.github.com/repos/openai/codex/releases/latest", timeout=60))
os.makedirs(os.path.expanduser("~/.local/bin/codex-resources"), exist_ok=True)
for x in ("bwrap", "codex-code-mode-host", "codex"):
    ad = f"{x}-{m}-unknown-linux-musl"; v = next(a for a in y["assets"] if a["name"] == ad + ".tar.gz")
    assert v["browser_download_url"].startswith("https://github.com/openai/codex/releases/download/") and v["digest"].startswith("sha256:")
    b = u.urlopen(v["browser_download_url"], timeout=300).read()
    assert hashlib.sha256(b).hexdigest() == v["digest"][7:], "codex özeti uyuşmuyor"
    h = os.path.expanduser("~/.local/bin/") + ("codex-resources/" if x == "bwrap" else "") + x
    open(h + ".yeni", "wb").write(tarfile.open(fileobj=io.BytesIO(b)).extractfile(ad).read()); os.chmod(h + ".yeni", 0o755); os.replace(h + ".yeni", h)''' + CODEX_DAMGA + "PY",
    "agy": r'''python3 - <<'PY'
import hashlib, io, json, os, platform, re, tarfile, urllib.request as u
a, x = {"x86_64": ("amd64", "x64"), "aarch64": ("arm64", "arm64")}[platform.machine()]
m = json.load(u.urlopen(f"https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/linux_{a}.json", timeout=60))
assert re.fullmatch(rf"https://storage\.googleapis\.com/antigravity-public/antigravity-cli/[A-Za-z0-9.-]+/linux-{x}/cli_linux_{x}\.tar\.gz", m["url"])
b = u.urlopen(m["url"], timeout=300).read()
assert hashlib.sha512(b).hexdigest() == m["sha512"], "agy özeti uyuşmuyor"
h = os.path.expanduser("~/.local/bin/agy")
open(h + ".yeni", "wb").write(tarfile.open(fileobj=io.BytesIO(b)).extractfile("antigravity").read()); os.chmod(h + ".yeni", 0o755); os.replace(h + ".yeni", h)
PY''',
}


ARACLAR = ("rg", "jq", "gh", "node")
# Uzak Linux cihazda bellek paketi olmadan çalışır (`_io` yok). Yönetici yetkisi istemez. Özet ayrı kanaldan gelir: GitHub yayın kaydı ya da nodejs.org özet listesi.
ARAC_KUR = r'''
from shutil import rmtree
import hashlib, io, json, os, platform, re, shutil, tarfile, urllib.request as u
m = platform.machine(); k = {"x86_64": "amd64", "aarch64": "arm64"}[m]
b = os.path.expanduser("~/.local/bin"); os.makedirs(b, exist_ok=True); os.environ["PATH"] = b + ":" + os.environ.get("PATH", "")
al = lambda a: u.urlopen(a, timeout=300).read()
def yaz(ad, veri):
    y = os.path.join(b, ad)
    open(y + ".yeni", "wb").write(veri); os.chmod(y + ".yeni", 0o755); os.replace(y + ".yeni", y)
def yayin(depo, desen):
    v = next(a for a in json.loads(al("https://api.github.com/repos/%s/releases/latest" % depo))["assets"] if re.fullmatch(desen, a["name"]))
    assert v["browser_download_url"].startswith("https://github.com/%s/releases/download/" % depo) and (v.get("digest") or "").startswith("sha256:"), depo + " özeti yok"
    x = al(v["browser_download_url"])
    assert hashlib.sha256(x).hexdigest() == v["digest"][7:], depo + " özeti uyuşmuyor"
    return x
def cikar(x, son):
    t = tarfile.open(fileobj=io.BytesIO(x))
    return t.extractfile(next(n for n in t if n.isfile() and n.name.endswith(son))).read()
if not shutil.which("rg"): yaz("rg", cikar(yayin("BurntSushi/ripgrep", r"ripgrep-[\d.]+-%s-unknown-linux-(musl|gnu)\.tar\.gz" % m), "/rg"))
if not shutil.which("jq"): yaz("jq", yayin("jqlang/jq", "jq-linux-" + k))
if not shutil.which("gh"): yaz("gh", cikar(yayin("cli/cli", r"gh_[\d.]+_linux_%s\.tar\.gz" % k), "/bin/gh"))
if not shutil.which("node"):
    s = next(x["version"] for x in json.loads(al("https://nodejs.org/dist/index.json")) if x["lts"])
    ad = "node-%s-linux-%s.tar.gz" % (s, {"amd64": "x64"}.get(k, k)); x = al("https://nodejs.org/dist/%s/%s" % (s, ad))
    assert hashlib.sha256(x).hexdigest() + "  " + ad in al("https://nodejs.org/dist/%s/SHASUMS256.txt" % s).decode().splitlines(), "node özeti uyuşmuyor"
    d = os.path.expanduser("~/.local/share/bellek/node"); rmtree(d + ".yeni", True)
    t = tarfile.open(fileobj=io.BytesIO(x)); t.extractall(d + ".yeni", **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    rmtree(d, True); os.rename(os.path.join(d + ".yeni", ad[:-7]), d); rmtree(d + ".yeni", True)
    for p in ("node", "npm", "npx"):
        y = os.path.join(b, p)
        if os.path.lexists(y): os.unlink(y)
        os.symlink(os.path.join(d, "bin", p), y)
'''


class KurError(kutu.KutuError):
    pass


# ---------------------------------------------------------------- SSH


class Ssh:
    """Tek bağlantı: ilk çağrı ana bağlantıyı açar, sonrakiler onu paylaşır. Yalnız sabitlenen host anahtarı kabul edilir."""

    def __init__(self, hedef: str, kimlik: str, port: int, host_anahtari: str):
        self.d = Path(tempfile.mkdtemp(prefix="bk-"))
        adres = hedef.split("@", 1)[1]
        (self.d / "kh").write_text(f"{adres if port == 22 else f'[{adres}]:{port}'} {host_anahtari}\n", encoding="ascii", newline="\n")
        sec = ("BatchMode=yes", "IdentitiesOnly=yes", "StrictHostKeyChecking=yes", f"UserKnownHostsFile={self.d}/kh",
               "GlobalKnownHostsFile=/dev/null", "HostKeyAlgorithms=ssh-ed25519", "ConnectTimeout=15", "ServerAliveInterval=15",
               "ForwardAgent=no", "ControlMaster=auto", f"ControlPath={self.d}/m", "ControlPersist=300")
        self.komut = ["ssh", "-T", "-F", "/dev/null", "-p", str(port), "-i", kimlik, *(x for s in sec for x in ("-o", s)), "--", hedef]

    def calis(self, betik: str, zaman: int = 900, ortam: str = "bash") -> str:
        """Betik standart girdiden gider: süreç listesinde ve kabuk geçmişinde görünmez."""
        on = "" if ortam != "bash" else ("set -euo pipefail\nexport PATH=\"$HOME/.local/bin:$HOME/.opencode/bin:$PATH\" "
                                          "XDG_RUNTIME_DIR=\"${XDG_RUNTIME_DIR:-/run/user/$(id -u)}\"\n")
        try:
            r = subprocess.run([*self.komut, "bash -s" if ortam == "bash" else "python3 -"], input=on + betik, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=zaman)
        except subprocess.TimeoutExpired:
            raise KurError(f"{zaman} sn içinde bitmedi") from None
        if r.returncode:
            from . import secretscan
            h = " ".join((r.stderr or r.stdout).split())[-400:]
            raise KurError(secretscan.redact(h, level="tam", replacement="[GİZLİ]") or f"çıkış {r.returncode}")
        return r.stdout

    def kapat(self) -> None:
        subprocess.run([*self.komut[:1], "-O", "exit", *self.komut[1:]], capture_output=True, timeout=10, check=False)
        _io.rmtree(self.d, True)


def host_anahtari(adres: str, port: int) -> tuple[str, bool]:
    """(ed25519 anahtarı, önceden tanınıyor mu). Tanınan anahtar değişmişse durur."""
    ad = adres if port == 22 else f"[{adres}]:{port}"
    r = subprocess.run(["ssh-keyscan", "-T", "10", "-t", "ed25519", "-p", str(port), adres], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    a = [" ".join(s.split()[1:3]) for s in r.stdout.splitlines() if not s.startswith("#")]
    if len(a) != 1 or not uyduonay.ACIK_RE.fullmatch(a[0]):
        raise KurError(f"{adres}: SSH'ye ulaşılamadı ya da ed25519 host anahtarı yok")
    b = subprocess.run(["ssh-keygen", "-F", ad, "-f", str(Path.home() / ".ssh" / "known_hosts")], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10).stdout
    bilinen = {" ".join(s.split()[1:3]) for s in b.splitlines() if " ssh-ed25519 " in s}
    if bilinen and a[0] not in bilinen:
        raise KurError("HOST ANAHTARI DEĞİŞMİŞ: bu adres daha önce başka anahtarla tanınmıştı; kurulum durdu")
    return a[0], bool(bilinen)


def _host_satiri(adres: str, port: int, anahtar: str) -> str:
    return f"{adres if port == 22 else f'[{adres}]:{port}'} {anahtar}\n"


def _host_tani(satir: str) -> None:
    y = Path.home() / ".ssh" / "known_hosts"
    y.parent.mkdir(exist_ok=True, mode=0o700)
    with open(y, "a", encoding="ascii", newline="\n") as f:
        f.write(satir)


# ---------------------------------------------------------------- plan


def _maske(e: str) -> str:
    a, _, b = e.partition("@")
    return f"{a[:2]}…{a[-1:]}@{b}" if b else e


def tasinan_mcp() -> dict:
    """host → {ad: kayıt}. Yalnız uzak MCP adresleri; yerel program, 127.0.0.1 ve başlık/ortam değeri taşıyan kayıt alınmaz."""
    from . import cihazyedek
    out: dict = {}
    for h, (f, anahtar) in cihazyedek.mcp_dosyalari().items():
        v = kutu._json_oku(f).get(anahtar)
        v = v.get("servers", v) if isinstance(v, dict) else {}
        out[h] = {ad: {k: x for k, x in m.items() if k in ("type", "url")} for ad, m in v.items() if isinstance(m, dict)
                  and re.match(r"https://(?!127\.|localhost)[^@?]+$", str(m.get("url") or "")) and not m.get("headers")}
    return out


def _yerel_mcp() -> list[str]:
    from . import cihazyedek
    tum = set()
    for f, anahtar in cihazyedek.mcp_dosyalari().values():
        v = kutu._json_oku(f).get(anahtar)
        tum |= set(v.get("servers", v)) if isinstance(v, dict) else set()
    return sorted(tum - {ad for x in tasinan_mcp().values() for ad in x})


def tercihler() -> dict:
    """Yalnız model ve görünüm seçimleri; izin, kanca, sağlayıcı anahtarı taşınmaz."""
    c = kutu._json_oku(Path.home() / ".claude" / "settings.json")
    try:
        x = (Path.home() / ".codex" / "config.toml").read_text(encoding="utf-8")
    except OSError:
        x = ""
    return {"claude": {k: c[k] for k in ("model", "effortLevel", "theme") if isinstance(c.get(k), str)},
            "codex": dict(re.findall(r'^(model|model_reasoning_effort) = "([A-Za-z0-9._-]+)"$', x.split("\n[")[0], re.M))}


def tasinan_skill() -> list[tuple[str, Path]]:
    out = []
    for k in (Path.home() / ".claude" / "skills", Path.home() / ".config" / "opencode" / "skills", Path.home() / ".agents" / "skills"):
        for p in sorted(k.iterdir()) if k.is_dir() else ():
            if (p / "SKILL.md").is_file() and p.name not in ("synced", "seslendirme"):
                out.append((k.relative_to(Path.home()).as_posix(), p))
    return out


def ek_paketler(root: Path) -> list[str]:
    from . import cihazyedek, extra
    var = set(extra.kurulu_kayitlar(root))
    pdir = root.parent / "bellek-projects"
    try:
        from .projects import projects_dir
        pdir = projects_dir(root)
    except (OSError, ValueError):
        pass
    bin_ = Path.home() / ".local" / "bin"
    for ad in (p["ad"] for p in (extra.katalog(root) or {}).get("paketler", [])):
        if (pdir / ad).is_dir() or (bin_ / ad).exists() or (cihazyedek.config_home() / ad).is_dir():
            var.add(ad)
    return sorted(var - {"bellek-servis"})


def _gh(*a: str, **e) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["gh", *a], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, **e)
    except (OSError, subprocess.SubprocessError) as x:
        return subprocess.CompletedProcess(a, 127, "", type(x).__name__)


def _depo_adi(url: str) -> str | None:
    m = re.fullmatch(r"(?:https://github\.com/|git@github\.com(?:-[\w.-]+)?:)([\w.-]+/[\w.-]+?)(?:\.git)?/?", url)
    return m[1] if m else None


def proje_uzaklari(root: Path) -> dict[str, str]:
    """Proje klasörleri: klasör adı → uzak adres ("" = uzağı yok). İkinci çalışma ağaçları (.git dosyası) sayılmaz."""
    from .projects import projects_dir
    out = {}
    try:
        for p in sorted(projects_dir(root).iterdir()):
            if (p / ".git").is_dir():
                r = subprocess.run(["git", "-C", str(p), "remote", "get-url", "origin"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
                out[p.name] = r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return out


def tasinan_projeler(root: Path) -> dict:
    """Ad → {"depo", "dal", "acik"}: uzak deposu kullanıcının kendi GitHub hesabında olan projeler (depo başına bir kez)."""
    out = {}
    for depo in sorted({d for u in proje_uzaklari(root).values() if (d := _depo_adi(u))}):
        r = _gh("api", f"repos/{depo}", "--jq", "[.private, .permissions.admin, .default_branch] | @json")
        try:
            gizli, sahip, dal = json.loads(r.stdout)
        except ValueError:
            continue
        ad = depo.split("/")[1]
        if sahip is True and isinstance(gizli, bool) and kutu.PROJE_RE.fullmatch(ad):
            out[ad] = {"depo": depo, "dal": dal, "acik": not gizli}
    return out


def proje_izinleri(projeler: dict, ev: str) -> dict:
    """Uyduda yazılacak izin: ayrı iş dalında çalışır; ana dala alma izni verilmez, herkese açık depoya gönderim kapalıdır."""
    return {ad: {"yol": f"{ev}/bellek-projects/{ad}", "dal": p["dal"], "gonder": not p["acik"],
                 "uzak": f"https://github.com/{p['depo']}.git" if p["acik"] else f"git@github.com-{ad}:{p['depo']}.git"}
            for ad, p in projeler.items()}


def _ayni_izin(eski, yeni: dict) -> bool:
    return isinstance(eski, dict) and not eski.get("birlestir") and all(eski.get(x) == v for x, v in yeni.items())


def plan(root: Path, k: dict, hesaplar: dict, giris_engeli: str, projeler: dict | None = None) -> tuple[list[tuple[str, str]], list[str]]:
    """(yapılacak adımlar, atlananlar ve nedenleri). `k` keşif çıktısıdır."""
    projeler = projeler or {}
    if k["sistem"] != "Linux" or k["makine"] not in ("x86_64", "aarch64"):
        raise KurError(f"desteklenmeyen sistem: {k['sistem']} {k['makine']}")
    if k["root"]:
        raise KurError("root ile kurulmaz; normal bir kullanıcıyla bağlanın")
    if tuple(k["python"]) < (3, 10, 12):
        raise KurError(f"Python {'.'.join(map(str, k['python']))} eski (en az 3.10.12)")
    a, eksik = k["arac"], [x for x in ("curl", "tar", "ssh-keygen") if not k["arac"][x]]
    if eksik:
        raise KurError(f"cihazda eksik ve yönetici yetkisi olmadan kurulamıyor: {', '.join(eksik)}")
    if k["kasa_dolu"] and not k["kasa"]:
        raise KurError(f"~/{KLASOR} dolu ama kasa değil; dokunulmadı")
    if k["disk_gb"] < 5:
        raise KurError("5 GB'tan az boş disk var")
    ad, atla = [], []
    if not a["git"]:
        if not (a["apt-get"] and a["dpkg-deb"]):
            raise KurError("git yok ve bu dağıtımda yönetici yetkisi olmadan kurulamıyor")
        ad.append(("git", "git'i yönetici yetkisi olmadan, dağıtımın imzalı paketinden ev dizinine kur"))
    if not k["kasa"]:
        ad.append(("kasa", "cihazda yeni anahtar üret, yalnız kasa deposuna yazma yetkisiyle ekle ve ana kasayı indir"))
    ad.append(("bellek", "bellek'i kur, cihazı tanıt, otomatik eşitlemeyi aç"))
    ad += [(f"cli:{x}", f"{x} programını resmî kaynağından kur") for x in KLI if not a[x]]
    if [x for x in ARACLAR if a.get(x) is False]:
        ad.append(("arac", f"eksik araçları yönetici yetkisi olmadan kur: {', '.join(x for x in ARACLAR if a.get(x) is False)}"))
    ad.append(("ortam", "model tercihleri, skill'ler ve uzak MCP adresleri"))
    for x in ek_paketler(root):
        if x == "guvenlik":
            ad.append(("paket:guvenlik", "guvenlik ek paketi"))
        else:
            atla.append(f"{x}: " + {"telegram-yonlendirici": "bot tek cihazda çalışır, anahtarı kopyalanmaz",
                                    "ses": "ekran kartı ve ses çıkışı ister" if not k["nvidia"] else "model dosyaları elle kurulur",
                                    "tarayici": "tarayıcı ve ekran ister"}.get(x, "OpenChamber eklentisi; cihazda OpenChamber yok"))
    atla += [f"MCP {x}: ana cihaza özgü program ya da anahtar" for x in _yerel_mcp()]
    izinli = (k.get("kutu") or {}).get("projeler") or {}
    for x, y in proje_izinleri(projeler, k["ev"]).items():
        if not _ayni_izin(izinli.get(x), y):
            p = projeler[x]
            ad.append((f"proje:{x}", f"{x} projesini indir (" + ("herkese açık; yalnız okuma)" if p["acik"] else
                       f"gizli; {p['depo']} deposuna yeni anahtar eklenir: yalnız bu depo, yazma yetkili)")))
    yok = [x for x, u in proje_uzaklari(root).items() if not u]
    if yok:
        atla.append(f"{len(yok)} proje klasörü: uzak deposu yok, yalnız bu cihazda ({', '.join(yok)})")
    for x in KLI:
        if k["giris"][x]:
            continue
        if giris_engeli or not hesaplar.get(x):
            atla.append(f"{x} girişi: {giris_engeli or 'ana cihazda hesabı bulunamadı'}")
        else:
            ad.append((f"giris:{x}", f"{x} hesabına resmî giriş ({_maske(hesaplar[x])}), ana cihazın tarayıcısında kendiliğinden"))
    ad += [("esles", "iki cihazı eşleştir ve aşağıdaki iş iznini ver"), ("servis", "iş kutusunu sürekli çalışır yap"),
           ("dogrula", "hepsini denetle")]
    return ad, atla


# ---------------------------------------------------------------- kalıcı durum ve imzalı onay


def _durum_yolu(hedef: str, port: int) -> Path:
    from . import cihazyedek
    return cihazyedek.state_home() / "bellek" / "cihaz-kur" / f"{re.sub(r'[^A-Za-z0-9.-]', '_', hedef)}-{port}.json"


def onay_yaz(kapsam: dict) -> dict:
    """YALNIZ kullanıcı onayından sonra çağrılır."""
    g = json.dumps({**kapsam, "bitis": time.time() + ONAY_OMRU_SN}, sort_keys=True, ensure_ascii=False)
    r = uyduonay._keygen(["-Y", "sign", "-f", str(uyduonay.anahtar_yolu()), "-n", AMAC], g.encode())
    if r is None or r.returncode:
        raise KurError("onay kaydedilemedi")
    return {"govde": g, "imza": r.stdout.decode("ascii")}


def onay_gecerli(o, kapsam: dict) -> bool:
    """Süresi dolmamış, imzası tutan ve şimdiki kapsamı KAPSAYAN onay (adımlar yapıldıkça azalabilir, artamaz)."""
    a = uyduonay.acik_anahtar()
    if a is None or not isinstance(o, dict) or not isinstance(o.get("govde"), str) \
            or not uyduonay.imza_dogru(a, o["govde"].encode(), o.get("imza"), AMAC):
        return False
    g = json.loads(o["govde"])
    return (g["bitis"] > time.time() and set(kapsam["adimlar"]) <= set(g["adimlar"])
            and all(g.get(x) == v for x, v in kapsam.items() if x != "adimlar"))


# ---------------------------------------------------------------- adımlar


class Kurulum:
    def __init__(self, root: Path, ssh: Ssh, k: dict, *, hedef: str, ad: str, kimlik: str, kapsam: dict, hesaplar: dict,
                 kasa_uzak: str, giris=None, projeler: dict | None = None, kayit: cihazgeri.Kayit | None = None):
        self.kayit = kayit or cihazgeri.Kayit()
        self.projeler = projeler or {}
        self.root, self.ssh, self.k, self.hedef, self.ad = root, ssh, k, hedef, ad
        self.kimlik, self.kapsam, self.hesaplar, self.kasa_uzak, self.giris = kimlik, kapsam, hesaplar, kasa_uzak, giris
        self.notlar: list[str] = []
        self.uydu: dict = {}

    def bellek(self, *a: str, zaman: int = 900) -> str:
        return self.ssh.calis(f'cd "$HOME/{KLASOR}" && ./bellek {shlex.join(a)}', zaman)

    def calis(self, adim: str) -> None:
        ne, _, x = adim.partition(":")
        getattr(self, f"_{ne}")(*([x] if x else []))

    def _git(self) -> None:
        self.ssh.calis(GIT_KUR)

    def _kasa(self) -> None:
        depo = _depo_adi(self.kasa_uzak)
        if not depo:  # GitHub dışı uzak: adres olduğu gibi kullanılır, anahtar eklenmez
            self._klonla(self.kasa_uzak)
            return
        # Anahtar `~/.ssh/config`e bağlanır: kasadaki `core.sshCommand` ayarını senkron güvenlik gereği reddeder.
        self._depo_anahtari(depo, "github.com")
        self._klonla(f"git@github.com:{depo}.git")

    def _depo_anahtari(self, depo: str, takma: str) -> None:
        """Cihazda anahtar üretir ve YALNIZ bu depoya ekler; `takma` adı ~/.ssh/config'te o anahtara bağlanır."""
        anahtar = f"$HOME/.ssh/id_ed25519_{depo.split('/')[1]}"
        acik = self.ssh.calis(f'mkdir -p -m 700 ~/.ssh; [ -f "{anahtar}" ] || ssh-keygen -q -t ed25519 -N "" -C {shlex.quote(self.ad)} '
                              f'-f "{anahtar}"; cat "{anahtar}.pub"').strip()
        acik = " ".join(acik.split()[:2])
        if not uyduonay.ACIK_RE.fullmatch(acik):
            raise KurError("depo anahtarı okunamadı")
        gh = _gh
        r = gh("api", f"repos/{depo}/keys", "--paginate", "--jq", ".[] | select(.read_only | not) | .key")
        if r.returncode:
            raise KurError("GitHub'a ulaşılamadı (`gh auth status`)")
        if acik not in r.stdout.splitlines():
            self.kayit.depo(depo, acik)  # eklemeden önce: kesinti olsa da geri alma bulur
            r = gh("repo", "deploy-key", "add", "-", "--repo", depo, "--title", f"bellek {self.ad}", "--allow-write", input=acik + "\n")
            if r.returncode:
                raise KurError(f"{depo} anahtarı GitHub'a eklenemedi: {' '.join(r.stderr.split())[-200:]}")
        r = gh("api", "meta", "--jq", ".ssh_keys[]")
        if r.returncode or not r.stdout.strip():
            raise KurError("GitHub host anahtarları alınamadı")
        kh = "".join(f"github.com {s}\n" for s in r.stdout.splitlines())
        self.ssh.calis(f"""touch ~/.ssh/known_hosts ~/.ssh/config; chmod 600 ~/.ssh/known_hosts ~/.ssh/config
ssh-keygen -F github.com >/dev/null || printf %s {shlex.quote(kh)} >> ~/.ssh/known_hosts
grep -qF "IdentityFile {anahtar}" ~/.ssh/config || printf '\\n# bellek: {depo}\\nHost {takma}\\n  HostName github.com\\n  IdentityFile %s\\n  IdentitiesOnly yes\\n' "{anahtar}" >> ~/.ssh/config
""")

    def _arac(self) -> None:
        self.ssh.calis(ARAC_KUR, ortam="python")

    def _proje(self, ad: str) -> None:
        p = self.projeler[ad]
        z = proje_izinleri({ad: p}, self.k["ev"])[ad]
        if not p["acik"]:
            self._depo_anahtari(p["depo"], f"github.com-{ad}")
        self.ssh.calis(f"""Y={shlex.quote(z['yol'])}; U={shlex.quote(z['uzak'])}
if [ -e "$Y" ]; then
  E=$(git -C "$Y" remote get-url origin 2>/dev/null || true); E=${{E%.git}}
  case "$E" in *[:/]{p['depo']}) git -C "$Y" remote set-url origin "$U";; *) echo "klasör dolu ve bu projenin değil: $Y" >&2; exit 1;; esac
  git -C "$Y" fetch -q origin
else mkdir -p "$(dirname "$Y")"; rm -rf "$Y.kur"; git clone -q -- "$U" "$Y.kur"; mv "$Y.kur" "$Y"; fi
""", 1800)

    def _klonla(self, adres: str) -> None:
        """Ya hep ya hiç: yarım ya da boş klon kasa klasörünün yerini almaz."""
        self.ssh.calis(f"""G="$HOME/.{KLASOR}.kur"; rm -rf "$G"
git clone -q -- {shlex.quote(adres)} "$G"
[ -f "$G/.bellek-vault" ] && [ -f "$G/.bellek/motor/VERSION" ] || {{ rm -rf "$G"; echo "uzak depoda motorlu bir kasa yok (ana cihazda bellek sync çalışmalı)" >&2; exit 1; }}
[ ! -d "$HOME/{KLASOR}" ] || rmdir "$HOME/{KLASOR}"
mv "$G" "$HOME/{KLASOR}"
""")

    def _bellek(self) -> None:
        if self.k["kasa"]:
            self.bellek("sync")
        surum = self.ssh.calis(f'cat "$HOME/{KLASOR}/.bellek/motor/VERSION"').strip()
        from . import __version__
        say = lambda s: tuple(int(x) for x in re.findall(r"\d+", s)[:3])  # noqa: E731
        if say(surum) < say(__version__):
            raise KurError(f"kasadaki motor {surum}, bu cihazdaki {__version__}: önce ana cihazda güncelleyip eşitleyin")
        # tanit önce: `setup` tanıtılmamış cihazda kasadaki TEK cihazın belirteçlerini de geri kurardı.
        self.bellek("cihaz", "tanit", "--ad", self.ad)
        self.bellek("setup", f"{self.k['ev']}/{KLASOR}", "--projects", f"{self.k['ev']}/bellek-projects", "--sorusuz",
                    "--no-cihaz-parcalari", "--no-gece", *(["--no-openchamber"] if not self.k["ekran"] else []), zaman=1800)
        self.ssh.calis(SENKRON_KUR.replace("@KASA@", f"{self.k['ev']}/{KLASOR}"))
        self.bellek("sync")

    def _cli(self, x: str) -> None:
        self.ssh.calis(f'mkdir -p "$HOME/.local/bin"\n{KLI_KUR[x]}\n{x} --version </dev/null', 900)

    def _ortam(self) -> None:
        import base64
        dosya = {}
        for yol, p in tasinan_skill():
            for f in p.rglob("*"):
                if f.is_file() and not f.is_symlink() and ".yedek" not in f.name and "__pycache__" not in f.parts and f.stat().st_size < 2**20:
                    dosya[f"{yol}/{p.name}/{f.relative_to(p).as_posix()}"] = base64.b64encode(f.read_bytes()).decode()
        veri = json.dumps({"dosya": dosya, "mcp": tasinan_mcp(), "tercih": tercihler()}, ensure_ascii=True)
        self.notlar.append(self.ssh.calis(f"V = {veri!r}\n" + ORTAM_KUR, ortam="python").strip())

    def _paket(self, x: str) -> None:
        self.bellek("extra", "kur", x, "--guncelle", zaman=300)
        kod = f"import sys; sys.path.insert(0, sys.argv.pop(1)); from {x}.cli import ana; sys.exit(ana(sys.argv[1:]))"
        self.ssh.calis(f"""cat > "$HOME/.local/bin/{x}" <<W
#!/bin/sh
exec python3 -I -c '{kod}' "$HOME/bellek-projects/{x}" "\\$@"
W
chmod 755 "$HOME/.local/bin/{x}"; {x} --help >/dev/null""")

    def _giris(self, x: str) -> None:
        self.giris(x, self.hesaplar[x], self.ssh)

    def anahtar_notu(self, yenilenen: list[str]) -> None:
        diger = [e["ad"] for e in kutu.izin_oku()["esler"].values() if e["ad"] != self.ad]
        if yenilenen and diger:
            self.notlar.append(f"DİKKAT: imza anahtarı yenilendi; şu cihazlar için de `bellek cihaz kur` yeniden çalıştırılmalı: {', '.join(sorted(diger))}")

    def _esles(self) -> None:
        self.anahtar_notu(esleme.anahtarlari_tazele(self.root))
        b = json.loads(self.bellek("kutu", "esle-bilgi"))
        izinler = self.kapsam["projeler"]
        if mevcut_izin({"kutu": b["izin"], "is": b["izin"]["is"]}, cihaz.kimlik()["id"], izinler, self.kapsam["is_izin"]) != self.kapsam["mevcut"]:
            raise KurError("cihazdaki izinler onaydan sonra değişmiş; yeniden onay gerekir")
        k = cihaz.kimlik()
        p = esleme.paketle(b, {"ana": {"id": k["id"], "ad": k.get("ad") or k["id"], "anahtar": kutu.acik_anahtar(olustur=True)},
                               "is_al": True, "ajanlar": self.kapsam["ajanlar"], "is_izin": self.kapsam["is_izin"],
                               "tam": self.kapsam["tam"], "onay": self.kapsam["onay"], "projeler": izinler}, self.kimlik)
        v = kutu.izin_oku()
        eski = v["esler"].get(b["cihaz"], {})
        self.kayit.ilk("es_once", eski or None)
        v["esler"][b["cihaz"]] = {"ad": b["ad"], "anahtar": b["anahtar"], "is_al": eski.get("is_al") is True}
        self.kayit.yaz(cihaz=b["cihaz"], es_sonra=v["esler"][b["cihaz"]])
        self.ssh.calis(f'cd "$HOME/{KLASOR}" && ./bellek kutu esle-kabul <<< {shlex.quote(json.dumps(p))}')
        kutu.izin_yaz(v)
        self.uydu = b
        from . import gece
        d = gece.systemd_user_dir()
        self.kayit.ilk("kutu_yeni", not (d / kutu.SERVIS_ADI).exists())
        ana_kutusu(self.root)
        if self.kapsam["onay"]:
            self.kayit.ilk("role_yeni", not (d / ROLE_ADI).exists())
            self.kayit.ilk("uydu_once", next((u for u in uyduonay.uydular() if u["cihaz"] == b["cihaz"]), None))
            uyduonay.uydu_yaz({"cihaz": b["cihaz"], "ad": b["ad"], "ssh": uyduonay.KASA, "bellek": str(self.root / "bellek")})
            role_servisi(self.root)

    def _servis(self) -> None:
        if self.k["kutu_cron"]:
            return
        self.ssh.calis('loginctl enable-linger && [ "$(loginctl show-user "$(id -un)" -p Linger --value)" = yes ]')
        self.bellek("kutu", "servis-kur")

    def _dogrula(self) -> None:
        k = json.loads(self.ssh.calis(KESIF, ortam="python"))
        eksik = [x for x in KLI if not k["arac"][x]]
        if not k["kasa"] or eksik:
            raise KurError(f"eksik: {', '.join(eksik) or 'kasa'}")
        self.notlar.append(f"bellek {k['motor']} · programlar: tamam · girişli hesaplar: "
                           + (", ".join(x for x in KLI if k["giris"][x]) or "yok"))
        self.bellek("doctor")
        self.bellek("sync")
        # Ana cihaz yeni cihazın kaydını görmeden ona iş veremez.
        r = subprocess.run([sys.executable, str(self.root / ".bellek" / "motor" / "bin" / "bellek"), "sync"], cwd=self.root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600)
        if r.returncode:
            raise KurError(f"ana cihazın eşitlemesi: {' '.join(r.stderr.split())[-200:]}")


def ana_kutusu(root: Path) -> None:
    """İşi gönderen ve sonucu alan bu cihazın kutusudur; servisi hiç kurulmamışsa kurulur, kuruluysa dokunulmaz."""
    from . import gece
    if not (gece.systemd_user_dir() / kutu.SERVIS_ADI).exists():
        kutu.servis_kur(root)


ROLE_ADI = "bellek-uydu-role.service"


def role_kaldir() -> None:
    from . import gece, zamanlayici
    ctl = gece.systemd_available()
    for a in (["disable", "--now", ROLE_ADI], None, ["daemon-reload"]):
        if a is None:
            (gece.systemd_user_dir() / ROLE_ADI).unlink(missing_ok=True)
        elif ctl:
            zamanlayici._run([ctl, "--user", *a])


def role_servisi(root: Path) -> None:
    """Ana cihazda onay aracısı: uydu listesini açılışta okur, bu yüzden her eklemede yeniden başlar."""
    from . import gece, zamanlayici
    ctl = gece.systemd_available()
    if not ctl:
        raise KurError("systemd --user yok: Telegram onay aracısını `bellek uzak-onay uydu-role` ile başlatın")
    y = gece.systemd_user_dir() / ROLE_ADI
    if not y.exists():
        q = gece._systemd_unit_arg
        gece._write_private(y, f"[Unit]\nDescription=bellek uydu onay aracisi\n\n[Service]\nWorkingDirectory={q(str(root))}\n"
                               f"ExecStart={q(str(root / 'bellek'))} uzak-onay uydu-role\nRestart=on-failure\nRestartSec=30\n\n[Install]\nWantedBy=default.target\n")
    if any(zamanlayici._run([ctl, "--user", *a]) for a in (["daemon-reload"], ["enable", y.name], ["restart", y.name])):
        raise KurError("Telegram onay aracısı başlatılamadı (`systemctl --user status bellek-uydu-role`)")


SENKRON_KUR = r'''
if crontab -l 2>/dev/null | grep -q 'sync --otomatik'; then exit 0; fi
loginctl enable-linger
D=$HOME/.config/systemd/user; mkdir -p "$D"
printf '[Unit]\nDescription=bellek uydu senkronu\n[Service]\nType=oneshot\nTimeoutStartSec=1800\nWorkingDirectory=%s\nEnvironment="PATH=%%h/.local/bin:/usr/local/bin:/usr/bin:/bin"\nExecStart=%s/bellek sync --otomatik --vault %s\n' "@KASA@" "@KASA@" "@KASA@" > "$D/bellek-senkron.service"
printf '[Unit]\nDescription=bellek uydu senkronu\n[Timer]\nOnBootSec=2min\nOnUnitActiveSec=5min\n[Install]\nWantedBy=timers.target\n' > "$D/bellek-senkron.timer"
systemctl --user daemon-reload; systemctl --user enable --now bellek-senkron.timer
'''

ORTAM_KUR = r'''
import base64, json, os, re
v = json.loads(V); ev = os.path.expanduser("~"); n = [0, 0, 0]
def yaz(y, b):
    os.makedirs(os.path.dirname(y), exist_ok=True); t = y + ".bellek-yeni"
    with open(t, "wb") as f: f.write(b)
    if os.path.exists(y): os.chmod(t, os.stat(y).st_mode & 0o777)
    else: os.chmod(t, 0o600)
    os.replace(t, y)
for a, b in v["dosya"].items():
    y = os.path.join(ev, a)
    if not os.path.exists(y): yaz(y, base64.b64decode(b)); n[0] += 1
def birlestir(y, anahtar, ek):
    try: d = json.load(open(y))
    except FileNotFoundError: d = {}
    except ValueError: return 0
    h = d
    for a in anahtar: h = h.setdefault(a, {})
    yeni = {k: x for k, x in ek.items() if k not in h}
    if yeni: h.update(yeni); yaz(y, (json.dumps(d, ensure_ascii=False, indent=2) + "\n").encode())
    return len(yeni)
c = ev + "/.config/opencode/opencode.json"
try: yeni_bicim = "servers" in json.load(open(c)).get("mcp", {"servers": 0})
except (OSError, ValueError): yeni_bicim = True
for y, a, h in ((ev + "/.claude.json", ["mcpServers"], "claude"), (c, ["mcp", "servers"] if yeni_bicim else ["mcp"], "opencode"),
                (ev + "/.gemini/config/mcp_config.json", ["mcpServers"], "agy")):
    n[1] += birlestir(y, a, v["mcp"].get(h, {}))
n[2] += birlestir(ev + "/.claude/settings.json", [], v["tercih"]["claude"])
y = ev + "/.codex/config.toml"
try: m = open(y).read()
except OSError: m = ""
ek = "".join('%s = "%s"\n' % (k, x) for k, x in v["tercih"]["codex"].items() if not re.search(r"^%s\s*=" % k, m.split("\n[")[0], re.M))
if ek: yaz(y, (ek + m).encode()); n[2] += ek.count("\n")
print("ortam: %d skill dosyası, %d MCP adresi, %d tercih eklendi" % tuple(n))
'''


def mevcut_izin(k: dict, ana: str, projeler: dict | None = None, is_izin: str | None = None) -> dict:
    """Uydudaki, bu onayın dokunmadığı ama onayda görünmesi gereken izinler. Bu onayın yazdıkları sayılmaz: yarıda kalan
    kurulum kendi verdiği izin yüzünden yeniden onay istemez."""
    projeler = projeler or {}
    v = k.get("kutu") or {}
    # Komut seviyesi tüm izinli gönderenlere uygulanır. Kurulumun eklediği ana cihazı yeniden onaylatma.
    gonderenler = (k.get("is") or {}).get("gonderenler") or []
    return {"diger_is_al": sorted(x for x, e in (v.get("esler") or {}).items() if x != ana and e.get("is_al")),
            "diger_gonderenler": sorted({x for x in gonderenler if isinstance(x, str) and x and x != ana}),
            "projeler": sorted(x for x, p in (v.get("projeler") or {}).items() if x not in projeler or not _ayni_izin(p, projeler[x])),
            "is": is_izin or (k.get("is") or {}).get("seviye") or isler.VARSAYILAN_SEVIYE}


def onay_metni(hedef: str, port: int, ad: str, k: dict, host: str, tanidik: bool, adimlar: list, atlanan: list, kapsam: dict,
               kasa_uzak: str) -> str:
    m = kapsam["mevcut"]
    yazma = f" Cihazda önceden izinli projeler: {', '.join(m['projeler'])}." if m["projeler"] else ""
    return "\n".join([
        f"{hedef}{'' if port == 22 else f':{port}'} cihazı “{ad}” adıyla kurulsun ve bu cihaza bağlansın mı?",
        f"Sistem: {k['dagitim']} ({k['ad']}), {k['ram_gb']} GB bellek",
        f"Host anahtarı ({'daha önce tanınıyor' if tanidik else 'İLK KEZ GÖRÜLÜYOR'}): {uyduonay.parmak_izi(host)}",
        f"Kasa: {kasa_uzak}", "", "Yapılacaklar:", *(f"• {b}" for _, b in adimlar), "",
        "Verilecek izin:",
        *([f"• TAM YETKİ: bu cihazdan gelen işler orada {', '.join(kapsam['ajanlar'])} ile, bu cihazdaki gibi, sorulmadan dosya yazar ve komut "
           f"çalıştırır. Silme, yayınlama, para ve güvenlik işleri size sorulur.{yazma}"] if kapsam.get("tam") else
          [f"• Bu cihazdan gelen işler orada {', '.join(kapsam['ajanlar'])} ile sorulmadan çalışır; proje seçilmeyen iş salt okunurdur.{yazma}"]),
        *([f"• İzinli projeler: {', '.join(kapsam['projeler'])}. İş ayrı dalda kalır, ana dala siz almadan geçmez."] if kapsam.get("projeler") else []),
        *(["• Oradaki tehlikeli işlerin onayı bu cihazın Telegram botuna gelir; onayınızı bu cihaz imzalar. Bu güven orada yönetici "
           "yetkisi olmadan, kullanıcı dosyasında tutulur. Bu cihazda onay aracısı servisi çalışır."] if kapsam.get("onay") else []),
        f"• Doğrudan komut izni: {kapsam['is_izin'] or m['is'] + ' (değişmez)'}",
        *(["• Serbest düzeyinde izinli gönderenlerin komutları ayrıca sorulmadan otomatik çalışır."]
          if (kapsam["is_izin"] or m["is"]) == "serbest" else []),
        *([f"• Bu düzey şu diğer komut gönderenleri için de geçerlidir: {', '.join(m['diger_gonderenler'])}"]
          if m.get("diger_gonderenler") else []),
        *([f"• DİKKAT: orada iş izni olan başka cihaz var: {', '.join(m['diger_is_al'])}"] if m["diger_is_al"] else []), "",
        "Atlanacaklar:", *(f"• {x}" for x in atlanan), "",
        "Belirteç, çerez ve bot anahtarı kopyalanmaz. Onay 2 saat ve yalnız bu liste için geçerlidir."])


def kur(root: Path, hedef: str, ad: str, *, kimlik: str, port: int = 22, ajanlar: tuple = KLI, is_izin: str | None = None,
        tam: bool = True, projeler: dict | None = None,
        hesaplar: dict | None = None, giris=None, giris_engeli: str = "", kasa_uzak: str = "", yalniz_plan: bool = False,
        onay=None, yaz=print) -> dict:
    """`onay(metin) -> bool` insan onayıdır. Dönen: {"tamam", "adimlar": [...], "atlanan", "notlar"}."""
    from . import cihazyedek, senkron, uzakonay
    if not uyduonay.HEDEF_RE.fullmatch(hedef) or not uyduonay.AD_RE.fullmatch(ad) or not 0 < port < 65536:
        raise KurError("hedef kullanıcı@adres, ad ise harf/rakam olmalı")
    if set(ajanlar) - set(kutu.AJANLAR) or not ajanlar or is_izin not in (None, *isler.SEVIYELER):
        raise KurError("ajan ya da iş izni seviyesi geçersiz")
    b = cihaz.kimlik()
    if not b["tanitildi"] or b["misafir"]:
        raise KurError("önce ana cihazı tanıtın")
    kasa_uzak = kasa_uzak or cihazyedek.temiz_uzak(senkron.remote_url(root, "origin") or "")
    if not kasa_uzak:
        raise KurError("kasanın uzak deposu yok (`bellek github kur`)")
    host, tanidik = host_anahtari(hedef.split("@", 1)[1], port)
    ssh = Ssh(hedef, kimlik, port, host)
    try:
        k = json.loads(ssh.calis(KESIF, 120, ortam="python"))
        if k["cihaz"].get("id") == b["id"]:
            raise KurError("hedef bu cihazın kendisi")
        adimlar, atlanan = plan(root, k, hesaplar or {}, giris_engeli, projeler)
        izinler = proje_izinleri(projeler or {}, k["ev"])
        kapsam = {"hedef": hedef, "port": port, "ad": ad, "host": host, "ajanlar": sorted(ajanlar), "is_izin": is_izin,
                  "mevcut": mevcut_izin(k, b["id"], izinler, is_izin), "tam": tam, "onay": tam and uzakonay.ayar() is not None,
                  "projeler": izinler, "kasa": kasa_uzak, "hesaplar": hesaplar or {}, "adimlar": [a for a, _ in adimlar]}
        metin = onay_metni(hedef, port, ad, k, host, tanidik, adimlar, atlanan, kapsam, kasa_uzak)
        if yalniz_plan:
            yaz(metin)
            return {"tamam": True, "plan": True, "adimlar": [a for a, _ in adimlar], "atlanan": atlanan, "notlar": []}
        y = _durum_yolu(hedef, port)
        uyduonay.anahtar_olustur()
        d, yenilenen = kutu._json_oku(y), []
        if not onay_gecerli(d.get("onay"), kapsam):
            if onay is None or not onay(metin):
                return {"tamam": False, "red": True, "adimlar": [], "atlanan": atlanan, "notlar": []}
            yenilenen = esleme.anahtarlari_tazele(root)
            d = {**({"geri": d["geri"]} if d.get("geri") else {}), "onay": onay_yaz(kapsam)}
            kutu._json_yaz(y, d)
        kayit = cihazgeri.Kayit(y)
        kayit.ilk("no", os.urandom(8).hex())
        kayit.ilk("cihaz_yeni", not k["cihaz"].get("id"))
        kayit.yaz(host=host, uzak_bitti=False)
        if not tanidik:
            satir = _host_satiri(hedef.split("@", 1)[1], port, host)
            kayit.yaz(host_satiri=satir)
            _host_tani(satir)
        ks = Kurulum(root, ssh, k, hedef=hedef, ad=ad, kimlik=kimlik, kapsam=kapsam, hesaplar=hesaplar or {}, kasa_uzak=kasa_uzak, giris=giris, projeler=projeler, kayit=kayit)
        ks.anahtar_notu(yenilenen)
        bitis = json.loads(d["onay"]["govde"])["bitis"]
        sonuc, tamam = [], True
        for a, baslik in adimlar:
            t = time.time()
            if t >= bitis:
                neden = "Kurulum onayının süresi doldu; devam etmek için yeniden onay gerekir."
                sonuc.append({"adim": a, "tamam": False, "neden": neden})
                yaz(f"✗ {baslik}: {neden}")
                tamam = False
                break
            try:
                if a == "dogrula":
                    ks.calis(a)
                else:
                    cihazgeri.uzak(ssh, "basla", adim=a, no=kayit.v["no"])
                    try:
                        ks.calis(a)
                    finally:
                        with contextlib.suppress(KurError, ValueError):  # bağlantı koptuysa sonraki koşu ya da geri alma yapar
                            cihazgeri.uzak(ssh, "bitti")
                sonuc.append({"adim": a, "tamam": True, "sn": round(time.time() - t)})
                yaz(f"✓ {baslik} ({round(time.time() - t)} sn)")
            except (KurError, kutu.KutuError, ValueError, OSError, subprocess.SubprocessError) as e:
                neden = f"{e}" or type(e).__name__
                sonuc.append({"adim": a, "tamam": False, "neden": neden})
                yaz(f"✗ {baslik}: {neden}")
                tamam = False
                # Eşleşme tüm projelerin iznini yazar; başarısız indirme de kurulu sanılıp sonraki plandan düşmesin.
                if a.split(":")[0] not in ("giris", "paket", "ortam", "cli", "arac"):
                    break
        if tamam:
            y.unlink(missing_ok=True)  # onay tek kullanımlıktır
            with contextlib.suppress(KurError, ValueError):
                cihazgeri.uzak(ssh, "tamam")
        return {"tamam": tamam, "adimlar": sonuc, "atlanan": atlanan, "notlar": [x for x in ks.notlar if x]}
    finally:
        ssh.kapat()
