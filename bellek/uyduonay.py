"""Uydu onayı (S-197): başka cihazda bekleyen onayı, bot belirtecini oraya kopyalamadan Telegram'dan vermek.

`uzakonay` tek cihaz içindir: motor mesajı kendi belirteciyle gönderir, düğme basışı o cihazın yönlendiricisine gelir.
İkinci cihaza (uydu) belirteç kopyalansaydı hem sır çoğalır hem basış yine ana cihaza giderdi. Burada iş bölünür:

1. Uydudaki motor her zamanki tek kullanımlık isteği açar (`UyduIstek`: kuyruk dosyası + Unix soketi). Telegram'a
   gitmez, sır tutmaz. Terminal sorusu aynen sürer; ilk gelen kazanır (`yetki._satir_bekle`).
2. Ana cihazdaki aracı (`bellek uzak-onay uydu-role`) uyduya kendisi SSH ile bağlanır (`uydu-dinle`); uydunun ana
   cihaza erişimi yoktur. İsteğin özetini yeniden hesaplar, cihaz kimliğini denetler ve AYNI soruyu kendi `Istek`iyle
   eşleşmiş sohbete sorar: düğme anahtarı, 4 haneli kod, deneme hakkı ve kilit `uzakonay`daki gibidir; bot değişmez.
3. Kullanıcının kararı imzalanır (OpenSSH imzası, ed25519, ayrı amaç adı). İmza cihaz kimliğini, istek kimliğini,
   içeriğin SHA-256 özetini (komut, klasör, düzey, bitiş dahil) ve kararı kapsar.
4. Uydu imzayı root'a ait `/etc/bellek-uzak-onay.json`daki AÇIK anahtarla ve kendi belleğindeki istekle doğrular:
   sahte, başka cihazın, değiştirilmiş, süresi geçmiş ya da ikinci kez gelen karar onay vermez.

Uyduda güveni bir kez insan kurar (`uydu-kur`, kendi terminali + sudo). İmza anahtarı yalnız ana cihazdadır.
Sınır (RESIDUAL-RISK OC-9): ana cihazda kullanıcının hesabıyla keyfi kod çalıştıran süreç imza anahtarını okuyabilir; aynı
süreç SSH anahtarıyla uyduda zaten komut çalıştırabilir. İmza komut satırından istenemez: tek yolu yanıtlanmış istektir.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import select
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from . import uzakonay

SURUM = 3  # /etc ayarının uydu biçimi ve uydu iletilerinin sürümü; eski motor ve yönlendirici onu "kapalı" sayar
AMAC = "bellek-uydu-onay-v1"  # imzanın amaç adı: başka iş için atılmış imza burada geçmez
IMZALAYAN = "bellek-ana"
ACIK_RE = re.compile(r"ssh-ed25519 [A-Za-z0-9+/]{68}")
CIHAZ_RE = re.compile(r"[a-z]-[0-9a-f]{8}")
AD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")
HEDEF_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.:-]*")
IMZA_RE = re.compile(r"-----BEGIN SSH SIGNATURE-----\n[A-Za-z0-9+/=\n]{100,1000}\n-----END SSH SIGNATURE-----\n?")
ISTEK_AZAMI = 256 * 1024
ACIK_ISTEK_AZAMI = 3  # bir uydunun aynı anda sohbette açık sorusu (mesaj yağmuru olmasın)
KALAN_ASGARI = 5.0
KASA = "kasa"  # `ssh` alanında: SSH yok, kasa kutusu üzerinden (S-198)
TESLIM_SN = {True: 90.0, False: 20.0}  # uydunun sonucunu bekleme: kutu / SSH
_KEYGEN = ("/usr/bin/ssh-keygen", "/usr/local/bin/ssh-keygen", "/run/current-system/sw/bin/ssh-keygen")
_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
_ALANLAR = ("surum", "id", "baslik", "metin", "baglam", "cihaz", "seviye", "olusturma", "bitis", "cihaz_id", "komut", "dizin")


# ---------------------------------------------------------------- imza


def _keygen(args: list[str], girdi: bytes = b"", fdler: tuple = ()) -> subprocess.CompletedProcess | None:
    prog = next((x for x in _KEYGEN if os.access(x, os.X_OK)), None)
    if prog is None:
        return None
    try:
        return subprocess.run([prog, *args], input=girdi, capture_output=True, timeout=10, env=_ENV, pass_fds=fdler)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _imza_verisi(cihaz: str, iid: str, ozet: str, karar: str) -> bytes:
    return json.dumps({"amac": AMAC, "cihaz": cihaz, "id": iid, "karar": karar, "ozet": ozet},
                      sort_keys=True, separators=(",", ":")).encode("ascii")


@contextmanager
def _gecici(*icerik: bytes):
    """İçerikleri ssh-keygen'in açabileceği yollar olarak verir. Linux'ta bellekte: doğrulama sırasında aynı kullanıcının
    başka süreci diskteki açık anahtar kopyasını değiştiremesin."""
    if hasattr(os, "memfd_create") and os.path.isdir("/proc/self/fd"):
        fdler: list[int] = []
        try:
            for b in icerik:
                fd = os.memfd_create("bellek")
                fdler.append(fd)
                os.write(fd, b)
            yield [f"/proc/self/fd/{fd}" for fd in fdler], tuple(fdler)
        finally:
            for fd in fdler:
                os.close(fd)
        return
    with tempfile.TemporaryDirectory(prefix="bellek-imza-") as d:
        yollar = []
        for k, b in enumerate(icerik):
            (Path(d) / str(k)).write_bytes(b)
            yollar.append(str(Path(d) / str(k)))
        yield yollar, ()


def imza_dogru(acik: str, veri: bytes, imza, amac: str = AMAC) -> bool:
    if not isinstance(imza, str) or not IMZA_RE.fullmatch(imza) or not ACIK_RE.fullmatch(acik):
        return False
    izinli = f'{IMZALAYAN} namespaces="{amac}" {acik}\n'.encode("ascii")
    with _gecici(izinli, imza.encode("ascii")) as ((a, i), fdler):
        r = _keygen(["-Y", "verify", "-f", a, "-I", IMZALAYAN, "-n", amac, "-s", i], veri, fdler)
    return r is not None and r.returncode == 0


def parmak_izi(acik: str) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(base64.b64decode(acik.split()[1])).digest()).decode().rstrip("=")


# ---------------------------------------------------------------- uydu tarafı


def _root_yetkisi_var() -> bool:
    """Bu cihazda root'un kurduğu onay ya da yetki ayarı var mı? Varsa kullanıcı dosyasındaki güven kullanılmaz."""
    from .yetki import ROOT_STATE_PATH
    return any(os.path.lexists(y) for y in (uzakonay.AYAR_YOLU, ROOT_STATE_PATH))


