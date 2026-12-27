"""CLI hesaplarına resmî giriş (S-200): yeni cihazda bekleyen giriş komutunun sayfası ANA cihazın tarayıcısında açılır,
kullanıcının zaten açık hesabı seçilir, tek kullanımlık kod yeni cihaza iletilir. Belirteç ve çerez kopyalanmaz.

Yalnız `cihaz kur` onayından sonra çalışır. `karar` saf bir tablodur, ajan muhakemesi yoktur: resmî giriş adresleri
dışında hiçbir şeye dokunmaz; parola, doğrulama, ödeme, başka hesap ya da tanınmayan ekranda o hesabı bırakır.
Ekran AT-SPI ile okunur (Firefox tabanlı tarayıcı); yoksa bütün girişler nedeniyle atlanır."""

from __future__ import annotations

import json
import os
import re
import select
import shlex
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import kutu

SURE_SN, SAYFA_SN = 240.0, 45.0
KOMUT = {"claude": "claude auth login --claudeai", "codex": "codex login --device-auth",
         "opencode": "opencode auth login opencode --method device", "agy": "agy login --no-browser"}
GOOGLE = ("accounts.google.com", ("/",))
IZINLI = {"claude": {"claude.ai": ("/oauth/", "/login", "/cai/oauth/"), "platform.claude.com": ("/oauth/",),
                     "console.anthropic.com": ("/oauth/",)},
          "codex": {"auth.openai.com": ("/",)},
          "opencode": {"opencode.ai": ("/console/device", "/console/login", "/auth"), "auth.opencode.ai": ("/",)},
          "agy": {"antigravity.google": ("/",)}}
DUR = ("/challenge/", "/password", "/mfa", "/two-factor", "/2fa", "/billing", "/checkout", "/signup", "/create-account")
ODEME = ("ödeme", "payment", "satın", "upgrade", "yükselt", "subscribe", "billing", "buy ")
GOOGLE_ILE = ("google ile devam et", "continue with google")
# Sayfa sonundaki tek düğme; sıra önemlidir. "Allow/İzin ver" bilerek yok: yeni yetki isteyen ekran tanınmaz sayılır.
ILERI = {"accounts.google.com": ("oturum açın", "sign in", "devam", "devam et", "continue"),
         "claude.ai": (*GOOGLE_ILE, "devam et", "continue", "yetkilendir", "authorize"),
         "auth.openai.com": ("devam et", "continue"),
         "opencode.ai": (*GOOGLE_ILE, "yeniden oturum aç", "sign in again", "devam et", "continue", "onayla", "approve"),
         "auth.opencode.ai": (*GOOGLE_ILE, "devam et", "continue", "onayla", "approve")}
EPOSTA = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


class GirisError(kutu.KutuError):
    pass


def adres_izinli(x: str, url: str) -> bool:
    try:
        p = urlsplit(url)
        port = p.port
    except ValueError:
        return False
    yol, izin = unquote(p.path) or "/", {**IZINLI[x], GOOGLE[0]: GOOGLE[1]}
    return (p.scheme == "https" and port is None and not p.username and p.hostname in izin and ".." not in yol
            and any(yol.startswith(o) for o in izin[p.hostname]))


