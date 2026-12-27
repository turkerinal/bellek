"""Uzak onay (S-139, S-142): ekranda ya da terminalde sorulan her onayı Telegram'dan da vermek.

Kullanıcı bilgisayardan uzaktayken (ya da SSH ile bağlıyken) `yetki.ask_consent`'in
sorduğu onay (sudo eylemleri, GitHub kurulumu, otomatik senkron, cihaz işleri) ve Telegram kanalından gelen
`commit --onayla` bu kanaldan da yanıtlanabilir. Özellik VARSAYILAN KAPALIDIR; yalnız kullanıcı kendi
terminalinde `bellek uzak-onay kur` ile ve sudo şifresiyle açar (ajan ortamında RET).

Güven kaynağı (S-141): ayar root'a ait `/etc/bellek-uzak-onay.json`dır. Yeri SABİTTİR: ortam değişkeni, HOME ya da
XDG onu değiştiremez; yoksa, sahibi ya da izni yanlışsa, sembolik bağsa ya da süreç ayrı bir kullanıcı ad alanındaysa
(`unshare -r` sahte "root" dosyası gösterebilir) özellik KAPALI sayılır. Kullanıcının yazabildiği eski ayar
(`~/.config/bellek/uzak-onay.json`) hiç okunmaz. Testler yolu yalnız süreç içinden (mock) değiştirir.

Akış (protokol v2; telegram-yonlendirici 0.10.0+ ile ortak):
1. Onay gerektiğinde motor kuyruk dizininde rastgele 128 bitlik kimlikli bir istek açar: önce isteğe özel Unix
   soketini dinlemeye başlar, SONRA `istek-<id>.json`u atomik yazar (başlık, metin, bağlam, cihaz, bitiş, özet,
   seviye). Bu dosyada SIR YOKTUR.
2. Motor Telegram mesajını KENDİSİ gönderir (Bot API, `uzak_telegram`): ✅ Onayla / ❌ Reddet düğmelerinin
   `callback_data`sında isteğe özel rastgele anahtar durur. Anahtar hiçbir dosyaya ya da sokete yazılmaz; aynı
   kullanıcıyla çalışan ajan kuyruğu ve soketi görse de anahtarı bilmeden onay veremez. Mesajlar iletmeye kapalıdır
   (`protect_content`): belirteci okuyan ajan onları kendi sohbetine iletip içeriğini okuyamaz.
3. Seviye (`duzey`, S-144; kod: S-146): `dugme` Onayla'yla biter. `kod` (PIN düzeyindeki işler) Onayla'dan sonra motorun
   KENDİSİ o sohbete isteğe özel rastgele 4 haneli bir kod gönderir (kriptografik üretim, `protect_content`); kullanıcı
   aynı 4 haneyi sohbete yazar (yönlendirici Onayla anahtarıyla birlikte iletir, mesajı siler) ya da kodla gelen tuş
   takımından girer. Kod tek kullanımlık, 5 dakikalık, isteğe ve sohbete bağlıdır; istek başına 3 yanlış deneme (yazı
   ve tuş takımı ortak) isteği iptal eder; karşılaştırma sabit zamanlıdır. Kod ajanın göreceği hiçbir yere (istek
   dosyası, soket yanıtı, denetim, çıktı) yazılmaz; kapanışta kod mesajı düzenlenip kod silinir. Telegram'a iletilemezse
   Onayla düğmesi hiç gitmez ya da kod gitmez: onay çıkmaz (fail closed). PIN kurulması GEREKMEZ; kurulu PIN yalnız
   terminal içindir. Kod, Telegram sohbetine erişimi kanıtlar (bilgi kanıtlamaz): bkz. RESIDUAL-RISK.
4. İstek tek kullanımlıktır (ilk geçerli karar soketi kapatır, dosyayı siler), kısa ömürlüdür (varsayılan 10 dk).
   Karar verilince motor kendi mesajlarını düzenler (sonuç yazılır, düğmeler kalkar). Onay metni KESİLMEZ: uzunsa
   birden çok mesaja bölünür, sınırı (METIN_AZAMI) aşarsa uzak istek açılmaz (kullanıcı görmediğini onaylamasın).
5. Terminal ya da sohbete yazılan onay kodu varsa onlar da aynı anda geçerlidir: İLK GELEN KAZANIR; öteki kapatılır.
6. Her açılış, onay, ret, yanlış kod, süre dolumu ve kilit `denetim.jsonl`e (kuyruk dizini) ve vault verilmişse
   denetim sayacına (`uzak_onay`) yazılır.

Tehdit modeli ve kurulum: docs/uzak-onay.tr.md. Hiçbir onay türü sessizce/otomatik onaylanmaz.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import select
import socket
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ._io import O_BINARY

SURUM = 2  # S-142; 1 (PIN türevi ayar dosyasında) kapalı sayılır. S-146 `kod` seviyesi aynı ayarla çalışır
OMUR_VARSAYILAN = 600
OMUR_ARALIK = (60, 1800)
KILIT_HATA = 5
KILIT_PENCERE = 900
KILIT_SURE = 900
METIN_AZAMI = 14000  # onay metni; daha uzunu uzak kanaldan sorulmaz (kesilmez)
PARCA = 3500  # tek Telegram mesajı (sınır 4096)
KOD_OMUR = 300  # kodun geçerlilik süresi (sn); süre dolunca istek iptal
KOD_DENEME = 3  # istek başına toplam yanlış kod hakkı (yazı ve tuş takımı ortak)
KOD_RE = r"[0-9]{4}"
ANAHTAR_RE = r"[A-Za-z0-9_-]{22}"
_YANIT_AZAMI = 4096


class UzakOnayError(RuntimeError):
    """Uzak onay kurulamadı ya da istek açılamadı."""


# ---------------------------------------------------------------- yollar ve ayar


AYAR_YOLU = "/etc/bellek-uzak-onay.json"
AYAR_SAHIBI = 0
AYAR_AZAMI = 64 * 1024
_UID_HARITASI = "/proc/self/uid_map"
_SUDO = ("/usr/bin/sudo", "/usr/local/bin/sudo", "/run/wrappers/bin/sudo")


def ayar_yolu() -> Path:
    return Path(AYAR_YOLU)


def _ev() -> Path:
    """Hesabın parola veritabanındaki ev dizini: `HOME` çağıranın elindedir, kuyruğu ve kilidi taşıyamasın."""
    import pwd
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def eski_ayar_yolu() -> Path:
    """0.87–0.88'in kullanıcıya ait ayarı: yalnız `durum` uyarısı ve `kur` temizliği için; güven kaynağı DEĞİL."""
    return _ev() / ".config" / "bellek" / "uzak-onay.json"


