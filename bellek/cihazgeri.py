"""Yarım kalan `bellek cihaz kur`u geri alma (`cihaz kur <hedef> --geri-al`): yalnız o kurulumun ekledikleri kalkar.

- Yeni cihazda ilk adımdan önce iz alınır (`once`), her adımın değiştirdiği yollar ayrıca yazılır (`sonra`). Kurulumdan önce
  olmayan ve sonra başkasının değiştirmediği dosya silinir; önceden olan, kurulumun değiştirdiği dosya eski hâline döner.
  Arada başkası değiştirmişse dokunulmaz ve rapora yazılır.
- İzin dosyaları (`kutu.json`, `isler.json`) ve `~/.ssh/config` bütün olarak değil, eklenen kayıt düzeyinde geri alınır.
- Kasa ve proje klasörü ancak bu kurulum indirmişse ve içinde gönderilmemiş iş yoksa silinir.
- Ana cihazdaki kayıt (`geri`), eklenen depo anahtarlarını eklenmeden ÖNCE yazar: araya kesinti girse de anahtar bulunur.
- Her parça yinelenebilir. Yapılamayan parça kayıtta kalır; komut yeniden çalıştırılınca oradan sürer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from . import cihaz, kutu, uyduonay, uzakonay

# Uzak cihazda bellek paketi olmadan çalışır. `A` çağıranın verdiği sözlüktür; son satır tek JSON yazar.
UZAK = r'''
import fnmatch, hashlib, json, os, re, shutil, stat, subprocess, sys, time
from shutil import rmtree
ev = os.path.expanduser("~"); S = os.path.join(ev, ".local/state/bellek-kur"); D = S + "/durum.json"
os.environ["PATH"] = ev + "/.local/bin:" + ev + "/.opencode/bin:" + os.environ.get("PATH", "")
os.environ.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
TEK = (".claude.json", ".bashrc", ".bash_profile", ".profile", ".zshrc", ".zprofile", ".claude/settings.json", ".claude/CLAUDE.md",
       ".claude/.credentials.json", ".codex/config.toml", ".codex/hooks.json", ".codex/AGENTS.md", ".codex/auth.json",
       ".local/share/opencode/auth.json", ".gemini/antigravity-cli/antigravity-oauth-token")
KOK = (".claude/skills", ".claude/agents", ".claude/commands", ".codex/skills", ".codex/rules", ".gemini/config", ".agents",
       ".config/bellek", ".config/opencode", ".config/fish", ".config/systemd/user", ".ssh", ".local/bin")
TOPLU = {"cli:claude": [".local/share/claude"], "cli:opencode": [".opencode"], "git": [".local/share/bellek/git"], "arac": [".local/share/bellek/node"],
         "kasa": ["bellek-vault"]}
GIRIS = {"claude": ".claude/.credentials.json", "codex": ".codex/auth.json", "opencode": ".local/share/opencode/auth.json",
         "agy": ".gemini/antigravity-cli/antigravity-oauth-token"}
SIR = ("*/.credentials.json", "*/auth.json", "*oauth*", "*/id_*", "*token*")
DIZIN = ("bellek-projects", ".claude", ".codex", ".gemini", ".gemini/antigravity-cli", ".config", ".config/systemd", ".local", ".local/bin/codex-resources", ".local/share", ".local/state",
         ".local/share/bellek", ".local/state/bellek", ".local/state/bellek-servis", ".local/share/systemd", ".local/share/systemd/timers", ".local/share/opencode", ".agents/skills")
KENDI = (".local/share/bellek", ".local/state/bellek", ".local/state/bellek-servis")  # yalnız bellek yazar: içlerine kurulumla gelen her şey kalkar
BIZIM = (".config/bellek/*", ".config/systemd/user/bellek-*", ".local/bin/*")  # önceden yoksa sonradan değişse de bizimdir
IZIN = (".config/bellek/kutu.json", ".config/bellek/isler.json", ".config/bellek/kutu-yetki.json")
y = lambda p: os.path.join(ev, p)
def c(*a, **k):
    try: return subprocess.run(a, capture_output=True, text=True, timeout=k.pop("sure", 120), stdin=subprocess.DEVNULL, **k)
    except Exception: return subprocess.CompletedProcess(a, 127, "", "")  # noqa: BLE001 - uzak: yok sayılır
def oku(p):
    try:
        with open(p, encoding="utf-8") as f: return f.read()
    except (OSError, ValueError): return ""
def js(p):
    try: v = json.loads(oku(p))
    except ValueError: v = {}
    return v if isinstance(v, dict) else {}
def yaz(p, m, kip=0o600):
    os.makedirs(os.path.dirname(p), exist_ok=True); t = p + ".bellek-yeni"
    with open(t, "w", encoding="utf-8") as f: f.write(m); f.flush(); os.fsync(f.fileno())
    os.chmod(t, kip); os.replace(t, p)
def iz(p):
    try:
        s = os.lstat(p)
        if stat.S_ISLNK(s.st_mode): return "b:" + os.readlink(p)
        if not stat.S_ISREG(s.st_mode): return None
        h = hashlib.sha256()
        with open(p, "rb") as f:
            for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
        return "%o:%s" % (stat.S_IMODE(s.st_mode), h.hexdigest())
    except OSError: return None
def tara():
    o = {p: iz(y(p)) for p in TEK}
    for k in KOK:
        for d, alt, ad in os.walk(y(k)):
            alt[:] = [x for x in alt if x not in ("node_modules", "__pycache__", ".git")]
            for x in ad + [z for z in alt if os.path.islink(os.path.join(d, z))]:
                if not x.endswith((".pyc", ".bellek-yeni", ".lock", ".kilit")): o[os.path.relpath(os.path.join(d, x), ev)] = iz(os.path.join(d, x))
    return {p: v for p, v in o.items() if v}
def agac(d):
    h = hashlib.sha256()
    for k, alt, ad in os.walk(d):
        alt[:] = sorted(x for x in alt if x != "__pycache__")
        for x in sorted(ad): h.update((os.path.relpath(os.path.join(k, x), d) + "\0" + str(iz(os.path.join(k, x))) + "\n").encode())
    return h.hexdigest()
def toplu(a):
    n, _, x = a.partition(":")
    return TOPLU.get(a, []) + (["bellek-projects/" + x] if n in ("proje", "paket") else [])
sir = lambda p: any(fnmatch.fnmatch("/" + p, s) for s in SIR)
kopya = lambda p, k="once": "%s/%s/%s" % (S, k, hashlib.sha256(p.encode()).hexdigest()[:24])
def kopyala(p, k):
    os.makedirs(S + "/" + k, exist_ok=True)
    if not sir(p) and os.path.isfile(y(p)) and not os.path.islink(y(p)) and os.path.getsize(y(p)) < 1 << 22: shutil.copy2(y(p), kopya(p, k))
def sakla(d): yaz(D, json.dumps(d))
def bilinen(d, p): return d["sonra"][p] if p in d["sonra"] else d["once"].get(p)
def degisen(d, s):
    for p in set(s) | set(d["once"]) | set(d["sonra"]):
        if s.get(p) != bilinen(d, p):
            d["sonra"][p] = s.get(p)
            if p not in d["karisik"] and p not in d["yapan"]: d["yapan"].append(p)
def isle(d):
    """Açık adımın değiştirdiklerini ona yazar (adım kesildiyse sonraki çağrı yapar)."""
    if not d.get("acik"): return
    s = tara()
    degisen(d, s)
    for p in toplu(d["acik"]):
        if os.path.isdir(y(p)) and not os.path.isdir(y(p) + "/.git"): d["agac"][p] = agac(y(p))
    if d["acik"] == "esles":
        for p in IZIN: kopyala(p, "sonra")
    d["acik"] = None
def basla(a):
    d = js(D)
    if d and d.get("no") != A.get("no"): rmtree(S, True); d = {}  # biten eski kurulumun kalan izi yeni kurulumun değildir
    if not d:
        os.makedirs(S, mode=0o700, exist_ok=True); os.chmod(S, 0o700); s = tara()
        for p in s: kopyala(p, "once")
        d = {"no": A.get("no"), "once": s, "sonra": {}, "karisik": [], "yapan": [], "agac": {}, "toplu": {}, "url": {}, "adimlar": [], "acik": None,
             "dizin": [k for k in {os.path.dirname(p) for p in s} | set(KOK) | set(DIZIN) if os.path.isdir(y(k))],
             "kendi": {k: os.listdir(y(k)) for k in KENDI if os.path.isdir(y(k))},
             "linger": c("loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value").stdout.strip()}
    if d.get("acik"): isle(d)
    else:
        s = tara()
        d["karisik"] = sorted(set(d["karisik"]) | {p for p in set(s) | set(d["once"]) | set(d["sonra"]) if s.get(p) != bilinen(d, p)})
        for p in d["karisik"]:
            if s.get(p) != bilinen(d, p): d["sonra"][p] = s.get(p)
    for p in toplu(a):
        d["toplu"].setdefault(p, os.path.lexists(y(p)))
        if d["toplu"][p] and p not in d["url"]: d["url"][p] = c("git", "-C", y(p), "remote", "get-url", "origin").stdout.strip()
    if a not in d["adimlar"]: d["adimlar"].append(a)
    d["acik"] = a; sakla(d)
def temiz(p):
    """Klasörde gönderilmemiş iş var mı? Yoksa None, varsa nedeni."""
    g = lambda *a: c("git", "-C", y(p), *a, sure=300)
    if p == "bellek-vault":
        c("./bellek", "sync", cwd=y(p), sure=600)
    s = g("status", "--porcelain")
    if s.returncode: return "git durumu okunamadı"
    if [x for x in s.stdout.splitlines() if p != "bellek-vault" or not re.match(r"...?(log/|\.index/|\.locks/)", x)]: return "kaydedilmemiş değişiklik var"
    if g("stash", "list").stdout.strip(): return "saklanmış (stash) iş var"
    if len(g("worktree", "list", "--porcelain").stdout.split("\n\n")) > 2: return "ek çalışma klasörü var"
    # Kasada makinenin kendi sayaç commit'leri iş sayılmaz; projede boş commit de iştir.
    r = g("log", "--branches", "--tags", "HEAD", "--not", "--remotes", *(["-m", "--name-only", "--format="] if p == "bellek-vault" else ["--format=%H"]))
    if r.returncode: return "git geçmişi okunamadı"
    if [x for x in r.stdout.splitlines() if x and not (p == "bellek-vault" and x.startswith("log/counters-"))]: return "gönderilmemiş iş var"
    return None
def geri():
    d = js(D); kalan, silinen = [], []
    if not d or d.get("no") != A.get("no"): return {"yok": True, "kalan": [], "silinen": []}
    isle(d); sakla(d)
    s = tara()
    d["karisik"] = sorted(set(d["karisik"]) | {p for p in set(s) | set(d["once"]) | set(d["sonra"]) if s.get(p) != bilinen(d, p)})
    for p in d["karisik"]: d["sonra"][p] = s.get(p)
    once, cope = d["once"], S + "/geri-alinan"
    # eşleşmeden önce kesildiyse kimliği yalnız bu cihaz bilir; kasadaki cihaz kaydı onunla kapatılır
    kim = js(y(".config/bellek/cihaz.json")).get("id") if ".config/bellek/cihaz.json" not in once else None
    def sil(p):
        if not sir(p) and os.path.isfile(y(p)) and not os.path.islink(y(p)): kopyala(p, "geri-alinan")
        try: os.unlink(y(p)); silinen.append(p)
        except OSError: pass
        k = os.path.dirname(p)
        while k and k not in d["dizin"]:
            try: os.rmdir(y(k))
            except OSError: break
            k = os.path.dirname(k)
    # 1) izinler: yalnız eklenen kayıtlar
    ana, e, n = A.get("ana"), js(kopya(IZIN[0])), js(y(IZIN[0]))
    son = js(kopya(IZIN[0], "sonra")) or n
    if n and "esles" in d["adimlar"]:
        for b in ("esler", "projeler"):
            for x, v in list((n.get(b) or {}).items()):
                o = (e.get(b) or {}).get(x)
                if v != o and v == (son.get(b) or {}).get(x) and (b == "projeler" or x == ana):
                    if o is None: del n[b][x]
                    else: n[b][x] = o
        if n.get("ajanlar") == son.get("ajanlar"): n["ajanlar"] = e.get("ajanlar") or []
        if IZIN[0] in once or n.get("esler") or n.get("projeler"): kopyala(IZIN[0], "geri-alinan"); yaz(y(IZIN[0]), json.dumps(n, ensure_ascii=False, sort_keys=True))
        else: sil(IZIN[0])
        silinen.append("iş izinleri")
    e, n = js(kopya(IZIN[1])), js(y(IZIN[1]))
    son = js(kopya(IZIN[1], "sonra")) or n
    if n and "esles" in d["adimlar"] and n != e:
        if n.get("seviye") == son.get("seviye"): n["seviye"] = e.get("seviye") or "kapali"
        if ana not in (e.get("gonderenler") or []): n["gonderenler"] = [x for x in n.get("gonderenler") or [] if x != ana]
        if IZIN[1] in once or n.get("gonderenler"): yaz(y(IZIN[1]), json.dumps(n, ensure_ascii=False, sort_keys=True))
        else: sil(IZIN[1])
    e, n = js(kopya(IZIN[2])), js(y(IZIN[2]))
    if n and n != e and "esles" in d["adimlar"]:
        if e: e["sira"] = max(int(e.get("sira") or 0), int(n.get("sira") or 0)); yaz(y(IZIN[2]), json.dumps(e))
        else: sil(IZIN[2])
    # 2) bu kurulumun açtığı servisler
    birim = [os.path.basename(p) for p in tara() if fnmatch.fnmatch(p, ".config/systemd/user/bellek-*") and p not in once]
    if birim: c("systemctl", "--user", "disable", "--now", *birim)
    # 3) kasa. Kancaları `install --uninstall` ile kaldırma: o dosyalar ortaktır, silinmeleri ana cihaza da giderdi
    if d["toplu"].get("bellek-vault") is False and os.path.isdir(y("bellek-vault")):
        neden = temiz("bellek-vault")
        if neden: kalan.append("~/bellek-vault: " + neden)
        else: rmtree(y("bellek-vault"), True); silinen.append("~/bellek-vault")
    rmtree(y(".bellek-vault.kur"), True)
    # 4) projeler ve ek paket
    for p, vardi in d["toplu"].items():
        if not p.startswith("bellek-projects/"): continue
        rmtree(y(p) + ".kur", True)
        if vardi:
            u = c("git", "-C", y(p), "remote", "get-url", "origin").stdout.strip()
            if u != d["url"].get(p) and "@github.com-" + os.path.basename(p) + ":" in u: c("git", "-C", y(p), "remote", "set-url", "origin", d["url"][p])
        elif os.path.isdir(y(p)):
            neden = temiz(p) if os.path.isdir(y(p) + "/.git") else (None if agac(y(p)) == d["agac"].get(p) else "içerik sonradan değişmiş")
            if neden: kalan.append("~/%s: %s" % (p, neden))
            else: rmtree(y(p), True); silinen.append("~/" + p)
    # 5) ssh ayarı: yalnız eklenen bölümler
    a = oku(y(".ssh/config")); o = oku(kopya(".ssh/config"))
    for b in re.findall(r"\n# bellek: \S+\nHost \S+\n  HostName github\.com\n  IdentityFile [^\n]+\n  IdentitiesOnly yes\n", a):
        if b not in o: a = a.replace(b, "", 1)
    if a != oku(y(".ssh/config")):
        if a.strip() or ".ssh/config" in once: yaz(y(".ssh/config"), a, stat.S_IMODE(os.stat(y(".ssh/config")).st_mode))
        else: sil(".ssh/config")
    # 6) öteki dosyalar
    s, girisler = tara(), {GIRIS[x[6:]] for x in d["adimlar"] if x.startswith("giris:")}
    for p in sorted(set(s) | set(once)):
        if p in IZIN or p == ".ssh/config" or s.get(p) == once.get(p): continue
        if p in GIRIS.values() and p not in girisler: continue  # oturumu bu kurulum açmadı
        if p not in d["yapan"]: continue
        if p not in once:
            if p in girisler or p not in d["karisik"] or any(fnmatch.fnmatch(p, b) for b in BIZIM): sil(p)
            else: kalan.append("~/%s: kurulum ekledi, sonra başkası değiştirdi" % p)
        else:
            if p in d["karisik"] or not (os.path.exists(kopya(p)) or once[p].startswith("b:")): kalan.append("~/%s: kurulumdan sonra başkası da değiştirdi" % p)
            else:
                if os.path.lexists(y(p)): kopyala(p, "geri-alinan")
                if once[p].startswith("b:"):
                    if os.path.lexists(y(p)): os.unlink(y(p))
                    os.symlink(once[p][2:], y(p))
                else: shutil.copy2(kopya(p), y(p) + ".bellek-yeni"); os.replace(y(p) + ".bellek-yeni", y(p))
                silinen.append("~/%s (eski hâline döndü)" % p)
    # 7) program klasörleri en sonda: yukarısı git kullanır
    for p, vardi in d["toplu"].items():
        if not vardi and not p.startswith(("bellek-projects/", "bellek-vault")) and os.path.isdir(y(p)): rmtree(y(p), True); silinen.append("~/" + p)
    for k in KENDI:
        for x in sorted(set(os.listdir(y(k)) if os.path.isdir(y(k)) else ()) - set(d["kendi"].get(k, ()))):
            if os.path.isdir(y(k + "/" + x)) and not os.path.islink(y(k + "/" + x)): rmtree(y(k + "/" + x), True)
            else: os.unlink(y(k + "/" + x))
    if ".config/bellek" not in d["dizin"] and os.path.isdir(y(".config/bellek")):
        for x in os.listdir(y(".config/bellek")):
            if x.endswith((".kilit", ".lock")): os.unlink(y(".config/bellek/" + x))
    for b in birim:
        try: os.unlink(y(".local/share/systemd/timers/stamp-" + b))
        except OSError: pass
    for p in sorted(set(DIZIN) | set(KOK), key=len, reverse=True):
        if p not in d["dizin"]:
            try: os.rmdir(y(p))
            except OSError: pass
    if birim: c("systemctl", "--user", "daemon-reload")
    if d["linger"] == "no" and {"bellek", "servis"} & set(d["adimlar"]): c("loginctl", "disable-linger")
    son = os.path.join(ev, ".local/state/bellek-kur-geri-alinan-%d" % time.time())
    if os.path.isdir(cope): os.rename(cope, son); kalan.append("silinen küçük dosyaların kopyası: " + son)
    rmtree(S, True)
    veri = [p for p in (".claude", ".codex", ".gemini", ".local/share/opencode") if p not in d["dizin"] and os.path.isdir(y(p))]
    if veri: kalan.append("programların kendi çalışma verisine (oturum, günlük) dokunulmadı: " + ", ".join("~/" + p for p in veri))
    return {"kalan": kalan, "silinen": silinen, "cihaz": kim}
o = {}
if A["ne"] == "basla": basla(A["adim"])
elif A["ne"] == "bitti":
    d = js(D); isle(d) if d else None; sakla(d) if d else None
elif A["ne"] == "tamam": rmtree(S, True)
elif A["ne"] == "geri": o = geri()
print(json.dumps(o))
'''


def uzak(ssh, ne: str, zaman: int = 300, **a) -> dict:
    return json.loads(ssh.calis(f"import json\nA = json.loads({json.dumps({'ne': ne, **a})!r})\n{UZAK}", zaman, ortam="python").strip().splitlines()[-1])


class Kayit:
    """Kurulumun ana cihazdaki değişiklikleri; `yol` verilirse her ekleme diske yazılır (onayla aynı dosya)."""

    def __init__(self, yol: Path | None = None):
        self.yol = yol
        self.v: dict = (kutu._json_oku(yol).get("geri") if yol else None) or {}

    def yaz(self, **k) -> None:
        self.v.update(k)
        if self.yol:
            kutu._json_yaz(self.yol, {**kutu._json_oku(self.yol), "geri": self.v})

    def ilk(self, ad: str, deger) -> None:
        """Yalnız ilk değer: yinelenen adım, kendi yazdığını "önceki hâl" sanmasın."""
        if ad not in self.v:
            self.yaz(**{ad: deger})

    def depo(self, depo: str, acik: str) -> None:
        x = {"depo": depo, "acik": acik}
        if x not in self.v.get("depolar", []):
            self.yaz(depolar=[*self.v.get("depolar", []), x])


def metin(hedef: str, g: dict) -> str:
    return "\n".join([
        f"{hedef} cihazındaki yarım kurulum geri alınsın mı?", "", "Yalnız o kurulumun ekledikleri kaldırılır:",
        "• Bu cihaza verilen iş, proje ve onay izinleri", "• Kurulumun indirdiği kasa, projeler ve programlar; açtığı servis ve hesap girişleri",
        *([f"• GitHub'daki depo anahtarları: {', '.join(x['depo'] for x in g['depolar'])}"] if g.get("depolar") else []),
        "• Bu cihazdaki eşleşme kaydı", "", "Gönderilmemiş iş bulunan klasörlere ve sonradan sizin değiştirdiğiniz dosyalara dokunulmaz; bunlar raporda yazılır."])


def _anahtarlari_sil(depolar: list, gh) -> tuple[list, list[str]]:
    kalan, notlar = [], []
    for x in depolar:
        r = gh("api", f"repos/{x['depo']}/keys", "--paginate", "--jq", ".[] | [.id, .key] | @json")
        try:
            if r.returncode:
                raise ValueError
            idler = [int(i) for i, a in map(json.loads, r.stdout.splitlines()) if " ".join(a.split()[:2]) == x["acik"]]
        except (ValueError, TypeError):
            idler = None
        if idler is None or any(gh("api", "-X", "DELETE", f"repos/{x['depo']}/keys/{i}").returncode for i in idler):
            kalan.append(x)
            notlar.append(f"{x['depo']}: depo anahtarı GitHub'dan silinemedi")
    return kalan, notlar


def _ana(root: Path, g: dict) -> None:
    """Ana cihazdaki eşleşme kaydı, uydu kaydı, açılan servisler ve tanınan host satırı."""
    from . import cihazkur, gece
    cid = g.get("cihaz")
    if cid:
        v = kutu.izin_oku()
        if v["esler"].get(cid) == g.get("es_sonra"):
            v["esler"].pop(cid, None)
            if g.get("es_once"):
                v["esler"][cid] = g["es_once"]
            kutu.izin_yaz(v)
        if "uydu_once" in g:
            uyduonay.uydu_sil(cid)
            if g["uydu_once"]:
                uyduonay.uydu_yaz(g["uydu_once"])
            y = gece.systemd_user_dir() / cihazkur.ROLE_ADI
            if g.get("role_yeni") and not uyduonay.uydular():
                cihazkur.role_kaldir()
            elif y.exists():
                cihazkur.role_servisi(root)
        if g.get("kutu_yeni") and not v["esler"]:
            kutu.servis_kaldir()
    if g.get("host_satiri"):
        y = Path.home() / ".ssh" / "known_hosts"
        m = y.read_text(encoding="utf-8", errors="surrogateescape")
        if g["host_satiri"] in m:
            t = y.with_name(".known_hosts.bellek-yeni")
            t.write_text(m.replace(g["host_satiri"], "", 1), encoding="utf-8", errors="surrogateescape", newline="\n")
            t.chmod(y.stat().st_mode & 0o777)
            t.replace(y)


def geri_al(root: Path, hedef: str, *, kimlik: str, port: int = 22, onay=None, yaz=print) -> dict:
    """Dönen: {"tamam", "kalan": [...], "cikar": kaydı kapatılacak cihaz kimliği | None}."""
    from . import cihazkur
    y = cihazkur._durum_yolu(hedef, port)
    kay = Kayit(y)
    g = kay.v
    if not g:
        raise cihazkur.KurError("bu cihaz için geri alınacak yarım kurulum yok")
    if onay is None or not onay(metin(hedef, g)):
        return {"tamam": False, "red": True, "kalan": [], "cikar": None}
    kalan: list[str] = []
    ssh, uzak_kaldi = None, not g.get("uzak_bitti")
    if uzak_kaldi:
        try:
            host, _ = cihazkur.host_anahtari(hedef.split("@", 1)[1], port)
            if host != g["host"]:
                raise cihazkur.KurError("host anahtarı kurulumdakiyle aynı değil")
            ssh = cihazkur.Ssh(hedef, kimlik, port, host)
            r = uzak(ssh, "geri", 1800, ana=cihaz.kimlik()["id"], no=g.get("no"))
            for x in r["silinen"]:
                yaz(f"✓ {hedef}: {x}")
            kalan += r["kalan"]
            kay.yaz(uzak_bitti=True, **({"tanitilan": r["cihaz"]} if r.get("cihaz") else {}))
            uzak_kaldi = False
        except (kutu.KutuError, OSError, ValueError, subprocess.SubprocessError) as e:
            kalan.append(f"{hedef} üzerindekiler kaldırılamadı: {e}")
        finally:
            if ssh:
                ssh.kapat()
    # Uzağa ulaşılamasa da yetki buradan kesilir: eşleşme ve depo anahtarları kalkar.
    ana_kaldi = False
    try:
        _ana(root, g)
        yaz("✓ bu cihazdaki eşleşme kaydı")
    except (kutu.KutuError, uzakonay.UzakOnayError, OSError) as e:
        ana_kaldi = True
        kalan.append(f"bu cihazdaki kayıt: {e}")
    depolar, notlar = _anahtarlari_sil(g.get("depolar", []), cihazkur._gh)
    if g.get("depolar") and not depolar:
        yaz("✓ GitHub depo anahtarları")
    kalan += notlar
    tamam = not (uzak_kaldi or ana_kaldi or depolar)
    if tamam:
        y.unlink(missing_ok=True)
    else:
        kay.yaz(depolar=depolar)
        d = kutu._json_oku(y)
        d.pop("onay", None)  # yarım geri almadan sonra eski kurulum onayı kullanılamaz
        kutu._json_yaz(y, d)
    return {"tamam": tamam, "kalan": kalan, "cikar": g.get("cihaz") or g.get("tanitilan") if g.get("cihaz_yeni") and not uzak_kaldi else None}
