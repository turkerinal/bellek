"""Web görevlerinin ağ sınırı: site listesi, süzgeç vekili ve tarayıcının kapatıldığı ağ kafesi (yalnız stdlib).

Üç katman:
1. `SiteListesi` / `url_ayir`: adres kuralları. Yalnız http(s); tam alan adı ya da onun alt alanı; IP adresi, tek
   parçalı ad, kullanıcı bilgisi (`iyi.com@kotu.com`), ters eğik çizgi ve belirsiz IDN harfleri reddedilir.
2. `Vekil`: tarayıcının tek çıkışı. Her bağlantıda alan adını listeyle karşılaştırır, DNS'i KENDİSİ çözer, dönen
   adreslerin HEPSİ açık internet adresi değilse reddeder ve denetlediği IP'ye bağlanır. Tarayıcı ikinci bir DNS sorgusu
   yapmadığı için DNS yeniden bağlama (rebinding) penceresi yoktur. TLS çözülmez: yol ve içerik görülmez.
3. Kafes (`kafes_main`): tarayıcı ve sürücüsü Linux'ta yeni bir ağ + süreç ad alanında çalışır; içeride yalnız `lo`
   vardır ve orada yalnız vekilin soketi dinler. QUIC, WebRTC, DNS ön yüklemesi ya da bir tarayıcı hatası da dışarı
   çıkamaz: sınırı tarayıcı ayarı değil çekirdek koyar. Kafesi açan süreç ölürse içerideki her süreç de ölür.

Kapsam dışı: listedeki bir sitenin kendisi kötüyse (ya da liste dışına kendi sunucusundan aktarıyorsa) vekil bunu göremez.
Bu dosya kafesin içinde betik olarak da çalışır; bu yüzden bellek modüllerini içe aktarmaz.
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import os
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
import unicodedata
from urllib.parse import parse_qsl, quote, unquote, urljoin, urlsplit  # noqa: F401 — tarayici.py de kullanır

URL_TAVANI = 4096
_ETIKET = re.compile(r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?\Z")
# IDNA2003 (Python) ile tarayıcıların UTS-46'sı bu harflerde ayrılır: aynı yazı iki ayrı siteye gidebilir.
_BELIRSIZ_IDN = frozenset("ßẞς\u200c\u200d")
_YEREL_SON = ("localhost", "local", "internal", "intranet", "lan", "home", "corp", "home.arpa", "onion")

# Alt alanlar kendiliğinden açıldığı için herkese ad veren bir uzantı (com.tr, github.io) listeye giremez. Stdlib'de
# genel uzantı listesi (Public Suffix List) yok; bu küçük tablo EKSİKTİR: burada olmayan bir uzantı kabul edilir.
_ULKE_IKINCI = frozenset("com net org gov gob gouv govt edu ac co mil or ne go gen sch nhs ltd plc nom ind firm".split())
_TR_IKINCI = frozenset("bel pol av dr biz info k12 kep name tel tsk tv web bbs nc".split())
_GENEL_SON = frozenset("""
github.io gitlab.io gitbook.io readthedocs.io pages.dev workers.dev r2.dev vercel.app now.sh netlify.app herokuapp.com web.app
firebaseapp.com appspot.com run.app cloudfunctions.net googleusercontent.com withgoogle.com blogspot.com wordpress.com
substack.com tumblr.com wixsite.com weebly.com webflow.io framer.app framer.website carrd.co neocities.org myshopify.com
azurewebsites.net azurestaticapps.net azureedge.net cloudapp.net windows.net core.windows.net blob.core.windows.net
web.core.windows.net trafficmanager.net amazonaws.com s3.amazonaws.com cloudfront.net elasticbeanstalk.com
onrender.com fly.dev surge.sh glitch.me repl.co replit.app replit.dev streamlit.app hf.space supabase.co deno.dev
ngrok.io ngrok.app ngrok-free.app trycloudflare.com loca.lt duckdns.org ddns.net no-ip.org hopto.org dyndns.org sytes.net
000webhostapp.com altervista.org notion.site fandom.com eu.org uk.com us.com eu.com de.com gb.net co.com
""".split())


class AdresHatasi(ValueError):
    """Adres kurala uymuyor (biçim, şema, yerel ad)."""


def alan_adi(ham: str) -> str:
    """Alan adını küçük harfli ASCII (punycode) biçime getirir; IP, yerel ad ve bozuk biçim `AdresHatasi` verir."""
    ad = str(ham or "")
    if any(c in _BELIRSIZ_IDN for c in ad):
        raise AdresHatasi("alan adında tarayıcıya göre değişen bir harf var; punycode (xn--…) yazın")
    ad = unicodedata.normalize("NFKC", ad).lower()
    if not ad.isascii():
        try:
            ad = ad.encode("idna").decode("ascii").lower()
        except UnicodeError:
            raise AdresHatasi("alan adı geçersiz") from None
    if ad.endswith("."):
        ad = ad[:-1]
    parca = ad.split(".")
    if not ad or len(ad) > 253 or not all(_ETIKET.match(p) for p in parca):
        raise AdresHatasi("alan adı geçersiz")
    # Son etiket sayıysa tarayıcı bunu IPv4 sayar (127.1, 0x7f.1, 2130706433).
    if re.fullmatch(r"\d+|0x[0-9a-f]*", parca[-1]):
        raise AdresHatasi("IP adresi kullanılamaz, alan adı yazın")
    if len(parca) < 2:
        raise AdresHatasi("tek parçalı ad (yerel ad ya da uzantı) kullanılamaz")
    if any(ad == s or ad.endswith("." + s) for s in _YEREL_SON):
        raise AdresHatasi("yerel ağ adı kullanılamaz")
    return ad


def genel_uzanti(ad: str) -> bool:
    """Ad, altında başkalarının da ad aldığı bilinen bir uzantı mı? (Eksik tablo; bilinmeyen uzantı False.)"""
    parca = ad.split(".")
    if ad in _GENEL_SON or len(parca) < 2:
        return True
    if parca[0] == "blogspot" and len(parca) <= 3:
        return True
    return len(parca) == 2 and len(parca[1]) == 2 and (parca[0] in _ULKE_IKINCI
                                                       or parca[1] == "tr" and parca[0] in _TR_IKINCI)


def _port(ham: str) -> int:
    if not re.fullmatch(r"[0-9]{1,5}", ham) or not 1 <= int(ham) <= 65535:
        raise AdresHatasi("kapı (port) geçersiz")
    return int(ham)


def url_ayir(url: str) -> tuple[str, str, int, str]:
    """(şema, alan adı, kapı, düzeltilmiş adres). Tarayıcı ile Python'un farklı okuyabileceği her biçim reddedilir."""
    ham = str(url or "").strip(" \t\r\n")
    if len(ham) > URL_TAVANI:
        raise AdresHatasi("adres çok uzun")
    if "\\" in ham or any(ord(c) <= 0x20 or ord(c) == 0x7F or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Zs")
                          for c in ham):
        raise AdresHatasi("adreste boşluk, görünmez karakter ya da ters eğik çizgi var")
    m = re.match(r"(https?)://([^/?#]*)(.*)\Z", ham, re.I)
    if not m:
        raise AdresHatasi("yalnız http:// ve https:// adresleri açılır")
    sema, yetkili, gerisi = m[1].lower(), m[2], m[3]
    if "@" in yetkili:
        raise AdresHatasi("adreste kullanıcı bilgisi (@) kullanılamaz")
    if "[" in yetkili or yetkili.count(":") > 1:
        raise AdresHatasi("IP adresi kullanılamaz, alan adı yazın")
    ad, _, kapi = yetkili.partition(":")
    host = alan_adi(ad)
    varsayilan = 443 if sema == "https" else 80
    port = _port(kapi) if kapi else varsayilan
    if not gerisi.startswith("/"):
        gerisi = "/" + gerisi
    gerisi = quote(gerisi, safe="/?#[]@!$&'()*+,;=:%-._~|{}^`\"<>")
    return sema, host, port, f"{sema}://{host}{'' if port == varsayilan else f':{port}'}{gerisi}"