def kuyruk_dizini() -> Path:
    return _ev() / ".local" / "state" / "bellek" / "uzak-onay"


def destekleniyor() -> bool:
    return hasattr(socket, "AF_UNIX") and os.name == "posix"


def _ilk_ad_alani() -> bool:
    """Süreç ilk kullanıcı ad alanında mı (Linux)? `unshare -rm` içinde kullanıcı kendi dosyasını uid 0 gösterip
    `/etc`nin üstüne bağlayabilir; orada sahiplik bir şey kanıtlamaz. Harita okunamazsa ya da procfs dosyası değilse
    (gerçeği 0 bayt görünür) hayır."""
    if not sys.platform.startswith("linux"):
        return True
    try:
        with open(_UID_HARITASI, "rb") as f:
            st = os.fstat(f.fileno())
            return stat.S_ISREG(st.st_mode) and st.st_size == 0 and f.read(256).split() == [b"0", b"0", b"4294967295"]
    except OSError:
        return False


def _guvenilir_oku() -> bytes | None:
    """Ayarın içeriği; yalnız root'a ait, başkasının yazamadığı düzenli dosyaysa (dizini de öyleyse). Yoksa None.
    Denetim AÇILAN dosya üzerinde yapılır (denetim ile okuma arasında dosya değiştirilemesin)."""
    if not _ilk_ad_alani():
        return None
    try:
        ust = os.stat(os.path.dirname(AYAR_YOLU))
        if ust.st_uid != AYAR_SAHIBI or ust.st_mode & 0o022:
            return None
        fd = os.open(AYAR_YOLU, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != AYAR_SAHIBI or st.st_mode & 0o022
                or st.st_size > AYAR_AZAMI):
            return None
        return os.read(fd, AYAR_AZAMI)
    except OSError:
        return None
    finally:
        os.close(fd)


def ayar() -> dict | None:
    """Geçerli, güvenilir ve etkin ayar; yoksa/bozuksa/kapalıysa/güvenilmezse None."""
    if not destekleniyor():
        return None
    ham = _guvenilir_oku()
    try:
        v = json.loads(ham.decode("utf-8")) if ham else None
    except ValueError:
        return None
    if not isinstance(v, dict) or v.get("surum") != SURUM or v.get("etkin") is not True:
        return None
    soh = v.get("sohbetler")
    from . import uzak_telegram
    if (not isinstance(soh, list) or not soh or not all(isinstance(s, int) and not isinstance(s, bool) for s in soh)
            or not uzak_telegram.token_gecerli(v.get("token"))):
        return None
    return v


def ayar_surumu() -> int | None:
    """Güvenilir ayar dosyasının `surum` alanı (eski PIN'li kurulumu ayırt etmek için); yoksa None."""
    ham = _guvenilir_oku() if destekleniyor() else None
    try:
        v = json.loads(ham.decode("utf-8")) if ham else None
    except ValueError:
        return None
    s = v.get("surum") if isinstance(v, dict) else None
    return s if isinstance(s, int) and not isinstance(s, bool) else None


