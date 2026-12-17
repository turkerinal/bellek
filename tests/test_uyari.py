"""S-152: düzeldiği kanıtlanan sayaç uyarısı hemen kapanır; yeni ya da kanıtsız olay görünür kalır."""
import contextlib
import io
import unittest

from bellek import audit, cli, doctor, gece, uyari
from tests.helpers import VaultCase

ONCE, OLAY, SONRA, NOW = ("2026-12-12T00:00:00Z", "2026-12-13T06:45:34Z", "2026-12-14T00:30:00Z", "2026-12-17T12:00:00Z")
KANIT = "f14534e sonrası 5 sandbox commit'i ertelendi, hata yok"


class UyariKapanisi(VaultCase):
    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(list(argv))
        return rc, out.getvalue(), err.getvalue()

    def uyarilar(self, parca):
        return [w for w in doctor.check(self.root, NOW)["warnings"] if parca in w]

    def git_fail(self, ts=OLAY):
        audit.count(self.root, ts, "git_fail", error="RuntimeError")

    def gece_fail(self, ts=OLAY, where="night:llm"):
        audit.count(self.root, ts, "failopen_total", where=where, reason="zaman aşımı")

    def test_kanitla_kapanir_gecmis_silinmez_yeni_olay_acar(self):
        self.git_fail()
        self.assertEqual(len(self.uyarilar("git commit'i başarısız")), 1)
        self.assertEqual(uyari.kapat(self.root, SONRA, "git_fail", KANIT), 1)
        self.assertEqual(self.uyarilar("git commit'i başarısız"), [])
        self.assertEqual(sum(c["name"] == "git_fail" for c in audit.read_counters(self.root)), 1)
        self.assertEqual(doctor.check(self.root, NOW)["info"]["uyari_cozulen"], 1)
        self.git_fail("2026-12-15T00:00:00Z")
        (w,) = self.uyarilar("git commit'i başarısız")
        self.assertIn("(son 7 gün): 1 ", w)

    def test_kanitsiz_ya_da_acik_olay_yokken_reddedilir(self):
        with self.assertRaises(ValueError):
            uyari.kapat(self.root, SONRA, "git_fail", KANIT)
        self.git_fail()
        for kanit in ("", "   ", "oldu"):
            with self.assertRaises(ValueError):
                uyari.kapat(self.root, SONRA, "git_fail", kanit)
        self.assertEqual(len(self.uyarilar("git commit'i başarısız")), 1)

    def test_ayni_saniye_ve_gelecek_tarihli_kapanis_gizlemez(self):
        self.git_fail()
        audit.count(self.root, OLAY, uyari.COZULDU, uyari="git_fail", kanit=KANIT)
        audit.count(self.root, "2027-01-01T00:00:00Z", uyari.COZULDU, uyari="git_fail", kanit=KANIT)
        self.assertEqual(len(self.uyarilar("git commit'i başarısız")), 1)

    def test_sonraki_hatasiz_gece_turu_kapatir(self):
        self.gece_fail()
        gece.record_run(self.root, ONCE, ok=True)
        self.assertEqual(len(self.uyarilar("fail-open")), 1)
        gece.record_run(self.root, SONRA, ok=False, error="x")
        self.assertEqual(len(self.uyarilar("fail-open")), 1)
        gece.record_run(self.root, SONRA, ok=True, bakim=True)  # bakım turu yinelenme denetimini koşmaz
        self.assertEqual(len(self.uyarilar("fail-open")), 1)
        gece.record_run(self.root, SONRA, ok=True)
        self.assertEqual(self.uyarilar("fail-open"), [])

    def test_gece_basarisi_baska_yeri_kapatmaz(self):
        self.gece_fail()
        self.gece_fail(where="serve")
        gece.record_run(self.root, SONRA, ok=True)
        (w,) = self.uyarilar("fail-open")
        self.assertIn("serve", w)
        self.assertIn("(son 7 gün): 1 ", w)

    def test_bozuk_satir_doctoru_dusurmez_ve_gorunur_kalir(self):
        p = self.root / "log" / "counters.jsonl"
        p.parent.mkdir(exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write('[1]\n{"name":["x"]}\n{"name":"git_fail","ts":null,"labels":[]}\n')
        self.assertEqual(len(self.uyarilar("git commit'i başarısız")), 1)

    def test_cli(self):
        audit.count(self.root, uyari.datetime.now(uyari.timezone.utc).strftime("%Y-%m-%dT00:00:00Z"),
                    "git_fail", error="RuntimeError")
        rc, _, err = self.run_cli("hata", "cozuldu", "git_fail", "--vault", str(self.root))
        self.assertEqual(rc, 2)
        self.assertIn("--kanit", err)
        rc, out, err = self.run_cli("hata", "cozuldu", "git_fail", "--kanit", KANIT, "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertIn("1 olay", out)


if __name__ == "__main__":
    unittest.main()