def ip_acik(ham: str) -> bool:
    """Adres açık internet adresi mi? Gömülü IPv4 taşıyan IPv6 biçimleri (eşlenmiş, 6to4, NAT64, Teredo) da açılır."""
    try:
        ip = ipaddress.ip_address(str(ham).partition("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        ic = ip.ipv4_mapped or ip.sixtofour
        if ic is None and ip in ipaddress.ip_network("64:ff9b::/96"):
            ic = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if ic is not None:
            return ip_acik(str(ic))
        if ip.teredo or ip not in ipaddress.ip_network("2000::/3"):
            return False
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_loopback or ip.is_link_local
                                 or ip.is_private or ip.is_unspecified)


def dns_coz(host: str, port: int) -> list[tuple[str, int]]:
    """Sistem DNS'i. Dönen adresler `Vekil` tarafından denetlenir; bu işlev karar vermez."""
    bulunan = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys((b[4][0], port) for b in bulunan))


class SiteListesi:
    """`["ornek.com", "ornek.org:8443"]`: her kayıt kendisini ve alt alanlarını açar. Kapı yazılmazsa yalnız 80 ve 443."""

    def __init__(self, siteler):
        if isinstance(siteler, str):
            siteler = [siteler]
        kayit: dict[str, set[int]] = {}
        for s in siteler or ():
            ad, _, kapi = str(s).strip().partition(":")
            try:
                if ad.startswith("*."):
                    raise AdresHatasi("alt alanlar kendiliğinden açıktır; '*.' yazmayın")
                ad = alan_adi(ad)
                if genel_uzanti(ad):
                    raise AdresHatasi(f"{ad} tek bir site değil, altında herkesin ad aldığı bir uzantı; "
                                      f"sitenin tam adını yazın (ör. ornek.{ad})")
                kayit.setdefault(ad, set()).update({_port(kapi)} if kapi else {80, 443})
            except AdresHatasi as e:
                raise AdresHatasi(f"site listesinde geçersiz kayıt {str(s)[:80]!r}: {e}") from None
        if not kayit:
            raise AdresHatasi("izinli site listesi boş; en az bir alan adı yazın")
        self._kayit = kayit

    @property
    def adlar(self) -> list[str]:
        return sorted(self._kayit)

    @property
    def kayitlar(self) -> list[str]:
        """Listeyi yeniden kurmaya yeten metin biçimi."""
        return [x for ad, kapilar in sorted(self._kayit.items())
                for x in ([ad] if {80, 443} <= kapilar else []) + [f"{ad}:{p}" for p in sorted(kapilar)
                                                                  if not ({80, 443} <= kapilar and p in (80, 443))]]

    def izinli(self, host: str, port: int) -> bool:
        try:
            host = alan_adi(host)
        except AdresHatasi:
            return False
        return any((host == ad or host.endswith("." + ad)) and port in kapilar for ad, kapilar in self._kayit.items())

    def alt_kume(self, oteki: "SiteListesi") -> bool:
        """Bu listedeki her kayıt `oteki` listenin içinde mi?"""
        return all(oteki.izinli(ad, p) for ad, kapilar in self._kayit.items() for p in kapilar)