def etkin() -> bool:
    # BELLEK_UZAK_ONAY=0: bu süreç ve alt süreçleri Telegram'a soru açmaz (testler; kapatmak yalnız kanal azaltır,
    # onay yine gerekir: kanal kalmazsa istek reddedilir).
    return destekleniyor() and os.environ.get("BELLEK_UZAK_ONAY") != "0" and _kanal_ayari() is not None


def _kanal_ayari() -> dict | None:
    """Bu cihazın onay kanalı: kendi Telegram ayarı ya da uydu ayarı (S-197: soruyu ana cihaz iletir)."""
    from . import uyduonay
    return ayar() or uyduonay.ayar()


def omur() -> int:
    """Etkin ayardaki istek ömrü (sn); ayar yoksa varsayılan."""
    return _omur(_kanal_ayari() or {})


def _omur(cfg: dict) -> int:
    o = cfg.get("omur_sn")
    if not isinstance(o, int) or isinstance(o, bool):
        return OMUR_VARSAYILAN
    return max(OMUR_ARALIK[0], min(OMUR_ARALIK[1], o))


def _yaz_atomik(p: Path, veri: dict, mod: int = 0o600) -> None:
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_BINARY, mod)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(veri, ensure_ascii=False, indent=1, sort_keys=True))
    os.replace(tmp, p)


def _root_calistir(betik: str, girdi: bytes = b"") -> None:
    """Sabit betiği root olarak çalıştırır; şifreyi sudo kullanıcının terminalinden kendisi sorar (bellek görmez)."""
    komut = ["/bin/sh", "-c", betik, "bellek-uzak-onay", AYAR_YOLU, str(os.getgid())]
    if os.getuid() != 0:
        sudo = next((x for x in _SUDO if os.access(x, os.X_OK)), None)
        if sudo is None:
            raise UzakOnayError("sudo bulunamadı: ayar root'a ait olmalı, kurulamaz")
        komut = [sudo, "--", *komut]
    try:
        rc = subprocess.run(komut, input=girdi, timeout=300).returncode
    except (OSError, subprocess.TimeoutExpired) as e:
        raise UzakOnayError(f"root adımı çalışmadı: {type(e).__name__}") from None
    if rc != 0:
        raise UzakOnayError("root adımı başarısız (sudo şifresi verilmedi ya da yetki yok); ayar değişmedi")


_YAZ = """set -eu
PATH=/usr/bin:/bin
umask 077
t=$(mktemp "$1.XXXXXX")
trap 'rm -f "$t"' EXIT
cat > "$t"
chown "0:$2" "$t"
chmod 0640 "$t"
mv -f "$t" "$1"
"""
_SIL = 'PATH=/usr/bin:/bin; rm -f -- "$1"'


def kur(sohbetler: list[int], token: str, omur_sn: int = OMUR_VARSAYILAN) -> dict:
    """Ayarı root'a ait dosyaya yazar (0640, grup = kullanıcı). Bot token'ı motorun onay mesajını kendisi
    gönderebilmesi içindir (yönlendiricinin token dosyası da aynı kullanıcıca okunur; yeni bir açıklık değildir).
    Çağıran insan kanalını DOĞRULAMIŞ olmalı; ayrıca sudo şifresi gerekir."""
    from . import uzak_telegram
    if not destekleniyor():
        raise UzakOnayError("bu sistemde uzak onay desteklenmiyor (Unix soketi yok)")
    if not uzak_telegram.token_gecerli(token):
        raise UzakOnayError("Telegram bot token'ı geçersiz (beklenen: 123456789:AA…)")
    soh = [int(s) for s in sohbetler]
    if not soh or any(s == 0 for s in soh):
        raise UzakOnayError("en az bir Telegram sohbet kimliği gerekir")
    cfg = {"surum": SURUM, "etkin": True, "sohbetler": sorted(set(soh)), "token": token,
           "omur_sn": max(OMUR_ARALIK[0], min(OMUR_ARALIK[1], int(omur_sn))), "kuruldu": _iso(time.time())}
    _root_calistir(_YAZ, json.dumps(cfg, ensure_ascii=False, indent=1, sort_keys=True).encode("utf-8"))
    if ayar() != cfg:
        raise UzakOnayError(f"ayar yazıldı ama güvenilir okunamadı ({AYAR_YOLU}); uzak onay kapalı sayılır")
    try:
        eski_ayar_yolu().unlink(missing_ok=True)  # 0.87–0.88'in PIN türevi kullanıcı dizininde kalmasın
    except OSError:
        pass
    _denetim("kuruldu", sohbet_sayisi=len(cfg["sohbetler"]), omur_sn=cfg["omur_sn"])
    return {k2: v for k2, v in cfg.items() if k2 != "token"}


