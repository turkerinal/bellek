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
        msv = fake_msvcrt()
        a, b = self.win(msv)
        with a, b:
            with WaitLock(self.root / ".locks" / "git.lock"):
                pass
        self.assertEqual(msv.calls, [(msv.LK_LOCK, 0, 1), (msv.LK_UNLCK, 0, 1)])

    def test_dead_owner_detected_without_pread(self):
        # Windows'ta os.pread yok: sahip bilgisi okunamıyorsa ölü sahibin kilidi "kurtarma" sayılmaz.
        p = self.root / ".locks" / "write.lock"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"pid": 999999, "boot_id": "baska-acilis"}))
        msv = fake_msvcrt()
        a, b = self.win(msv)
        pread = os.pread
        try:
            del os.pread
            with a, b:
                with WriteLock(p) as lk:
                    self.assertTrue(lk.recovered, "önceki boot'tan kalan sahip raporlanmalı")
        finally:
            os.pread = pread

    def test_pid_alive_on_windows_is_conservative(self):
        with mock.patch.object(sys, "platform", "win32"):
            self.assertTrue(locking._pid_alive(12345))
            self.assertFalse(locking._pid_alive(0))

    def test_boot_id_missing_is_empty(self):
        with mock.patch.object(Path, "read_text", side_effect=OSError("yok")):
            self.assertEqual(locking.boot_id(), "")


if __name__ == "__main__":
    unittest.main()
