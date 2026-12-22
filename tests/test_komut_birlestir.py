"""Komut birleştirme: `sync X` = `senkron X`, `update X` = `guncelleme X`.

Her alt işlem iki yazımla aynı kasa durumundan çalıştırılır; çıkış kodu, çıktı ve yazılan ayarlar aynı olmalı. Onay ve
izin denetimleri iki yazımda aynı sonucu verir. Çıplak `sync` ve `update` davranışı değişmez; yarım yazım (`sync --ac`)
sessizce senkron ya da güncelleme başlatmaz. Ağa çıkılmaz.
"""

import contextlib
import io
import json
import os
import shutil
import unittest
from unittest import mock

from bellek import cli, duzey, extra, guncelleme, isler, senkron
from bellek.commands import sync
from bellek.commands.parser import _SENKRON_OP, _SURUM_OP
from bellek.hosts import install

from .helpers import NOW
from .test_senkron_hedef import EVIL, HedefCase

ESKI = {"sync": "senkron", "update": "guncelleme"}


class Birlestir(HedefCase):
    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / "cfg"
        self.cfg.mkdir()
        for p in (mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.cfg), "XDG_CACHE_HOME": str(self.tmp / "cache"),
                                               "BELLEK_GUNCELLEME": ""}),
                  mock.patch.object(cli.context, "utcnow", return_value=NOW)):
            p.start()
            self._p.append(p)

    def cli(self, *argv, insan=False):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.context, "_interactive_human", return_value=insan), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main([*argv, "--vault", str(self.root)])
            except SystemExit as e:
                rc = e.code
        return rc, out.getvalue(), err.getvalue()

    def ayarlar(self):
        """Alt işlemlerin yazabildiği her şey: politika, sabit hedef, otomatik ayar ve cihaz düzeyi ayar dosyaları."""
        return {"politika": (self.root / "policy.json").read_text(encoding="utf-8"),
                "hedef": senkron.hedef_oku(self.root), "otomatik": senkron.otomatik_ayar(self.root),
                "cfg": {str(p.relative_to(self.cfg)): p.read_text(encoding="utf-8")
                        for p in sorted(self.cfg.rglob("*")) if p.is_file()}}

    def iki_yazim(self, ana, *argv, insan=False):
        """Aynı başlangıçtan önce eski, sonra yeni yazım; sonuç (çıkış, çıktı, hata) ve ayarlar eşit olmalı."""
        yedek = self.tmp / "yedek"
        kaynak = ((self.root, yedek / "kasa"), (self.cfg, yedek / "cfg"))
        for a, b in kaynak:
            shutil.copytree(a, b, symlinks=True)
        eski = (self.cli(ESKI[ana], *argv, insan=insan), self.ayarlar())
        for a, b in kaynak:
            shutil.rmtree(a)
            shutil.copytree(b, a, symlinks=True)
        yeni = (self.cli(ana, *argv, insan=insan), self.ayarlar())
        shutil.rmtree(yedek)
        self.assertEqual(eski, yeni, f"{ana} {argv}")
        return yeni[0]


class AyniSonuc(Birlestir):
    def test_senkron_durum_ve_hedef(self):
        self.sabitle()
        for argv in (["durum"], ["durum", "--json"], ["hedef"], ["hedef", "--json"], ["hedef", "--remote", "origin"]):
            with self.subTest(argv=argv):
                rc, out, _ = self.iki_yazim("sync", *argv)
                self.assertEqual(rc, 0)
                self.assertTrue(out)

    def test_hedef_sabitleme_yalniz_insan_terminalinden(self):
        self.sabitle()
        self.git("remote", "set-url", "origin", EVIL)
        rc, _, err = self.iki_yazim("sync", "hedef", "--sabitle")
        self.assertEqual(rc, 1)
        self.assertIn("kendi terminalinden", err)
        self.assertEqual(senkron.hedef_oku(self.root)["slug"], "sahip/kasa")
        self.assertEqual(self.iki_yazim("sync", "hedef", "--sabitle", insan=True)[0], 0)
        self.assertEqual(senkron.hedef_oku(self.root)["slug"], "kotu/depo")

    def test_otomatik_kapatma_onaysiz_acma_onayli(self):
        self.assertEqual(self.iki_yazim("sync", "otomatik")[0], 2)
        self.assertEqual(self.iki_yazim("sync", "otomatik", "--kapat")[0], 0)
        self.assertFalse(senkron.otomatik_etkin(self.root))
        for onay, kod in ((False, 1), (True, 0)):
            with self.subTest(onay=onay), mock.patch.object(sync, "_onay_al", return_value=onay) as sor:
                self.assertEqual(self.iki_yazim("sync", "otomatik", "--ac")[0], kod)
                self.assertEqual(sor.call_count, 2)  # iki yazım da sorar
                self.assertEqual(sor.call_args_list[0], sor.call_args_list[1])  # ve aynı isteği sorar
                self.assertEqual(senkron.otomatik_etkin(self.root), onay)

    def test_surum_bildirimi(self):
        for argv in (["durum"], ["durum", "--json"], ["kapat"], ["kapat", "--json"], ["ac"],
                     ["ac", "--depo", "https://git.example.org/a/b"], ["durum", "--depo", "https://git.example.org/c/d"],
                     ["ac", "--depo", "http://guvensiz.example.org/a"]):
            with self.subTest(argv=argv):
                self.assertEqual(self.iki_yazim("update", *argv)[0], 1 if "http://" in argv[-1] else 0)

    def test_kontrol_ve_uygula(self):
        with mock.patch.object(guncelleme, "kontrol", return_value={"en_yeni": "99.0.0"}) as k, \
                mock.patch.object(extra, "tazele_gerekirse", return_value={}):
            self.assertEqual(self.iki_yazim("update", "kontrol", "--json")[0], 0)
            self.assertEqual(k.call_count, 2)
        for tamam in (True, False):
            sonuc = {"tamam": tamam, "uyarilar": [], "adimlar": [{"adim": "update", "kod": 0, "cikti": ""}]}
            with mock.patch.object(guncelleme, "uygula", return_value=sonuc) as u:
                self.assertEqual(self.iki_yazim("update", "uygula")[0], 0 if tamam else 1)
                self.assertEqual(u.call_args_list[0], u.call_args_list[1])

    def test_ciplak_guncelleme_durum_gosterir(self):
        self.assertEqual(self.cli("guncelleme"), self.cli("update", "durum"))