def karar(x: str, eposta: str, kod: str, s: dict) -> tuple:
    """Sayfa → ("bekle",) | ("tikla", no) | ("yaz", [(no, metin)…]) | ("kod", değer) | ("dur", neden).
    `s`: {"url", "metin": [...], "parola": bool, "ogeler": [{"tur": "tikla"|"yaz", "ad", "dolu"}]}."""
    if not adres_izinli(x, s["url"]):
        return ("bekle",)  # kullanıcının başka sekmesi önde olabilir: dokunma, süre dolunca bırak
    p = urlsplit(s["url"])
    yol, q = unquote(p.path).lower(), parse_qs(p.query)
    if s["parola"] or any(d in yol for d in DUR):
        return "dur", "parola ya da ek doğrulama istedi"
    if x == "claude" and yol.endswith("/code/callback") and len(q.get("code", [])) == 1 and len(q.get("state", [])) == 1:
        return "kod", f"{q['code'][0]}#{q['state'][0]}"
    if x == "agy" and "callback" in yol and len(q.get("code", [])) == 1:
        return "kod", q["code"][0]
    if "error" in q:
        return "dur", "giriş sayfası hata verdi"
    tik = [(n, o["ad"].strip().casefold()) for n, o in enumerate(s["ogeler"]) if o["tur"] == "tikla"]
    hesap = [n for n, ad in tik if eposta.casefold() in EPOSTA.findall(ad)]
    if "accountchooser" in yol or "choose-an-account" in yol or "select-account" in yol or (p.hostname != "claude.ai" and hesap):
        return ("tikla", hesap[0]) if hesap else (("dur", "beklenen hesap listede yok") if tik else ("bekle",))
    gorunen = {e.casefold().rstrip(".") for m in s["metin"] for e in EPOSTA.findall(m)}
    if gorunen and eposta.casefold() not in gorunen:
        return "dur", "tarayıcıda başka hesap açık"
    alan = [(n, o) for n, o in enumerate(s["ogeler"]) if o["tur"] == "yaz"]
    if alan:
        sade = kod.replace("-", "")
        if not kod or p.hostname not in ("auth.openai.com", "opencode.ai", "auth.opencode.ai"):
            return "dur", "bilgi girişi isteyen, tanınmayan ekran"
        if not any(o["dolu"] for _, o in alan):
            if len(alan) == 1:
                return "yaz", [(alan[0][0], kod)]
            return ("yaz", list(zip([n for n, _ in alan], sade))) if len(alan) == len(sade) else ("dur", "kod alanı tanınmadı")
        if not all(o["dolu"] for _, o in alan):
            return "dur", "kod alanı yarım kaldı"
    onay = ("onayla", "approve")
    for ad in ILERI.get(p.hostname, ()):
        for n, a in tik:
            if a == ad and not any(o in a for o in ODEME):
                if ad in onay and kod and kod not in " ".join(s["metin"]) and kod.replace("-", "") not in "".join(s["metin"]):
                    return "dur", "sayfadaki kod cihazın koduyla aynı değil"
                return "tikla", n
    return ("bekle",)


def cikti_coz(x: str, ham: str) -> tuple[str, str]:
    """Giriş komutunun ekranı → (adres, cihaz kodu)."""
    t = re.sub(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]", "", ham)
    url = next((u for u in re.findall(r"(https://[^\s<>\"\x1b]+)(?=\s)", t) if adres_izinli(x, u)), "")
    m = re.search(r"(?<![A-Za-z0-9-])[A-Z0-9]{4}-[A-Z0-9]{4,5}(?![A-Za-z0-9-])", t) if x in ("codex", "opencode") else None
    return url, m[0] if m else ""


# ---------------------------------------------------------------- ekran (AT-SPI)

AX, KOK = "org.a11y.atspi.", "/org/a11y/atspi/accessible/root"
DUGME, PAROLA, YAZI, BELGE = {43, 88, 7, 44, 62, 32, 35}, 40, {61, 79}, 95
TARAYICI = ("zen-bin", "zen", "firefox", "firefox-bin", "firefox-esr", "librewolf")