def _eslenen_ayar() -> dict | None:
    """S-201: sudo'suz kurulan uyduda onaylayan, PIN'li eşleştirmenin (`esleme.kabul`) sabitlediği ana cihazdır. Kayıt
    kullanıcı dosyasıdır (kutu izinleriyle aynı düzey): root yetkisi kurulu cihazda bu yol kapalıdır."""
    from . import cihaz, esleme
    v = uzakonay._json_oku_kucuk(esleme._yol(esleme.YETKI_DOSYA))
    k = cihaz.kimlik()
    if (not isinstance(v, dict) or v.get("onay") is not True or not k["tanitildi"] or k["misafir"]
            or not isinstance(v.get("onaylayan"), str) or not ACIK_RE.fullmatch(v["onaylayan"])):
        return None
    return {"surum": SURUM, "etkin": True, "tur": "uydu", "cihaz": k["id"], "ad": k.get("ad") or k["id"], "anahtar": v["onaylayan"],
            "omur_sn": uzakonay.OMUR_VARSAYILAN}


def eslesmeye_bagli() -> bool:
    """Onaylar yalnız eşleştirme kaydıyla mı ana cihaza gidiyor? Root yetkisi kurulursa bu yol kapanır (`yetki kur` söyler)."""
    return uzakonay.destekleniyor() and not os.path.lexists(uzakonay.AYAR_YOLU) and _eslenen_ayar() is not None


def ayar() -> dict | None:
    """Uydunun güvenilir ayarı (root'a ait dosya ya da eşleştirme kaydı); yoksa ya da bozuksa None. Sır içermez."""
    if not uzakonay.destekleniyor():
        return None
    ham = uzakonay._guvenilir_oku()
    if ham is None and not _root_yetkisi_var():
        return _eslenen_ayar()
    try:
        v = json.loads(ham.decode("utf-8")) if ham else None
    except ValueError:
        return None
    if (not isinstance(v, dict) or v.get("surum") != SURUM or v.get("etkin") is not True or v.get("tur") != "uydu"
            or not all(isinstance(v.get(k), str) and r.fullmatch(v[k])
                       for k, r in (("cihaz", CIHAZ_RE), ("ad", AD_RE), ("anahtar", ACIK_RE)))):
        return None
    return v