class Vekil:
    """Tarayıcının tek çıkışı: CONNECT ve düz http isteklerini süzen, IP sabitleyen yerel vekil.

    `dinleyici` kafesin içinde açılmış bir TCP soketidir (çağıran verir); dış bağlantıyı bu süreç kurar. `kimlik`
    verilirse (kafes yoksa) her istek `Proxy-Authorization` taşımalıdır. Yalnız alan ADI kaydedilir, yol kaydedilmez."""

    def __init__(self, liste: SiteListesi, *, coz=dns_coz, kimlik: tuple[str, str] | None = None,
                 bayt_tavani: int = 256 * 1024 * 1024, denetle=ip_acik):
        self.liste, self._coz, self._denetle = liste, coz, denetle
        self._kimlik = ("Basic " + base64.b64encode(":".join(kimlik).encode()).decode()) if kimlik else None
        self._tavan, self.bayt, self.asildi = bayt_tavani, 0, False
        self._kilit = threading.Lock()
        self._soketler: set[socket.socket] = set()
        self._bekleyen: dict[int, float] = {}
        self._engel: list[tuple[str, str]] = []
        self._engel_say = 0
        self._dinleyici: socket.socket | None = None
        self._kapali = False

    # --- durum ---
    @property
    def engellenen(self) -> list[str]:
        """Engellenen alan adları (yalnız ad; yol ve sorgu tutulmaz)."""
        with self._kilit:
            return list(dict.fromkeys(h for h, _ in self._engel))

    def isaret(self) -> int:
        return self._engel_say

    def engel_sonrasi(self, isaret: int) -> list[str]:
        with self._kilit:
            n = self._engel_say - isaret
            return list(dict.fromkeys(h for h, _ in self._engel[-n:])) if n > 0 else []

    def bekliyor(self) -> bool:
        """Yanıtı henüz gelmemiş istek var mı? (TLS'te son gönderilen baytların yanıtı beklenir.)"""
        with self._kilit:
            return bool(self._bekleyen)

    def _engelle(self, host: str, neden: str) -> None:
        ad = re.sub(r"[^a-z0-9._-]", "?", str(host).lower())[:253]
        with self._kilit:
            self._engel_say += 1
            self._engel.append((ad, neden))
            del self._engel[:-500]

    # --- karar ---
    def adresler(self, host: str, port: int) -> list[tuple[str, int]]:
        """Bağlanılabilecek denetlenmiş adresler. Liste dışı ya da bir adresi bile kapalı ağda olan ad reddedilir."""
        if not self.liste.izinli(host, port):
            raise AdresHatasi(f"{host} izinli site listesinde değil")
        try:
            bulunan = self._coz(alan_adi(host), port)
        except (OSError, UnicodeError):
            raise OSError(f"{host} çözülemedi (DNS)") from None
        if not bulunan:
            raise OSError(f"{host} çözülemedi (DNS)")
        if not all(self._denetle(ip) for ip, _ in bulunan):
            raise AdresHatasi(f"{host} yerel ya da özel bir ağ adresine çözülüyor")
        return bulunan

    def _baglan(self, host: str, port: int) -> socket.socket:
        hata: OSError = OSError("bağlanılamadı")
        for ip, p in self.adresler(host, port)[:4]:
            try:
                return socket.create_connection((ip, p), timeout=10)
            except OSError as e:
                hata = e
        raise hata

    # --- sunucu ---
    def baslat(self, dinleyici: socket.socket) -> None:
        self._dinleyici = dinleyici
        threading.Thread(target=self._kabul, name="bellek-vekil", daemon=True).start()

    def _kabul(self) -> None:
        while not self._kapali:
            try:
                s, _ = self._dinleyici.accept()
            except OSError:
                return
            with self._kilit:
                dolu = len(self._soketler) >= 400
            if dolu:
                s.close()
                continue
            threading.Thread(target=self._istek, args=(s,), daemon=True).start()

    def _istek(self, s: socket.socket) -> None:
        ust = None
        with self._kilit:
            self._soketler.add(s)
            self._bekleyen[id(s)] = time.monotonic()
        try:
            s.settimeout(30)
            tampon = b""
            while b"\r\n\r\n" not in tampon:
                parca = s.recv(65536)
                if not parca or len(tampon) > 131072:
                    return
                tampon += parca
            bas, _, govde = tampon.partition(b"\r\n\r\n")
            satirlar = bas.decode("latin-1").split("\r\n")
            parcalar = satirlar[0].split(" ")
            if len(parcalar) != 3:
                return self._yanit(s, 400, "istek anlasilmadi")
            yontem, hedef, surum = parcalar
            if self._kimlik is not None:
                gelen = next((x.partition(":")[2].strip() for x in satirlar[1:]
                              if x.lower().startswith("proxy-authorization:")), "")
                if not hmac.compare_digest(gelen, self._kimlik):
                    return self._yanit(s, 407, "kimlik gerekli", "Proxy-Authenticate: Basic realm=\"bellek\"\r\n")
            host = hedef[:253]
            try:
                if yontem == "CONNECT":
                    host, _, kapi = hedef.rpartition(":")
                    port = _port(kapi)
                    yol = ""
                else:
                    u = urlsplit(hedef)
                    host = u.hostname or ""
                    if u.scheme.lower() != "http" or "@" in u.netloc:
                        raise AdresHatasi("şema")
                    port = u.port or 80
                    yol = (u.path or "/") + (f"?{u.query}" if u.query else "")
                ust = self._baglan(host, port)
            except (AdresHatasi, ValueError) as e:
                self._engelle(host, str(e))
                return self._yanit(s, 403, "bellek: bu adres izinli listede degil")
            except OSError:
                return self._yanit(s, 502, "bellek: siteye baglanilamadi")
            with self._kilit:
                self._soketler.add(ust)
            if yontem == "CONNECT":
                s.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                with self._kilit:
                    self._bekleyen.pop(id(s), None)
                if govde:
                    ust.sendall(govde)
            else:
                atla = ("proxy-", "connection:", "keep-alive:")
                basliklar = [x for x in satirlar[1:] if not x.lower().startswith(atla)]
                ws = any(x.lower().startswith("upgrade:") for x in basliklar)
                basliklar.append("Connection: Upgrade" if ws else "Connection: close")
                ust.sendall((f"{yontem} {yol} {surum}\r\n" + "\r\n".join(basliklar) + "\r\n\r\n").encode("latin-1")
                            + govde)
            self._aktar(s, ust)
        except (OSError, ValueError, UnicodeError):
            pass
        finally:
            with self._kilit:
                self._bekleyen.pop(id(s), None)
                self._soketler.discard(s)
                if ust is not None:
                    self._soketler.discard(ust)
            for x in (s, ust):
                if x is not None:
                    try:
                        x.close()
                    except OSError:
                        pass

    @staticmethod
    def _yanit(s: socket.socket, kod: int, metin: str, ek: str = "") -> None:
        b = metin.encode()
        s.sendall(f"HTTP/1.1 {kod} bellek\r\n{ek}Content-Type: text/plain\r\nContent-Length: {len(b)}\r\n"
                  "Connection: close\r\n\r\n".encode() + b)

    def _aktar(self, s: socket.socket, ust: socket.socket) -> None:
        acik = {s: ust, ust: s}
        while acik:
            okunur, _, _ = select.select(list(acik), [], [], 120)
            if not okunur or self._kapali:
                return
            for k in okunur:
                veri = k.recv(65536)
                if not veri:
                    hedef = acik.pop(k)
                    if k is ust:
                        return
                    try:
                        hedef.shutdown(socket.SHUT_WR)
                    except OSError:
                        return
                    continue
                acik[k].settimeout(60)
                acik[k].sendall(veri)
                with self._kilit:
                    if k is s:
                        self._bekleyen[id(s)] = time.monotonic()
                    else:
                        self._bekleyen.pop(id(s), None)
                    self.bayt += len(veri)
                    if self.bayt > self._tavan:
                        self.asildi = True
                if self.asildi:
                    self.kapat()
                    return

    def kapat(self) -> None:
        self._kapali = True
        with self._kilit:
            hepsi = list(self._soketler)
        for x in [self._dinleyici, *hepsi]:
            if x is None:
                continue
            for f in (lambda: x.shutdown(socket.SHUT_RDWR), x.close):
                try:
                    f()
                except OSError:
                    pass


