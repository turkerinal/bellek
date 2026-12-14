"""PIN (S-144): geri alınamaz işlerin onayı. Bu modül kullanıcı tarafıdır; türev ve deneme sayacı root yardımcısındadır
(`pinkok`, kurulu kopyası `/usr/local/libexec/bellek-pin`). PIN yalnız yardımcının stdin'ine yazılır; argümana, ortama,
dosyaya, günlüğe ya da sohbete girmez.

Kurulum yalnız kullanıcının kendi terminalinde (`bellek pin kur`, sudo şifresi ister). Kurulu değilken PIN düzeyindeki
işler Telegram'dan onaylanamaz (nedeni söylenir); masaüstü penceresi/terminal bugünkü onayla, uyarı yazarak çalışır.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from . import pinkok

YARDIMCI = "/usr/local/libexec/bellek-pin"
SUDOERS = "/etc/sudoers.d/bellek-pin"
_SUDO = ("/usr/bin/sudo", "/usr/local/bin/sudo", "/run/wrappers/bin/sudo")
PIN_RE = pinkok.PIN_RE
DENEME = 3  # istek başına


class PinError(RuntimeError):
    """PIN kurulamadı ya da yardımcı çalışmadı."""


def _sudo() -> str | None:
    return next((x for x in _SUDO if os.access(x, os.X_OK)), None)


def yardimci_guvenilir() -> bool:
    """Kurulu yardımcı root'a ait ve başkasınca yazılamaz mı (dizini de)?"""
    try:
        st, ust = os.lstat(YARDIMCI), os.stat(os.path.dirname(YARDIMCI))
    except OSError:
        return False
    import stat
    return stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not st.st_mode & 0o022 and ust.st_uid == 0 \
        and not ust.st_mode & 0o022


def _cagir(op: str, istek: dict | None = None, **kw) -> subprocess.CompletedProcess:
    """Yardımcıyı `sudo -n` ile çağırır (testler bunu süreç içi sahteyle değiştirir)."""
    sudo = _sudo()
    if sudo is None or not yardimci_guvenilir():
        raise PinError("PIN kurulu değil")
    girdi = (json.dumps(istek) + "\n").encode() if istek is not None else b""
    ek = kw or {"stdout": subprocess.PIPE, "stderr": subprocess.DEVNULL, "timeout": 30}
    try:
        return subprocess.run([sudo, "-n", "--", YARDIMCI, op], input=girdi, **ek)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PinError(f"PIN yardımcısı çalışmadı: {type(e).__name__}") from None