def kur(acik: str, cihaz: str, ad: str, omur_sn: int = uzakonay.OMUR_VARSAYILAN) -> dict:
    """Uyduda: ana cihazın açık anahtarını root'a ait ayara yazar. Çağıran insan kanalını DOĞRULAMIŞ olmalı."""
    acik = " ".join(str(acik).split()[:2])
    if not ACIK_RE.fullmatch(acik):
        raise uzakonay.UzakOnayError("--onaylayan geçersiz (beklenen: ssh-ed25519 AAAA…; ana cihazda `uydu-anahtar` yazar)")
    if not CIHAZ_RE.fullmatch(cihaz) or not AD_RE.fullmatch(ad):
        raise uzakonay.UzakOnayError(f"cihaz kimliği ya da adı uygun değil: {cihaz!r} {ad!r}")
    lo, hi = uzakonay.OMUR_ARALIK
    cfg = {"surum": SURUM, "etkin": True, "tur": "uydu", "cihaz": cihaz, "ad": ad, "anahtar": acik,
           "omur_sn": max(lo, min(hi, int(omur_sn))), "kuruldu": uzakonay._iso(time.time())}
    uzakonay._root_calistir(uzakonay._YAZ, json.dumps(cfg, indent=1, sort_keys=True).encode("utf-8"))
    if ayar() != cfg:
        raise uzakonay.UzakOnayError(f"ayar yazıldı ama güvenilir okunamadı ({uzakonay.AYAR_YOLU}); kapalı sayılır")
    uzakonay._denetim("uydu_kuruldu", anahtar=parmak_izi(acik))
    return cfg


def surec_komutu() -> str:
    """Onayı isteyen bellek komutunun tamamı (gizli bilgi maskeli): soruda aynen görünür."""
    from . import secretscan
    return secretscan.redact("bellek " + shlex.join(sys.argv[1:]), level="tam", replacement="[GİZLİ]")


class UyduIstek(uzakonay.Istek):
    """Ana cihazın ileteceği istek. Yalnız `ayar()["anahtar"]`ın imzaladığı, bu cihaza ve bu içeriğe ait karar geçer."""

    def _ayar_oku(self) -> dict | None:
        return ayar()

    def _ek_icerik(self, komut: str | None, dizin: str | None) -> dict:
        from .yetki import _plain
        return {"cihaz": self.cfg["ad"], "cihaz_id": self.cfg["cihaz"], "komut": _plain(komut or surec_komutu()),
                "dizin": _plain(dizin or os.getcwd())}

    def _duyur(self) -> None:
        """Mesajı ana cihaz gönderir; `alindi` gelince `ulasti` olur."""

    def ulasma_bekle(self, sn: float = 30.0) -> bool:
        son = self.saat() + sn
        while not self.ulasti and not self.kapali and self.saat() < son:
            self.isle(0.5)
        return self.ulasti or self.karar is not None

    def _degerlendir(self, msj) -> tuple[str, dict]:
        if self.kapali:
            return "kapandi", {}
        if self.saat() >= self.bitis_ts:
            return "suresi_doldu", {}
        if not isinstance(msj, dict) or msj.get("surum") != SURUM or msj.get("id") != self.id:
            return "gecersiz", {}
        karar = msj.get("karar")
        if karar == "alindi":  # yalnız bilgi: imzasızdır, hiçbir şeyi onaylamaz
            self.ulasti = True
            return "alindi", {}
        # Veri iletiden değil bu sürecin belleğinden kurulur: kuyruk dosyası değiştirilmişse imza tutmaz.
        if karar not in ("evet", "hayir") or not imza_dogru(
                self.cfg["anahtar"], _imza_verisi(self.cfg["cihaz"], self.id, self.ozet, karar), msj.get("imza")):
            return "gecersiz", {}
        if self.saat() >= self.bitis_ts:
            return "suresi_doldu", {}
        return ("onaylandi" if karar == "evet" else "reddedildi"), {}


