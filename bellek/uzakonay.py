"""Uzak onay (S-139): masaüstü onay penceresinin sorduğu her şeyi Telegram'dan İKİ AŞAMALI vermek.

Kullanıcı bilgisayardan uzaktayken (ya da kiralık uzak bir PC'de masaüstü hiç yokken) `yetki.ask_consent`'in
sorduğu onay (sudo eylemleri, GitHub kurulumu, otomatik senkron, cihaz işleri) ve Telegram kanalından gelen
`commit --onayla` bu kanaldan da yanıtlanabilir. Özellik VARSAYILAN KAPALIDIR; yalnız kullanıcı kendi
terminalinde `bellek uzak-onay kur` ile açar (ajan ortamında RET).

Akış (protokol v1, telegram-yonlendirici ile ortak):
1. Onay gerektiğinde motor kuyruk dizininde rastgele 128 bitlik kimlikli bir istek açar: önce isteğe özel Unix
   soketini dinlemeye başlar, SONRA `istek-<id>.json`u atomik yazar (başlık, metin, bağlam, cihaz, bitiş, özet).
   `ozet_sha256` isteğin tam içeriğinin (ne, hangi dosya/komut, hangi cihaz, kimlik, zaman) özetidir.
2. Yönlendirici isteği izinli sohbete düğmelerle duyurur (1. aşama: düğme), "Onayla"dan sonra PIN ister
   (2. aşama: PIN). Yanıt sokete tek satır JSON olarak gider: kimlik + özet + karar + sohbet + PIN.
3. PIN'i MOTOR doğrular (scrypt; PIN düz metin saklanmaz). Yanıt yalnız bu isteğin kimliği ve özetiyle
   geçerlidir; istek tek kullanımlıktır (ilk geçerli karar soketi kapatır, dosyayı siler), kısa ömürlüdür
   (varsayılan 10 dk). Başka isteğe taşıma (özet/kimlik farkı), yeniden oynatma (kapalı soket), eski onay
   (süre) RET'tir. İstek başına 3, 15 dakikada toplam 5 yanlış PIN: istek yanar / kanal 15 dk kilitlenir.
4. Masaüstü penceresi ya da terminal varsa onlar da aynı anda sorar: İLK GELEN KAZANIR; öteki kapatılır.
5. Her açılış, onay, ret, yanlış PIN, süre dolumu ve kilit `denetim.jsonl`e (kuyruk dizini) ve vault verilmişse
   denetim sayacına (`uzak_onay`) yazılır. Ret PIN istemez (güvenli yön).

Tehdit modeli ve kurulum: docs/uzak-onay.tr.md. Hiçbir onay türü sessizce/otomatik onaylanmaz.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import select
import socket
import stat
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ._io import O_BINARY

SURUM = 1
PIN_EN_AZ = 8
PIN_EN_COK = 64
OMUR_VARSAYILAN = 600
OMUR_ARALIK = (60, 1800)
ISTEK_DENEME = 3
KILIT_HATA = 5
KILIT_PENCERE = 900
KILIT_SURE = 900
KDF = {"ad": "scrypt", "n": 2 ** 15, "r": 8, "p": 1}
_YANIT_AZAMI = 4096


class UzakOnayError(RuntimeError):
    """Uzak onay kurulamadı ya da istek açılamadı."""


# ---------------------------------------------------------------- yollar ve ayar


def _xdg(var: str, yedek: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / yedek)


def ayar_yolu() -> Path:
    return Path(os.environ.get("BELLEK_UZAK_ONAY_AYAR")
                or _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "uzak-onay.json")


def kuyruk_dizini() -> Path:
    return Path(os.environ.get("BELLEK_UZAK_ONAY_DIZIN")
                or _xdg("XDG_STATE_HOME", ".local/state") / "bellek" / "uzak-onay")


def destekleniyor() -> bool:
    return hasattr(socket, "AF_UNIX") and hasattr(hashlib, "scrypt") and os.name == "posix"


def ayar() -> dict | None:
    """Geçerli ve etkin ayar; yoksa/bozuksa/kapalıysa None."""
    try:
        v = json.loads(ayar_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(v, dict) or v.get("surum") != SURUM or v.get("etkin") is not True:
        return None
    soh = v.get("sohbetler")
    kdf = v.get("kdf")
    if (not isinstance(soh, list) or not soh or not all(isinstance(s, int) and not isinstance(s, bool) for s in soh)
            or not isinstance(kdf, dict) or kdf.get("ad") != "scrypt" or not isinstance(v.get("dogrulayici"), str)):
        return None
    return v


def etkin() -> bool:
    return destekleniyor() and ayar() is not None


def _omur(cfg: dict) -> int:
    o = cfg.get("omur_sn")
    if not isinstance(o, int) or isinstance(o, bool):
        return OMUR_VARSAYILAN
    return max(OMUR_ARALIK[0], min(OMUR_ARALIK[1], o))


def _turet(pin: str, kdf: dict) -> bytes:
    n, r, p = int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
    return hashlib.scrypt(pin.encode("utf-8"), salt=bytes.fromhex(kdf["tuz"]), n=n, r=r, p=p,
                          maxmem=128 * r * n * p + 16 * 1024 * 1024, dklen=32)


def _yaz_atomik(p: Path, veri: dict, mod: int = 0o600) -> None:
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_BINARY, mod)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(veri, ensure_ascii=False, indent=1, sort_keys=True))
    os.replace(tmp, p)


def pin_gecerli(pin: str) -> str | None:
    """Kurulum PIN'i kuralı: 8–64 karakter, boşluk/kontrol karakteri yok. Hata metni ya da None."""
    if not isinstance(pin, str) or not (PIN_EN_AZ <= len(pin) <= PIN_EN_COK):
        return f"PIN {PIN_EN_AZ}–{PIN_EN_COK} karakter olmalı"
    if any(c.isspace() or ord(c) < 32 for c in pin):
        return "PIN boşluk ya da kontrol karakteri içeremez"
    if len(set(pin)) < 3:
        return "PIN en az 3 farklı karakter içermeli"
    return None


