"""İlk yanıt süresi: yanıt bu sürede başlamazsa çağrı kesilir, başladıysa (güvenlik tavanına kadar) beklenir."""

import subprocess
import sys
import time
import unittest

from bellek import _proc


def _py(code: str) -> list[str]:
    return [sys.executable, "-I", "-c", code]


class IlkYanit(unittest.TestCase):
    def test_yanit_baslarsa_ilk_sureden_uzun_beklenir(self):
        cmd = _py("import time;print('basladi',flush=True);time.sleep(1.5);print('bitti',flush=True)")
        t0 = time.monotonic()
        r = _proc.run_group_until_response(cmd, ".", None, 0.5, 30)
        self.assertGreaterEqual(time.monotonic() - t0, 1.4)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.split(), ["basladi", "bitti"])

    def test_yanit_baslamazsa_ilk_surede_kesilir(self):
        cmd = _py("import time;time.sleep(20)")
        t0 = time.monotonic()
        with self.assertRaises(_proc.FirstOutputTimeout):
            _proc.run_group_until_response(cmd, ".", None, 0.5, 30)
        self.assertLess(time.monotonic() - t0, 10)

    def test_sinyal_olmayan_satir_yanit_sayilmaz(self):
        cmd = _py("import time;print('gurultu',flush=True);time.sleep(20)")
        with self.assertRaises(_proc.FirstOutputTimeout) as cm:
            _proc.run_group_until_response(cmd, ".", None, 0.5, 30, started=lambda ln: ln.startswith("yanit"))
        self.assertIn("gurultu", cm.exception.output)

    def test_toplam_tavan_asilinca_kesilir(self):
        cmd = _py("import time;print('basladi',flush=True);time.sleep(20)")
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired) as cm:
            _proc.run_group_until_response(cmd, ".", None, 0.5, 1.5)
        self.assertNotIsInstance(cm.exception, _proc.FirstOutputTimeout)
        self.assertLess(time.monotonic() - t0, 10)

    def test_sinyalsiz_biten_surec_oldugu_gibi_doner(self):
        r = _proc.run_group_until_response(_py("import sys;sys.exit(3)"), ".", None, 5, 30)
        self.assertEqual((r.returncode, r.stdout), (3, ""))


if __name__ == "__main__":
    unittest.main()
