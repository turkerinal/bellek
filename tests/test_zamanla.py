"""S-165 `bellek zamanla`: işletim sisteminin zamanlayıcısıyla ajan görevi. Gerçek zamanlayıcı ve ajan çağrılmaz."""

import contextlib
import io
import json
import os
import plistlib
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, vault
from bellek.hosts import devir, zamanla

NOW = "2026-12-19T09:00:00Z"


class Zamanla(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-zamanla-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = vault.init_vault(self.tmp / "v")
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")})
        env.start()
        self.addCleanup(env.stop)
        self.kur = mock.patch.object(zamanla, "_kur", return_value=("systemd", []))
        self.kur_m = self.kur.start()
        self.addCleanup(self.kur.stop)

    def cli(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["zamanla", *a, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def test_ekle_liste_sil(self):
        rc, out, err = self.cli("ekle", "sabah-ozet", "--istem", "Dünkü kayıtları özetle", "--saat", "08:30",
                                "--ajan", "claude")
        self.assertEqual(rc, 0, err)
        self.assertIn("zamanlayıcı systemd", out)
        is_ = zamanla.yukle()["sabah-ozet"]
        self.assertEqual((is_["saat"], is_["ajan"], is_["mod"]), ("08:30", "claude", "oku"))
        self.assertFalse(str(zamanla.config_path()).startswith(str(self.root)), "iş listesi kasaya girmez")
        rc, out, _ = self.cli("liste")
        self.assertIn("sabah-ozet", out)
        with mock.patch.object(zamanla, "_kaldir", return_value=["x.timer"]):
            rc, out, _ = self.cli("sil", "sabah-ozet")
        self.assertEqual(rc, 0)
        self.assertEqual(zamanla.yukle(), {})

    def test_gecersiz_girdiler(self):
        for a in (["ekle", "Kötü Ad", "--istem", "x", "--saat", "08:00", "--ajan", "claude"],
                  ["ekle", "a", "--istem", "x", "--ajan", "claude"],
                  ["ekle", "a", "--istem", "x", "--saat", "25:00", "--ajan", "claude"],
                  ["ekle", "a", "--istem", "x", "--her", "5", "--ajan", "claude"],
                  ["ekle", "a", "--istem", " ", "--her", "60", "--ajan", "claude"]):
            with self.subTest(a):
                self.assertEqual(self.cli(*a)[0], 2)
        self.kur_m.assert_not_called()

    def test_yaz_ajan_oturumunda_onay_ister(self):
        with mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch.object(cli.context, "_insan_onayi", return_value=False) as sor:
            rc, _, err = self.cli("ekle", "duzelt", "--istem", "x", "--her", "60", "--ajan", "claude", "--yaz")
        self.assertEqual(rc, 1)
        sor.assert_called_once()
        self.assertEqual(zamanla.yukle(), {})

    def test_calistir_episode_yazar(self):
        self.cli("ekle", "rapor", "--istem", "Durumu yaz", "--her", "60", "--ajan", "claude")
        res = devir.Sonuc("claude", "", True, "Her şey yolunda.", "s1", 0, 3.0, {})
        with mock.patch.object(devir, "run", return_value=res) as run:
            rc, out, err = self.cli("calistir", "rapor")
        self.assertEqual(rc, 0, err)
        self.assertEqual(run.call_args.kwargs["mode"], "oku")
        self.assertEqual(run.call_args.kwargs["cwd"], self.root)
        eps = [p.read_text(encoding="utf-8") for p in (self.root / "notes").rglob("*.md") if "rapor" in p.read_text(encoding="utf-8")]
        self.assertTrue(any("Zamanlanmış görev rapor" in t for t in eps))

    def test_calistir_hata_da_kaydedilir(self):
        self.cli("ekle", "rapor", "--istem", "Durumu yaz", "--her", "60", "--ajan", "claude")
        with mock.patch.object(devir, "run", side_effect=devir.DevirError("claude bulunamadı")):
            rc, out, _ = self.cli("calistir", "rapor")
        self.assertEqual(rc, 1)
        self.assertIn("BAŞARISIZ", out)

    def test_bilinmeyen_is(self):
        self.assertEqual(self.cli("calistir", "yok")[0], 2)


class Metinler(unittest.TestCase):
    def test_systemd_ve_launchd_ve_windows(self):
        v = Path(tempfile.gettempdir()) / "kasa"
        gunluk, aralik = {"saat": "08:30"}, {"her_dk": 60}
        self.assertIn("OnCalendar=*-*-* 08:30:00", zamanla.timer_text("a", gunluk))
        self.assertIn("Persistent=true", zamanla.timer_text("a", gunluk))
        self.assertIn("OnUnitActiveSec=60min", zamanla.timer_text("a", aralik))
        self.assertIn("zamanla calistir a", zamanla.service_text(v, "a"))
        pl = plistlib.loads(zamanla.plist_bytes(v, "a", gunluk))
        self.assertEqual(pl["StartCalendarInterval"], {"Hour": 8, "Minute": 30})
        self.assertEqual(plistlib.loads(zamanla.plist_bytes(v, "a", aralik))["StartInterval"], 3600)
        x = zamanla.task_xml(v, "a", gunluk).decode("utf-16")
        self.assertIn("<DaysInterval>1</DaysInterval>", x)
        self.assertIn("T08:30:00", x)
        self.assertIn("PT60M", zamanla.task_xml(v, "a", aralik).decode("utf-16"))


if __name__ == "__main__":
    unittest.main()