# --- kafes: tarayıcının çalıştığı kapalı süreç ------------------------------------------------------------------------

ISARET_ORTAM = "BELLEK_TARAYICI_KOSU"
_AYRIL = ("--user", "--map-current-user", "--keep-caps", "--net", "--pid", "--mount-proc", "--fork", "--kill-child")


def surecleri_bul(kok: str) -> list[int]:
    """Bu koşunun geçici klasörünü ortamında ya da komut satırında taşıyan süreçler (yalnız kendi başlattıklarımız)."""
    iz, bulunan = kok.encode(), []
    if os.path.isdir("/proc/self"):
        for ad in os.listdir("/proc"):
            if not ad.isdigit() or int(ad) == os.getpid():
                continue
            try:
                with open(f"/proc/{ad}/cmdline", "rb") as f:
                    komut = f.read()
                try:
                    with open(f"/proc/{ad}/environ", "rb") as f:
                        ortam = f.read()
                except OSError:
                    ortam = b""
            except OSError:
                continue
            if (ISARET_ORTAM.encode() + b"=" + iz) in ortam or iz + b"/" in komut:
                bulunan.append(int(ad))
        return bulunan
    try:
        r = subprocess.run(["/bin/ps", "-axww", "-o", "pid=,command="], capture_output=True, text=True, timeout=10,
                           stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return []
    for satir in r.stdout.splitlines():
        pid, _, komut = satir.strip().partition(" ")
        if pid.isdigit() and int(pid) != os.getpid() and kok + "/" in komut:
            bulunan.append(int(pid))
    return bulunan


def surecleri_oldur(kok: str, bekle: float = 5.0) -> bool:
    """Koşunun kalan süreçlerini öldürür; hiçbiri kalmadıysa True."""
    son = time.monotonic() + bekle
    while True:
        kalan = surecleri_bul(kok)
        if not kalan:
            return True
        for pid in kalan:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass
        if time.monotonic() > son:
            return False
        time.sleep(0.05)


def _lo_ac() -> None:
    """Yeni ağ ad alanında yalnız geri döngü arayüzünü açar, sonra ayrıcalıkları çocuklara geçmeyecek biçimde bırakır."""
    import ctypes
    import fcntl
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        istek = struct.pack("16sh22x", b"lo", 0)
        bayrak = struct.unpack("16sh22x", fcntl.ioctl(s, 0x8913, istek))[1]  # SIOCGIFFLAGS
        fcntl.ioctl(s, 0x8914, struct.pack("16sh22x", b"lo", bayrak | 1))    # SIOCSIFFLAGS, IFF_UP
    if ctypes.CDLL(None, use_errno=True).prctl(47, 4, 0, 0, 0) != 0:         # PR_CAP_AMBIENT_CLEAR_ALL
        raise OSError("ayrıcalık bırakılamadı")


def kafes_main(argv: list[str]) -> int:
    """Kafes süreci: `<fd> <kök klasör> <ömür sn> <ayrık 0|1>`.

    TCP dinleyicisini açıp ana sürece verir, sonra komutları sırayla çalıştırır. Ana süreç kapanır ya da ölürse
    (soket sonu) veya ömür dolarsa tarayıcıyı kapatır, bütün çocukları öldürür ve geçici klasörü siler."""
    fd, kok, omur, ayrik = int(argv[0]), argv[1], float(argv[2]), argv[3] == "1"
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from bellek._io import rmtree  # baştan yüklenir: koşu sürerken motor güncellense de temizlik çalışsın
    hat = socket.socket(fileno=fd)
    os.umask(0o077)
    if ayrik:
        _lo_ac()
    dinleyici = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    dinleyici.bind(("127.0.0.1", 0))
    dinleyici.listen(128)
    hat.sendmsg([str(dinleyici.getsockname()[1]).encode() + b"\n"],
                [(socket.SOL_SOCKET, socket.SCM_RIGHTS, struct.pack("i", dinleyici.fileno()))])
    if os.environ.get("BELLEK_VEKIL_KIMLIK"):  # kafes yoksa: parola komut satırında değil, ortamda gider
        os.environ["AGENT_BROWSER_PROXY"] = (f"http://{os.environ.pop('BELLEK_VEKIL_KIMLIK')}"
                                             f"@127.0.0.1:{dinleyici.getsockname()[1]}")
    dinleyici.close()
    son, kapat_komutu = time.monotonic() + omur, None
    tampon = b""

    def koptu() -> bool:
        """Komut sürerken ana süreç gitti mi? (Beklenmeyen veri de kopma sayılır: protokol sıralıdır.)"""
        return bool(select.select([hat], [], [], 0)[0]) or time.monotonic() > son

    def calistir(istek: dict) -> dict:
        cikti, hata = os.path.join(kok, "cikti"), os.path.join(kok, "hata")
        bitis, tavan = time.monotonic() + float(istek["sure"]), int(istek.get("tavan") or 0)
        durum = {"zaman": False, "buyuk": False, "koptu": False}
        with open(cikti, "wb") as o, open(hata, "wb") as e:
            p = subprocess.Popen(istek["argv"], stdin=subprocess.DEVNULL, stdout=o, stderr=e, cwd=os.path.join(kok, "ev"),
                                 start_new_session=True)
            ara = 0.001
            while p.poll() is None:
                if koptu():
                    durum["koptu"] = True
                elif time.monotonic() > bitis:
                    durum["zaman"] = True
                elif tavan and os.path.getsize(cikti) > tavan:
                    durum["buyuk"] = True
                if any(durum.values()):
                    try:
                        os.killpg(p.pid, signal.SIGTERM if istek.get("nazik") else signal.SIGKILL)
                        p.wait(timeout=10)
                    except (OSError, subprocess.TimeoutExpired):
                        p.kill()
                        p.wait()
                    break
                time.sleep(ara)
                ara = min(ara * 1.5, 0.1)
        if tavan and os.path.getsize(cikti) > tavan:
            durum["buyuk"] = True

        def oku(yol, n):
            with open(yol, "rb") as f:
                return f.read(n).decode("utf-8", "replace")
        sonuc = {"kod": p.returncode, "cikti": "" if durum["buyuk"] or not tavan else oku(cikti, tavan),
                 "hata": oku(hata, 4000) if tavan else "", **durum}
        os.unlink(cikti)
        os.unlink(hata)
        return sonuc

    try:
        while True:
            kalan = son - time.monotonic()
            if kalan <= 0 or not select.select([hat], [], [], kalan)[0]:
                break
            veri = hat.recv(1 << 20)
            if not veri:
                break
            tampon += veri
            while b"\n" in tampon:
                satir, tampon = tampon.split(b"\n", 1)
                istek = json.loads(satir)
                if "kapat" in istek:
                    kapat_komutu = istek["kapat"]
                    hat.sendall(b"{}\n")
                    continue
                hat.sendall(json.dumps(calistir(istek)).encode() + b"\n")
    except (OSError, ValueError, KeyError):
        pass
    finally:
        try:
            if kapat_komutu:
                subprocess.run(kapat_komutu, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=10, cwd=kok)
        except (OSError, subprocess.SubprocessError):
            pass
        if ayrik:
            for _ in range(100):
                try:
                    os.kill(-1, signal.SIGKILL)
                    os.waitpid(-1, 0)
                except OSError:
                    break
        else:
            surecleri_oldur(kok)
        rmtree(kok, ignore_errors=True)
    return 0


class KafesHatasi(RuntimeError):
    pass


class Kafes:
    """Ana süreçteki uç: kafesi açar, `dinleyici` soketini alır, komutları tek tek çalıştırtır."""

    def __init__(self, kok: str, ortam: dict, omur: float, *, ayrik: bool = True,
                 kimlik: tuple[str, str] | None = None):
        if kimlik:
            ortam = {**ortam, "BELLEK_VEKIL_KIMLIK": ":".join(kimlik)}
        self.kok, self.ayrik = kok, ayrik
        self._hat, oteki = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        komut = [sys.executable, "-I", "-S", os.path.abspath(__file__), "kafes", str(oteki.fileno()), kok, str(omur),
                 "1" if ayrik else "0"]
        if ayrik:
            ayir = shutil.which("unshare", path="/usr/bin:/bin")
            if not ayir:
                self._hat.close()
                oteki.close()
                raise KafesHatasi("unshare bulunamadı")
            komut = [ayir, *_AYRIL, *komut]
        try:
            self._p = subprocess.Popen(komut, env={**ortam, ISARET_ORTAM: kok}, pass_fds=(oteki.fileno(),),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                       start_new_session=True, cwd=kok)
        except OSError as e:
            self._hat.close()
            raise KafesHatasi(f"kafes açılamadı: {type(e).__name__}") from None
        finally:
            oteki.close()
        self._hat.settimeout(15)
        try:
            veri, fdler, _, _ = socket.recv_fds(self._hat, 64, 1)
        except OSError:
            veri, fdler = b"", []
        if not fdler or not veri.strip().isdigit():
            for f in fdler:
                os.close(f)
            self._hat.close()
            self._bitir()
            raise KafesHatasi("çekirdek yeni ağ alanı açmaya izin vermiyor")
        self.port = int(veri)
        self.dinleyici = socket.socket(fileno=fdler[0])

    def _gonder(self, istek: dict, sure: float) -> dict:
        try:
            self._hat.settimeout(sure)
            self._hat.sendall(json.dumps(istek).encode() + b"\n")
            parcalar = []
            while True:
                b = self._hat.recv(1 << 20)
                if not b:
                    raise KafesHatasi("tarayıcı süreci kapandı")
                parcalar.append(b)
                if b.endswith(b"\n"):
                    return json.loads(b"".join(parcalar))
        except (OSError, ValueError):
            raise KafesHatasi("tarayıcı süreci yanıt vermedi") from None

    def calistir(self, argv: list[str], sure: float, tavan: int = 16 * 1024 * 1024) -> dict:
        return self._gonder({"argv": argv, "sure": sure, "tavan": tavan}, sure + 20)

    def pencere(self, argv: list[str], sure: float) -> dict:
        """Çıktısı hiç okunmayan, süre dolunca nazikçe kapatılan süreç (kullanıcının kendi giriş penceresi)."""
        return self._gonder({"argv": argv, "sure": sure, "tavan": 0, "nazik": True}, sure + 30)

    def kapat_komutu(self, argv: list[str]) -> None:
        self._gonder({"kapat": argv}, 10)

    def _bitir(self, sure: float = 25) -> None:
        try:
            self._p.wait(timeout=sure)
        except subprocess.TimeoutExpired:
            self._p.kill()
            self._p.wait()

    def kapat(self) -> None:
        for f in (self._hat.close, self.dinleyici.close):
            try:
                f()
            except OSError:
                pass
        self._bitir()


if __name__ == "__main__" and sys.argv[1:2] == ["kafes"]:
    sys.exit(kafes_main(sys.argv[2:]))