class Ekran:
    def __init__(self):
        import dbus
        self.dbus = dbus
        b = dbus.SessionBus()
        adres = b.get_object("org.a11y.Bus", "/org/a11y/bus").GetAddress(dbus_interface="org.a11y.Bus")
        self.b = dbus.bus.BusConnection(str(adres))
        self.eski: set = set()

    def onceki_sayfalari_yoksay(self) -> None:
        """Eski girişten kalan sekmedeki kod ya da hesap bu girişe karışmasın."""
        self.eski = {(str(b[0]), str(b[1])) for b in self._belgeler()}

    def _c(self, sahip, yol, arayuz, m, *a):
        return self.b.get_object(sahip, yol, introspect=False).get_dbus_method(m, AX + arayuz)(*a, timeout=5)

    def _p(self, sahip, yol, arayuz, ad):
        return self.b.get_object(sahip, yol, introspect=False).get_dbus_method("Get", "org.freedesktop.DBus.Properties")(
            AX + arayuz, ad, timeout=5)

    def _bit(self, s, y) -> int:
        return int(self._c(s, y, "Accessible", "GetState")[0])

    def _belgeler(self) -> list:
        out = []
        for sahip, kok in self._c(AX + "Registry", KOK, "Accessible", "GetChildren"):
            try:
                pid = int(self.b.get_object("org.freedesktop.DBus", "/org/freedesktop/DBus", introspect=False)
                          .GetConnectionUnixProcessID(sahip, dbus_interface="org.freedesktop.DBus"))
                if Path(f"/proc/{pid}/exe").resolve().name not in TARAYICI:
                    continue
                yigin, n = [kok], 0
                while yigin and n < 1500:
                    y, n = yigin.pop(), n + 1
                    if int(self._c(sahip, y, "Accessible", "GetRole")) == BELGE:
                        if self._bit(sahip, y) & (1 << 25):
                            out.append((sahip, y, str(self._c(sahip, y, "Document", "GetAttributes").get("DocURL", "")), pid))
                        continue
                    yigin += [c[1] for c in self._c(sahip, y, "Accessible", "GetChildren")]
            except (self.dbus.DBusException, OSError):
                continue
        return out

    def oku(self, x: str) -> dict | None:
        """Görünen TEK resmî giriş sayfası. Birden çoksa yalnız Google penceresi + onu açan sayfa ikilisi kabul edilir."""
        d = [b for b in self._belgeler() if adres_izinli(x, b[2]) and (str(b[0]), str(b[1])) not in self.eski]
        if len(d) == 2:
            d = [b for b in d if urlsplit(b[2]).hostname == GOOGLE[0]]
        if len(d) != 1:
            return None
        sahip, belge, url, pid = d[0]
        s = {"url": url, "metin": [], "parola": False, "ogeler": [], "yer": [], "sahip": sahip, "pid": pid}
        yigin, n = [belge], 0
        try:
            while yigin and n < 2500:
                y, n = yigin.pop(), n + 1
                rol, bit = int(self._c(sahip, y, "Accessible", "GetRole")), self._bit(sahip, y)
                gorunur, ad = bit & (1 << 25) and bit & (1 << 30), str(self._p(sahip, y, "Accessible", "Name"))
                s["parola"] = s["parola"] or bool(rol == PAROLA and gorunur)
                if ad and (not s["metin"] or s["metin"][-1] != ad):
                    s["metin"].append(ad)
                # Claude'un yetki düğmesi kaydırma alanının altında kalabiliyor: etkinse görünür sayılır.
                if rol == 43 and ad in ("Yetkilendir", "Authorize") and bit & (1 << 30):
                    gorunur = True
                if bit & (1 << 7) and rol in YAZI:
                    if gorunur:
                        s["ogeler"].append({"tur": "yaz", "ad": ad, "dolu": int(self._p(sahip, y, "Text", "CharacterCount")) > 0})
                        s["yer"].append(y)
                    continue
                if gorunur and bit & (1 << 8) and rol != BELGE and (rol in DUGME or bit & (1 << 11)):
                    s["ogeler"].append({"tur": "tikla", "ad": ad})
                    s["yer"].append(y)
                yigin += reversed([c[1] for c in self._c(sahip, y, "Accessible", "GetChildren")])
        except self.dbus.DBusException:
            return None  # sayfa değişirken okundu
        return s

    def _ayni(self, x: str, s: dict) -> None:
        y = self.oku(x)
        if y is None or (y["url"], y["yer"], y["sahip"]) != (s["url"], s["yer"], s["sahip"]):
            raise BlockingIOError  # sayfa değişti: yeniden okunup karar verilir

    def tikla(self, x: str, s: dict, n: int) -> None:
        self._ayni(x, s)
        self._one_al(s["pid"])
        self._c(s["sahip"], s["yer"][n], "Action", "DoAction", self.dbus.Int32(0))

    def yaz(self, x: str, s: dict, parcalar: list) -> None:
        self._ayni(x, s)
        for n, m in parcalar:
            self._c(s["sahip"], s["yer"][n], "EditableText", "InsertText", self.dbus.Int32(0), m, self.dbus.Int32(len(m)))

    def _one_al(self, pid: int) -> None:
        """KDE: pencere öne gelmeden bazı düğmeler `busy` kalıyor. Başka masaüstünde sessizce atlanır."""
        b, ad = self.dbus.SessionBus(), f"bellek-giris-{os.getpid()}"
        with tempfile.NamedTemporaryFile("w", suffix=".js") as f:
            f.write(f"for (const w of workspace.windowList()) if (w.pid === {pid}) workspace.activeWindow = w;")
            f.flush()
            try:
                k = b.get_object("org.kde.KWin", "/Scripting", introspect=False)
                n = k.loadScript(f.name, ad, dbus_interface="org.kde.kwin.Scripting")
                b.get_object("org.kde.KWin", f"/Scripting/Script{n}", introspect=False).run(dbus_interface="org.kde.kwin.Script")
                time.sleep(0.3)
                k.unloadScript(ad, dbus_interface="org.kde.kwin.Scripting")
            except self.dbus.DBusException:
                pass

    def kilitli(self) -> bool:
        try:
            return bool(self.dbus.SessionBus().get_object("org.freedesktop.ScreenSaver", "/ScreenSaver", introspect=False)
                        .GetActive(dbus_interface="org.freedesktop.ScreenSaver"))
        except self.dbus.DBusException:
            return False


def _ekran_var() -> bool:
    """Bot ve ajan oturumunun ortamında DISPLAY olmayabilir; sayfayı kullanıcı yöneticisi (`systemd-run`) açar, ona sorulur."""
    try:
        r = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return bool(re.search(r"^(?:WAYLAND_)?DISPLAY=.", r.stdout, re.M))