def kur(sohbetler: list[int], pin: str, omur_sn: int = OMUR_VARSAYILAN, kdf: dict | None = None) -> dict:
    """Ayarı yazar (0600). PIN yalnız scrypt türevi olarak saklanır. Çağıran insan kanalını DOĞRULAMIŞ olmalı."""
    if not destekleniyor():
        raise UzakOnayError("bu sistemde uzak onay desteklenmiyor (Unix soketi/scrypt yok)")
    hata = pin_gecerli(pin)
    if hata:
        raise UzakOnayError(hata)
    soh = [int(s) for s in sohbetler]
    if not soh or any(s == 0 for s in soh):
        raise UzakOnayError("en az bir Telegram sohbet kimliği gerekir")
    k = {**(kdf or KDF), "tuz": secrets.token_hex(16)}
    cfg = {"surum": SURUM, "etkin": True, "sohbetler": sorted(set(soh)), "kdf": k,
           "dogrulayici": _turet(pin, k).hex(), "omur_sn": max(OMUR_ARALIK[0], min(OMUR_ARALIK[1], int(omur_sn))),
           "kuruldu": _iso(time.time())}
    _yaz_atomik(ayar_yolu(), cfg)
    _denetim("kuruldu", sohbet_sayisi=len(cfg["sohbetler"]), omur_sn=cfg["omur_sn"])
    return {k2: v for k2, v in cfg.items() if k2 not in ("dogrulayici", "kdf")}


def kapat() -> bool:
    """Özelliği kapatır (ayar silinir; PIN türevi de gider). Bekleyen istekler süresi dolunca kendiliğinden düşer."""
    p = ayar_yolu()
    var = p.exists()
    p.unlink(missing_ok=True)
    if var:
        _denetim("kapatildi")
    return var


def durum() -> dict:
    cfg = ayar()
    d = kuyruk_dizini()
    bekleyen = sorted(x.name for x in d.glob("istek-*.json")) if d.is_dir() else []
    kl = _kilit_oku()
    return {"destek": destekleniyor(), "etkin": cfg is not None,
            "sohbetler": (cfg or {}).get("sohbetler", []), "omur_sn": _omur(cfg) if cfg else None,
            "bekleyen": len(bekleyen), "kilitli": kl.get("bitis", 0) > time.time(),
            "ayar": str(ayar_yolu()), "kuyruk": str(d)}


