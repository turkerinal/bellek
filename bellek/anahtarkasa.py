"""İşletim sisteminin anahtar kasası (S-210): Secret Service (GNOME Anahtarlık, KeePassXC, yeni KWallet) ya da KWallet.

Yalnız mühürlü metin yazılır ve okunur (`cihazparola`); düz parola bu modüle hiç gelmez. Kayıt
etiketinde cihazın adı vardır, adresi yoktur: Secret Service etiketleri şifresiz tutar.

Masaüstü kasası olmayan sistemde (ör. yalnız Debian minimal) mühür aracının root'a ait deposunda durur (`Sistem`, S-211).
Bu sessiz bir geçiş değildir: kayıt eklenirken kullanıcıya sorulur ve kaydın hangi kasada olduğu yazılır. Kilitli kasa hatadır."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys

UYGULAMA = "bellek-cihaz-parola"
CUZDAN = "kdewallet"
YOLLAR = os.pathsep.join(("/usr/bin", "/bin", "/usr/local/bin"))   # PATH'e konan sahte araç çağrılmaz
SURE_SN = 90                                                       # kasa kilitliyse masaüstü parolasını sorma süresi


class KasaHata(RuntimeError):
    """İleti kullanıcıya gösterilir; saklanan değeri içermez."""


def _arac(ad: str) -> str | None:
    return shutil.which(ad, path=YOLLAR)


def _ortam() -> dict:
    """SSH oturumunda D-Bus adresi boş olabilir: aynı kullanıcının açık oturumu standart yoldadır."""
    env = {**os.environ, "LC_ALL": "C.UTF-8"}
    yol = os.path.join(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}", "bus")
    if not env.get("DBUS_SESSION_BUS_ADDRESS") and os.path.exists(yol):
        env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={yol}"
    return env


def _calis(komut: list[str], girdi: str | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(komut, input=girdi if girdi is not None else "", capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=SURE_SN, env=_ortam())
    except subprocess.TimeoutExpired:
        raise KasaHata("anahtar kasası yanıt vermedi (kilit açma penceresi yanıtlanmamış olabilir)") from None
    except OSError as e:
        raise KasaHata(f"anahtar kasası aracı çalışmadı ({type(e).__name__})") from None


def _dbus(*a: str) -> str | None:
    b = _arac("busctl")
    if not b:
        return None
    r = _calis([b, "--user", *a])
    return r.stdout.strip() if r.returncode == 0 else None


class _Kasa:
    """`oku`, `yaz`, `sil` alt sınıftadır."""
    aciklama = ""

    def kurulu(self) -> bool:
        """Bu bilgisayarda bulunuyor ama `hazir` değilse (masaüstü oturumu kapalı) içinde kayıt kalmış olabilir."""
        return self.hazir()

    def hazirla(self, ad: str) -> None:
        """Kilitliyse ya da ulaşılamıyorsa `KasaHata`; hiçbir şey yazmaz."""
        self.oku(ad)

    def dogrula(self, ad: str, deger: str) -> bool:
        return self.oku(ad) == deger

    def istek(self, ad: str) -> dict | None:
        """Aracıya gidecek isteğin kayıt bölümü."""
        m = self.oku(ad)
        return {"muhur": m} if m else None


class SecretService(_Kasa):
    ad = "secret-service"

    def __init__(self) -> None:
        self.arac = _arac("secret-tool")

    def kurulu(self) -> bool:
        return self.arac is not None

    def hazir(self) -> bool:
        """`secret-tool` bulunamayan kayıtta sessizce 1 döner; servis yoksa nedenini stderr'e yazar."""
        if not self.arac:
            return False
        r = _calis([self.arac, "search", "uygulama", UYGULAMA + "-yok"])
        return not r.stderr.strip()

    def kilitli(self) -> bool:
        return _dbus("get-property", "org.freedesktop.secrets", "/org/freedesktop/secrets/aliases/default",
                     "org.freedesktop.Secret.Collection", "Locked") == "b true"

    def _oz(self, ad: str) -> list[str]:
        return ["uygulama", UYGULAMA, "cihaz", ad]

    def yaz(self, ad: str, deger: str) -> None:
        r = _calis([self.arac, "store", f"--label=bellek cihaz parolası: {ad}", *self._oz(ad)], deger)
        if r.returncode:
            raise KasaHata("anahtar kasasına yazılamadı: " + (self._neden() or " ".join(r.stderr.split())[-200:]))

    def oku(self, ad: str) -> str | None:
        r = _calis([self.arac, "lookup", *self._oz(ad)])
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
        if self.kilitli():
            raise KasaHata(self._neden())
        return None

    def sil(self, ad: str) -> None:
        _calis([self.arac, "clear", *self._oz(ad)])
        if self.oku(ad) is not None:
            raise KasaHata("anahtar kasasındaki kayıt silinemedi")

    def _neden(self) -> str:
        return "anahtar kasası kilitli: masaüstü oturumunda kilidini açın" if self.kilitli() else ""


