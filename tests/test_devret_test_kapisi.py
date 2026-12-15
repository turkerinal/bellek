"""`bellek devret --review --test KOMUT`: KOMUT kabukta çalışır (`inceleme.run_tests`); kapı onu iç komut olarak görmeli.
Düzeltmeden önce `--test "rm -rf notes"` hiçbir yazma hedefi ve onay düzeyi üretmiyordu, tek başına `rm -rf notes`
yakalanıyordu."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from bellek import shellgate

from .test_duzey_inceleme import D, Duzenek, O, P


class TestYazmaHedefi(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory(prefix="bellek-devret-test-")
        self.addCleanup(self._d.cleanup)
        kok = Path(self._d.name).resolve()
        self.kasa, self.proje = kok / "kasa", kok / "proje"
        (self.kasa / "notes").mkdir(parents=True)
        self.proje.mkdir()

    def hedefler(self, betik, cwd=None):
        return shellgate.write_targets(betik, str(cwd or self.kasa), self.kasa)

    def test_test_komutu_kasa_yazimi_sayilir(self):
        notes = str(self.kasa / "notes")
        self.assertEqual(self.hedefler("rm -rf notes"), [notes])
        for b in ('bellek devret --to claude --review --test "rm -rf notes"',
                  "./bellek devret --to claude --review --test='rm -rf notes' 'tanım'",
                  "bin/bellek devret --review --test 'true' --test 'rm -rf notes'",
                  "timeout 60 bellek devret --review --test 'bash -c \"rm -rf notes\"'",
                  "python3 -m bellek devret --review --test 'rm -rf notes'",
                  "python3 -I /x/bin/bellek devret --review --test 'rm -rf notes'",
                  "python3 bellek/cli.py --vault v devret --review --test 'rm -rf notes'"):
            self.assertIn(notes, self.hedefler(b), b)

    def test_test_komutu_proje_klasorunde_calisir(self):
        notes = str(self.kasa / "notes")
        proje = self.proje
        for b in (f"bellek devret --review --dir {self.kasa} --test 'rm -rf notes'",
                  f"bellek devret --review -d {self.kasa} --test 'rm -rf notes'",
                  f"bellek devret --review -d{self.kasa} --test 'rm -rf notes'",
                  "bellek devret --review --cwd ../kasa --test 'rm -rf notes'",
                  "bellek devret --review --cw=../kasa --test 'rm -rf notes'"):
            self.assertIn(notes, [str(Path(t).resolve()) for t in self.hedefler(b, proje)], b)
        self.assertEqual(self.hedefler("bellek devret --review --dir . --test 'rm -rf notes'", proje),
                         [str(proje / "notes")])

    def test_zararsiz_ve_test_olmayanlar(self):
        for b in ("bellek devret --to claude --review --test 'python3 -m unittest -q'",
                  "bellek devret --to claude -- --test 'rm -rf notes'",  # `--`dan sonrası görev metnidir
                  "bellek devret --to claude 'rm -rf notes'",
                  "bellek recall --test 'rm -rf notes'",
                  "echo bellek devret --test 'rm -rf notes'"):
            self.assertEqual(self.hedefler(b), [], b)

    def test_dis_cagri_komut_listesinde_kalir(self):
        komutlar = [w for w, _d in shellgate.commands("bellek devret --to claude --review --test 'ls'", str(self.kasa))]
        self.assertIn(["bellek", "devret", "--to", "claude", "--review"], komutlar)
        self.assertIn(["ls"], komutlar)


class TestOnayDuzeyi(Duzenek):
    """Onay düzeyi, test komutu tek başına yazılmış gibi olmalı."""

    def test_sarilinca_duzey_dusmez(self):
        (self.ev / "X" / "a" / "d.txt").write_text("x", encoding="utf-8", newline="\n")
        for ic in ("rm -rf ~/X", "rm -rf ~/X/{a,b}", "git push --force origin main", "cat liste | xargs rm -rf"):
            yalin = self.duzey(ic).duzey
            self.assertNotEqual(yalin, O, ic)
            sarili = f"bellek devret --to claude --review --test {shellgate.shlex.quote(ic)}"
            self.assertEqual(self.duzey(sarili).duzey, yalin, sarili)

    def test_zararsiz_test_onaysiz(self):
        self.bekle(O, "bellek devret --to claude --review --test 'python3 -m unittest discover -q'")

    def test_duzeyler(self):
        self.bekle(P, "bellek devret --to claude --review --test 'rm -rf ~/X'")
        self.bekle(D, "bellek devret --to claude --review --test 'cat liste | xargs rm -rf'")


if __name__ == "__main__":
    unittest.main()