# ---------------------------------------------------------------- denetim ve kilit


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _denetim(olay: str, root: Path | None = None, **alan) -> None:
    kayit = {"ts": _iso(time.time()), "olay": olay, **alan}
    try:
        d = kuyruk_dizini()
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(d / "denetim.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND | O_BINARY, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8", newline="") as f:
            f.write(json.dumps(kayit, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError as e:
        print(f"bellek uzak-onay: denetim yazılamadı: {e}", file=sys.stderr)
    if root is not None:
        try:
            from . import audit
            audit.count(Path(root), kayit["ts"], "uzak_onay", olay=olay)
        except Exception as e:  # noqa: BLE001 — sayaç yazılamazsa onay akışı bozulmasın, ama sessiz değil
            print(f"bellek uzak-onay: sayaç yazılamadı: {type(e).__name__}", file=sys.stderr)


def _kilit_yolu() -> Path:
    return kuyruk_dizini() / "kilit.json"


def _kilit_oku() -> dict:
    try:
        v = json.loads(_kilit_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def kilitli_mi(simdi: float | None = None) -> bool:
    b = _kilit_oku().get("bitis", 0)
    return isinstance(b, (int, float)) and b > (simdi if simdi is not None else time.time())


def _hata_say(simdi: float) -> bool:
    """Yanlış PIN'i kaydeder; pencerede KILIT_HATA'ya ulaşıldıysa kanalı kilitler. Kilitlendiyse True."""
    kl = _kilit_oku()
    hatalar = [t for t in kl.get("hatalar", []) if isinstance(t, (int, float)) and simdi - t < KILIT_PENCERE]
    hatalar.append(simdi)
    kl["hatalar"] = hatalar
    kilit = len(hatalar) >= KILIT_HATA
    if kilit:
        kl["bitis"] = simdi + KILIT_SURE
        kl["hatalar"] = []
    try:
        _yaz_atomik(_kilit_yolu(), kl)
    except OSError:
        pass
    return kilit


# ---------------------------------------------------------------- istek


def ozet_hesapla(icerik: dict) -> str:
    return hashlib.sha256(json.dumps(icerik, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


class Istek:
    """Tek kullanımlık uzak onay isteği. `with Istek(...) as i: karar = i.bekle(60)`."""

    def __init__(self, baslik: str, metin: str, baglam: dict | None = None, root: Path | None = None,
                 saat=time.time):
        cfg = ayar()
        if cfg is None or not destekleniyor():
            raise UzakOnayError("uzak onay etkin değil")
        self.cfg, self.saat, self.root = cfg, saat, root
        self.id = secrets.token_hex(16)
        self.dizin = kuyruk_dizini()
        self.dizin.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.dizin, 0o700)
        except OSError:
            pass
        st = os.lstat(self.dizin)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
            raise UzakOnayError("kuyruk dizini güvenli değil (sembolik bağ ya da başka kullanıcı)")
        simdi = saat()
        self.bitis_ts = simdi + _omur(cfg)
        self.deneme = ISTEK_DENEME
        self.karar: bool | None = None
        self.kapali = False
        icerik = {"surum": SURUM, "id": self.id, "baslik": str(baslik)[:200], "metin": str(metin)[:4000],
                  "baglam": dict(baglam or {}), "cihaz": socket.gethostname()[:100],
                  "olusturma": _iso(simdi), "bitis": _iso(self.bitis_ts)}
        self.ozet = ozet_hesapla(icerik)
        self.soket_yolu = str(self.dizin / f"s-{self.id[:16]}.sock")
        self.dosya = self.dizin / f"istek-{self.id}.json"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        eski = os.umask(0o177)
        try:
            self.sock.bind(self.soket_yolu)
        finally:
            os.umask(eski)
        self.sock.listen(4)
        self.sock.setblocking(False)
        _yaz_atomik(self.dosya, {**icerik, "bitis_ts": self.bitis_ts, "ozet_sha256": self.ozet,
                                 "soket": self.soket_yolu})
        _denetim("acildi", root, id=self.id[:12], ozet=self.ozet[:12], baslik=icerik["baslik"])

    # -- yaşam döngüsü
    def fileno(self) -> int:
        return self.sock.fileno()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.kapat("cikis" if self.karar is None else None)

    def suresi_doldu(self) -> bool:
        return self.saat() >= self.bitis_ts

    def kapat(self, neden: str | None = None) -> None:
        if self.kapali:
            return
        self.kapali = True
        try:
            self.sock.close()
        except OSError:
            pass
        for p in (self.dosya, Path(self.soket_yolu)):
            try:
                p.unlink()
            except OSError:
                pass
        if neden:
            _denetim(neden, self.root, id=self.id[:12])

    # -- yanıt işleme
    def _yanitla(self, conn, sonuc: str, **ek) -> None:
        try:
            conn.sendall((json.dumps({"sonuc": sonuc, **ek}) + "\n").encode())
        except OSError:
            pass

    def _degerlendir(self, msj) -> tuple[str, dict]:
        simdi = self.saat()
        if self.kapali:
            return "kapandi", {}
        if simdi >= self.bitis_ts:
            return "suresi_doldu", {}
        if (not isinstance(msj, dict) or msj.get("surum") != SURUM or msj.get("id") != self.id
                or not isinstance(msj.get("ozet_sha256"), str)
                or not hmac.compare_digest(msj["ozet_sha256"], self.ozet)
                or msj.get("karar") not in ("evet", "hayir")):
            return "gecersiz", {}
        soh = msj.get("sohbet")
        if not isinstance(soh, int) or isinstance(soh, bool) or soh not in self.cfg["sohbetler"]:
            return "gecersiz", {}
        if msj["karar"] == "hayir":
            return "reddedildi", {}
        if kilitli_mi(simdi):
            return "kilitli", {}
        pin = msj.get("pin")
        if not isinstance(pin, str) or not (1 <= len(pin) <= PIN_EN_COK):
            return "gecersiz", {}
        try:
            dogru = hmac.compare_digest(_turet(pin, self.cfg["kdf"]).hex(), self.cfg["dogrulayici"])
        except (ValueError, KeyError, TypeError, MemoryError):
            return "gecersiz", {}
        if dogru:
            return "onaylandi", {}
        self.deneme -= 1
        if _hata_say(simdi):
            return "kilitli", {}
        return "yanlis_pin", {"kalan_deneme": max(0, self.deneme)}

    def _baglanti(self, conn) -> None:
        conn.settimeout(5.0)
        veri = b""
        try:
            while b"\n" not in veri and len(veri) < _YANIT_AZAMI:
                parca = conn.recv(1024)
                if not parca:
                    break
                veri += parca
        except OSError:
            pass
        try:
            msj = json.loads(veri.split(b"\n", 1)[0].decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            msj = None
        sonuc, ek = self._degerlendir(msj)
        soh = msj.get("sohbet") if isinstance(msj, dict) else None
        if sonuc == "onaylandi":
            self.karar = True
        elif sonuc == "reddedildi":
            self.karar = False
        elif sonuc == "yanlis_pin" and self.deneme <= 0:
            self.karar = False
            sonuc, ek = "yanlis_pin", {"kalan_deneme": 0}
        elif sonuc == "kilitli":
            self.karar = False
        self._yanitla(conn, sonuc, **ek)
        if sonuc not in ("suresi_doldu", "kapandi"):
            _denetim(sonuc, self.root, id=self.id[:12], ozet=self.ozet[:12],
                     sohbet=soh if isinstance(soh, int) and not isinstance(soh, bool) else None)
        if self.karar is not None:
            self.kapat("yanit_kilit_ya_da_deneme_bitti" if sonuc in ("yanlis_pin", "kilitli") else None)

    def isle(self, sure: float) -> bool | None:
        """En çok `sure` saniye bağlantı bekler ve gelenleri işler. Karar verildiyse True/False, yoksa None."""
        if self.karar is not None or self.kapali:
            return self.karar
        if self.suresi_doldu():
            self.kapat("suresi_doldu")
            return None
        try:
            hazir, _, _ = select.select([self.sock], [], [], max(0.0, sure))
        except (OSError, ValueError):
            return None
        if not hazir:
            return None
        try:
            conn, _ = self.sock.accept()
        except (BlockingIOError, OSError):
            return None
        with conn:
            self._baglanti(conn)
        return self.karar

    def bekle(self, timeout: float | None = None) -> bool | None:
        """Karar ya da süre sonuna kadar bekler. Karar: True/False; süre doldu: None (çağıran RET sayar)."""
        son = self.bitis_ts if timeout is None else min(self.bitis_ts, self.saat() + timeout)
        while not self.kapali:
            kalan = son - self.saat()
            if kalan <= 0:
                break
            k = self.isle(min(1.0, kalan))
            if k is not None:
                return k
        if self.karar is None:
            self.kapat("suresi_doldu")
        return self.karar


def sor(baslik: str, metin: str, baglam: dict | None = None, timeout: float | None = None,
        root: Path | None = None) -> bool:
    """Yalnız uzak kanaldan sorar (masaüstü/terminal yokken ya da kabuk kapısı gibi çağıranlar için).
    Etkin değilse UzakOnayError. Süre dolumu ve her belirsizlik RET'tir."""
    with Istek(baslik, metin, baglam, root=root) as i:
        return i.bekle(timeout) is True


def yanit_gonder(soket_yolu: str, mesaj: dict, zaman_asimi: float = 10.0) -> dict:
    """Test ve tanılama için istemci (yönlendirici kendi istemcisini kullanır)."""
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(zaman_asimi)
    try:
        s.connect(soket_yolu)
        s.sendall((json.dumps(mesaj) + "\n").encode())
        veri = b""
        while b"\n" not in veri:
            p = s.recv(1024)
            if not p:
                break
            veri += p
    except OSError:
        return {"sonuc": "kapandi"}
    finally:
        s.close()
    try:
        return json.loads(veri.decode() or "{}") or {"sonuc": "kapandi"}
    except ValueError:
        return {"sonuc": "kapandi"}


def bekleyenler() -> list[dict]:
    d = kuyruk_dizini()
    out = []
    if not d.is_dir():
        return out
    for p in sorted(d.glob("istek-*.json")):
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(v, dict):
            out.append({k: v.get(k) for k in ("id", "baslik", "bitis", "cihaz", "ozet_sha256")})
    return out