class KWallet(_Kasa):
    """D-Bus'tan (`busctl`): `kwallet-query` yeni kayıt yazamıyor ve hatada da 0 dönüyor (ölçüm: 5.115). Burada MÜHÜRLÜ metin
    kısa süre süreç listesinde görünür; mühür parolayı ve uzunluğunu vermez. Secret Service varsa önce o denenir."""

    ad = "kwallet"

    def __init__(self) -> None:
        self.servis = next((x for x in ((f"org.kde.kwalletd{n}", f"/modules/kwalletd{n}", "org.kde.KWallet") for n in ("6", "5"))
                            if _dbus("call", *x, "isEnabled") == "b true"), None)

    def kurulu(self) -> bool:
        return self.servis is not None or any(_arac(f"kwalletd{n}") for n in ("6", "5"))

    def hazir(self) -> bool:
        return self.servis is not None

    def _cagir(self, yontem: str, imza: str, *a: str) -> str | None:
        return _dbus("call", *self.servis, yontem, imza, *a)

    def _ac(self) -> str:
        """Cüzdan kapalıysa KWallet kullanıcıya sorar. Dönüş: tutamaç."""
        no = (self._cagir("open", "sxs", CUZDAN, "0", UYGULAMA) or "").removeprefix("i ")
        if not no.isdigit():
            raise KasaHata("KWallet açılmadı: masaüstünde cüzdanın kilidini açıp izin verin")
        return no

    def yaz(self, ad: str, deger: str) -> None:
        no = self._ac()
        if self._cagir("hasFolder", "iss", no, UYGULAMA, UYGULAMA) != "b true":
            self._cagir("createFolder", "iss", no, UYGULAMA, UYGULAMA)
        if self._cagir("writePassword", "issss", no, UYGULAMA, ad, deger, UYGULAMA) != "i 0":
            raise KasaHata("KWallet'a yazılamadı")

    def oku(self, ad: str) -> str | None:
        r = self._cagir("readPassword", "isss", self._ac(), UYGULAMA, ad, UYGULAMA) or ""
        return r.removeprefix("s ").strip('"') or None

    def sil(self, ad: str) -> None:
        self._cagir("removeEntry", "isss", self._ac(), UYGULAMA, ad, UYGULAMA)
        if self.oku(ad) is not None:
            raise KasaHata("KWallet kaydı silinemedi; KWalletManager'dan elle silin")


class Sistem(_Kasa):
    """Aracının root'a ait deposu (`cihazaraci.kayit_yaz`): mührü bu kullanıcı bile geri okuyamaz. Masaüstü kasasından farkı:
    kayıt oturum parolasıyla kilitli değildir; açan anahtar aynı diskte, root'tadır."""

    ad = "sistem"
    aciklama = "root'a ait dosya: masaüstü anahtar kasası yok"

    def hazir(self) -> bool:
        return sys.platform == "linux"

    def _araci(self, islem: str, ad: str, **ek) -> dict:
        from . import cihazparola
        try:
            r = cihazparola._araci({"islem": islem, "ad": ad, **ek})
        except cihazparola.ParolaHata as e:
            raise KasaHata(str(e)) from None
        if r["durum"] not in ("tamam", "kayit-yok"):
            raise KasaHata(f"root deposu: {r.get('ileti')}")
        return r

    def hazirla(self, ad: str) -> None:
        self._araci("ozet", ad)

    def yaz(self, ad: str, deger: str) -> None:
        self._araci("sakla", ad, muhur=deger)

    def dogrula(self, ad: str, deger: str) -> bool:
        return self._araci("ozet", ad).get("ozet") == hashlib.sha256(deger.encode("ascii")).hexdigest()

    def istek(self, ad: str) -> dict | None:
        return {"kayitli": True}

    def sil(self, ad: str) -> None:
        self._araci("unut", ad)
        if self._araci("ozet", ad)["durum"] != "kayit-yok":
            raise KasaHata("root deposundaki kayıt silinemedi")


KASALAR = {k.ad: k for k in (SecretService, KWallet, Sistem)}


def bilinen(ad) -> bool:
    return isinstance(ad, str) and ad in KASALAR


def hepsi() -> tuple[list, list[str]]:
    """(çalışan kasalar, kurulu ama ulaşılamayanların adları): listede kasa adı yoksa ya da bozuksa kayıt hepsinden silinir;
    ulaşılamayan kasa "temizlendi" sayılmaz. Hiçbiri yoksa `KasaHata`."""
    acik, kapali = [], []
    for ad, k in KASALAR.items():
        try:
            kasa = k()
            if kasa.hazir():
                acik.append(kasa)
            elif kasa.kurulu():
                kapali.append(ad)
        except KasaHata:
            kapali.append(ad)
    if not acik and not kapali:
        raise KasaHata("anahtar kasası bulunamadı")
    return acik, kapali


def sec(ad: str | None = None):
    """Çalışan ilk kasa; `ad` verilirse yalnız o (kayıt hangi kasadaysa oradan okunur)."""
    if ad is not None and not bilinen(ad):
        raise KasaHata("bilinmeyen anahtar kasası")
    for k in [KASALAR[ad]] if ad else KASALAR.values():
        kasa = k()
        if kasa.hazir():
            return kasa
    raise KasaHata("anahtar kasasına ulaşılamadı: masaüstü oturumu açık ve kasa çalışıyor olmalı")
