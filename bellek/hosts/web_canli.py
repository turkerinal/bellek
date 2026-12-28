"""Web koşusunun salt okunur canlı izleme sunucusu (AF_UNIX, yalnız aynı kullanıcı).

Her web koşusu `XDG_RUNTIME_DIR/bellek-web/` (yoksa kullanıcıya özel 0700 klasör) altında rastgele kimlikli
0600 bir AF_UNIX soketi açar. Bağlanan sürecin kullanıcı kimliği `SO_PEERCRED` ile denetlenir; sembolik bağ
izlenmez, ölü soketler temizlenir.

Güvenlik ve gizlilik sınırları:
- Kayıt yalnız koşu no, iş adı (ya da "tek seferlik"), başlangıç, ajan, siteler ve yetkiyi taşır.
  Görev metni ve oturum adı ASLA yazılmaz.
- Olaylar en çok 200 tanedir ve yalnız bellekte durur (diske yazılmaz). Yazılan metin ve form değerleri olaya
  girmez. Bütün metinler `_tek_satir`den geçer.
- İzleme koşuyu ASLA bozmaz: soket açılamazsa, izleyici yavaşsa ya da çökerse, eski sürücüde `canli_*` yoksa
  iş aynen sürer. Tarayıcı akışı yalnız izleyen varken açılır; son izleyici gidince 5 sn içinde kapatılır.
"""

from __future__ import annotations

import collections
import contextlib
import json
import os
import re
import secrets
import select
import socket
import stat
import struct
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

OLAY_TAVANI = 200
KAPATMA_GECIKME = 2.0      # son izleyici gidince `canli_durdur()` beklemesi (< 5 sn)
MESAJ_TAVANI = 3 * 1024 * 1024
_DURUM_TAVANI = 512 * 1024
_ISTEK_TAVANI = 512
_KOSU_RE = re.compile(r"[a-f0-9]{6,32}")
_ENGELLENEN_AZAMI = 20

# İkili abone akışı çerçeve türleri (AF_UNIX: sunucu -> izleyici, tek yönlü)
TIP_DURUM = 1   # UTF-8 JSON: {"kayit": ..., "olaylar": [...]}
TIP_KARE = 2    # !I (sıra) + JPEG baytları
TIP_CANLI = 3   # boş yoklama (kopan izleyiciyi erken yakalamak için)

NEDEN_ESKI_SURUCU = "Bu tarayıcı sürücüsü canlı görüntüyü desteklemiyor; yalnız adımlar gösteriliyor."
NEDEN_KAFESSIZ = ("Ağ kafesi kapalı olduğu için canlı görüntü güvenlik nedeniyle açılmadı "
                  "(akış portu diğer yerel süreçlere açık olurdu); yalnız adımlar gösteriliyor.")
NEDEN_ACILAMADI = "Canlı görüntü açılamadı; yalnız adımlar gösteriliyor."


def destekleniyor() -> bool:
    return hasattr(socket, "AF_UNIX") and os.name == "posix"


def _tek_satir(s, azami: int = 200) -> str:
    """Denetim/yön karakterleri ve satır sonları temizlenmiş tek satır metin."""
    s = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c for c in str(s or "")
                if unicodedata.category(c) not in ("Cf", "Co", "Cs"))
    s = " ".join(s.split())
    return s if len(s) <= azami else s[:azami] + "…"


def _simdi_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _dizin_guvenli(yol: Path) -> bool:
    try:
        st = os.lstat(yol)
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()


def _soket_guvenli(yol: Path) -> bool:
    try:
        st = os.lstat(yol)
    except OSError:
        return False
    return not stat.S_ISLNK(st.st_mode) and stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid()


def soket_dizini(*, olustur: bool = False) -> Path | None:
    """`XDG_RUNTIME_DIR/bellek-web` ya da kullanıcıya özel 0700 klasör; sembolik bağ izlenmez."""
    if not destekleniyor():
        return None
    xdg = os.environ.get("XDG_RUNTIME_DIR") or ""
    if xdg and os.path.isabs(xdg) and _dizin_guvenli(Path(xdg)):
        hedef = Path(xdg) / "bellek-web"
    else:
        hedef = Path(tempfile.gettempdir()) / f"bellek-web-{os.getuid()}"
    try:
        os.lstat(hedef)
    except FileNotFoundError:
        if not olustur:
            return None
        try:
            os.mkdir(hedef, 0o700)
        except FileExistsError:
            pass
        except OSError:
            return None
    except OSError:
        return None
    if not _dizin_guvenli(hedef):
        return None
    if olustur:
        try:
            os.chmod(hedef, 0o700)
        except OSError:
            return None
    return hedef