def kapat() -> bool:
    """Özelliği kapatır (ayar root adımıyla silinir; token kopyası da gider). Bekleyen istekler süresi dolunca düşer."""
    var = os.path.lexists(AYAR_YOLU)
    if var:
        _root_calistir(_SIL)
        _denetim("kapatildi")
    return var


def _json_oku_kucuk(p: Path, azami: int = AYAR_AZAMI) -> object:
    """Küçük bir JSON dosyası; bağlantı (symlink) değilse ve sınırı aşmıyorsa. Okunamazsa None."""
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | O_BINARY)
    except (OSError, ValueError):
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > azami:
            return None
        return json.loads(os.read(fd, azami).decode("utf-8"))
    except (OSError, ValueError):
        return None
    finally:
        os.close(fd)


def _sohbet_kimligi(x) -> int | None:
    return x if isinstance(x, int) and not isinstance(x, bool) and x != 0 else None


def yonlendirici_durum_yollari() -> list[Path]:
    """Telegram yönlendiricisinin eşleşmiş sohbeti yazdığı durum dosyası (varsayılan ve XDG_STATE_HOME)."""
    yollar = [_ev() / ".local" / "state" / "telegram-yonlendirici" / "durum.json"]
    xdg = os.environ.get("XDG_STATE_HOME")
    if xdg and os.path.isabs(xdg):
        y = Path(xdg) / "telegram-yonlendirici" / "durum.json"
        if y not in yollar:
            yollar.append(y)
    return yollar


def yonlendirici_token() -> str | None:
    """`kur` için: Telegram yönlendiricisinin bot token dosyası (varsayılan ve XDG_CONFIG_HOME). Yalnız biçimi
    geçerliyse döner; içerik hiçbir yere yazdırılmaz."""
    from . import uzak_telegram
    yollar = [_ev() / ".config" / "telegram-yonlendirici" / "token"]
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and os.path.isabs(xdg):
        yollar.append(Path(xdg) / "telegram-yonlendirici" / "token")
    for y in yollar:
        try:
            fd = os.open(y, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | O_BINARY)
        except (OSError, ValueError):
            continue
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                continue
            t = os.read(fd, 512).decode("utf-8", "replace").strip()
        except OSError:
            continue
        finally:
            os.close(fd)
        if uzak_telegram.token_gecerli(t):
            return t
    return None


def bilinen_sohbetler() -> list[tuple[int, str]]:
    """`kur`un seçim listesi: bu hesapta bilinen Telegram sohbet kimlikleri ve nereden geldikleri.
    Yalnız ÖNERİDİR: kullanıcı kendi terminalinde seçer ve onaylar; hiçbiri kendiliğinden izinli sayılmaz."""
    kaynak: dict[int, list[str]] = {}

    def ekle(sid, ad):
        sid = _sohbet_kimligi(sid)
        if sid is not None and ad not in kaynak.setdefault(sid, []):
            kaynak[sid].append(ad)

    for y in yonlendirici_durum_yollari():
        v = _json_oku_kucuk(y)
        if isinstance(v, dict):
            ekle(v.get("chat_id"), "Telegram yönlendiricisinin eşleştiği sohbet")
    cfg = ayar()
    for sid in (cfg or {}).get("sohbetler", []):
        ekle(sid, "şu anki uzak onay ayarı")
    eski = _json_oku_kucuk(eski_ayar_yolu())
    if isinstance(eski, dict) and isinstance(eski.get("sohbetler"), list):
        for sid in eski["sohbetler"]:
            ekle(sid, "0.87–0.88 kurulumundaki eski ayar")
    return [(sid, ", ".join(ad)) for sid, ad in kaynak.items()]


def durum() -> dict:
    cfg = ayar()
    if not destekleniyor():
        return {"destek": False, "etkin": False, "sohbetler": [], "omur_sn": None, "bekleyen": 0, "kilitli": False,
                "ayar": AYAR_YOLU, "kuyruk": None, "guvenilmez": False, "eski_ayar": False, "eski_surum": False}
    from . import uyduonay
    uydu = uyduonay.ayar()
    d = kuyruk_dizini()
    bekleyen = sorted(x.name for x in d.glob("istek-*.json")) if d.is_dir() else []
    kl = _kilit_oku()
    return {"destek": destekleniyor(), "etkin": cfg is not None,
            "sohbetler": (cfg or {}).get("sohbetler", []), "omur_sn": _omur(cfg) if cfg else None,
            "bekleyen": len(bekleyen), "kilitli": kl.get("bitis", 0) > time.time(),
            "ayar": str(ayar_yolu()), "kuyruk": str(d),
            "uydu": {k: uydu[k] for k in ("cihaz", "ad")} if uydu else None,
            "guvenilmez": cfg is None and uydu is None and os.path.lexists(AYAR_YOLU) and ayar_surumu() not in (1,),
            "eski_ayar": eski_ayar_yolu().exists(), "eski_surum": cfg is None and ayar_surumu() == 1}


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
    """Hatayı (yanlış anahtar) kaydeder; pencerede KILIT_HATA'ya ulaşıldıysa kanalı kilitler. Kilitlendiyse True."""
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