def _acik_soketler() -> str | None:
    """Dinlenen Unix soketleri (Linux). Penceresi kapatılan sürecin istek dosyası geride kalır; sorulmasın."""
    try:
        return Path("/proc/net/unix").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _bekleyen_istekler() -> dict[str, dict]:
    out = {}
    d, soketler = uzakonay.kuyruk_dizini(), _acik_soketler()
    for p in sorted(d.glob("istek-*.json")) if d.is_dir() else []:
        v = uzakonay._json_oku_kucuk(p, ISTEK_AZAMI)
        if not isinstance(v, dict) or not isinstance(v.get("id"), str) or "cihaz_id" not in v or p.name != f"istek-{v.get('id')}.json":
            continue
        kalan = v.get("bitis_ts", 0) - time.time() if isinstance(v.get("bitis_ts"), (int, float)) else 0
        if kalan > 0 and (soketler is None or _soket(v["id"]) in soketler):
            out[v["id"]] = {"olay": "istek", "istek": {k: v.get(k) for k in (*_ALANLAR, "ozet_sha256")}, "kalan_sn": kalan}
    return out


def _soket(iid: str) -> str:
    return str(uzakonay.kuyruk_dizini() / f"s-{iid[:16]}.sock")


def dinle(giris: int, yaz, aralik: float = 0.5) -> int:
    """Uyduda, ana cihazın SSH bağlantısında çalışır: açılan ve kapanan istekleri satır satır JSON yazar, gelen kararı
    isteğin soketine iletir. Karar vermez, imza denetlemez (motor yapar). Bağlantı kapanınca biter."""
    cfg = ayar()
    if cfg is None:
        yaz({"olay": "kapali"})
        return 1
    yaz({"olay": "hazir", "surum": SURUM, "cihaz": cfg["cihaz"]})
    acik: set[str] = set()
    tampon = b""
    while True:
        simdi = _bekleyen_istekler()
        for iid in sorted(acik - set(simdi)):
            yaz({"olay": "kapandi", "id": iid})
        for iid in sorted(set(simdi) - acik):
            yaz(simdi[iid])
        acik = set(simdi)
        if not select.select([giris], [], [], aralik)[0]:
            continue
        parca = os.read(giris, 65536)
        if not parca or len(tampon) > 65536:
            return 0
        *satirlar, tampon = (tampon + parca).split(b"\n")
        for s in satirlar:
            try:
                m = json.loads(s)
                iid = m["id"]
            except (ValueError, KeyError, TypeError):
                continue
            if isinstance(iid, str) and re.fullmatch(r"[0-9a-f]{32}", iid):
                y = uzakonay.yanit_gonder(_soket(iid), {k: m.get(k) for k in ("surum", "id", "karar", "imza")})
                yaz({"olay": "sonuc", "id": iid, "karar": m.get("karar"), "sonuc": y.get("sonuc")})


# ---------------------------------------------------------------- ana cihaz: kayıt ve anahtar


def _dizin() -> Path:
    return uzakonay._ev() / ".config" / "bellek" / "uydu-onay"


def anahtar_yolu() -> Path:
    return _dizin() / "id_ed25519"  # bu ad kapının sır okuma denetiminde anahtar sayılır


def test_korumasi(yol: Path) -> None:
    """Test koşusu (`tests/__init__.py`) kendi kökünü `BELLEK_TEST_KOK` ile bildirir; onun dışındaki imza anahtarı silinmez,
    üretilmez. Değişken yalnız reddettirir, hiçbir yetki açmaz."""
    kok = os.environ.get("BELLEK_TEST_KOK")
    if kok and not yol.resolve().is_relative_to(Path(kok).resolve()):
        raise RuntimeError(f"test koşusu gerçek imza anahtarına dokunamaz: {yol}")


def acik_anahtar() -> str | None:
    try:
        a = " ".join(anahtar_yolu().with_suffix(".pub").read_text(encoding="ascii").split()[:2])
    except (OSError, ValueError):
        return None
    return a if ACIK_RE.fullmatch(a) else None


def ozelden_acik(yol: Path) -> str | None:
    """Özel yarıdan türetilen açık anahtar; dosya yok, bozuk ya da parolalıysa None."""
    r = _keygen(["-y", "-P", "", "-f", str(yol)])
    a = " ".join(r.stdout.decode("ascii", "replace").split()[:2]) if r is not None and r.returncode == 0 else ""
    return a if ACIK_RE.fullmatch(a) else None