class CiplakKomut(Birlestir):
    """Alt işlemsiz `sync` ve `update` eski işini yapar; karışık ya da yarım yazım hiçbir işi başlatmaz."""

    def test_ciplak_sync_senkron_calistirir(self):
        res = {"remote": "origin", "branch": "main"}
        with mock.patch.object(senkron, "run", return_value=res) as run, mock.patch.object(sync, "cmd_senkron") as ayar, \
                mock.patch.object(sync, "_cihaz_yedek_oto"), mock.patch.object(sync, "_isler_sonrasi"):
            self.cli("sync", "--no-push")
            self.assertFalse(run.call_args.kwargs["push"])
            self.cli("sync", insan=True)
            self.assertTrue(run.call_args.kwargs["push"])
            self.assertEqual(run.call_count, 2)
            ayar.assert_not_called()

    def test_ciplak_update_motoru_yeniler(self):
        res = {"status": "up_to_date", "current": "1", "available": "1", "source": "x"}
        with mock.patch.object(install, "update", return_value=res) as up, \
                mock.patch.object(sync, "cmd_guncelleme") as bildirim:
            self.assertEqual(self.cli("update")[0], 0)
            self.assertFalse(up.call_args.kwargs["check_only"])
            self.assertEqual(self.cli("update", "--check")[0], 0)
            self.assertTrue(up.call_args.kwargs["check_only"])
            bildirim.assert_not_called()

    def test_karisik_yazim_hata_verir_ve_is_baslatmaz(self):
        yasak = AssertionError("çalışmamalıydı")
        once = self.ayarlar()
        with mock.patch.object(senkron, "run", side_effect=yasak), mock.patch.object(senkron, "run_auto", side_effect=yasak), \
                mock.patch.object(install, "update", side_effect=yasak), \
                mock.patch.object(guncelleme, "uygula", side_effect=yasak):
            for argv in (["sync", "--ac"], ["sync", "--kapat"], ["sync", "--sabitle"], ["sync", "durum", "--otomatik"],
                         ["sync", "otomatik", "--no-push"], ["sync", "hedef", "--kontrol"],
                         ["sync", "durum", "--zamanlayici", "durum"], ["sync", "otomatik", "--ac", "--zamanli"],
                         ["update", "--depo", "https://git.example.org/a/b"], ["update", "--depo", ""],
                         ["update", "durum", "--check"], ["update", "--from", "/kaynak", "uygula"],
                         ["sync", "bilinmeyen"], ["update", "bilinmeyen"]):
                with self.subTest(argv=argv):
                    rc, out, err = self.cli(*argv, insan=True)
                    self.assertEqual((rc, out), (2, ""))
                    self.assertTrue(err)
        self.assertEqual(self.ayarlar(), once)


class AyniIzin(Birlestir):
    def test_is_izin_listesi_genislemez(self):
        """Başka cihazdan sorusuz çalışan işler: yeni yazım yalnız eski karşılığı listedeyse geçer."""
        ekler = ([], ["--json"], ["--ac"], ["--kapat"], ["--sabitle"], ["--depo", "https://git.example.org/a/b"])
        izinli = set()
        for ana, oplar in (("sync", _SENKRON_OP), ("update", _SURUM_OP)):
            for op in oplar:
                for ek in ekler:
                    eski, yeni = (isler.bellek_guvenli(["bellek", ad, op, *ek]) for ad in (ESKI[ana], ana))
                    self.assertEqual(eski, yeni, (ana, op, ek))
                    if yeni:
                        izinli.add((ana, op, *ek))
        self.assertEqual(izinli, {("update", "durum"), ("update", "durum", "--json")})
        self.assertFalse(isler.bellek_guvenli(["bellek", "update"]))

    def test_onay_duzeyi_ayni(self):
        for ana, oplar in (("sync", _SENKRON_OP), ("update", _SURUM_OP)):
            for op in oplar:
                for ek in ("", " --ac", " --kapat", " --sabitle", " && rm -rf /srv/veri"):
                    kararlar = []
                    for ad in (ESKI[ana], ana):
                        k = duzey.degerlendir(f"./bellek {ad} {op}{ek}", str(self.root), self.root)
                        kararlar.append((k.duzey, k.nedenler, k.yasak))
                    self.assertEqual(kararlar[0], kararlar[1], (ana, op, ek))

    def test_json_alanlari_bozulmadi(self):
        d = json.loads(self.cli("sync", "durum", "--json")[1])
        self.assertIn("otomatik", d)


if __name__ == "__main__":
    unittest.main()
