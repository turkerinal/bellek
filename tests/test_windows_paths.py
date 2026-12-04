"""Windows dallarının mantığı (Linux'ta sahte `msvcrt` ile). Gerçek Windows çekirdek kilidini
sınamaz; çağrı sırasını, kilit baytının konumunu ve kurtarma mantığını sınar."""

import json
import os
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

from bellek import locking
from bellek.locking import LockBusy, WaitLock, WriteLock

from .helpers import VaultCase


def fake_msvcrt(busy=False):
    m = types.ModuleType("msvcrt")
    m.LK_NBLCK, m.LK_LOCK, m.LK_UNLCK = 2, 1, 0
    m.calls = []

    def lk(fd, mode, n):
        m.calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), n))
        if busy and mode == m.LK_NBLCK:
            raise OSError(13, "Permission denied")
    m.locking = lk
    return m


class WindowsLocks(VaultCase):
    def win(self, msv):
        return mock.patch.multiple(sys, platform="win32"), mock.patch.dict(sys.modules, {"msvcrt": msv})

    def test_writelock_locks_and_unlocks_byte_zero(self):
        msv = fake_msvcrt()
        a, b = self.win(msv)
        with a, b:
            with WriteLock(self.root / ".locks" / "write.lock"):
                pass
        self.assertEqual([c[0] for c in msv.calls], [msv.LK_NBLCK, msv.LK_UNLCK])
        self.assertEqual([c[1] for c in msv.calls], [0, 0], "kilit ve çözüm aynı baytta olmalı")

    def test_writelock_busy_raises_and_closes_fd(self):
        msv = fake_msvcrt(busy=True)
        a, b = self.win(msv)
        with a, b, mock.patch("os.close", wraps=os.close) as close:
            with self.assertRaises(LockBusy):
                WriteLock(self.root / ".locks" / "write.lock").__enter__()
            self.assertEqual(close.call_count, 1, "fd sızmamalı")

    def test_waitlock_blocking_mode(self):
        # Gerçek Windows'ta LK_LOCK süresiz beklemez: ~10 deneme (1 sn arayla) sonra OSError(36, EDEADLOCK)
        # verir (Win11'de 9.0 sn'de ölçüldü). Süresiz bekleyen kilit LK_NBLCK döngüsüyle yapılmalı.
        msv = fake_msvcrt()
        state = {"busy": 3}

        def lk(fd, mode, n):
            msv.calls.append((mode, os.lseek(fd, 0, os.SEEK_CUR), n))
            if mode == msv.LK_LOCK:
                raise OSError(36, "Resource deadlock avoided")
            if mode == msv.LK_NBLCK and state["busy"]:
                state["busy"] -= 1
                raise OSError(13, "Permission denied")
        msv.locking = lk
        a, b = self.win(msv)
        with a, b, mock.patch("time.sleep"):
            with WaitLock(self.root / ".locks" / "git.lock"):
                pass
        modes = [c[0] for c in msv.calls]
        self.assertNotIn(msv.LK_LOCK, modes)
        self.assertEqual(modes, [msv.LK_NBLCK] * 4 + [msv.LK_UNLCK])
        self.assertEqual({c[1] for c in msv.calls}, {0}, "hep aynı bayt")

    def test_dead_owner_detected_without_pread(self):
        # Windows'ta os.pread yok: sahip bilgisi okunamıyorsa ölü sahibin kilidi "kurtarma" sayılmaz.
        p = self.root / ".locks" / "write.lock"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"pid": 999999, "boot_id": "baska-acilis"}), encoding="utf-8", newline="")
        msv = fake_msvcrt()
        a, b = self.win(msv)
        pread = getattr(os, "pread", None)  # Windows'ta zaten yok
        try:
            if pread is not None:
                del os.pread
            with a, b:
                with WriteLock(p) as lk:
                    self.assertTrue(lk.recovered, "önceki boot'tan kalan sahip raporlanmalı")
        finally:
            if pread is not None:
                os.pread = pread

    def test_pid_alive_on_windows_asks_the_kernel(self):
        # Eskiden Windows'ta her pid "canlı" sayılıyordu; boot_id de orada boş olduğundan ölü sahibin kilidi
        # hiç kurtarma olarak raporlanmıyordu. os.kill Windows'ta süreci SONLANDIRIR: kullanılmamalı.
        with mock.patch.object(sys, "platform", "win32"), mock.patch("os.kill") as kill:
            with mock.patch.object(locking, "_win_pid_alive", return_value=False) as q:
                self.assertFalse(locking._pid_alive(12345))
                q.assert_called_once_with(12345)
            with mock.patch.object(locking, "_win_pid_alive", side_effect=OSError("ctypes yok")):
                self.assertTrue(locking._pid_alive(12345), "sorgu yapılamazsa temkinli: canlı")
            self.assertFalse(locking._pid_alive(0))
            kill.assert_not_called()

    def test_boot_id_missing_is_empty(self):
        with mock.patch.object(Path, "read_text", side_effect=OSError("yok")):
            self.assertEqual(locking.boot_id(), "")


def _hold(path, secs, ready):
    import time
    with WaitLock(Path(path)):
        Path(ready).write_text("x", encoding="utf-8", newline="")
        time.sleep(secs)


@unittest.skipUnless(sys.platform == "win32", "gerçek Windows çekirdek kilidi")
class RealWindowsLock(VaultCase):
    def test_waitlock_waits_longer_than_lk_lock_retries(self):
        import multiprocessing
        import time
        lock, ready = self.root / ".locks" / "git.lock", self.root / "hazir"
        lock.parent.mkdir(parents=True, exist_ok=True)
        pr = multiprocessing.get_context("spawn").Process(target=_hold, args=(str(lock), 11, str(ready)))
        pr.start()
        try:
            t0 = time.monotonic()
            while not ready.exists():
                self.assertLess(time.monotonic() - t0, 60, "alt süreç kilidi alamadı")
                time.sleep(0.05)
            t1 = time.monotonic()
            with WaitLock(lock):
                waited = time.monotonic() - t1
        finally:
            pr.join(30)
        self.assertGreater(waited, 9.5, "kilit gerçekten tutulmalıydı")


if __name__ == "__main__":
    unittest.main()
