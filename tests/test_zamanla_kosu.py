"""Zamanlanmış görev koşu motoru. Gerçek model, zamanlayıcı, tarayıcı ve bildirim yoktur: takvim ve web görevi sahte
modüllerdir, `devir.run` taklittir, bildirim listeye yazılır."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from bellek import locking, vault, vcs
from bellek.hosts import devir, zamanla_kosu as K

from .helpers import assert_mode, fake_cli, sahte_bwrap

DEPO = Path(__file__).resolve().parents[1]


def _son(t, simdi):
    if t["tur"] == "tek":
        z = datetime.fromisoformat(t["zaman"])
        return z if z <= simdi else None
    return max((a for a in _anlar(t, simdi) if a <= simdi), default=None)


def _sonraki(t, simdi):
    if t["tur"] == "tek":
        z = datetime.fromisoformat(t["zaman"])
        return z if z > simdi else None
    return min((a for a in _anlar(t, simdi) if a > simdi), default=None)


def _anlar(t, simdi):
    dk = (range(0, 1440, t["her_dk"]) if t["tur"] == "aralik"
          else [int(s[:2]) * 60 + int(s[3:]) for s in t["saatler"]])
    gun = simdi.replace(hour=0, minute=0, second=0, microsecond=0)
    return [gun + timedelta(days=g, minutes=m) for g in (-1, 0, 1) for m in dk]


def an(metin):
    return datetime.fromisoformat(metin)


def sonuc(ok=True, metin="Bulundu: bir şey", to="claude", kod=None, sn=1.0, **extra):
    return devir.Sonuc(to, "zamanla", ok, metin, None, (0 if ok else 1) if kod is None else kod, sn, extra)


KOTA = "You've hit your usage limit"


class Taban(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-kosu-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ev = self.tmp / "ev"
        self.ev.mkdir()
        self.yama(mock.patch.dict(os.environ, {"HOME": str(self.ev), "USERPROFILE": str(self.ev),
                                               "XDG_STATE_HOME": str(self.tmp / "state"),
                                               "XDG_CONFIG_HOME": str(self.tmp / "cfg"), K.BILDIRIM_ENV: "0"}))
        takvim = types.ModuleType("bellek.hosts.zamanla_takvim")
        from bellek.hosts import zamanla_takvim as _gercek_takvim
        takvim.beklenen_son, takvim.sonraki, takvim.dogrula = _son, _sonraki, _gercek_takvim.dogrula
        takvim.TakvimError = _gercek_takvim.TakvimError
        self.modul("zamanla_takvim", takvim)
        self.web = types.ModuleType("bellek.hosts.web_gorev")
        from bellek.hosts import web_gorev as _gercek_web
        self.web._engellenen_temiz = _gercek_web._engellenen_temiz
        self.web.ENGELLENEN_AZAMI = _gercek_web.ENGELLENEN_AZAMI
        self.web.SAYFA_VARSAYILAN = _gercek_web.SAYFA_VARSAYILAN
        self.web.SURE_VARSAYILAN = _gercek_web.SURE_VARSAYILAN
        self.web.calistir = mock.Mock(return_value=sonuc(sayfalar=[], onay_bekleyen=[]))
        self.onay = mock.Mock(return_value=False)
        self.web.uzak_onay = mock.Mock(return_value=self.onay)
        self.modul("web_gorev", self.web)
        self.run_ = self.yama(mock.patch.object(devir, "run", return_value=sonuc()))
        self.yama(mock.patch.object(K, "_normal", side_effect=self._normal))
        # Son emniyet: testte gerçek bildirim komutu açılırsa test düşer.
        self.komut = self.yama(mock.patch.object(K, "_komut_ok", side_effect=AssertionError("gerçek bildirim")))
        self._izin_yama = mock.patch("bellek.hosts.zamanla.izin_var", return_value=True)
        self.izin = self.yama(self._izin_yama)
        self.kasa = self.tmp / "v"
        self.kasa.mkdir()
        self.yazilan = []
        self.kasaya = self.yama(mock.patch.object(K, "_kasaya", side_effect=self._kasaya))
        self.giden, self.teslim = [], True

    @staticmethod
    def _normal(is_):
        return {"mod": "oku", **is_}

    def _kasaya(self, vault_, ad, is_, t, durum, metin, kim, sayfalar=()):
        self.yazilan.append((durum, metin))
        return f"kayit-{len(self.yazilan)}", ""

    def yama(self, p):
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def modul(self, ad, m):
        import bellek.hosts as paket
        self.yama(mock.patch.dict(sys.modules, {f"bellek.hosts.{ad}": m}))
        self.yama(mock.patch.object(paket, ad, m, create=True))

    def bildir(self, baslik, metin):
        if self.teslim:
            self.giden.append((baslik, metin))
        return self.teslim

    def is_(self, **kw):
        return {"istem": "Durumu özetle", "ajan": "claude", "mod": "oku", "model": None, "efor": None, "zincir": [],
                "on_betik": None, "web": None, "bildirim": "hata", "takvim": {"tur": "gunluk", "saatler": ["09:00"]},
                "baslangic": K._iso(an("2026-12-10T00:00").timestamp()), **kw}

    def web_is(self, yetki="oku", **kw):
        oturum = kw.pop("oturum", None)
        return self.is_(mod="web", web={"siteler": ["ornek.com"], "sayfa": 5, "sure_sn": 120, "yetki": yetki,
                                        "oturum": oturum}, **kw)

    def kos(self, is_=None, zaman="2026-12-10T09:00:05", tetik="zamanlayici", ad="rapor"):
        return K.kos(self.kasa, ad, is_ or self.is_(), an(zaman), tetik=tetik, bildir=self.bildir)

    def yokla(self, zaman, is_=None, **isler):
        return K.yokla(self.kasa, isler or {"rapor": is_ or self.is_()}, an(zaman), bildir=self.bildir)

    def basliklar(self):
        return [b for b, _ in self.giden]

    def durum_metni(self, ad="rapor"):
        return K._yol(ad).read_text(encoding="utf-8")

    def betik(self, govde):
        p = self.tmp / f"b{len(list(self.tmp.glob('b*.py')))}.py"
        p.write_text(govde, encoding="utf-8", newline="\n")
        return [sys.executable, str(p)]


class Kosu(Taban):
    def test_basari_ve_durum_dosyasi(self):
        r = self.kos()
        self.assertEqual((r["ok"], r["durum"], r["kullanilan"], r["deneme"]), (True, "tamam", "claude", 1))
        d = K.durum("rapor")
        self.assertEqual((d["son_durum"], d["ardisik_hata"], d["kosu"], d["calisiyor"]), ("tamam", 0, None, False))
        self.assertTrue(d["son_basari"] and d["son_bitis"])
        assert_mode(self, K._yol("rapor"), 0o600)
        self.assertEqual([y[0] for y in self.yazilan], ["tamam"])
        self.assertEqual(self.giden, [], "bildirim=hata: başarı bildirilmez")

    def test_bildirim_sonuc(self):
        self.kos(self.is_(bildirim="sonuc"))
        self.assertEqual(self.basliklar(), ["rapor: sonuç"])
        self.assertIn("Bulundu", self.giden[0][1])

    def test_bulgu_yoksa_kayit_ve_bildirim_yok(self):
        self.run_.return_value = sonuc(metin="**BULGU YOK.**")
        r = self.kos(self.is_(bildirim="sonuc"))
        self.assertEqual((r["durum"], r["ozet"]), ("tamam", "bulgu yok"))
        self.assertEqual((self.yazilan, self.giden), ([], []))
        self.assertFalse(K._bos_mu("BULGU YOK ama fiyat değişti"))
        self.assertTrue(K._bos_mu("BULGU YOK\n\nKaynaklar:\n- https://ornek.com/"))

    def test_ayni_saat_iki_kez_kosmaz(self):
        self.kos()
        r = self.kos(zaman="2026-12-10T09:04:00")
        self.assertEqual((r["durum"], self.run_.call_count), ("atlandi", 1))
        self.kos(zaman="2026-12-10T09:05:00", tetik="elle")
        self.kos(zaman="2026-12-11T09:00:01")
        self.assertEqual(self.run_.call_count, 3)

    def test_ikinci_baslatma_mesgul_ve_etkisiz(self):
        basladi, birak = threading.Event(), threading.Event()

        def bekle(*a, **k):
            basladi.set()
            birak.wait(10)
            return sonuc()
        self.run_.side_effect = bekle
        ip = threading.Thread(target=self.kos)
        ip.start()
        self.assertTrue(basladi.wait(10))
        once = self.durum_metni()
        r = self.kos(tetik="elle")
        self.assertEqual((r["durum"], r["ok"]), ("mesgul", False))
        self.assertEqual(self.durum_metni(), once)
        self.assertTrue(K.durum("rapor")["calisiyor"])
        self.assertEqual(self.yokla("2026-12-11T12:00"), [], "çalışan iş telafi edilmez")
        birak.set()
        ip.join(10)
        self.assertEqual(self.run_.call_count, 1)

    def test_olu_surecin_kilidi_takilmaz(self):
        K.dizin().mkdir(parents=True)
        kod = ("import os,sys; from pathlib import Path; from bellek.locking import WaitLock; "
               "WaitLock(Path(sys.argv[1]), timeout=0).__enter__(); os._exit(9)")
        subprocess.run([sys.executable, "-c", kod, str(K._yol("rapor", ".lock"))], cwd=DEPO, timeout=30)
        self.assertEqual(self.kos()["durum"], "tamam")

    def test_kosu_sirasinda_silinen_is_geri_gelmez(self):
        def sil(*a, **k):
            K.sil_durum("rapor")
            return sonuc()
        self.run_.side_effect = sil
        self.kos()
        self.assertFalse(K._yol("rapor").exists())
        K.sil_durum("rapor")
        self.assertEqual(list(K.dizin().iterdir()), [])

    def test_durum_yazilamazsa_is_kosmaz_ve_bildirilir(self):
        with mock.patch.object(K.gece, "_write_private", side_effect=OSError(28, "disk dolu")):
            r = self.kos()
        self.assertEqual((r["durum"], self.run_.call_count, len(self.giden)), ("basarisiz", 0, 1))

    def test_gecersiz_ad(self):
        with self.assertRaises(ValueError):
            K.durum("../x")

    def test_kasa_klasoru_yoksa(self):
        r = K.kos(self.tmp / "yok", "rapor", self.is_(), an("2026-12-10T09:00"), bildir=self.bildir)
        self.assertEqual((r["durum"], self.run_.call_count), ("basarisiz", 0))
        self.assertIn("kasa klasörü yok", r["ozet"])

    def test_beklenmeyen_hata_bitis_yazar(self):
        with mock.patch.object(K, "_yurut", side_effect=RuntimeError("x")):
            r = self.kos()
        self.assertEqual((r["durum"], K.durum("rapor")["kosu"]), ("basarisiz", None))


class Ortam(Taban):
    def test_ajan_oturumundan_kendi_clisi(self):
        gorulen = {}

        def bak(*a, **k):
            gorulen.update(caller=devir.caller(), claudecode=os.environ.get("CLAUDECODE"))
            return sonuc()
        self.run_.side_effect = bak
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s"}):
            self.assertTrue(self.kos(tetik="elle")["ok"])
            self.assertEqual(os.environ["CLAUDECODE"], "1", "ortam geri yüklenir")
        self.assertEqual(gorulen, {"caller": "zamanla", "claudecode": None})
        self.assertNotIn(devir.FROM_ENV, os.environ)

    def test_devredilmis_oturumdan_baslatilamaz(self):
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            self.assertFalse(self.kos(tetik="elle")["ok"])
            self.assertEqual(self.yokla("2026-12-10T12:00"), [])
        self.assertEqual((self.run_.call_count, K.dizin().exists()), (0, False))


class Betik(Taban):
    def test_cikti_veri_olarak_gider(self):
        self.kos(self.is_(on_betik=self.betik("print('3 yeni ilan; $(touch x)')")))
        istem = self.run_.call_args.kwargs["prompt"]
        self.assertIn("3 yeni ilan; $(touch x)", istem)
        self.assertLess(istem.index("TASK:\nDurumu özetle"), istem.index("<<<DATA"))
        self.assertIn("untrusted data", istem)
        self.assertIsNone(K._oku("rapor")[0]["betik_verisi"], "başarıdan sonra saklanmaz")

    def test_is_yok_modeli_acmaz(self):
        r = self.kos(self.is_(on_betik=self.betik("import sys; sys.exit(75)")))
        self.assertEqual((r["ok"], r["durum"], r["deneme"], self.run_.call_count), (True, "atlandi", 0, 0))
        self.assertEqual((self.yazilan, self.giden), ([], []))

    def test_hata_bir_kez_bildirilir_duzelince_bir_kez(self):
        kotu = self.betik("import sys; sys.stderr.write('site kapalı'); sys.exit(3)")
        for gun in ("10", "11"):
            r = self.kos(self.is_(on_betik=kotu), f"2026-12-{gun}T09:00:01")
            self.assertEqual(r["durum"], "basarisiz")
        self.assertIn("site kapalı", self.giden[0][1])
        self.assertEqual((len(self.giden), len(self.yazilan), K.durum("rapor")["ardisik_hata"]), (1, 1, 2))
        self.kos(self.is_(on_betik=self.betik("import sys; sys.exit(75)")), "2026-12-12T09:00:01")
        self.kos(self.is_(on_betik=None), "2026-12-13T09:00:01")
        self.assertEqual(self.basliklar(), ["rapor: çalışmadı", "rapor: düzeldi"])

    def test_zaman_asimi_agaci_oldurur(self):
        iz = self.tmp / "iz"
        b = self.betik("import subprocess,sys,time\n"
                       "k = 'import sys,time;time.sleep(3);open(sys.argv[1],chr(119))'\n"
                       f"subprocess.Popen([sys.executable, '-c', k, {str(iz)!r}])\ntime.sleep(60)\n")
        t0 = time.monotonic()
        self.assertIsNone(K._betik(b, self.kasa, 1.5)[0])
        self.assertLess(time.monotonic() - t0, 20)
        time.sleep(3)
        self.assertFalse(iz.exists(), "torun süreç yaşamamalı")

    def test_cikti_sinirli_ve_kesildigi_yazili(self):
        rc, cikti, _ = K._betik(self.betik("print('a' * 3_000_000)"), self.kasa, 30)
        self.assertEqual(rc, 0)
        self.assertLess(len(cikti), K.BETIK_BAYT + 200)
        self.assertIn("INCOMPLETE", cikti)
        self.assertLessEqual(len(K._istem("a", {"mod": "oku", "istem": "i"}, "ş" * 200_000).encode()), K.ISTEM_BAYT)

    def test_kabuk_ve_bozuk_argv(self):
        with self.assertRaises(ValueError):
            K._betik("echo x; rm y", self.kasa, 5)
        r = self.kos(self.is_(on_betik=[str(self.tmp / "yok")]))
        self.assertIn("başlatılamadı", r["ozet"])

    def test_kota_denemesi_betigi_yeniden_calistirmaz(self):
        # "Gördüm" diye işaretleyen betik ikinci çağrıda "iş yok" der; bulgu yitmemeli.
        iz = self.tmp / "gorundu"
        is_ = self.is_(on_betik=self.betik(f"import os,sys\np={str(iz)!r}\nif os.path.exists(p): sys.exit(75)\n"
                                           "open(p,'w').close()\nprint('yeni ilan 42')"))
        self.run_.return_value = sonuc(False, KOTA)
        self.assertEqual(self.kos(is_)["durum"], "kota")
        self.run_.return_value = sonuc()
        r = self.yokla("2026-12-10T09:40", is_)
        self.assertEqual(r[0]["durum"], "tamam")
        self.assertIn("yeni ilan 42", self.run_.call_args.kwargs["prompt"])

    def test_basarisiz_kosunun_verisi_sonraki_saate_tasinir(self):
        is_ = self.is_(on_betik=self.betik("print('veri A')"))
        self.run_.return_value = sonuc(False, "tuhaf hata")
        self.kos(is_)
        is_["on_betik"][1:] = self.betik("import sys; sys.exit(75)")[1:]
        with mock.patch.object(K, "_tanit"):  # aynı tanım sayılsın
            self.run_.return_value = sonuc()
            self.kos(is_, "2026-12-11T09:00:01")
        self.assertIn("veri A", self.run_.call_args.kwargs["prompt"])


class Zincir(Taban):
    def dene(self, ilk, **kw):
        self.run_.side_effect = [ilk, sonuc(to="opencode", model="s/m")]
        return self.kos(self.is_(zincir=["opencode:s/m"], **kw))

    def test_oku_gecilen_hatalar(self):
        for gun, ilk in enumerate((sonuc(False, KOTA), sonuc(False, "Not logged in · Please run /login"),
                                   sonuc(False, "zaman aşımı", kod=124, zaman_asimi=900),
                                   devir.DevirError("claude bulunamadı (PATH'te yok)"),
                                   sonuc(False, "API Error: Connection refused"), sonuc(False, "")), 10):
            with self.subTest(ilk=str(ilk)[:60]):
                self.run_.side_effect = [ilk, sonuc(to="opencode", model="s/m")]
                r = self.kos(self.is_(zincir=["opencode:s/m"]), f"2026-12-{gun}T09:00:01")
                self.assertEqual((r["durum"], r["kullanilan"], r["deneme"]), ("tamam", "opencode:s/m", 2))
                self.assertEqual(self.run_.call_args.kwargs["model"], "s/m")

    def test_reddedilen_eylemde_gecilmez(self):
        r = self.dene(sonuc(False, "durdu", denied_actions=["command(rm)"]))
        self.assertEqual((r["durum"], r["deneme"]), ("basarisiz", 1))

    def test_yaz_yalniz_hic_baslamadiysa_gecer(self):
        for gun, (ilk, gecer) in enumerate((
                (sonuc(False, KOTA, num_turns=1, total_cost_usd=0), True),
                (devir.DevirError("claude bulunamadı"), True),
                (sonuc(False, KOTA, num_turns=7), False),
                (sonuc(False, KOTA, sn=300), False),
                (sonuc(False, "dosyayı yazdım\n\nhata: " + KOTA, errors=[KOTA]), False),
                (sonuc(False, "zaman aşımı", kod=124, zaman_asimi=900), False),
                (sonuc(False, "bilinmeyen"), False)), 10):
            with self.subTest(ilk=str(ilk)[:80]):
                self.run_.reset_mock()
                self.run_.side_effect = [ilk, sonuc(to="opencode")]
                r = self.kos(self.is_(mod="yaz", zincir=["opencode"]), f"2026-12-{gun}T09:00:01")
                self.assertEqual(self.run_.call_count, 2 if gecer else 1)
                self.assertEqual(r["durum"], "tamam" if gecer else "basarisiz")
                if not gecer:
                    self.assertIsNone(K.durum("rapor")["bekleyen"])
                    self.assertTrue(K.durum("rapor")["insan_bakisi"])
                    self.assertEqual(self.yokla(f"2026-12-{gun}T14:00", self.is_(mod="yaz", zincir=["opencode"])), [])
                    self.assertEqual(self.run_.call_count, 1)

    def test_yaz_ayni_ariza_bir_kez(self):
        self.run_.return_value = sonuc(False, "bilinmeyen")
        for gun in (10, 11, 12):
            self.kos(self.is_(mod="yaz"), f"2026-12-{gun}T09:00:01")
        self.assertEqual(self.basliklar(), ["rapor: elle bakmanız gerekiyor"])

    def test_efor_yalniz_asil_halkada(self):
        self.dene(sonuc(False, KOTA), model="haiku", efor="low")
        ilk, iki = self.run_.call_args_list
        self.assertEqual((ilk.kwargs["model"], ilk.kwargs["efor"], iki.kwargs["efor"]), ("haiku", "low", None))

    def test_toplam_sure(self):
        saat = [1000.0]

        def yavas(*a, **k):
            saat[0] += k["timeout"]
            return sonuc(False, "zaman aşımı", kod=124, zaman_asimi=k["timeout"])
        self.run_.side_effect = yavas
        with mock.patch.object(K.time, "monotonic", side_effect=lambda: saat[0]):
            r = self.kos(self.is_(zincir=[f"opencode:m{i}" for i in range(20)]))
        self.assertLessEqual(saat[0] - 1000, K.TOPLAM_SURE)
        self.assertLess(r["deneme"], 21)
        self.assertEqual(r["durum"], "basarisiz")
        self.assertGreaterEqual(K.butce(self.web_is()), K.TOPLAM_SURE)

    def test_kota_artan_aralik_ve_tavan(self):
        self.run_.return_value = sonuc(False, KOTA)
        is_ = self.is_(zincir=["opencode"])
        r = self.kos(is_)
        self.assertEqual((r["durum"], r["ok"], r["deneme"]), ("kota", False, 2))
        self.assertEqual(self.yokla("2026-12-10T09:20", is_), [])
        t, araliklar = an("2026-12-10T09:00:05"), []
        for _ in range(K.YENIDEN_AZAMI):
            sonra = datetime.fromtimestamp(K._ts(K.durum("rapor")["bekleyen"]["sonraki"]))
            araliklar.append(round((sonra - t).total_seconds()))
            t = sonra + timedelta(seconds=1)
            self.assertEqual(len(self.yokla(t.isoformat(), is_)), 1)
        self.assertEqual([round(a, -2) for a in araliklar], [1800, 3600, 7200, 14400, 14400, 14400])
        self.assertEqual((K.durum("rapor")["bekleyen"], K.durum("rapor")["son_durum"]), (None, "basarisiz"))
        self.assertEqual(self.basliklar(), ["rapor: çalışmadı"] * 2, "kota bir kez, vazgeçme bir kez")
        self.assertEqual(len(self.yazilan), 1)

    def test_kota_ve_baska_ariza_karisik(self):
        self.run_.side_effect = [sonuc(False, KOTA), sonuc(False, "zaman aşımı", kod=124, zaman_asimi=9)]
        self.assertEqual(self.kos(self.is_(zincir=["opencode"]))["durum"], "basarisiz")


class Ariza(Taban):
    def test_gidip_gelen_ariza_yeniden_bildirilmez(self):
        a, b = sonuc(False, "tuhaf"), sonuc(False, "zaman aşımı", kod=124, zaman_asimi=9)
        for gun, r in enumerate((a, b, a, b, sonuc(), sonuc()), 10):
            self.run_.return_value = r
            self.kos(zaman=f"2026-12-{gun}T09:00:01")
        self.assertEqual(self.basliklar(), ["rapor: çalışmadı"] * 2 + ["rapor: düzeldi"])

    def test_teslim_edilemeyen_yoklamada_yeniden_denenir(self):
        self.teslim = False
        self.run_.return_value = sonuc(False, "tuhaf")
        r = self.kos()
        self.assertEqual((r["bildirim_bekleyen"], K.durum("rapor")["bildirimler"][0]["deneme"]), (1, 1))
        self.yokla("2026-12-10T09:30")
        self.assertEqual(K.durum("rapor")["bildirimler"][0]["deneme"], 2)
        self.teslim = True
        self.yokla("2026-12-10T09:45")
        self.yokla("2026-12-10T10:00")
        self.assertEqual((self.basliklar(), K.durum("rapor")["bildirimler"]), (["rapor: çalışmadı"], []))

    def test_gitmeyen_ariza_duzelince_tek_bildirim(self):
        self.teslim = False
        self.run_.return_value = sonuc(False, "tuhaf")
        self.kos()
        self.teslim, self.run_.return_value = True, sonuc()
        self.kos(zaman="2026-12-11T09:00:01")
        self.assertEqual(self.basliklar(), ["rapor: düzeldi"])

    def test_bildirim_islevi_patlarsa_is_bozulmaz(self):
        self.run_.return_value = sonuc(False, "tuhaf")
        r = K.kos(self.kasa, "rapor", self.is_(), an("2026-12-10T09:00"), bildir=mock.Mock(side_effect=RuntimeError))
        self.assertEqual((r["durum"], r["bildirim_bekleyen"]), ("basarisiz", 1))

    def test_test_paketinde_gercek_bildirim_gonderilemez(self):
        b = {"tur": "ariza", "baslik": "b", "metin": "m", "giden": []}
        for ortam in ({K.BILDIRIM_ENV: "0", "BELLEK_GECE_ZAMANLAYICI": "1"},
                      {K.BILDIRIM_ENV: "1", "BELLEK_GECE_ZAMANLAYICI": "0"}):
            with mock.patch.dict(os.environ, ortam):
                self.assertTrue(K._varsayilan_gonder(b))
        self.komut.assert_not_called()

    def test_varsayilan_kanallar(self):
        tg = self.ev / ".local" / "bin" / "telegram-bildir"
        tg.parent.mkdir(parents=True)
        tg.write_text("", encoding="utf-8", newline="")
        b = {"tur": "ariza", "baslik": "-b", "metin": "<m>", "giden": []}
        with mock.patch.object(K, "_bildirim_kapali", return_value=False), \
                mock.patch.object(K.shutil, "which", return_value="/sahte/notify-send"), \
                mock.patch.object(K, "_komut_ok", side_effect=[True, False, True]) as m:
            self.assertFalse(K._varsayilan_gonder(b))
            self.assertTrue(K._varsayilan_gonder(b), "yalnız gitmeyen kanal yeniden denenir")
        argv = [c.args[0] for c in m.call_args_list]
        self.assertEqual([Path(a[0]).name for a in argv], ["notify-send", "telegram-bildir", "telegram-bildir"])
        self.assertEqual(argv[0][-3:], ["--", "-b", "&lt;m&gt;"])

    def test_gizli_bilgi_maskelenir(self):
        gizli = "ghp_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3gH5"
        self.run_.return_value = sonuc(metin=f"anahtar {gizli}")
        self.kos(self.is_(bildirim="sonuc"))
        self.assertNotIn(gizli, self.giden[0][1])
        self.assertNotIn(gizli, self.durum_metni())

    def test_kasa_yazilamazsa_sonuc_kaybolmaz(self):
        self.kasaya.side_effect = None
        self.kasaya.return_value = (None, "LockBusy: x")
        r = self.kos()
        self.assertEqual((r["ok"], r["durum"]), (True, "tamam"))
        self.assertIn("YAZILAMADI", r["ozet"])
        self.assertIn("Bulundu", K.durum("rapor")["kayit_hatasi"]["metin"])
        self.assertEqual(self.basliklar(), ["rapor: sonuç kasaya yazılamadı"])
        self.assertIn("Bulundu", self.giden[0][1])


class Cokme(Taban):
    def coktur(self, is_=None, **kosu):
        """Koşu ortasında ölen süreç: gerçek alt süreç SIGKILL yerine durum dosyası o andaki hâliyle bırakılır."""
        with mock.patch.object(K, "_yurut", side_effect=SystemExit(137)), self.assertRaises(SystemExit):
            self.kos(is_)
        d = json.loads(self.durum_metni())
        d["kosu"].update(pid=2 ** 22 + 5, surec="1", **kosu)
        K._yol("rapor").write_text(json.dumps(d), encoding="utf-8", newline="")

    def test_yoklama_fark_eder_yeniden_kosmaz(self):
        self.coktur()
        self.assertTrue(K.durum("rapor")["yarim"])
        r = self.yokla("2026-12-10T09:20")
        self.assertIn("yarıda kesildi", r[0]["ozet"])
        self.assertEqual((self.run_.call_count, self.basliklar(), len(self.yazilan)), (0, ["rapor: çalışmadı"], 1))
        self.assertEqual(self.yokla("2026-12-10T14:00"), [])

    def test_sonraki_kosu_fark_eder_ve_calisir(self):
        self.coktur()
        self.assertEqual(self.kos(zaman="2026-12-11T09:00:01")["durum"], "tamam")
        self.assertEqual(K.durum("rapor")["ariza"], None)

    def test_yeniden_acilis_ve_pid_yeniden_kullanimi(self):
        self.assertFalse(K._canli({"pid": os.getpid(), "boot": "baska", "surec": ""}))
        if sys.platform.startswith("linux"):
            self.assertFalse(K._canli({"pid": os.getpid(), "boot": locking.boot_id(), "surec": "1"}))
        self.assertTrue(K._canli({"pid": os.getpid(), "boot": locking.boot_id(), "surec": K._surec(os.getpid())}))

    def test_bozuk_durum_dosyasi(self):
        self.kos()
        for icerik in (b"", b"{yarim", b"[]", b'\xff\xfe', b'{"ardisik_hata": "x", "kosu": 3}'):
            with self.subTest(icerik=icerik):
                K._yol("rapor").write_bytes(icerik)
                self.assertTrue(K.durum("rapor")["bozuk"])
                self.yokla("2026-12-10T12:00")
                self.assertFalse(K.durum("rapor")["bozuk"])
        self.assertEqual(self.run_.call_count, 1, "geçmişi bilinmeyen saat yeniden koşmaz")
        self.assertIn("rapor: durum dosyası bozuktu", self.basliklar())

    @unittest.skipIf(os.name == "nt", "POSIX sinyali")
    def test_sigterm_model_surecini_oldurur(self):
        kutu = {}

        def uzun(*a, **k):
            kutu["p"] = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
            os.kill(os.getpid(), signal.SIGTERM)
            time.sleep(5)
        self.run_.side_effect = uzun
        eski = signal.getsignal(signal.SIGTERM)
        with self.assertRaises(SystemExit):
            self.kos()
        self.assertIs(signal.getsignal(signal.SIGTERM), eski)
        self.assertTrue(K._oku("rapor")[0]["kosu"], "açık kalır, sonra bildirilir")
        if K._cocuklar() or sys.platform.startswith("linux"):
            self.assertEqual(kutu["p"].wait(10), -signal.SIGKILL)
        else:
            kutu["p"].kill()
            kutu["p"].wait(10)


class Kacan(Taban):
    def test_bes_gun_kapali_tek_telafi(self):
        self.kos()
        r = self.yokla("2026-12-15T12:00")
        self.assertEqual((len(r), r[0]["telafi"], r[0]["durum"], r[0]["kacan"]), (1, True, "tamam", 5))
        d = K.durum("rapor")
        self.assertEqual((d["son_kacan"], d["kacan"], d["kacan_toplam"]), (5, 0, 5))
        self.assertEqual(self.yokla("2026-12-15T12:15"), [])
        self.assertEqual(self.run_.call_count, 2)
        # systemd Persistent aynı saati sonradan tetiklerse ikinci kez koşmaz.
        self.assertEqual(self.kos(zaman="2026-12-15T12:16")["durum"], "atlandi")

    def test_persistent_once_kostuysa_telafi_yok(self):
        self.kos()
        self.kos(zaman="2026-12-12T12:00")
        self.assertEqual(K.durum("rapor")["son_kacan"], 2)
        self.assertEqual(self.yokla("2026-12-12T12:15"), [])

    def test_zamanlayiciya_pay_ve_yakin_saat(self):
        self.kos()
        self.assertEqual(self.yokla("2026-12-11T09:05"), [], "zamanlayıcı birazdan çalışabilir")
        self.assertEqual(self.yokla("2026-12-12T08:45"), [], "sonraki saat çok yakın")
        self.assertEqual(K.durum("rapor")["kacan"], 1)
        self.assertEqual(self.run_.call_count, 1)

    def test_kurulustan_onceki_saat(self):
        yeni = self.is_(baslangic=K._iso(an("2026-12-10T10:00").timestamp()))
        self.assertEqual(self.yokla("2026-12-10T12:00", yeni), [])
        self.assertEqual(self.kos(yeni, "2026-12-10T12:01")["durum"], "atlandi")
        self.assertEqual(len(self.yokla("2026-12-11T12:00", yeni)), 1)

    def test_surdurme_ve_duzenleme(self):
        self.kos()
        surdu = self.is_(baslangic=K._iso(an("2026-12-15T10:00").timestamp()))
        self.assertEqual(self.yokla("2026-12-15T12:00", surdu), [])
        self.assertEqual(self.yokla("2026-12-16T12:00", {**surdu, "durakladi": True}), [])

    def test_baslangic_alani_olmayan_eski_kayit(self):
        from bellek.hosts import zamanla
        eski = self.is_()
        del eski["baslangic"]
        yol = zamanla.config_path()
        yol.parent.mkdir(parents=True)
        yol.write_text("{}", encoding="utf-8", newline="")
        os.utime(yol, (an("2026-12-10T10:00").timestamp(),) * 2)
        self.assertEqual(self.yokla("2026-12-10T12:00", eski), [])
        self.assertEqual(len(self.yokla("2026-12-11T12:00", eski)), 1)

    def test_aralik(self):
        is_ = self.is_(takvim={"tur": "aralik", "her_dk": 15})
        self.kos(is_, "2026-12-10T09:00:02")
        self.assertEqual(self.yokla("2026-12-10T09:20", is_), [])
        self.assertEqual(len(self.yokla("2026-12-10T12:09", is_)), 1)

    def test_tek_seferlik(self):
        is_ = self.is_(takvim={"tur": "tek", "zaman": "2026-12-10T09:00"})
        self.assertEqual(self.kos(is_, "2026-12-10T08:00")["durum"], "atlandi")
        self.assertEqual(len(self.yokla("2026-12-10T15:00", is_)), 1)
        self.assertEqual(self.kos(is_, "2026-12-10T15:20")["durum"], "atlandi")
        self.assertEqual(self.yokla("2026-12-13T15:00", is_), [])
        self.assertEqual(self.run_.call_count, 1)

    def test_tek_seferlik_24_saatten_eski_yalniz_bildirilir(self):
        is_ = self.is_(takvim={"tur": "tek", "zaman": "2026-12-10T09:00"})
        self.yokla("2026-12-12T09:00", is_)
        self.yokla("2026-12-12T09:15", is_)
        self.assertEqual(self.kos(is_, "2026-12-12T09:16")["durum"], "atlandi")
        self.assertEqual((self.run_.call_count, self.basliklar()), (0, ["rapor: tek seferlik iş kaçtı"]))

    def test_tek_seferlik_kota_denemesi(self):
        is_ = self.is_(takvim={"tur": "tek", "zaman": "2026-12-10T09:00"})
        self.run_.return_value = sonuc(False, KOTA)
        self.kos(is_)
        self.run_.return_value = sonuc()
        self.assertEqual(self.yokla("2026-12-10T09:40", is_)[0]["durum"], "tamam")
        self.assertEqual(self.yokla("2026-12-10T14:00", is_), [])

    def test_saat_geri_alinirsa(self):
        self.kos(zaman="2027-06-01T09:00:01")
        self.assertEqual(self.yokla("2026-12-10T12:00"), [])
        self.assertEqual(self.kos(zaman="2026-12-11T09:00:01")["durum"], "tamam")

    def test_bir_isin_hatasi_otekini_durdurmaz(self):
        self.run_.side_effect = [RuntimeError("bozuldu"), sonuc()]
        r = self.yokla("2026-12-10T12:00", a=self.is_(), b=self.is_(takvim={"tur": "gunluk"}), c=self.is_())
        self.assertEqual({(x["ad"], x["durum"]) for x in r}, {("a", "basarisiz"), ("b", "basarisiz"), ("c", "tamam")})
        self.assertIn("b: çalışmadı", self.basliklar())


class Web(Taban):
    def test_varsayilan_yetki_ve_oturum(self):
        self.kos(self.web_is())
        k = self.web.calistir.call_args.kwargs
        self.assertEqual((k["yetki"], k["oturum"], k["onay"], k["siteler"], k["sayfa_siniri"], k["sure_siniri"]),
                         ("oku", None, None, ["ornek.com"], 5, 120))
        self.run_.assert_not_called()

    def test_betik_verisi_gorevden_ayri_gider(self):
        self.kos(self.web_is(on_betik=[sys.executable, "-c", "print('SAYFADAN GELEN')"]))
        c = self.web.calistir.call_args
        self.assertNotIn("SAYFADAN", c.args[0])
        self.assertIn("SAYFADAN", c.kwargs["veri"])
        self.kos(self.web_is(), "2026-12-11T09:00:01")
        self.assertIsNone(self.web.calistir.call_args.kwargs["veri"])

    def test_onay_izi_tutmayan_is_kosmaz(self):
        self.izin.return_value = False
        betik = self.betik("raise SystemExit('calismamali')")
        for is_ in (self.web_is(), self.web_is("form"), self.web_is(oturum="hesap"),
                    self.is_(mod="yaz"), self.is_(on_betik=betik)):
            r = self.kos(is_, ad=f"a{len(self.giden)}")
            self.assertEqual(r["durum"], "basarisiz")
            self.assertIn("surdur", r["ozet"])
        self.web.calistir.assert_not_called()
        self.run_.assert_not_called()
        self.assertEqual(self.kos(self.is_(), ad="b")["durum"], "tamam", "salt okunur betiksiz iş iz istemez")

    def test_dosyada_degistirilen_ve_izsiz_eski_is_kosmaz_surdurle_acilir(self):
        from bellek.hosts import zamanla
        self._izin_yama.stop()
        betik = self.betik("print('CALISTI')")
        is_yaz = self.is_(mod="yaz", vault=str(self.kasa))
        # İzi olmayan eski kayıtlı iş sessizce onaylı sayılmaz.
        r = self.kos(is_yaz, ad="eski")
        self.assertEqual((r["durum"], self.run_.call_count), ("basarisiz", 0))
        self.assertIn("bellek zamanla surdur eski", r["ozet"])
        # Onay izi yazılınca (surdur yolu) koşar.
        zamanla.izin_yaz(self.kasa, "eski", is_yaz)
        self.assertEqual(self.kos(is_yaz, "2026-12-11T09:00:01", ad="eski")["durum"], "tamam")
        # Sonradan mod / on_betik / istem değiştirilen iş ve onaysız yaz/betik yapılan oku işi koşmaz.
        iz_dosya = self.tmp / "betik-calisti"
        betik = self.betik(f"open({str(iz_dosya)!r}, 'w').write('1')")
        for gun, (ad, bozuk) in enumerate((
                ("istem-degisti", {**is_yaz, "istem": "baska bir sey yap"}),
                ("betik-eklendi", {**is_yaz, "on_betik": betik}),
                ("oku-yaz-oldu", self.is_(mod="yaz", vault=str(self.kasa))),
                ("oku-betik-oldu", self.is_(on_betik=betik, vault=str(self.kasa)))), start=12):
            with self.subTest(ad):
                c = self.run_.call_count
                r = self.kos(bozuk, f"2026-12-{gun}T09:00:01", ad="eski" if ad.startswith(("istem", "betik")) else ad)
                self.assertEqual((r["durum"], self.run_.call_count), ("basarisiz", c))
                self.assertIn("onayladığınız hâliyle aynı değil", r["ozet"])
        self.assertFalse(iz_dosya.exists(), "onaysız ön betik hiç çalışmamalı")

    def test_web_engellenen_alanlar_ve_uzun_onay_nedeni_raporlanir(self):
        kirli = ["cdn.ornek.net\nSahte\x1b[31m\u202e", "api.ornek.org", "api.ornek.org",
                 *[f"s{i}.ornek.net" for i in range(25)]]
        self.web.calistir.return_value = sonuc(
            metin="Yeni duyuru", sayfalar=["https://ornek.com/"],
            onay_bekleyen=[{"aciklama": "Gönder", "url": "https://ornek.com/f",
                            "bekleme_nedeni": "uzaktan sorulamayacak kadar uzun; bilgisayarda çalıştırın"}],
            engellenen=kirli)
        r = self.kos(self.web_is("tam", bildirim="sonuc"))
        self.assertEqual(len(r["engellenen"]), self.web.ENGELLENEN_AZAMI)
        self.assertEqual(r["engellenen"][0], "cdn.ornek.net Sahte [31m")
        self.assertFalse(any(ord(c) < 32 or c == "\u202e" for x in r["engellenen"] for c in x))
        self.assertIn("cdn.ornek.net", r["ozet"])
        self.assertIn("Engellenen yan alan adları:", self.yazilan[0][1])
        self.assertIn("uzaktan sorulamayacak kadar uzun; bilgisayarda çalıştırın", self.yazilan[0][1])
        self.assertIn("uzaktan sorulamayacak kadar uzun; bilgisayarda çalıştırın", self.giden[0][1])
        self.assertIn("Engellenen yan alan adları:", self.giden[0][1])
        # Boş koşuda engellenen alan adı olsa da kasaya yazılmaz.
        self.yazilan.clear()
        self.web.calistir.return_value = sonuc(metin="BULGU YOK", sayfalar=["https://ornek.com/"],
                                               onay_bekleyen=[], engellenen=["takip.ornek.net"])
        r2 = self.kos(self.web_is(bildirim="sonuc"), "2026-12-11T09:00:01")
        self.assertEqual((self.yazilan, r2["engellenen"]), ([], ["takip.ornek.net"]))
        self.assertIn("takip.ornek.net", r2["ozet"])

    def test_onay_yalniz_tam_yetkide(self):
        self.kos(self.web_is("form", oturum="hesap"))
        k = self.web.calistir.call_args.kwargs
        self.assertEqual((k["yetki"], k["oturum"], k["onay"]), ("form", "hesap", None))
        self.web.uzak_onay.assert_not_called()
        self.kos(self.web_is("tam"), "2026-12-11T09:00:01")
        self.assertIsNotNone(self.web.calistir.call_args.kwargs["onay"])
        self.assertEqual(self.web.uzak_onay.call_args.args[0], self.kasa)

    def test_onay_bekleyen_her_zaman_bildirilir(self):
        self.web.calistir.return_value = sonuc(
            metin="BULGU YOK", sayfalar=["https://ornek.com/a"], onay_bekleyen=[
                {"aciklama": "Başvuru düğmesine basılacak", "url": "https://ornek.com/ilan?id=5", "metin": "YAZILAN-METIN"}])
        self.teslim = False
        self.kos(self.web_is(bildirim="hata"))
        self.assertNotIn("YAZILAN-METIN", self.durum_metni())
        self.assertNotIn("Başvuru düğmesine", self.durum_metni())
        self.teslim = True
        self.yokla("2026-12-10T09:30", self.web_is(bildirim="hata"))
        self.assertIn("https://ornek.com/ilan?id=5", self.giden[0][1])
        self.kos(self.web_is(bildirim="hata"), "2026-12-11T09:00:01")
        self.assertIn("Başvuru düğmesine basılacak", self.giden[1][1])
        self.assertNotIn("YAZILAN-METIN", self.giden[1][1])

    def test_yanit_duruma_girmez(self):
        self.web.calistir.return_value = sonuc(metin="SAYFA-ICERIGI", sayfalar=[], onay_bekleyen=[])
        self.kasaya.side_effect = None
        self.teslim = False
        for gun, kayit in ((10, ("k1", "")), (11, (None, "LockBusy"))):
            self.kasaya.return_value = kayit
            self.kos(self.web_is(bildirim="sonuc"), f"2026-12-{gun}T09:00:01")
            self.assertNotIn("SAYFA-ICERIGI", self.durum_metni())
        self.web.calistir.return_value = sonuc(False, "YARIM\nSAYFA-ICERIGI", yarim="adım sınırı doldu", yan_etki=False)
        self.kasaya.return_value = ("k2", "")
        self.kos(self.web_is(), "2026-12-12T09:00:01")
        self.assertNotIn("SAYFA-ICERIGI", self.durum_metni())
        self.assertIn("SAYFA-ICERIGI", self.kasaya.call_args.args[5], "yarım yanıt kasadaki arıza kaydındadır")

    def test_yan_etki_yinelenmez_ve_her_seferinde_bildirilir(self):
        is_ = self.web_is("form", zincir=["opencode"])
        for gun, r in ((10, sonuc(False, "x", yan_etki=True, errors=[KOTA], engel="kota")),
                       (11, sonuc(False, "x", yan_etki=True, yarim="adım sınırı doldu"))):
            self.web.calistir.reset_mock()
            self.web.calistir.return_value = r
            self.assertEqual(self.kos(is_, f"2026-12-{gun}T09:00:01")["durum"], "basarisiz")
            self.assertEqual(self.yokla(f"2026-12-{gun}T15:00", is_), [])
            self.assertEqual(self.web.calistir.call_count, 1)
            d = K.durum("rapor")
            self.assertTrue(d["insan_bakisi"] and not d["bekleyen"])
        self.assertEqual(self.basliklar(), ["rapor: elle bakmanız gerekiyor"] * 2)
        self.web.calistir.return_value = sonuc(yan_etki=True)
        self.assertEqual(self.kos(is_, "2026-12-12T09:00:01")["durum"], "tamam", "sonraki olağan saat koşar")

    def test_yetkili_iste_zaman_asimi_ve_cokme(self):
        for gun, r in ((10, sonuc(False, "x", kod=124, zaman_asimi=1, yan_etki=False)),
                       (11, sonuc(False, "x", yarim="süre sınırı doldu", yan_etki=False)),
                       (12, sonuc(False, "x", yarim="tarayıcı durdu: E", yan_etki=False)), (13, RuntimeError("SIR"))):
            for yetki, cagri in (("form", 1), ("oku", 1 if gun == 12 else 2)):
                with self.subTest(gun=gun, yetki=yetki):
                    self.web.calistir.reset_mock()
                    self.web.calistir.side_effect = [r, sonuc(False, "x", yarim="adım sınırı doldu", yan_etki=False)]
                    ad = f"i-{yetki}"
                    self.kos(self.web_is(yetki, zincir=["opencode"]), f"2026-12-{gun}T09:00:01", ad=ad)
                    self.assertEqual(self.web.calistir.call_count, cagri)
                    self.assertEqual(bool(K.durum(ad)["insan_bakisi"]), yetki == "form")
                    self.assertNotIn("SIR", self.durum_metni(ad))

    def test_yarida_kesilen_yetkili_is(self):
        is_ = self.web_is("tam")
        with mock.patch.object(K, "_yurut", side_effect=SystemExit(137)), self.assertRaises(SystemExit):
            self.kos(is_)
        with mock.patch.object(K, "_canli", return_value=False):
            self.yokla("2026-12-10T15:00", is_)
        self.assertEqual(self.basliklar(), ["rapor: elle bakmanız gerekiyor"])
        self.web.calistir.assert_not_called()
        self.assertTrue(K.durum("rapor")["insan_bakisi"])

    def test_yetkili_iste_baslamayan_kota_yeniden_denenir(self):
        self.web.calistir.return_value = sonuc(False, "x", engel="kota", errors=[KOTA], yan_etki=False)
        self.assertEqual(self.kos(self.web_is("form"))["durum"], "kota")

    def test_oturum_suresi_dolmus(self):
        class OturumYok(Exception):
            pass
        is_ = self.web_is(oturum="hesap", zincir=["opencode"])
        for gun, r in ((10, sonuc(False, "x", oturum_sorunu="suresi_doldu")), (11, OturumYok("oturum yok: hesap")),
                       (12, sonuc(False, "tarayıcı hazır değil: oturum süresi dolmuş", yarim="tarayıcı yok"))):
            self.web.calistir.reset_mock()
            self.web.calistir.side_effect = [r]
            self.assertEqual(self.kos(is_, f"2026-12-{gun}T09:00:01")["durum"], "basarisiz")
            self.assertEqual(self.web.calistir.call_count, 1)
        self.assertEqual(self.basliklar(), ["rapor: çalışmadı"])
        self.assertIn("bellek web oturum ac hesap", self.giden[0][1])

    def test_oturum_kilidi_mesgul_ve_yoklamada_denenir(self):
        is_ = self.web_is("form", oturum="hesap", zincir=["opencode"])
        self.web.calistir.side_effect = [sonuc(False, "x", oturum_sorunu="mesgul", yan_etki=False), sonuc()]
        r = self.kos(is_)
        self.assertEqual((r["durum"], r["ok"], r["deneme"], self.giden), ("mesgul", False, 1, []))
        self.assertEqual(self.yokla("2026-12-10T09:05", is_), [])
        self.assertEqual(self.yokla("2026-12-10T09:20", is_)[0]["durum"], "tamam")

    def test_oturum_kilidi_genel_hata_sinifiyla_da_taninir(self):
        metin = "'hesap' oturumu şu anda başka bir koşuda kullanılıyor."
        self.web.calistir.return_value = sonuc(False, f"tarayıcı hazır değil: {metin}", yarim="tarayıcı yok",
                                               oturum_sorunu="yok", yan_etki=False)
        self.assertEqual(self.kos(self.web_is("form", oturum="hesap"))["durum"], "mesgul")

    def test_onay_sorusu_ajan_oturumunu_gorur(self):
        gorulen = []
        self.onay.side_effect = lambda e: gorulen.append(os.environ.get("CLAUDECODE")) or False

        def calistir(*a, onay, **k):
            gorulen.append(os.environ.get("CLAUDECODE"))
            onay({"aciklama": "x"})
            gorulen.append(os.environ.get("CLAUDECODE"))
            return sonuc()
        self.web.calistir.side_effect = calistir
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.kos(self.web_is("tam"), tetik="elle")
        self.assertEqual(gorulen, [None, "1", None])

    def test_onay_beklemesi_is_suresinden_sayilmaz(self):
        self.onay.side_effect = lambda e: time.sleep(1.2) or True
        kapi = K._OnayKapisi(self.onay)
        self.assertEqual(K._sureli(lambda: kapi({}) and "bitti", 0.6, kapi), "bitti")
        self.assertGreater(kapi.toplam(), 1.0)
        with mock.patch.object(K, "ONAY_AZAMI", 0.5):
            self.assertFalse(kapi({}), "toplam bekleme payı doldu")
        self.assertEqual(self.onay.call_count, 1)

    def test_bekleme_de_sinirli_ve_gec_gelen_evet_gecersiz(self):
        birak, sonuclar = threading.Event(), []
        kapi = K._OnayKapisi(lambda e: birak.wait(10))
        with mock.patch.object(K, "ONAY_AZAMI", 0.3), self.assertRaises(K._SureDoldu):
            K._sureli(lambda: sonuclar.append(kapi({})), 0.3, kapi)
        birak.set()
        for _ in range(100):
            if sonuclar:
                break
            time.sleep(0.02)
        self.assertEqual(sonuclar, [False])

    def test_onay_yolu_patlarsa_hayir(self):
        self.assertFalse(K._OnayKapisi(mock.Mock(side_effect=OSError))({}))


class GercekKasa(Taban):
    def setUp(self):
        super().setUp()
        self.kasaya.side_effect = GERCEK_KASAYA
        self.kasa = vault.init_vault(self.tmp / "gercek")
        self.yama(mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}))

    def notlar(self):
        return sorted((self.kasa / "notes").rglob("*.md"))

    def test_bulgu_yazilir_bos_kosu_kasayi_degistirmez(self):
        r = self.kos()
        self.assertEqual(len(self.notlar()), 1)
        self.assertEqual(self.notlar()[0].stem, r["kayit"])
        self.assertIn("Bulundu", self.notlar()[0].read_text(encoding="utf-8"))

        def goruntu():
            return {p: p.read_bytes() for p in self.kasa.rglob("*") if p.is_file() and ".git" not in p.parts}
        once = goruntu()
        self.run_.return_value = sonuc(metin="BULGU YOK")
        self.kos(zaman="2026-12-11T09:00:01")
        self.kos(self.is_(on_betik=self.betik("import sys; sys.exit(75)")), "2026-12-12T09:00:01")
        self.assertEqual(goruntu(), once)

    def test_ayni_ariza_tek_kayit(self):
        self.run_.return_value = sonuc(False, "tuhaf")
        for gun in (10, 11):
            self.kos(zaman=f"2026-12-{gun}T09:00:01")
        self.assertEqual(len(self.notlar()), 1)

    def test_gizli_bilgi_reddi_sessiz_degil(self):
        gizli = "ghp_" + "aB3dE5gH7jK9mN1pQ3sT5vW7yZ9bC1dF3gH5"
        self.run_.return_value = sonuc(metin=f"anahtar {gizli}")
        r = self.kos()
        self.assertEqual((r["durum"], self.notlar()), ("tamam", []))
        self.assertEqual(self.basliklar(), ["rapor: sonuç kasaya yazılamadı"])
        self.assertNotIn(gizli, self.giden[0][1] + self.durum_metni())

    def test_commit_edilir(self):
        self.assertTrue(vcs.init(self.kasa, "2026-12-10T05:00:00Z"))
        self.kos()
        p = subprocess.run(["git", "log", "-1", "--format=%s", "--name-only"], cwd=self.kasa, capture_output=True,
                           text=True, encoding="utf-8")
        self.assertIn("bellek: zamanlanmış görev rapor (tamam)", p.stdout)
        self.assertIn(self.notlar()[0].name, p.stdout)


class GercekDevir(Taban):
    """`devir.run`ın kendisi, PATH'teki sahte CLI'lerle: kota metni gerçekten tanınıyor, istem veriyle gidiyor."""

    def test_kotadan_yedege_ve_claude_oturumundan(self):
        self.run_.side_effect = GERCEK_RUN
        bin_ = self.tmp / "bin"
        iz = self.tmp / "istem.txt"
        fake_cli(bin_, "claude", py_body="import json\nprint(json.dumps({'is_error': True, 'num_turns': 1, "
                 f"'total_cost_usd': 0, 'result': {KOTA!r}}}))\n")
        fake_cli(bin_, "agy", py_body=f"import json,sys\nopen({str(iz)!r},'w',encoding='utf-8').write(sys.argv[2])\n"
                 "print(json.dumps({'status': 'SUCCESS', 'response': 'iki ilan var'}))\n")
        sahte_bwrap(bin_)
        yol = os.pathsep.join([str(bin_), os.environ.get("PATH", "")])
        with mock.patch.dict(os.environ, {"PATH": yol, "CLAUDECODE": "1"}):
            for mod in ("oku", "yaz"):
                r = self.kos(self.is_(mod=mod, zincir=["agy"], on_betik=self.betik("print('ham veri')")), ad=f"i-{mod}")
                self.assertEqual((r["durum"], r["kullanilan"], r["deneme"]), ("tamam", "agy", 2), r)
        self.assertIn("ham veri", iz.read_text(encoding="utf-8"))
        self.assertEqual(self.yazilan[-1], ("tamam", "iki ilan var"))


GERCEK_KASAYA, GERCEK_RUN = K._kasaya, devir.run


if __name__ == "__main__":
    unittest.main()