def eski_anahtar_yolu(yol: Path, acik: str) -> Path:
    """Yenilemede saklanan eski özel anahtar: yalnız ona sabitlenmiş uydunun yenisine geçişini imzalar (`esleme`)."""
    return yol.with_name(f"{yol.name}.eski-{hashlib.sha256(acik.encode()).hexdigest()[:16]}")


def cifti_onar(yol: Path) -> None:
    """Yer değiştirme iki dosyanın arasında kesilmişse açık yarıyı özel yarıdan yeniden yazar."""
    a = ozelden_acik(yol)
    pub = yol.with_suffix(".pub")
    try:
        eski = " ".join(pub.read_text(encoding="ascii").split()[:2])
    except (OSError, ValueError):
        eski = ""
    if a and a != eski:
        test_korumasi(yol)
        with tempfile.TemporaryDirectory(prefix=".yeni-", dir=yol.parent) as d:
            (Path(d) / "pub").write_text(a + "\n", encoding="ascii", newline="\n")
            os.replace(Path(d) / "pub", pub)


def anahtar_uret(yol: Path, amac: str, sakla: bool = False) -> bool:
    """Yeni çifti yanında üretir ve DOĞRULAR; ancak hazırsa eskisinin yerine koyar. Herhangi bir hatada eski çift aynen kalır."""
    test_korumasi(yol)
    yol.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(yol.parent, 0o700)
    with tempfile.TemporaryDirectory(prefix=".yeni-", dir=yol.parent) as d:
        y, onceki = Path(d) / yol.name, Path(d) / "onceki"
        r = _keygen(["-q", "-t", "ed25519", "-N", "", "-C", amac, "-f", str(y)])
        a = ozelden_acik(y) if r is not None and r.returncode == 0 else None
        try:
            pub = " ".join(y.with_suffix(".pub").read_text(encoding="ascii").split()[:2])
        except (OSError, ValueError):
            pub = ""
        im = _keygen(["-Y", "sign", "-f", str(y), "-n", amac], b"deneme") if a and a == pub else None
        if im is None or im.returncode or not imza_dogru(a, b"deneme", im.stdout.decode("ascii", "replace"), amac):
            return False
        try:
            eski = ozelden_acik(yol) if yol.exists() else None
            if yol.exists():
                shutil.copy2(yol, onceki)
            if eski and sakla:
                shutil.copy2(yol, Path(d) / "eski")
                os.replace(Path(d) / "eski", eski_anahtar_yolu(yol, eski))
            os.replace(y, yol)
            try:
                os.replace(y.with_suffix(".pub"), yol.with_suffix(".pub"))
            except OSError:
                if onceki.exists():
                    os.replace(onceki, yol)
                raise
        except OSError:
            return False
    return True


def anahtar_olustur() -> str:
    """Yalnız bu iş için imza anahtarı (yoksa). SSH girişinde kullanılmaz."""
    y = anahtar_yolu()
    if y.exists():
        cifti_onar(y)
    elif not anahtar_uret(y, AMAC):
        raise uzakonay.UzakOnayError("imza anahtarı üretilemedi (ssh-keygen gerekir)")
    a = acik_anahtar()
    if a is None:
        raise uzakonay.UzakOnayError(f"imza anahtarının açık yarısı okunamadı: {y}.pub")
    return a


def _imzala(cihaz: str, iid: str, ozet: str, karar: str) -> str | None:
    r = _keygen(["-Y", "sign", "-f", str(anahtar_yolu()), "-n", AMAC], _imza_verisi(cihaz, iid, ozet, karar))
    return r.stdout.decode("ascii", "replace") if r is not None and r.returncode == 0 else None


