import contextlib
import io
import json
from unittest.mock import patch

from bellek import audit, cli, doctor, gece, hatarapor, uyari
from .helpers import VaultCase

ESKI = "2026-11-01T00:00:00Z"
OLAY = "2026-11-09T00:00:00Z"
SONRA = "2026-11-10T00:00:00Z"
NOW = "2026-11-11T00:00:00Z"


class Pano(VaultCase):
    def status(self, *args, sy=None):
        out = io.StringIO()
        with patch.object(cli.context, "utcnow", return_value=NOW), patch("bellek.commands.sync.senkron_durum", return_value=sy or {}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["status", "--vault", str(self.root), *args]), 0)
        return json.loads(out.getvalue()) if "--json" in args else out.getvalue()

    def test_gecmis_ve_yeniden_acilma(self):
        for name in ("inject_fail", "index_fail"):
            audit.count(self.root, ESKI, name, 2)
        audit.count(self.root, OLAY, "git_fail")
        audit.count(self.root, OLAY, "failopen_total", where="night:llm")
        gece.record_run(self.root, SONRA, ok=True)
        self.assertEqual(self.status("--json")["pano"]["acik"], 1)
        uyari.kapat(self.root, SONRA, "git_fail", "Sorun giderildi ve doğrulandı")
        d = self.status("--json")
        self.assertEqual(d["pano"], dict(durum="yeşil", acik=0, eski=4, cozulen=2,
                                         oneriler=None, bayat_oran=None, senkron="kapalı"))
        self.assertEqual(d["counters"]["git_fail"], 1)
        self.assertNotIn("inject_fail", self.status())
        self.assertIn("inject_fail · açık 0 · çözülen 0 · eski 2", self.status("--detay"))
        for name in ("git_fail", "inject_fail", "index_fail"):
            audit.count(self.root, NOW, name)
        self.assertEqual(self.status("--json")["pano"]["acik"], 3)

    def test_pencere_siniri_ve_bozuk_tarih(self):
        audit.count(self.root, "2026-11-04T00:00:00Z", "index_fail")
        audit.count(self.root, "2026-11-03T23:59:59Z", "inject_fail")
        audit.count(self.root, "?", "failopen_total")
        p = self.status("--json")["pano"]
        self.assertEqual((p["acik"], p["eski"]), (2, 1))

    def test_doktor_yalniz_acik_enjeksiyon_ve_indeks_olaylarini_gosterir(self):
        for ad in ("inject_fail", "index_fail"):
            audit.count(self.root, ESKI, ad, 5)
            audit.count(self.root, NOW, ad, 2)
        uyarilar = "\n".join(doctor.check(self.root, NOW)["warnings"])
        for ad in ("inject_fail", "index_fail"):
            self.assertIn(f"{ad} (son 7 gün): 2", uyarilar)

    def test_ic_hata(self):
        hatarapor.kaydet(self.root, ESKI, "test", RuntimeError("örnek"))
        p = self.status("--json")["pano"]
        self.assertEqual((p["durum"], p["acik"]), ("kırmızı", 1))

    def test_son_gecerli_olcum(self):
        for name, values in (("proposals_open", [7, 0, -1, 1.5, None]), ("stale_oran", [0.8, 0.2, 2, "nan", True])):
            for v in values:
                audit.count(self.root, NOW, name, v)
        d = self.status("--json")
        self.assertEqual(d["pano"]["oneriler"], 0)
        self.assertIs(type(d["pano"]["oneriler"]), int)
        self.assertEqual(d["pano"]["bayat_oran"], 0.2)
        self.assertEqual(d["counters"]["proposals_open"], 0)
        self.assertEqual(d["counters"]["stale_oran"], 0.2)
        self.assertEqual(d["pano"]["durum"], "sarı")

    def test_senkron_ayrintisi_yalniz_eski_alanda(self):
        sy = dict(otomatik=True, uzak="özel", son=dict(ok=False, hata="ayrıntı"), uyarilar=["adres"])
        d = self.status("--json", sy=sy)
        self.assertEqual(d["senkron"], sy)
        self.assertEqual(d["pano"]["senkron"], "uyarı")
        self.assertEqual(d["pano"]["durum"], "sarı")
        self.assertNotIn("özel", self.status(sy=sy))
        self.assertEqual(self.status("--json", sy=dict(sy, kritik="adres"))["pano"]["durum"], "kırmızı")