def _sor(op: str, istek: dict | None = None) -> dict:
    r = _cagir(op, istek)
    try:
        v = json.loads((r.stdout or b"").decode("utf-8", "replace") or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def durum() -> dict:
    """{"kurulu", "calistir", "bekle_sn"}; yardımcı yoksa/çalışmıyorsa kurulu değil."""
    try:
        v = _sor("durum")
    except PinError:
        v = {}
    return {"kurulu": v.get("kurulu") is True, "calistir": v.get("calistir") is True,
            "bekle_sn": v.get("bekle_sn") if isinstance(v.get("bekle_sn"), int) else 0}


def kurulu() -> bool:
    return durum()["kurulu"]


def _dokumu_kapat() -> None:
    """Bu süreç PIN taşıyacak: aynı kullanıcının süreçleri (onu başlatan ajan dahil) belleğini okuyamasın, ptrace
    edemesin (Linux `PR_SET_DUMPABLE=0`). En iyi çaba: ajan, motorun değiştirilmiş kopyasını da çalıştırabilir (RESIDUAL-RISK)."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0)
    except Exception:  # noqa: BLE001 — Linux dışı: çağrı yok
        pass


class Dogrulayici:
    """Bir onay isteği boyunca PIN denemeleri. Doğru PIN yalnız bu nesnede, root komutu çalıştırılana dek tutulur."""

    def __init__(self):
        _dokumu_kapat()
        self.kalan, self.kilitli, self._pin = DENEME, False, None
        self.denendi = False

    def dene(self, pin: str) -> str:
        """dogru | yanlis | kilitli | hata. İstek başına en çok DENEME yanlış; sonrası kilitli sayılır."""
        if self.kilitli or self.kalan <= 0:
            return "kilitli"
        if not isinstance(pin, str) or not re.fullmatch(PIN_RE, pin):
            s = "yanlis"  # biçimsiz giriş yardımcıya gitmez (genel kilidi boşuna tüketmez) ama isteğin hakkını yakar
        else:
            self.denendi = True
            try:
                s = _sor("dogrula", {"pin": pin}).get("sonuc")
            except PinError:
                return "hata"
        if s == "dogru":
            self._pin = pin
            return "dogru"
        if s == "yanlis":
            self.kalan -= 1
            return "yanlis"
        if s == "kilitli":
            self.kilitli = True
            return "kilitli"
        return "hata"

    def root_calistir(self, argv: list[str], cwd: str) -> int:
        """Doğrulanmış PIN'le argv'yi root yardımcısında çalıştırır; PIN bellekten silinir."""
        pin, self._pin = self._pin, None
        if pin is None:
            raise PinError("PIN doğrulanmadı")
        rc = _cagir("calistir", {"pin": pin, "argv": argv, "cwd": cwd}, timeout=3600).returncode
        if rc == pinkok.CIKIS_RET:
            raise PinError("root komutu çalıştırılmadı (yardımcı reddetti)")
        return rc


_KUR = """set -eu
PATH=/usr/bin:/bin:/usr/sbin:/sbin
umask 077
d=$(dirname "$1"); [ -d "$d" ] || install -d -m 0755 "$d"
t=$(mktemp "$1.XXXXXX"); s=$(mktemp "$2.XXXXXX")
trap 'rm -f "$t" "$s"' EXIT
cat > "$t"
chown 0:0 "$t"; chmod 0755 "$t"
printf '%s ALL=(root) NOPASSWD: %s dogrula, %s durum, %s calistir\\n' "$3" "$1" "$1" "$1" > "$s"
chown 0:0 "$s"; chmod 0440 "$s"
visudo -cqf "$s"
mv -f "$t" "$1"; mv -f "$s" "$2"
"""
_KALDIR = 'PATH=/usr/bin:/bin; "$1" kaldir >/dev/null 2>&1 || true; rm -f -- "$2" "$1"'


def _root(komut: list[str], girdi: bytes = b"") -> subprocess.CompletedProcess:
    """Şifreyi sudo kullanıcının terminalinden kendisi sorar (bellek görmez)."""
    sudo = _sudo()
    if sudo is None:
        raise PinError("sudo bulunamadı")
    try:
        r = subprocess.run([sudo, "--", *komut], input=girdi, stdout=subprocess.PIPE, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise PinError(f"root adımı çalışmadı: {type(e).__name__}") from None
    if r.returncode != 0:
        raise PinError("root adımı başarısız (sudo şifresi verilmedi ya da yetki yok)")
    return r


def kur(pin: str, calistir: bool) -> None:
    """Yardımcıyı, dar sudoers satırını ve PIN türevini kurar. Çağıran insan terminalini DOĞRULAMIŞ olmalı."""
    import getpass
    if pinkok.zayif(pin):
        raise PinError("PIN 6-12 rakam olmalı; ardışık ya da tekrar eden rakamlar kabul edilmez")
    kullanici = getpass.getuser()
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", kullanici):
        raise PinError("kullanıcı adı sudoers için uygun değil")
    kaynak = Path(pinkok.__file__).read_bytes()
    _root(["/bin/sh", "-c", _KUR, "bellek-pin", YARDIMCI, SUDOERS, kullanici], kaynak)
    r = _root([YARDIMCI, "kur"], (json.dumps({"pin": pin, "calistir": calistir, "uid": os.getuid()}) + "\n").encode())
    if b'"kuruldu"' not in (r.stdout or b"") or not kurulu():
        raise PinError("PIN yazıldı ama doğrulanamadı; `bellek pin durum` ile bak")


def kaldir() -> None:
    _root(["/bin/sh", "-c", _KALDIR, "bellek-pin", YARDIMCI, SUDOERS])