def uydu_dogrula(u) -> dict:
    """Uydu kaydı: cihaz, ad, ssh (kullanıcı@adres), kimlik (SSH anahtar dosyası), bellek (uydudaki komutun tam yolu)."""
    u = u if isinstance(u, dict) else {}
    kasa = u.get("ssh") == KASA
    for k, r in (("cihaz", CIHAZ_RE), ("ad", AD_RE), *(() if kasa else (("ssh", HEDEF_RE),))):
        if not isinstance(u.get(k), str) or not r.fullmatch(u[k]):
            raise uzakonay.UzakOnayError(f"uydu kaydında `{k}` geçersiz: {u.get(k)!r}")
    for k in ("bellek",) if kasa else ("kimlik", "bellek"):
        if not isinstance(u.get(k), str) or not u[k].startswith("/") or any(ord(c) < 32 for c in u[k]):
            raise uzakonay.UzakOnayError(f"uydu kaydında `{k}` tam yol olmalı: {u.get(k)!r}")
    if kasa:  # `bellek`: bu cihazdaki komut
        return {**{k: u[k] for k in ("cihaz", "ad", "ssh", "bellek")}, "kimlik": ""}
    return {k: u[k] for k in ("cihaz", "ad", "ssh", "kimlik", "bellek")}


def uydular() -> list[dict]:
    v = uzakonay._json_oku_kucuk(_dizin() / "uydular.json")
    out = []
    for u in v if isinstance(v, list) else []:
        try:
            out.append(uydu_dogrula(u))
        except uzakonay.UzakOnayError as e:
            print(f"bellek uzak-onay: {e}; atlandı", file=sys.stderr)
    return out


def uydu_yaz(u: dict) -> None:
    u = uydu_dogrula(u)
    uzakonay._yaz_atomik(_dizin() / "uydular.json", [x for x in uydular() if x["cihaz"] != u["cihaz"]] + [u])


def uydu_sil(ad: str) -> bool:
    eski = uydular()
    yeni = [x for x in eski if ad not in (x["ad"], x["cihaz"])]
    if len(yeni) == len(eski):
        return False
    uzakonay._yaz_atomik(_dizin() / "uydular.json", yeni)
    return True


# ---------------------------------------------------------------- ana cihaz: aracı


class RoleIstek(uzakonay.Istek):
    """Uydunun sorusunu eşleşmiş sohbete soran yerel istek. Karardan sonra mesaj hemen "Onaylandı" yazmaz: uydu kararı
    kabul edince (`bitir`) yazar."""
    _bitti = False

    def _mesajlari_kapat(self) -> None:
        if self._bitti or self.karar is None:
            super()._mesajlari_kapat()

    def bitir(self, metin: str) -> None:
        self._bitti = True
        self._not = metin if self.karar or self._not is None else self._not
        super()._mesajlari_kapat()

    def kapat_notla(self, neden: str, metin: str) -> None:
        self._not = metin
        self.kapat(neden)


def istek_dogrula(v, uydu: dict) -> dict:
    """Uydudan gelen istek: biçim, cihaz ve özet. Özet burada yeniden hesaplanır: gösterilen içerik imzalanan içeriktir."""
    if not isinstance(v, dict) or set(v) != {*_ALANLAR, "ozet_sha256"}:
        raise uzakonay.UzakOnayError("istek biçimi tanınmadı")
    if v["surum"] != uzakonay.SURUM or not isinstance(v["id"], str) or not re.fullmatch(r"[0-9a-f]{32}", v["id"]):
        raise uzakonay.UzakOnayError("istek kimliği ya da sürümü geçersiz")
    if v["cihaz_id"] != uydu["cihaz"]:
        raise uzakonay.UzakOnayError("istek başka cihaza ait")
    if (not all(isinstance(v[k], str) for k in ("baslik", "metin", "komut", "dizin")) or not isinstance(v["baglam"], dict)
            or v["seviye"] not in ("dugme", "kod")):
        raise uzakonay.UzakOnayError("istek alanları geçersiz")
    if uzakonay.ozet_hesapla({k: v[k] for k in _ALANLAR}) != v["ozet_sha256"]:
        raise uzakonay.UzakOnayError("istek özeti içerikle uyuşmuyor")
    return v


def _soru(uydu: dict, v: dict) -> tuple[str, str]:
    from .yetki import _plain
    return (_plain(f"[{uydu['ad']}] {v['baslik']}"),
            _plain(f"📟 Bu iş {uydu['ad']} cihazında yapılacak ({uydu['cihaz']}).\n\nKomut:\n{v['komut']}\nKlasör: {v['dizin']}\n\n"
                   f"{v['metin']}"))


_popen = subprocess.Popen  # testler yalnız bunu değiştirir


