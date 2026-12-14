#!/usr/bin/python3 -I
"""bellek PIN yardımcısı (S-144). `bellek pin kur` bu dosyayı root'a ait `/usr/local/libexec/bellek-pin` olarak kopyalar.

Neden ayrı ve root: PIN türevi kullanıcı dosyasında dursaydı, aynı kullanıcıyla çalışan ajan onu kopyalayıp 6 haneyi
saniyeler içinde çevrimdışı denerdi. Burada türev ve deneme sayacı yalnız root'un okuduğu dosyadadır; denemenin tek yolu
bu programdır ve program sayar: 5 yanlışta 15 dk, sonra katlanarak en çok 24 saat kilit.

Kendi başına çalışır (bellek paketini içe aktarmaz; `python3 -I`). Komutlar, girdi stdin'den tek JSON satırı:
  dogrula   {"pin"}                  → {"sonuc": dogru|yanlis|kilitli|kurulu_degil, "kalan", "bekle_sn"}
  durum                              → {"kurulu", "calistir", "bekle_sn"}
  calistir  {"pin","argv","cwd"}     → PIN doğruysa argv'yi root olarak çalıştırır (yalnız kurulumda açıldıysa)
  kur       {"pin","calistir","uid"} → türevi yazar (sudoers'ta şifresiz DEĞİLDİR: sudo şifresi ister)
  kaldir                             → türevi ve sayacı siler (şifresiz DEĞİL)
PIN hiçbir çıktıya, argümana ya da dosyaya yazılmaz.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import sys
import time

AYAR = "/etc/bellek-pin.json"
DURUM = "/var/lib/bellek-pin/durum.json"
SAHIP = 0
PIN_RE = r"[0-9]{6,12}"
HAK = 5
KILIT = 900
KILIT_AZAMI = 86400
N, R, P = 2 ** 15, 8, 1
CIKIS_RET = 97
TEMIZ_ORTAM = {"PATH": "/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/bin:/sbin", "LANG": "C.UTF-8", "HOME": "/root"}

O_BINARY = getattr(os, "O_BINARY", 0)  # Windows metin kipi çevirmesin; modül tek başına kurulur

def zayif(pin):
    """Tahmin sırasının başındaki PIN'ler: aynı rakam, ardışık artan/azalan, tekrar eden kısa örüntü."""
    if not re.fullmatch(PIN_RE, pin or ""):
        return True
    fark = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    return len(fark) == 1 or any(len(pin) % k == 0 and pin == pin[:k] * (len(pin) // k) for k in (1, 2, 3))


def _turev(pin, tuz):
    return hashlib.scrypt(pin.encode(), salt=tuz, n=N, r=R, p=P, maxmem=128 * 1024 * 1024, dklen=32)


def _oku(yol):
    try:
        fd = os.open(yol, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != SAHIP or st.st_mode & 0o077:
            return None
        try:
            v = json.loads(f.read(65536).decode())
        except ValueError:
            return None
    return v if isinstance(v, dict) else None


def _yaz(yol, veri):
    d = os.path.dirname(yol)
    os.makedirs(d, mode=0o700, exist_ok=True)
    tmp = "%s.%s.tmp" % (yol, secrets.token_hex(4))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | O_BINARY, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(json.dumps(veri).encode())
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, yol)


def kur(pin, calistir, uid):
    if zayif(pin):
        return {"sonuc": "zayif"}
    tuz = secrets.token_bytes(16)
    _yaz(AYAR, {"surum": 1, "tuz": tuz.hex(), "turev": _turev(pin, tuz).hex(), "calistir": calistir is True, "uid": int(uid)})
    _yaz(DURUM, {"hata": 0, "kilit": 0, "bitis": 0})
    return {"sonuc": "kuruldu"}


def kaldir():
    for y in (AYAR, DURUM):
        try:
            os.unlink(y)
        except FileNotFoundError:
            pass
    return {"sonuc": "kaldirildi"}


def durum(simdi=None):
    simdi = time.time() if simdi is None else simdi
    c, d = _oku(AYAR), _oku(DURUM) or {}
    return {"kurulu": c is not None, "calistir": bool(c and c.get("calistir") is True),
            "bekle_sn": max(0, int(d.get("bitis", 0) - simdi + 0.999))}


def dogrula(pin, simdi=None):
    """Deneme SAYILDIKTAN sonra doğrulanır: süreç yarıda öldürülse de hak geri gelmez. Dosya kilidi yarışı önler."""
    simdi = time.time() if simdi is None else simdi
    import fcntl  # yalnız Linux/macOS; modül Windows'ta da içe aktarılabilmeli
    c = _oku(AYAR)
    if c is None:
        return {"sonuc": "kurulu_degil"}
    os.makedirs(os.path.dirname(DURUM), mode=0o700, exist_ok=True)
    kfd = os.open(DURUM + ".kilit", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | O_BINARY, 0o600)
    try:
        fcntl.flock(kfd, fcntl.LOCK_EX)
        d = _oku(DURUM)
        if d is None:  # sayaç yoksa/bozuksa hak verilmez: kilitli başlar
            d = {"hata": HAK, "kilit": 1, "bitis": simdi + KILIT}
            _yaz(DURUM, d)
        if d["bitis"] > simdi:
            return {"sonuc": "kilitli", "bekle_sn": int(d["bitis"] - simdi + 0.999)}
        if d["hata"] >= HAK:
            d["hata"] = 0
        d["hata"] += 1
        if d["hata"] >= HAK:
            d["kilit"] += 1
            d["bitis"] = simdi + min(KILIT_AZAMI, KILIT * 2 ** (min(d["kilit"], 10) - 1))
        _yaz(DURUM, d)
        if isinstance(pin, str) and re.fullmatch(PIN_RE, pin) and hmac.compare_digest(
                _turev(pin, bytes.fromhex(c["tuz"])), bytes.fromhex(c["turev"])):
            _yaz(DURUM, {"hata": 0, "kilit": 0, "bitis": 0})
            return {"sonuc": "dogru"}
        if d["hata"] >= HAK:
            return {"sonuc": "kilitli", "bekle_sn": int(d["bitis"] - simdi + 0.999)}
        return {"sonuc": "yanlis", "kalan": HAK - d["hata"]}
    finally:
        os.close(kfd)


def program_bul(ad):
    """Yolsuz program adının temiz PATH'teki yeri ya da None."""
    return next((y for y in (os.path.join(d, ad) for d in TEMIZ_ORTAM["PATH"].split(":")) if os.access(y, os.X_OK)), None)


def kok_denetimli(yol):
    """Yolu ve üstündeki her dizini yalnız root değiştirebilir mi (sembolik bağın hem kendisi hem hedefi)?"""
    for y in {os.path.normpath(yol), os.path.realpath(yol)}:
        if not os.path.isabs(y):
            return False
        while True:
            try:
                st = os.lstat(y)
            except OSError:
                return False
            if st.st_uid != 0 or (st.st_mode & 0o022 and not stat.S_ISLNK(st.st_mode)):
                return False
            if y == "/":
                break
            y = os.path.dirname(y)
    return True


def calistir(istek, exec_=os.execve):
    """PIN doğruysa argv'yi root olarak çalıştırır. Yalnız hata durumunda döner."""
    c = _oku(AYAR)
    if not c or c.get("calistir") is not True:
        return {"sonuc": "calistir_kapali"}
    argv, cwd = istek.get("argv"), istek.get("cwd")
    if (not isinstance(argv, list) or not argv or not all(isinstance(a, str) and "\0" not in a for a in argv)
            or not isinstance(cwd, str) or not os.path.isabs(cwd)):
        return {"sonuc": "gecersiz"}
    s = dogrula(istek.get("pin"))
    if s["sonuc"] != "dogru":
        return s
    prog = argv[0] if "/" in argv[0] else program_bul(argv[0])
    if not prog or not os.path.isabs(prog):
        return {"sonuc": "program_yok"}
    if not kok_denetimli(prog):  # kullanıcının yazabildiği program onaydan sonra değiştirilmiş olabilir
        return {"sonuc": "program_guvenilmez"}
    os.chdir(cwd)
    fd = os.open("/dev/null", os.O_RDONLY)
    os.dup2(fd, 0)
    os.umask(0o022)  # yardımcının kendi sıkı umask'ı komutun oluşturduğu sistem dosyalarını okunamaz yapmasın
    exec_(prog, argv, TEMIZ_ORTAM)
    return {"sonuc": "calismadi"}


def main(argv):
    if os.geteuid() != SAHIP:
        print(json.dumps({"sonuc": "root_gerekli"}))
        return CIKIS_RET
    os.umask(0o077)
    op = argv[1] if len(argv) == 2 else ""
    istek = {}
    if op in ("dogrula", "calistir", "kur"):
        try:
            istek = json.loads(sys.stdin.buffer.readline(65536).decode())
        except ValueError:
            istek = None
        if not isinstance(istek, dict):
            print(json.dumps({"sonuc": "gecersiz"}))
            return CIKIS_RET
    if op in ("dogrula", "calistir"):
        c = _oku(AYAR)
        if c is not None and os.environ.get("SUDO_UID", "") not in (str(c.get("uid")), "0"):
            print(json.dumps({"sonuc": "gecersiz"}))
            return CIKIS_RET
    if op == "dogrula":
        r = dogrula(istek.get("pin"))
    elif op == "durum":
        r = durum()
    elif op == "kur":
        r = kur(istek.get("pin"), istek.get("calistir"), istek.get("uid"))
    elif op == "kaldir":
        r = kaldir()
    elif op == "calistir":
        r = calistir(istek)
        print("bellek-pin: " + json.dumps(r), file=sys.stderr)
        return CIKIS_RET
    else:
        r = {"sonuc": "gecersiz"}
    print(json.dumps(r))
    return 0 if r.get("sonuc") in (None, "dogru", "kuruldu", "kaldirildi") else CIKIS_RET


if __name__ == "__main__":
    sys.exit(main(sys.argv))