def peer_uid(conn: socket.socket) -> int | None:
    """AF_UNIX eşinin kullanıcı kimliği (`SO_PEERCRED`); alınamazsa None (erişim reddedilir)."""
    if not hasattr(socket, "SO_PEERCRED"):
        return None
    try:
        veri = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", veri)
        return uid
    except OSError:
        return None


def _oku_tam(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        parca = s.recv(n - len(buf))
        if not parca:
            raise EOFError("bağlantı kapandı")
        buf.extend(parca)
    return bytes(buf)


def _soket_koptu(s: socket.socket) -> bool:
    """Eş taraf bağlantıyı kapattı mı (yazma beklemeden anında denetim)."""
    try:
        okunur, _, hatali = select.select([s], [], [s], 0)
        if hatali:
            return True
        if okunur:
            return s.recv(1, socket.MSG_PEEK) == b""
    except OSError:
        return True
    return False


def _satir_oku(s: socket.socket, azami: int) -> bytes:
    buf = bytearray()
    while b"\n" not in buf:
        parca = s.recv(min(4096, azami - len(buf) + 1))
        if not parca:
            break
        buf.extend(parca)
        satir, sep, _ = buf.partition(b"\n")
        if len(satir) > azami or (not sep and len(buf) > azami):
            raise ValueError("satır çok uzun")
    return bytes(buf.partition(b"\n")[0])


def mesaj_gonder(s: socket.socket, tip: int, veri: bytes) -> None:
    s.sendall(struct.pack("!BI", tip, len(veri)) + veri)


def mesaj_oku(s: socket.socket) -> tuple[int, bytes] | None:
    try:
        bas = _oku_tam(s, 5)
    except (EOFError, OSError):
        return None
    tip, uz = struct.unpack("!BI", bas)
    if tip not in (TIP_DURUM, TIP_KARE, TIP_CANLI) or uz > MESAJ_TAVANI:
        return None
    if uz == 0:
        return tip, b""
    try:
        return tip, _oku_tam(s, uz)
    except (EOFError, OSError):
        return None


def kosu_no_gecerli(kosu_no: str) -> bool:
    return bool(_KOSU_RE.fullmatch(str(kosu_no or "")))


def soket_yolu(kosu_no: str, dizin: Path | None = None) -> Path | None:
    if not kosu_no_gecerli(kosu_no):
        return None
    d = dizin if dizin is not None else soket_dizini(olustur=False)
    if d is None or not _dizin_guvenli(d):
        return None
    yol = d / f"{kosu_no}.sock"
    return yol if _soket_guvenli(yol) else None


def _olu_ise_sil(yol: Path) -> None:
    if _soket_guvenli(yol):
        with contextlib.suppress(OSError):
            yol.unlink()


def oku_durum(yol: Path, *, sure: float = 1.0) -> dict | None:
    """Tek soketten anlık kayıt ve olayları okur (akış başlatmaz). Ölü soketi temizler."""
    if not destekleniyor() or not _soket_guvenli(yol):
        return None
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(sure)
    try:
        s.connect(str(yol))
        s.sendall(b'{"istek":"durum"}\n')
        satir = _satir_oku(s, _DURUM_TAVANI)
        if not satir:
            return None
        veri = json.loads(satir.decode("utf-8"))
        return veri if isinstance(veri, dict) and isinstance(veri.get("kayit"), dict) else None
    except ConnectionRefusedError:
        _olu_ise_sil(yol)
        return None
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    finally:
        with contextlib.suppress(OSError):
            s.close()


def olu_soketleri_temizle(dizin: Path | None = None) -> int:
    """Yanıt vermeyen ölü `.sock` dosyalarını kaldırır (sembolik bağlara dokunmaz)."""
    if not destekleniyor():
        return 0
    d = dizin if dizin is not None else soket_dizini(olustur=False)
    if d is None or not _dizin_guvenli(d):
        return 0
    silinen = 0
    try:
        girdiler = list(os.scandir(d))
    except OSError:
        return 0
    for e in girdiler:
        if e.name.startswith(".") or not e.name.endswith(".sock") or e.is_symlink():
            continue
        yol = Path(e.path)
        if not _soket_guvenli(yol):
            continue
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(0.2)
        try:
            s.connect(str(yol))
        except ConnectionRefusedError:
            _olu_ise_sil(yol)
            silinen += 1
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                s.close()
    return silinen


def listele(dizin: Path | None = None) -> list[dict]:
    """Çalışan web koşularının kayıt listesi (en yeni önce). Ölü soketleri temizler; akışı açmaz."""
    if not destekleniyor():
        return []
    d = dizin if dizin is not None else soket_dizini(olustur=False)
    if d is None or not _dizin_guvenli(d):
        return []
    out: list[dict] = []
    try:
        girdiler = list(os.scandir(d))
    except OSError:
        return []
    for e in girdiler:
        if e.name.startswith(".") or not e.name.endswith(".sock") or e.is_symlink():
            continue
        yol = Path(e.path)
        if not _soket_guvenli(yol):
            continue
        veri = oku_durum(yol)
        if veri and isinstance(veri.get("kayit"), dict):
            out.append(veri["kayit"])
    out.sort(key=lambda k: str(k.get("baslangic") or ""), reverse=True)
    return out


def abone_baglan(kosu_no: str, *, dizin: Path | None = None, sure: float = 2.0) -> socket.socket:
    """Bir koşuya salt okunur canlı izleme aboneliği açar."""
    if not destekleniyor():
        raise OSError("AF_UNIX desteklenmiyor")
    yol = soket_yolu(kosu_no, dizin=dizin)
    if yol is None:
        raise FileNotFoundError(f"koşu bulunamadı: {kosu_no}")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(sure)
    try:
        s.connect(str(yol))
        s.sendall(b'{"istek":"izle"}\n')
        return s
    except BaseException:
        with contextlib.suppress(OSError):
            s.close()
        raise


class CanliSunucu:
    """Tek web koşusunun canlı izleme sunucusu. Herhangi bir hatada koşuyu bozmaz."""

    def __init__(self, *, tarayici, ajan: str, siteler: list[str], yetki: str,
                 is_adi: str | None = None, dizin: Path | None = None,
                 kapatma_gecikme: float = KAPATMA_GECIKME):
        self._t = tarayici
        self._dizin_ozel = dizin
        self._kapatma_gecikme = max(0.05, min(4.0, float(kapatma_gecikme)))
        self.kosu_no = secrets.token_hex(6)
        self._kilit = threading.Lock()
        self._kosul = threading.Condition(self._kilit)
        self._akis_kilit = threading.Lock()
        self._olaylar: collections.deque[dict] = collections.deque(maxlen=OLAY_TAVANI)
        self._olay_no = 0
        self._surum = 0
        self._izleyici = 0
        self._akis_acik = False
        self._kapat_zamanlayici: threading.Timer | None = None
        self._kapali = False
        self._sunucu: socket.socket | None = None
        self._yol: Path | None = None
        self._kabul_ip: threading.Thread | None = None
        self._istemci_ipler: set[threading.Thread] = set()
        self._istemci_soketler: set[socket.socket] = set()
        self._engellenen_set: set[str] = set()
        self._kayit: dict = {
            "kosu_no": self.kosu_no,
            "is_adi": _tek_satir(is_adi, 80) if is_adi else "tek seferlik",
            "zamanlanmis": bool(is_adi),
            "baslangic": _simdi_iso(),
            "ajan": _tek_satir(ajan, 40),
            "siteler": [_tek_satir(s, 100) for s in (siteler or [])[:30]],
            "yetki": _tek_satir(yetki, 20),
            "durum": "calisiyor",
            "url": "",
            "baslik": "",
            "goruntu": self._goruntu_bilgi(aktif=False),
            "engellenen": [],
            "sonuc_ok": None,
        }

    @property
    def yol(self) -> Path | None:
        return self._yol

    def _canli_metotlari_var(self) -> bool:
        t = self._t
        return all(callable(getattr(t, ad, None)) for ad in ("canli_baslat", "canli_durdur", "canli_kare"))

    def _goruntu_bilgi(self, *, aktif: bool, neden: str = "") -> dict:
        if not self._canli_metotlari_var():
            return {"destekli": False, "aktif": False, "neden": NEDEN_ESKI_SURUCU}
        if getattr(self._t, "ag_kafesi", True) is False:
            return {"destekli": False, "aktif": False, "neden": NEDEN_KAFESSIZ}
        return {"destekli": True, "aktif": bool(aktif), "neden": _tek_satir(neden, 200) if neden else ""}

    def baslat(self) -> bool:
        """AF_UNIX soketini 0600 izinle açar ve dinleme iş parçacığını başlatır. Başarısızsa False."""
        if not destekleniyor():
            return False
        try:
            d = self._dizin_ozel if self._dizin_ozel is not None else soket_dizini(olustur=True)
            if d is None:
                return False
            if self._dizin_ozel is not None:
                if not d.exists():
                    os.mkdir(d, 0o700)
                if not _dizin_guvenli(d):
                    return False
                os.chmod(d, 0o700)
            olu_soketleri_temizle(d)
            gecici = d / f".{self.kosu_no}.tmp"
            yol = d / f"{self.kosu_no}.sock"
            if len(os.fsencode(str(gecici))) > 100 or len(os.fsencode(str(yol))) > 100:
                return False
            for p in (gecici, yol):
                try:
                    os.lstat(p)
                    return False  # beklenmedik dosya/bağ varsa üstüne yazma
                except FileNotFoundError:
                    pass
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                s.bind(str(gecici))
                os.chmod(gecici, 0o600)
                s.listen(16)
                s.settimeout(0.5)
                os.replace(gecici, yol)  # yalnız dinlemeye hazır + 0600 olduktan sonra görünür olur
            except BaseException:
                with contextlib.suppress(OSError):
                    s.close()
                for p in (gecici, yol):
                    with contextlib.suppress(OSError):
                        if _soket_guvenli(p):
                            p.unlink()
                return False
            with self._kilit:
                if self._kapali:
                    with contextlib.suppress(OSError):
                        s.close()
                    with contextlib.suppress(OSError):
                        yol.unlink()
                    return False
                self._sunucu = s
                self._yol = yol
                ip = threading.Thread(target=self._kabul_dongusu, name=f"bellek-canli-{self.kosu_no[:6]}", daemon=True)
                self._kabul_ip = ip
            ip.start()
            return True
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            return False

    # --- olay kayıtları (koşu tarafından çağrılır; asla hata yükseltmez) ---
    def olay(self, tur: str, ozet: str, *, url: str = "", baslik: str | None = None,
             durum: str | None = None, eylem_durum: str = "") -> None:
        try:
            with self._kilit:
                self._olay_no += 1
                temiz_url = _tek_satir(url, 500) if url else ""
                kayit_olay = {
                    "no": self._olay_no,
                    "zaman": _simdi_iso(),
                    "tur": _tek_satir(tur, 30),
                    "ozet": _tek_satir(ozet, 200),
                    "url": temiz_url,
                }
                if eylem_durum:
                    kayit_olay["durum"] = _tek_satir(eylem_durum, 30)
                self._olaylar.append(kayit_olay)
                if temiz_url:
                    self._kayit["url"] = temiz_url
                if baslik is not None:
                    self._kayit["baslik"] = _tek_satir(baslik, 200)
                if durum is not None and self._kayit["durum"] != "bitti":
                    self._kayit["durum"] = _tek_satir(durum, 30)
                self._kayit["goruntu"] = self._goruntu_bilgi(
                    aktif=self._akis_acik,
                    neden=self._kayit["goruntu"].get("neden", ""),
                )
                self._surum += 1
                self._kosul.notify_all()
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            pass

    def engellenen_guncelle(self, adlar) -> None:
        try:
            if not isinstance(adlar, (list, tuple, set)):
                return
            yeniler = []
            with self._kilit:
                for a in adlar:
                    s = _tek_satir(a, 253)
                    if s and s not in self._engellenen_set and len(self._engellenen_set) < _ENGELLENEN_AZAMI:
                        self._engellenen_set.add(s)
                        self._kayit["engellenen"].append(s)
                        yeniler.append(s)
            if yeniler:
                self.olay("engellenen", "Engellenen yan alan adı: " + ", ".join(yeniler))
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            pass

    def onay_bekliyor(self, eylem: dict) -> None:
        try:
            etiket = _tek_satir(eylem.get("oge") or eylem.get("etiket") or "(adsız)", 120)
            sinif = _tek_satir(eylem.get("sinif") or "belirsiz", 30)
            url = _tek_satir(eylem.get("url") or "", 500)
            self.olay("onay_bekliyor", f"Onay bekleniyor ({sinif.replace('geri_alinamaz', 'geri alınamaz')}): «{etiket}»", url=url, durum="onay_bekliyor")
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            pass

    def onay_bitti(self) -> None:
        try:
            with self._kilit:
                if self._kayit["durum"] == "onay_bekliyor":
                    self._kayit["durum"] = "calisiyor"
                    self._surum += 1
                    self._kosul.notify_all()
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            pass

    def bitir(self, *, ok: bool, neden: str = "") -> None:
        try:
            ozet = "Görev tamamlandı" if ok else ("Görev tamamlanamadı: " + _tek_satir(neden, 150) if neden else "Görev tamamlanamadı")
            with self._kilit:
                self._kayit["durum"] = "bitti"
                self._kayit["sonuc_ok"] = bool(ok)
                self._kayit["goruntu"]["aktif"] = False
                self._olay_no += 1
                self._olaylar.append({
                    "no": self._olay_no,
                    "zaman": _simdi_iso(),
                    "tur": "bitis",
                    "ozet": _tek_satir(ozet, 200),
                    "url": self._kayit["url"],
                    "durum": "tamam" if ok else "basarisiz",
                })
                self._surum += 1
                izleyici_var = self._izleyici > 0
                self._kosul.notify_all()
            self._esitle_arkada(2.0)
            if izleyici_var:
                time.sleep(0.15)  # bağlı izleyicilerin son "bitti" olayını alması için kısa pay
        except Exception:  # noqa: BLE001 — izleme koşuyu asla bozmaz
            pass

    # --- akış yönetimi ---
    def _akis_esitle(self) -> None:
        """Akışı istenen duruma getirir (izleyen varsa açık, yoksa kapalı). Tek kilitle sıralanır: açma sürerken ayrılan
        izleyici akışı açık bırakamaz, hızlı bağlan-ayrıl sırayı bozamaz."""
        with self._akis_kilit:
            while True:
                with self._kilit:
                    istenen = self._izleyici > 0 and not self._kapali and self._kayit["durum"] != "bitti"
                    acik = self._akis_acik
                if istenen == acik:
                    return
                bilgi = self._goruntu_bilgi(aktif=False)
                acildi = False
                if bilgi["destekli"]:
                    try:
                        if istenen:
                            acildi = bool(self._t.canli_baslat())
                        else:
                            self._t.canli_durdur()
                    except Exception:  # noqa: BLE001 — akış hatası koşuyu durdurmaz
                        acildi = False
                    if istenen:
                        bilgi = self._goruntu_bilgi(aktif=acildi, neden="" if acildi else NEDEN_ACILAMADI)
                with self._kilit:
                    self._akis_acik = acildi
                    self._kayit["goruntu"] = bilgi
                    self._surum += 1
                    self._kosul.notify_all()
                if istenen and not acildi:
                    return

    def _esitle_arkada(self, bekle: float = 0.0) -> None:
        ip = threading.Thread(target=self._akis_esitle, name="bellek-canli-akis", daemon=True)
        ip.start()
        if bekle:
            ip.join(timeout=bekle)  # koşuyu en çok bu kadar bekletir; sürücü kapanırken akışı zaten kapatır

    def _izleyici_ekle(self) -> None:
        with self._kilit:
            if self._kapat_zamanlayici is not None:
                self._kapat_zamanlayici.cancel()
                self._kapat_zamanlayici = None
            self._izleyici += 1
        self._esitle_arkada()

    def _izleyici_cikar(self) -> None:
        with self._kilit:
            self._izleyici = max(0, self._izleyici - 1)
            if self._izleyici == 0 and not self._kapali:
                if self._kapat_zamanlayici is not None:
                    self._kapat_zamanlayici.cancel()
                t = threading.Timer(self._kapatma_gecikme, self._akis_esitle)
                t.daemon = True
                self._kapat_zamanlayici = t
                t.start()

    # --- soket kabul ve istemci hizmeti ---
    def _anlik_paket(self) -> tuple[int, bytes, bool, bool]:
        with self._kilit:
            veri = json.dumps({"kayit": self._kayit, "olaylar": list(self._olaylar)}, ensure_ascii=False).encode("utf-8")
            return self._surum, veri, self._akis_acik, self._kayit["durum"] == "bitti"

    def _kabul_dongusu(self) -> None:
        while not self._kapali:
            srv = self._sunucu
            if srv is None:
                return
            try:
                conn, _ = srv.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            if self._kapali:
                with contextlib.suppress(OSError):
                    conn.close()
                return
            if peer_uid(conn) != os.getuid():
                with contextlib.suppress(OSError):
                    conn.close()
                continue
            with self._kilit:
                if self._kapali or len(self._istemci_soketler) >= 32:
                    with contextlib.suppress(OSError):
                        conn.close()
                    continue
                self._istemci_soketler.add(conn)
                ip = threading.Thread(target=self._istemci_is, args=(conn,), daemon=True)
                self._istemci_ipler.add(ip)
            ip.start()

    def _istemci_is(self, conn: socket.socket) -> None:
        abone = False
        try:
            conn.settimeout(2.0)
            satir = _satir_oku(conn, _ISTEK_TAVANI)
            if not satir:
                return
            istek = json.loads(satir.decode("utf-8"))
            if not isinstance(istek, dict):
                return
            tur = istek.get("istek")
            if tur == "durum":
                _, veri, _, _ = self._anlik_paket()
                conn.sendall(veri + b"\n")
                return
            if tur != "izle":
                return
            abone = True
            self._izleyici_ekle()
            son_surum = -1
            son_kare = 0
            son_gonderim = time.monotonic()
            while not self._kapali:
                if _soket_koptu(conn):
                    break
                surum, veri, akis_acik, bitti = self._anlik_paket()
                if surum != son_surum:
                    conn.settimeout(2.0)
                    mesaj_gonder(conn, TIP_DURUM, veri)
                    son_surum = surum
                    son_gonderim = time.monotonic()
                    if bitti:
                        break
                if akis_acik and self._canli_metotlari_var():
                    try:
                        kare = self._t.canli_kare()
                    except Exception:  # noqa: BLE001 — sürücü hatası izleyiciyi düşürür, koşuyu değil
                        kare = None
                    if isinstance(kare, tuple) and len(kare) == 2:
                        sira, bayt = kare
                        if isinstance(sira, int) and sira > son_kare and isinstance(bayt, (bytes, bytearray)):
                            conn.settimeout(2.0)
                            mesaj_gonder(conn, TIP_KARE, struct.pack("!I", sira) + bytes(bayt))
                            son_kare = sira
                            son_gonderim = time.monotonic()
                if time.monotonic() - son_gonderim >= 5.0:
                    conn.settimeout(2.0)
                    mesaj_gonder(conn, TIP_CANLI, b"")
                    son_gonderim = time.monotonic()
                with self._kilit:
                    if not self._kapali and self._surum == son_surum:
                        self._kosul.wait(timeout=0.08 if self._akis_acik else 0.5)
        except (OSError, ValueError, UnicodeDecodeError):
            pass
        finally:
            with contextlib.suppress(OSError):
                conn.close()
            if abone:
                self._izleyici_cikar()
            with self._kilit:
                self._istemci_soketler.discard(conn)
                self._istemci_ipler.discard(threading.current_thread())

    def kapat(self) -> None:
        """Soketi siler, açık bağlantıları keser, zamanlayıcı ve iş parçacıklarını kapatır (idempotent)."""
        with self._kilit:
            self._kapali = True
            srv, yol = self._sunucu, self._yol
            self._sunucu = self._yol = None
            kabul_ip = self._kabul_ip
            self._kabul_ip = None
            istemciler = list(self._istemci_soketler)
            ipler = list(self._istemci_ipler)
            z = self._kapat_zamanlayici
            self._kapat_zamanlayici = None
            self._kosul.notify_all()
        if z is not None:
            z.cancel()
        if srv is not None:
            with contextlib.suppress(OSError):
                srv.close()
        if yol is not None:
            _olu_ise_sil(yol)
        for c in istemciler:
            with contextlib.suppress(OSError):
                c.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                c.close()
        self._esitle_arkada(2.0)
        ben = threading.current_thread()
        for ip in [kabul_ip, *ipler]:
            if ip is not None and ip is not ben:
                ip.join(timeout=1.5)

    def __enter__(self) -> "CanliSunucu":
        self.baslat()
        return self

    def __exit__(self, *_a) -> None:
        self.kapat()