def ssh_komutu(u: dict) -> list[str]:
    sec = ("BatchMode=yes", "IdentitiesOnly=yes", "StrictHostKeyChecking=yes", "ConnectTimeout=10", "ServerAliveInterval=15",
           "ServerAliveCountMax=3", "ForwardAgent=no", "ClearAllForwardings=yes")
    return ["ssh", "-T", "-i", u["kimlik"], *(x for s in sec for x in ("-o", s)), "--", u["ssh"],
            f"{shlex.quote(u['bellek'])} uzak-onay uydu-dinle"]


class Role:
    """Tek uydunun aracısı: bir bağlantı boyunca istekleri sorar, kararları imzalayıp iletir."""

    def __init__(self, uydu: dict, dur: threading.Event | None = None, komut: list[str] | None = None):
        self.uydu, self.dur = uydu, dur or threading.Event()
        self.kasa = uydu["ssh"] == KASA
        self.komut = komut or ([uydu["bellek"], "kutu", "onay-koprusu", uydu["cihaz"]] if self.kasa else ssh_komutu(uydu))
        self.acik: dict[str, tuple[RoleIstek, dict]] = {}  # uydudaki istek kimliği → (yerel soru, uydunun isteği)
        self.teslim: dict[str, tuple[RoleIstek, float]] = {}  # imzalanıp gönderilen, uydunun sonucunu bekleyen
        self.p: subprocess.Popen | None = None

    def _de(self, *a) -> None:
        print(f"bellek uydu-role [{self.uydu['ad']}]:", *a, file=sys.stderr, flush=True)

    def _yolla(self, m: dict) -> bool:
        try:
            self.p.stdin.write(json.dumps({"surum": SURUM, **m}).encode() + b"\n")
            self.p.stdin.flush()
            return True
        except (OSError, ValueError):
            return False

    def baglan(self) -> bool:
        """Bağlantı kapanana ya da `dur` gelene kadar çalışır. Uydu tanınıp dinlenebildiyse True."""
        try:
            self.p = _popen(self.komut, stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        except OSError as e:
            self._de(f"bağlanılamadı ({type(e).__name__})")
            return False
        hazir, tampon, fd = False, b"", self.p.stdout.fileno()
        try:
            while not self.dur.is_set():
                self._kararlar()
                soketler = [i for i, _ in self.acik.values()]
                try:
                    okunur = select.select([fd, *soketler], [], [], 0.5)[0]
                except (OSError, ValueError):
                    continue
                if fd not in okunur:
                    continue
                parca = os.read(fd, 65536)
                if not parca or len(tampon) > 4 * ISTEK_AZAMI:
                    break
                *satirlar, tampon = (tampon + parca).split(b"\n")
                for s in satirlar:
                    try:
                        m = json.loads(s)
                    except ValueError:
                        continue
                    if not isinstance(m, dict):
                        continue
                    if not hazir:
                        if m.get("olay") != "hazir" or m.get("surum") != SURUM or m.get("cihaz") != self.uydu["cihaz"]:
                            self._de("uydu onaya hazır değil ya da beklenen cihaz değil; hiçbir istek sorulmadı")
                            return False
                        hazir = True
                        self._de("dinleniyor")
                    else:
                        self._olay(m)
            return hazir
        finally:
            self._birak()

    def _olay(self, m: dict) -> None:
        iid = m.get("id")
        if m.get("olay") == "istek":
            self._sor(m)
        elif m.get("olay") == "kapandi" and iid in self.acik:
            i, _ = self.acik.pop(iid)
            i.kapat_notla("uyduda_kapandi", f"⏹ Kapandı: {self.uydu['ad']} ekranından yanıtlandı ya da süre doldu.")
        elif m.get("olay") == "sonuc" and m.get("karar") in ("evet", "hayir") and iid in self.teslim:
            self._bitir(iid, m.get("sonuc"))

    def _sor(self, m: dict) -> None:
        try:
            v = istek_dogrula(m.get("istek"), self.uydu)
            kalan = m.get("kalan_sn")
            if not isinstance(kalan, (int, float)) or isinstance(kalan, bool) or not kalan >= KALAN_ASGARI:
                raise uzakonay.UzakOnayError("isteğin süresi dolmuş")
            if v["id"] in self.acik or v["id"] in self.teslim:
                return
            if len(self.acik) >= ACIK_ISTEK_AZAMI:
                raise uzakonay.UzakOnayError(f"bu cihazın zaten {ACIK_ISTEK_AZAMI} açık sorusu var")
            seviye = "kod" if "kod" in (v["seviye"], uzakonay.seviye_bul(v["baglam"])) else "dugme"
            baslik, metin = _soru(self.uydu, v)
            i = RoleIstek(baslik, metin, {"tur": "uydu", "cihaz": self.uydu["cihaz"]}, seviye=seviye, omur_sn=kalan,
                          cihaz=self.uydu["ad"])
        except (uzakonay.UzakOnayError, OSError) as e:
            self._de(f"istek sorulmadı: {e}")
            return
        if not i.ulasti:
            i.kapat("gonderilemedi")
            return
        self.acik[v["id"]] = (i, v)
        self._yolla({"id": v["id"], "karar": "alindi"})

    def _kararlar(self) -> None:
        for iid, (i, v) in list(self.acik.items()):
            karar = i.isle(0.0)
            if karar is None and not i.kapali:
                continue
            del self.acik[iid]
            if karar is None:
                continue  # süre doldu: uydu da kendi süresiyle reddeder
            k = "evet" if karar else "hayir"
            imza = _imzala(self.uydu["cihaz"], iid, v["ozet_sha256"], k)
            self.teslim[iid] = (i, time.monotonic() + TESLIM_SN[self.kasa])
            if imza is None or not self._yolla({"id": iid, "karar": k, "imza": imza}):
                self._bitir(iid, None)
        for iid in [x for x, (_, son) in self.teslim.items() if time.monotonic() > son]:
            self._bitir(iid, None)

    def _bitir(self, iid: str, sonuc) -> None:
        i, _ = self.teslim.pop(iid)
        ad = self.uydu["ad"]
        if i.karar and sonuc == "onaylandi":
            i.bitir(f"✅ Onaylandı; {ad} kararı doğruladı.")
        elif i.karar:
            uzakonay._denetim("uydu_teslim_yok", id=i.id[:12], sonuc=str(sonuc)[:20])
            sohbetler = {s for s, _, _ in i._mesajlar}
            metin = (f"⚠️ Onayınız {ad} cihazında geçmedi (istek kapanmış ya da bağlantı kopmuş). "
                     "Emin olmak için cihazdaki sonucu denetleyin; gerekirse iş yeniden istenir.")
            i.bitir(metin)
            for s in sohbetler:  # bot "onaylandı" demiş olabilir: ayrı mesajla düzelt
                uzakonay._tg_gonder(i.cfg["token"], s, f"{metin}\n{i.icerik['baslik']} · Özet: {i.ozet[:12]}")
        else:
            i.bitir("❌ Reddedildi.")

    def _birak(self) -> None:
        for i, _ in self.acik.values():
            i.kapat_notla("uydu_baglantisi_kapandi", f"⏹ {self.uydu['ad']} bağlantısı kapandı; onay verilmedi. "
                          "İstek hâlâ açıksa bağlantı gelince yeniden sorulur.")
        self.acik = {}
        for iid in list(self.teslim):
            self._bitir(iid, None)
        if self.p is not None:
            try:
                self.p.stdin.close()
            except OSError:
                pass
            try:
                self.p.terminate()
                self.p.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                self.p.kill()
                self.p.wait()
            self.p.stdout.close()

    def surdur(self) -> None:
        bekle = 2.0
        while not self.dur.is_set():
            bekle = 2.0 if self.baglan() else min(bekle * 2, 60.0)
            self.dur.wait(bekle)


def role_calistir() -> int:
    """`uydu-role`: kayıtlı bütün uyduların aracısı (ön planda; kullanıcı servisi olarak çalıştırılır)."""
    import fcntl
    liste = uydular()
    if uzakonay.ayar() is None or acik_anahtar() is None or not liste:
        print("bellek uydu-role: bu cihazda Telegram onayı, imza anahtarı ve en az bir kayıtlı uydu gerekir", file=sys.stderr)
        return 1
    d = uzakonay.kuyruk_dizini()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open(d / "uydu-role.kilit", "w", encoding="ascii", newline="") as kilit:
        try:
            fcntl.flock(kilit, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print("bellek uydu-role: zaten çalışıyor", file=sys.stderr)
            return 1
        dur = threading.Event()
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda *_: dur.set())
        isler = [threading.Thread(target=Role(u, dur).surdur, name=u["ad"]) for u in liste]
        for t in isler:
            t.start()
        for t in isler:
            t.join()
    return 0
