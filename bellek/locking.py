"""Süreçler arası tek yazar kilidi (D1).

POSIX'te `fcntl.flock(LOCK_EX | LOCK_NB)`, Windows'ta `msvcrt.locking(LK_NBLCK)`.
Alınamazsa BEKLEMEZ: `LockBusy` yükselir; CLI bunu `exit 75` (EX_TEMPFAIL) yapar.

İşletim sistemi kilidi süreç ölünce kendiliğinden bırakır; dolayısıyla "bayat kilit"
yalnız kilit dosyasındaki sahip bilgisinin ölü bir sürece ait olmasıdır. Bu durumda
kilit yine alınır ve `lock_recovered` olarak RAPORLANIR (sessiz değil).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


class LockBusy(RuntimeError):
    pass


def boot_id() -> str:
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform == "win32":
        return True  # Windows'ta güvenilir ucuz kontrol yok; kurtarma yalnız boot_id ile
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class WriteLock:
    """`with WriteLock(path) as lk:`; `lk.recovered` önceki sahibin öldüğünü söyler."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.fd: int | None = None
        self.recovered = False
        self.previous_owner: dict | None = None

    def __enter__(self) -> "WriteLock":
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # yalnız yeni dizinin izni
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if sys.platform == "win32":
                import msvcrt
                try:
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise LockBusy(str(self.path)) from None
            else:
                import fcntl
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    raise LockBusy(str(self.path)) from None
        except BaseException:  # LockBusy ve diğer OSError'lar: tanıtıcı sızmasın
            os.close(fd)
            raise
        self.fd = fd
        try:
            self._read_owner(fd)
        except BaseException:
            # Kilit alındıktan sonra hata (bozuk sahip bilgisi, yazma hatası): __exit__ çağrılmaz;
            # tanıtıcı ve flock süreç ölene kadar tutulmasın.
            self.fd = None
            try:
                os.close(fd)  # kapanış flock'u da bırakır
            except OSError:
                pass
            raise
        return self

    def _read_owner(self, fd: int) -> None:
        # Windows'ta os.pread yok: konumlu okuma ile aynı sonuç. Önceden b"" dönüyor ve ölü sahibin
        # kilidi Windows'ta hiç "kurtarma" olarak raporlanmıyordu.
        if hasattr(os, "pread"):
            raw = os.pread(fd, 4096, 0)
        else:
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 4096)
        if raw.strip():
            try:
                owner = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                owner = {"pid": -1, "boot_id": "?"}
            if isinstance(owner, dict) and owner.get("pid") is not None:
                self.previous_owner = owner
                same_boot = owner.get("boot_id") == boot_id()
                pid = owner.get("pid")
                # Sayı olmayan/taşan pid bozuk sahip bilgisidir: ölü sayılır (kilit zaten bizde).
                if isinstance(pid, bool) or not isinstance(pid, int):
                    pid = -1
                try:
                    alive = _pid_alive(pid)
                except (OverflowError, ValueError, OSError):
                    alive = False
                self.recovered = (not same_boot) or (not alive)
        me = json.dumps({"pid": os.getpid(), "boot_id": boot_id()}).encode()
        os.ftruncate(fd, 0)
        os.lseek(fd, 0, os.SEEK_SET)
        os.write(fd, me)

    def __exit__(self, *exc) -> None:
        if self.fd is None:
            return
        # Temiz çıkış: sahip bilgisini sil, böylece sonraki alış "kurtarma" sayılmaz.
        os.ftruncate(self.fd, 0)
        if sys.platform == "win32":
            import msvcrt
            os.lseek(self.fd, 0, os.SEEK_SET)
            msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)
        self.fd = None


class LockTimeout(TimeoutError):
    """Bekleyen kilit süresinde alınamadı (`WaitLock(timeout=...)`). OSError alt sınıfıdır."""


class WaitLock:
    """BEKLEYEN kilit (kısa kritik bölümler için: oturum durumu, git commit). WriteLock'tan farkı:
    alınamazsa hata vermez, sırasını bekler. Süreç ölünce işletim sistemi bırakır (flock/msvcrt; bayat
    kilit dosyası diye bir şey yoktur, dosyanın varlığı kilit değildir).

    `timeout` (sn): verilirse en çok bu kadar beklenir, sonra `LockTimeout`; 0 tek denemedir. Verilmezse
    süresiz bekler (eski davranış). Asılı kalan bir kanca aynı oturumun diğer kancalarını süresiz
    bekletmesin diye kanca yolu süre verir.

    Kilit dosyası silinebilir (oturum temizliği): alındıktan sonra tutulan tanıtıcının hâlâ yoldaki dosya
    olduğu doğrulanır; değilse (silinmiş/yenilenmiş) yeni dosyada yeniden denenir. Yoksa silinen eski
    düğümü kilitleyen süreç ile yeni dosyayı kilitleyen süreç aynı anda "sahip" olurdu."""

    def __init__(self, path: Path, timeout: float | None = None):
        self.path = Path(path)
        self.timeout = timeout
        self.fd: int | None = None

    def __enter__(self) -> "WaitLock":
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        deadline = None if self.timeout is None else time.monotonic() + max(0.0, self.timeout)
        delay = 0.005
        while True:
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            try:
                got = _try_lock(fd, blocking=deadline is None)
            except BaseException:
                os.close(fd)
                raise
            if got:
                if _same_file(fd, self.path):
                    self.fd = fd
                    return self
                _unlock(fd)
                os.close(fd)
                continue
            os.close(fd)
            left = deadline - time.monotonic()
            if left <= 0:
                raise LockTimeout(str(self.path))
            time.sleep(min(delay, left))
            delay = min(delay * 2, 0.05)

    def __exit__(self, *exc) -> None:
        if self.fd is None:
            return
        _unlock(self.fd)
        os.close(self.fd)
        self.fd = None


def _try_lock(fd: int, blocking: bool) -> bool:
    if sys.platform == "win32":
        import msvcrt
        if blocking:
            msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
            return True
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True
    import fcntl
    if blocking:
        fcntl.flock(fd, fcntl.LOCK_EX)
        return True
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd: int) -> None:
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


def _same_file(fd: int, path: Path) -> bool:
    """Tanıtıcı hâlâ yoldaki dosya mı? Windows'ta açık dosya silinemez: her zaman aynıdır."""
    if sys.platform == "win32":
        return True
    try:
        a, b = os.fstat(fd), os.stat(path)
    except FileNotFoundError:
        return False
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)