def engel() -> str:
    """Girişlerin neden yapılamayacağı; yapılabiliyorsa boş."""
    if sys.platform != "linux" or not _ekran_var():
        return "ana cihazda açık ekran oturumu yok"
    try:
        e = Ekran()
    except ImportError:
        return "ana cihazda python dbus paketi yok"
    except Exception:  # noqa: BLE001 - D-Bus istisna türü pakete bağlı
        return "ana cihazda erişilebilirlik servisi yok"
    return "ana cihazın ekranı kilitli" if e.kilitli() else ""


def hesaplar() -> dict[str, str]:
    """Ana cihazda girişli hesapların e-postası. codex adres yazmaz: claude'unki varsayılır (`--hesap` değiştirir)."""
    def c(*a):
        try:
            return json.loads(subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL).stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}
    v = c("claude", "auth", "status", "--json")
    try:
        ag = subprocess.run(["agy", "login", "--status"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        agy = next(iter(EPOSTA.findall(ag.stdout)), "") if ag.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        agy = ""
    ana = v.get("email") if isinstance(v, dict) and EPOSTA.fullmatch(str(v.get("email"))) else ""
    o = c("opencode", "api", "GET", "/api/credential")
    o = o if isinstance(o, list) else o.get("data") or []
    oc = {str((((m.get("value") or {}).get("metadata")) or {}).get("email") or "").lower() for m in o if m.get("integrationID") == "opencode"} - {""}
    return {k: e for k, e in {"claude": ana, "codex": ana, "agy": agy or ana, "opencode": oc.pop() if len(oc) == 1 else ""}.items() if e}


# ---------------------------------------------------------------- akış


def yurut(x: str, eposta: str, p, ekran, ac, saat=time.monotonic, uyu=time.sleep) -> None:
    """`p`: giriş komutunun süreci (stdin/stdout boru). Bitince döner; sorun varsa GirisError (değer içermez)."""
    ham, url, kod, son, gorulen, sayac, verildi = "", "", "", saat() + SURE_SN, saat(), {}, False
    while saat() < son:
        if select.select([p.stdout], [], [], 0 if url else 1)[0]:
            b = os.read(p.stdout.fileno(), 65536)
            if not b:
                if p.wait(30) == 0:
                    return
                raise GirisError("giriş komutu hata verdi")
            ham = (ham + b.decode("utf-8", "replace"))[-65536:]
        if not url:
            url, kod = cikti_coz(x, ham)
            if x in ("codex", "opencode") and not kod:
                url = ""
            if url:
                ac(url)
                gorulen = saat()
            continue
        s = None if verildi else ekran.oku(x)
        k = karar(x, eposta, kod, s) if s else ("bekle",)
        if k[0] == "dur":
            raise GirisError(k[1])
        if k[0] == "bekle":
            if not verildi and saat() - gorulen > SAYFA_SN and not (kod and sayac):
                raise GirisError("tanınan bir giriş ekranı gelmedi")
            uyu(1)
            continue
        gorulen = saat()
        if k[0] == "kod":
            if not k[1].isprintable() or " " in k[1]:
                raise GirisError("dönüş kodu tanınmadı")
            p.stdin.write(k[1].encode() + b"\r")
            p.stdin.flush()
            verildi = True
            continue
        iz = (k[0], urlsplit(s["url"]).path, s["ogeler"][k[1]]["ad"] if k[0] == "tikla" else "")
        sayac[iz] = sayac.get(iz, 0) + 1
        if sayac[iz] > 3:
            raise GirisError("aynı ekranda ilerlenemedi")
        try:
            ekran.tikla(x, s, k[1]) if k[0] == "tikla" else ekran.yaz(x, s, k[1])
        except BlockingIOError:
            pass
        uyu(2)
    raise GirisError("süre doldu")


def gir(x: str, eposta: str, ssh) -> None:
    ekran = Ekran()
    if ekran.kilitli():
        raise GirisError("ana cihazın ekranı kilitli")
    ekran.onceki_sayfalari_yoksay()
    ic = f'export PATH="$HOME/.local/bin:$HOME/.opencode/bin:$PATH"; stty cols 4000 -echo; exec timeout {int(SURE_SN) + 30} {KOMUT[x]}'
    p = subprocess.Popen([*["-tt" if a == "-T" else a for a in ssh.komut], f"bash -c {shlex.quote(ic)}"], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        yurut(x, eposta, p, ekran, lambda u: subprocess.run(
            ["systemd-run", "--user", "--quiet", "--collect", "xdg-open", u], check=True, timeout=20, capture_output=True))
    finally:
        if p.poll() is None:
            p.kill()
        p.wait(10)
        for f in (p.stdin, p.stdout):
            f.close()