def _tg_gonder(token: str, sohbet: int, metin: str, dugmeler=None) -> int | None:
    from . import uzak_telegram  # ağ modülü yalnız istek açıldığında yüklenir
    return uzak_telegram.gonder(token, sohbet, metin, dugmeler)


def _tg_duzenle(token: str, sohbet: int, mesaj_id: int, metin: str) -> bool:
    from . import uzak_telegram
    return uzak_telegram.duzenle(token, sohbet, mesaj_id, metin)


def seviye_bul(baglam: dict | None) -> str:
    """İsteğin Telegram'daki seviyesi, ortak düzey tablosundan (`duzey`): `dugme` (Onayla) ya da `kod` (PIN düzeyi:
    Onayla + rastgele 4 haneli kod)."""
    from . import duzey
    return "kod" if duzey.baglam_duzeyi(baglam) == duzey.PIN else "dugme"


def parcala(metin: str, boy: int = PARCA) -> list[str]:
    """Metni satır sınırında, hiçbir karakter düşürmeden parçalara böler."""
    out, kalan = [], metin
    while len(kalan) > boy:
        k = kalan.rfind("\n", 1, boy) + 1 or boy
        out.append(kalan[:k])
        kalan = kalan[k:]
    return [*out, kalan]


def _saat_metni(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


_SONUC_METNI = {True: "✅ Onaylandı.", False: "❌ Reddedildi.",
                None: "⏹ Kapandı (ekrandan yanıtlandı ya da süre doldu)."}


def _dokumu_kapat() -> None:
    """Bu süreç onay kodu taşıyacak: aynı kullanıcının süreçleri (onu başlatan ajan dahil) belleğini okuyamasın, ptrace
    edemesin (Linux `PR_SET_DUMPABLE=0`). En iyi çaba: ajan, motorun değiştirilmiş kopyasını da çalıştırabilir (RESIDUAL-RISK)."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)
    except Exception:  # noqa: BLE001 — Linux dışı: çağrı yok
        pass


def kod_uret() -> str:
    """İsteğe özel 4 haneli kod: kriptografik rastgele (`secrets`), baştaki sıfırlar korunur."""
    return f"{secrets.randbelow(10000):04d}"


class KodDurumu:
    """Bir isteğin kodu: yalnız bellekte, tek kullanımlık, kısa ömürlü, sınırlı denemeli. Kod `repr`e, dosyaya ya da
    soket yanıtına çıkmaz. Karşılaştırma sabit zamanlıdır."""
    __slots__ = ("_kod", "bitis", "kalan", "sure_bitti")

    def __init__(self):
        self._kod: str | None = None
        self.bitis = 0.0
        self.kalan = KOD_DENEME
        self.sure_bitti = False

    def __repr__(self) -> str:
        return "<KodDurumu>"

    @property
    def aktif(self) -> bool:
        return self._kod is not None

    def yeni(self, kod: str, bitis: float) -> None:
        self._kod, self.bitis = kod, bitis

    def sil(self) -> None:
        self._kod = None

    def dene(self, girilen, simdi: float) -> str:
        """dogru | yanlis | kilitli (hak bitti) | suresi_doldu | yok. Doğru kod bir kez geçer. Hak İSTEK başınadır:
        yeni kod hakkı yenilemez."""
        if self._kod is None:
            return "yok"
        if simdi >= self.bitis:
            self._kod, self.sure_bitti = None, True
            return "suresi_doldu"
        if self.kalan <= 0:
            self._kod = None
            return "kilitli"
        g = girilen if isinstance(girilen, str) and re.fullmatch(KOD_RE, girilen) else "x" * 4
        ok = hmac.compare_digest(g.encode("ascii"), self._kod.encode("ascii")) and g != "xxxx"
        if ok:
            self._kod = None  # tek kullanımlık
            return "dogru"
        self.kalan -= 1
        if self.kalan <= 0:
            self._kod = None
        return "yanlis"


class Istek:
    """Tek kullanımlık uzak onay isteği. `with Istek(...) as i: karar = i.bekle(60)`."""

    def __init__(self, baslik: str, metin: str, baglam: dict | None = None, root: Path | None = None,
                 saat=time.time, *, cihaz: str | None = None, seviye: str | None = None, omur_sn: float | None = None,
                 komut: str | None = None, dizin: str | None = None):
        cfg = self._ayar_oku()
        if cfg is None or not destekleniyor():
            raise UzakOnayError("uzak onay etkin değil")
        self.seviye = seviye or seviye_bul(baglam)
        if len(str(metin)) > METIN_AZAMI:
            raise UzakOnayError(f"onay metni uzak kanal için çok uzun ({len(str(metin))} karakter; sınır {METIN_AZAMI}): "
                                "kesilerek sorulmaz, işi küçük parçalara böl ya da bilgisayarda onayla")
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
        self.bitis_ts = simdi + (_omur(cfg) if omur_sn is None else min(omur_sn, _omur(cfg)))
        self.karar: bool | None = None
        self.kapali = False
        # Sırlar YALNIZ bu süreçte ve Telegram düğmesinde: dosyaya, sokete, denetime yazılmaz.
        self._anahtar_e = secrets.token_urlsafe(16)
        self._anahtar_h = secrets.token_urlsafe(16)
        self._tuslar: dict[str, str] = {}  # opak anahtar → "0".."9", "sil", "tamam"
        self._girilen = ""
        self._kod = KodDurumu()
        self._kod_sohbet: int | None = None
        self._not: str | None = None  # kapanış mesajının özel sonucu (süre doldu, hak bitti)
        self.ulasti = False  # onay mesajı en az bir yetkili sohbete gitti mi
        self._mesajlar: list[tuple[int, int, str]] = []  # (sohbet, mesaj_id, tür)
        icerik = {"surum": SURUM, "id": self.id, "baslik": str(baslik)[:200], "metin": str(metin),
                  "baglam": dict(baglam or {}), "cihaz": (cihaz or socket.gethostname())[:100], "seviye": self.seviye,
                  "olusturma": _iso(simdi), "bitis": _iso(self.bitis_ts), **self._ek_icerik(komut, dizin)}
        self.icerik = icerik
        self.ozet = ozet_hesapla(icerik)
        self.soket_yolu = str(self.dizin / f"s-{self.id[:16]}.sock")
        self.dosya = self.dizin / f"istek-{self.id}.json"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        # umask süreç genelidir: pencere ve uzak onay ayrı iş parçacıklarındayken 0177 kalıcı olabiliyordu (S-155).
        # Dizin 0700; `listen`den önce bağlanılamaz, izin o arada daralır.
        self.sock.bind(self.soket_yolu)
        os.chmod(self.soket_yolu, 0o600)
        self.sock.listen(4)
        self.sock.setblocking(False)
        _yaz_atomik(self.dosya, {**icerik, "bitis_ts": self.bitis_ts, "ozet_sha256": self.ozet,
                                 "soket": self.soket_yolu})
        _denetim("acildi", root, id=self.id[:12], ozet=self.ozet[:12], baslik=icerik["baslik"], seviye=self.seviye)
        self._duyur()
        self.ulasti = bool(self._mesajlar)

    # -- uydu kanalının (`uyduonay`) değiştirdiği noktalar
    def _ayar_oku(self) -> dict | None:
        return ayar()

    def _ek_icerik(self, komut: str | None, dizin: str | None) -> dict:
        return {}

    def ulasma_bekle(self, sn: float = 30.0) -> bool:
        """Soru kullanıcının sohbetine ulaştı mı? (Burada mesajı motor kendisi gönderdi: bekleme yok.)"""
        return self.ulasti

    # -- Telegram
    def _duyuru_metni(self) -> str:
        c = self.icerik
        ek = ("\n\n🔐 Bu iş çok tehlikeli sayılır: ✅ Onayla'dan sonra bu sohbete 4 haneli bir kod gelecek; aynısını "
              "yazın ya da tuşlayın. Kod yalnız bu isteği onaylar."
              if self.seviye == "kod" else "")
        return (f"🔔 {c['baslik']}\n\n{c['metin']}\n\nCihaz: {c['cihaz']} · Son: "
                f"{_saat_metni(self.bitis_ts)} · Özet: {self.ozet[:12]}{ek}")

    def _duyur(self) -> None:
        dugmeler = [("✅ Onayla", f"uo2|{self.id}|e|{self._anahtar_e}"),
                    ("❌ Reddet", f"uo2|{self.id}|h|{self._anahtar_h}")]
        *bas, son = parcala(self._duyuru_metni())
        self._son_parca = son
        for soh in self.cfg["sohbetler"]:
            for k, parca in enumerate(bas, 1):  # düğme yalnız SON parçada: hepsi ulaşmadan onay istenmez
                if _tg_gonder(self.cfg["token"], soh, f"({k}/{len(bas) + 1})\n{parca}") is None:
                    break
            else:
                mid = _tg_gonder(self.cfg["token"], soh, son, dugmeler)
                if mid is not None:
                    self._mesajlar.append((soh, mid, "duyuru"))
        if not self._mesajlar:
            _denetim("gonderilemedi", self.root, id=self.id[:12])
            print("bellek uzak-onay: Telegram'a onay mesajı gönderilemedi (ağ ya da token); ekrandan yanıtlanabilir",
                  file=sys.stderr)

    def _kod_gonder(self, soh: int, simdi: float) -> bool:
        """Onayla'dan sonra kodu YALNIZ bu sohbete gönderir (yazı ya da tuş takımıyla girilir). Gitmezse kod hemen silinir:
        onay çıkmaz."""
        _dokumu_kapat()  # kod bu süreçte tutulur: aynı kullanıcının süreçleri belleğini okuyamasın (en iyi çaba)
        kod = kod_uret()
        self._kod.yeni(kod, min(simdi + KOD_OMUR, self.bitis_ts))
        self._kod_sohbet, self._tuslar, self._girilen = soh, {}, ""

        def tus(etiket: str, anlam: str) -> tuple[str, str]:
            k = secrets.token_urlsafe(16)
            self._tuslar[k] = anlam
            return etiket, f"uo2|{self.id}|e|{k}"
        satirlar = [[tus(x, x) for x in satir] for satir in ("123", "456", "789")]
        satirlar.append([tus("⌫", "sil"), tus("0", "0"), tus("✅ Tamam", "tamam")])
        satirlar.append([("❌ Reddet", f"uo2|{self.id}|h|{self._anahtar_h}")])
        mid = _tg_gonder(self.cfg["token"], soh,
                         f"🔐 Onay kodu: {kod}\n{self.icerik['baslik']} · Özet: {self.ozet[:12]}\n"
                         f"Aynı 4 haneyi bu sohbete yazın ya da aşağıdan tuşlayıp ✅ Tamam'a basın "
                         f"({_saat_metni(self._kod.bitis)}'e kadar, {KOD_DENEME} deneme). Kodu kimseyle paylaşmayın.", satirlar)
        if mid is None:
            self._kod.sil()
            self._tuslar = {}
            return False
        self._mesajlar.append((soh, mid, "tus"))
        return True

    def _kod_sonucu(self, s: str, simdi: float) -> tuple[str, dict]:
        if s == "dogru":
            return "onaylandi", {}
        if s == "yanlis":
            if _hata_say(simdi):
                return "kilitli", {}
            return "yanlis_kod", {"kalan_deneme": max(0, self._kod.kalan)}
        if s == "suresi_doldu":
            return "suresi_doldu", {}
        return ("kilitli", {}) if s == "kilitli" else ("gecersiz", {})

    def _tusa_basildi(self, anlam: str, simdi: float) -> tuple[str, dict]:
        if anlam == "sil":
            self._girilen = self._girilen[:-1]
        elif anlam != "tamam":
            if len(self._girilen) < 8:
                self._girilen += anlam
        else:
            girilen, self._girilen = self._girilen, ""
            return self._kod_sonucu(self._kod.dene(girilen, simdi), simdi)
        return "tus", {"hane": len(self._girilen)}

    def _mesajlari_kapat(self) -> None:
        sonuc = self._not or _SONUC_METNI[self.karar]
        for soh, mid, tur in self._mesajlar:
            metin = f"{self._son_parca}\n\n{sonuc}" if tur == "duyuru" else f"🔐 Kod ekranı kapandı; kod artık geçersiz. {sonuc}"
            try:
                _tg_duzenle(self.cfg["token"], soh, mid, metin)
            except Exception as e:  # noqa: BLE001 — düzenleme süs: onay sonucu değişmez, ama sessiz değil
                print(f"bellek uzak-onay: Telegram mesajı düzenlenemedi: {type(e).__name__}", file=sys.stderr)
        self._mesajlar = []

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
        self._tuslar, self._girilen = {}, ""
        self._kod.sil()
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
        self._mesajlari_kapat()

    # -- yanıt işleme
    def _yanitla(self, conn, sonuc: str, **ek) -> None:
        try:
            conn.sendall((json.dumps({"sonuc": sonuc, **ek}) + "\n").encode())
        except OSError:
            pass

    def _hata(self, simdi: float, sonuc: str = "gecersiz", **ek) -> tuple[str, dict]:
        """Yanlış anahtar: genel kilit sayacına işler."""
        if _hata_say(simdi):
            return "kilitli", {}
        return sonuc, ek

    def _degerlendir(self, msj) -> tuple[str, dict]:
        simdi = self.saat()
        if self.kapali:
            return "kapandi", {}
        if simdi >= self.bitis_ts:
            return "suresi_doldu", {}
        if (not isinstance(msj, dict) or msj.get("surum") != SURUM or msj.get("id") != self.id
                or msj.get("karar") not in ("evet", "hayir", "kod")):
            return "gecersiz", {}
        soh = msj.get("sohbet")
        if not isinstance(soh, int) or isinstance(soh, bool) or soh not in self.cfg["sohbetler"]:
            return "gecersiz", {}
        anahtar = msj.get("anahtar")
        if not isinstance(anahtar, str) or not re.fullmatch(ANAHTAR_RE, anahtar):
            return "gecersiz", {}
        if msj["karar"] == "hayir":
            if hmac.compare_digest(anahtar, self._anahtar_h):
                return "reddedildi", {}
            return self._hata(simdi)
        if kilitli_mi(simdi):
            return "kilitli", {}
        if msj["karar"] == "kod":  # yazılan kod: Onayla anahtarı + kod, kodun gönderildiği sohbetten
            if not hmac.compare_digest(anahtar, self._anahtar_e):
                return self._hata(simdi)
            if self.seviye != "kod" or not self._kod.aktif or soh != self._kod_sohbet:
                return "gecersiz", {}
            return self._kod_sonucu(self._kod.dene(msj.get("kod"), simdi), simdi)
        anlam = next((v for k, v in self._tuslar.items() if hmac.compare_digest(anahtar, k)), None)
        if anlam is not None:
            return self._tusa_basildi(anlam, simdi) if soh == self._kod_sohbet and self._kod.aktif else ("gecersiz", {})
        if not hmac.compare_digest(anahtar, self._anahtar_e):
            return self._hata(simdi)
        if self.seviye == "dugme":
            return "onaylandi", {}
        if self._kod.aktif:  # Onayla'ya yeniden basmak kodu yenilemez, hakkı sıfırlamaz
            return ("kod_gonderildi", {"kalan_deneme": max(0, self._kod.kalan)}) if soh == self._kod_sohbet \
                else ("gecersiz", {})
        if not self._kod_gonder(soh, simdi):
            return "gecersiz", {}
        return "kod_gonderildi", {"kalan_deneme": max(0, self._kod.kalan)}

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
        elif sonuc == "yanlis_kod" and ek.get("kalan_deneme", 1) <= 0:
            self.karar, self._not = False, "❌ Deneme hakkı bitti; reddedildi."
        elif sonuc == "suresi_doldu" and self._kod.sure_bitti:
            self.karar, self._not = False, "⌛ Kodun süresi doldu; onaylanmadı."
        elif sonuc == "kilitli":
            self.karar = False
        self._yanitla(conn, sonuc, **ek)
        if sonuc not in ("suresi_doldu", "kapandi", "tus"):
            _denetim(sonuc, self.root, id=self.id[:12], ozet=self.ozet[:12],
                     sohbet=soh if isinstance(soh, int) and not isinstance(soh, bool) else None)
        if self.karar is not None:
            self.kapat("kod_suresi_doldu" if sonuc == "suresi_doldu" else
                       "yanit_kilit_ya_da_deneme_bitti" if sonuc in ("yanlis_kod", "kilitli") else None)

    def isle(self, sure: float) -> bool | None:
        """En çok `sure` saniye bağlantı bekler ve gelenleri işler. Karar verildiyse True/False, yoksa None."""
        if self.karar is not None or self.kapali:
            return self.karar
        if self.suresi_doldu():
            self.kapat("suresi_doldu")
            return None
        if self._kod.aktif and self.saat() >= self._kod.bitis:  # kod süresi doldu: istek iptal (kimse yanıt beklemesin)
            self._kod.sil()
            self.karar, self._not = False, "⌛ Kodun süresi doldu; onaylanmadı."
            self.kapat("kod_suresi_doldu")
            return False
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


def istek_ac(baslik: str, metin: str, baglam: dict | None = None, root: Path | None = None, *,
             komut: str | None = None, dizin: str | None = None) -> Istek:
    """Bu cihazın kanalına uygun isteği açar: Telegram'a kendisi soran `Istek` ya da ana cihazın ilettiği `UyduIstek`."""
    if ayar() is None:
        from . import uyduonay
        if uyduonay.ayar() is not None:
            return uyduonay.UyduIstek(baslik, metin, baglam, root=root, komut=komut, dizin=dizin)
    return Istek(baslik, metin, baglam, root=root)


def sor(baslik: str, metin: str, baglam: dict | None = None, timeout: float | None = None,
        root: Path | None = None) -> bool:
    """Yalnız uzak kanaldan sorar (terminal yokken ya da kabuk kapısı gibi çağıranlar için).
    Etkin değilse UzakOnayError. Süre dolumu ve her belirsizlik RET'tir."""
    with istek_ac(baslik, metin, baglam, root=root) as i:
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
    if not destekleniyor():
        return []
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
            out.append({k: v.get(k) for k in ("id", "baslik", "bitis", "cihaz", "ozet_sha256", "seviye")})
    return out
