"""Yüklü ek paketlerin kendiliğinden güncellenmesi (0.96.0). AĞ YOK: katalog kaynağı yerel git deposu."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import extra, extra_oto

from .helpers import VaultCase

NOW = "2026-12-17T10:00:00Z"
AD = "demo-paket"


def katalog(surum):
    return {"surum": 1, "depo": "https://example.invalid/x", "paketler": [{
        "ad": AD, "surum": surum, "yol": f"paketler/{AD}",
        "ozet": {"tr": "Demo", "en": "Demo"}, "aciklama": {"tr": "x", "en": "x"},
        "anahtarlar": ["demo"], "gerekenler": [], "kurulum": "AGENTS.md"}]}


class OtoCase(VaultCase):
    def setUp(self):
        super().setUp()
        if shutil.which("git") is None:
            self.skipTest("git yok")
        self.tmp2 = Path(tempfile.mkdtemp(prefix="bellek-oto-"))
        self.addCleanup(shutil.rmtree, self.tmp2, ignore_errors=True)
        self.repo = self.tmp2 / "kaynak"
        (self.repo / "paketler" / AD).mkdir(parents=True)
        self.proj = self.tmp2 / "projeler"
        self.birim = self.tmp2 / "birim"
        self.birim.mkdir()
        self.xdg = self.tmp2 / "xdg"
        env = mock.patch.dict(os.environ, {"BELLEK_EXTRA_KAYNAK": str(self.repo), "XDG_CONFIG_HOME": str(self.xdg),
                                           "XDG_STATE_HOME": str(self.tmp2 / "state"),
                                           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})
        env.start()
        self.resmi = mock.patch.object(extra, "resmi", return_value=True).start()  # yerel depo resmi katalog yerine geçer
        self.addCleanup(mock.patch.stopall)
        self.addCleanup(env.stop)
        os.environ.pop("BELLEK_EXTRA", None)
        os.environ.pop("BELLEK_GUNCELLEME", None)
        self.surum("1.0.0", {"a.txt": "bir", "b.txt": "iki"})
        self.git("init", "-q")
        self.yayinla("1.0.0")

    def git(self, *a):
        r = subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=t", "-c", "user.email=t@localhost", *a],
                           capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)

    def surum(self, s, dosyalar):
        d = self.repo / "paketler" / AD
        for f in d.glob("*"):
            f.unlink()
        for ad, ic in dosyalar.items():
            (d / ad).write_text(ic, encoding="utf-8", newline="")
        (self.repo / "katalog.json").write_text(json.dumps(katalog(s)), encoding="utf-8", newline="")

    def yayinla(self, s, dosyalar=None):
        if dosyalar is not None:
            self.surum(s, dosyalar)
        else:
            (self.repo / "katalog.json").write_text(json.dumps(katalog(s)), encoding="utf-8", newline="")
        self.git("add", ".")
        self.git("commit", "-q", "-m", s)

    def kur(self):
        self.hedef = self.proj / AD
        extra.kur(self.root, AD, self.hedef, proj_dir=self.proj, now=NOW)

    def calistir(self, **kw):
        kw.setdefault("birim_dizini", self.birim)
        kw.setdefault("calis", lambda a, t=30: (0, "active\n"))
        kw.setdefault("bekle", lambda s: None)
        return extra_oto.calistir(self.root, NOW, **kw)

    def oku(self, ad):
        return (self.hedef / ad).read_text(encoding="utf-8")


class Guncelleme(OtoCase):
    def test_yeni_surum_kendiliginden_guncellenir(self):
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni", "c.txt": "uc"})
        r = self.calistir()
        self.assertEqual(self.oku("a.txt"), "yeni")
        self.assertTrue((self.hedef / "c.txt").exists())
        self.assertEqual([g["ad"] for g in r["guncellenen"]], [AD])
        self.assertEqual(extra.kurulu_kayitlar(self.root)[AD]["surum"], "1.1.0")
        self.assertEqual(len(r["mesajlar"]), 1)

    def test_esit_eski_ve_on_surum_yok_sayilir(self):
        self.kur()
        for s in ("1.0.0", "0.9.0", "1.2.0-rc1", "bozuk"):
            self.yayinla(s, {"a.txt": "DEGISTI"})
            r = self.calistir()
            self.assertEqual(r["guncellenen"], [], s)
            self.assertEqual(r["mesajlar"], [], s)
            self.assertEqual(self.oku("a.txt"), "bir", s)

    def test_baska_gelistiricinin_paketi_onaysiz_guncellenmez(self):
        self.resmi.return_value = False
        extra.kur(self.root, AD, self.proj / AD, proj_dir=self.proj, now=NOW, onay=lambda b: True)
        self.hedef = self.proj / AD
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        for resmi in (False, True):  # kaynak sonradan resmi yapılsa da yabancı kurulum üzerine yazılmaz
            self.resmi.return_value = resmi
            r = self.calistir()
            self.assertEqual((r["guncellenen"], self.oku("a.txt")), ([], "bir"))
            self.assertEqual(len(r["atlanan"]), 1)
            self.assertEqual(len(r["mesajlar"]), 0 if resmi else 1)  # sürüm başına bir kez
        self.resmi.return_value = False
        extra.kur(self.root, AD, self.hedef, guncelle_var=True, now=NOW, onay=lambda b: True)
        self.assertEqual(self.oku("a.txt"), "yeni")

    def test_gelistirme_kopyasi_ezilmez(self):
        self.kur()
        (self.hedef / ".git").mkdir()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        r = self.calistir()
        self.assertEqual(self.oku("a.txt"), "bir")
        self.assertEqual(r["guncellenen"], [])
        self.assertTrue(any("geliştirme" in a["neden"] for a in r["atlanan"]))

    def test_kayitsiz_paket_dokunulmaz(self):
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        self.assertEqual(self.calistir()["guncellenen"], [])

    def test_kopyalama_hatasinda_geri_alir(self):
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni", "b.txt": "yeni2", "c.txt": "uc"})
        gercek = shutil.copy2
        sayac = {"n": 0}

        def bozuk(s, d, *a, **k):
            sayac["n"] += 1
            if sayac["n"] == 2:
                raise OSError("disk")
            return gercek(s, d, *a, **k)
        with mock.patch.object(extra_oto.shutil, "copy2", bozuk):
            r = self.calistir()
        self.assertEqual(self.oku("a.txt"), "bir")
        self.assertEqual(self.oku("b.txt"), "iki")
        self.assertFalse((self.hedef / "c.txt").exists())
        self.assertEqual(r["guncellenen"], [])
        self.assertEqual(len(r["basarisiz"]), 1)
        self.assertEqual(extra.kurulu_kayitlar(self.root)[AD]["surum"], "1.0.0")

    def test_ag_yokken_sessiz_atlar(self):
        self.kur()
        os.environ["BELLEK_EXTRA_KAYNAK"] = str(self.tmp2 / "yok")
        r = self.calistir()
        self.assertEqual((r["guncellenen"], r["basarisiz"], r["mesajlar"]), ([], [], []))
        self.assertEqual(r["durum"], "ag_yok")
        self.assertEqual(self.oku("a.txt"), "bir")

    def test_ayni_surum_icin_tek_bildirim(self):
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        self.assertEqual(len(self.calistir()["mesajlar"]), 1)
        self.assertEqual(self.calistir()["mesajlar"], [])

    def test_basarisizlik_bir_kez_bildirilir_ve_sinirli_yeniden_dener(self):
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        with mock.patch.object(extra_oto.shutil, "copy2", side_effect=OSError("disk")):
            r1 = self.calistir()
            r2 = self.calistir()  # bekleme süresi dolmadı: yeniden denenmez
            r3 = self.calistir(simdi_saat=__import__('time').time() + 7200)  # bekleme doldu: yeniden dener ama bildirmez
        self.assertEqual(len(r1["mesajlar"]), 1)
        self.assertIn("BAŞARISIZ", r1["mesajlar"][0])
        self.assertEqual(r2["basarisiz"], [])
        self.assertEqual(len(r3["basarisiz"]), 1)
        self.assertEqual(r3["mesajlar"], [])
        self.assertEqual(self.oku("a.txt"), "bir")


class Ayar(OtoCase):
    def test_varsayilan_acik(self):
        self.assertTrue(extra_oto.etkin())

    def test_false_kapatir(self):
        p = self.xdg / "bellek" / "guncelleme.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"extra_otomatik": False}), encoding="utf-8", newline="")
        self.assertFalse(extra_oto.etkin())
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        r = self.calistir()
        self.assertEqual(r["durum"], "kapali")
        self.assertEqual(self.oku("a.txt"), "bir")

    def test_ortam_degiskeni_kapatir(self):
        with mock.patch.dict(os.environ, {"BELLEK_EXTRA": "0"}):
            self.assertFalse(extra_oto.etkin())


class Servis(OtoCase):
    def birim_yaz(self):
        (self.birim / "demo.service").write_text(
            f"[Service]\nWorkingDirectory={self.hedef}\nExecStart=/bin/true\n", encoding="utf-8", newline="")

    def test_servis_yeniden_baslatilir_ve_dogrulanir(self):
        self.kur()
        self.birim_yaz()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        cagri = []

        def calis(a, t=30):
            cagri.append(a)
            return 0, "active\n"
        r = self.calistir(calis=calis)
        self.assertTrue(any("restart" in a and "demo.service" in a for a in cagri))
        self.assertEqual(r["guncellenen"][0]["servis"], "yeniden başlatıldı")

    def test_servis_acilmazsa_dosyalar_ve_servis_geri_doner(self):
        self.kur()
        self.birim_yaz()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        cagri = []

        def calis(a, t=30):
            cagri.append(a)
            if "is-active" in a:
                restart = len([x for x in cagri if "restart" in x])
                if restart == 1:  # yeni sürümle açılmadı; geri almadan sonra açılır
                    return 3, "failed\n"
                return 0, "active\n"
            return 0, ""
        r = self.calistir(calis=calis)
        self.assertEqual(self.oku("a.txt"), "bir")
        self.assertEqual(len([a for a in cagri if "restart" in a]), 2)  # yeni sürüm + geri alma
        self.assertEqual(len(r["basarisiz"]), 1)
        self.assertEqual(extra.kurulu_kayitlar(self.root)[AD]["surum"], "1.0.0")

    def test_durum_dosyasi_bozuksa_telegram_servisi_icin_ertelenir(self):
        global AD
        self.kur()
        self.birim_yaz()
        d = Path(os.environ["XDG_STATE_HOME"]) / "telegram-yonlendirici"
        d.mkdir(parents=True)
        (d / "durum.json").write_text("{bozuk", encoding="utf-8", newline="")
        with mock.patch.object(extra_oto, "TELEGRAM_PAKET", AD):
            self.yayinla("1.1.0", {"a.txt": "yeni"})
            r = self.calistir()
        self.assertEqual(self.oku("a.txt"), "bir")
        self.assertEqual(r["guncellenen"], [])
        self.assertTrue(any("ertelendi" in a["neden"] for a in r["atlanan"]))


class Komut(OtoCase):
    def test_komut_json_ve_cikis_kodu(self):
        import contextlib
        import io
        from bellek import cli
        self.kur()
        self.yayinla("1.1.0", {"a.txt": "yeni"})
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["extra", "otomatik", "--json", "--vault", str(self.root)]), 0)
        v = json.loads(out.getvalue())
        self.assertEqual(v["guncellenen"][0]["yeni"], "1.1.0")
        self.assertEqual(self.oku("a.txt"), "yeni")


if __name__ == "__main__":
    unittest.main()
