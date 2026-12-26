"""S-165 `bellek zamanla`: kayıt, izin ve kurulum. Gerçek zamanlayıcı, ajan, onay ve koşu motoru çağrılmaz."""

import contextlib
import io
import json
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from bellek import cli, gece, vault, web_surucu, zamanlayici
from bellek.commands import delegation
from bellek.hosts import zamanla

NOW = "2026-12-19T09:00:00Z"
TEMEL = ("--istem", "Durumu yaz", "--ajan", "claude")
_WHICH = shutil.which


class Motor:
    """`zamanla_kosu`nun belgelenmiş arayüzü."""

    def __init__(self):
        self.kosular, self.yoklamalar, self.silinen, self.durumlar, self.sonuc = [], [], [], {}, "tamam"

    def kos(self, vault, ad, is_, now, *, tetik="zamanlayici"):
        self.kosular.append((vault, ad, is_, tetik))
        return {"ad": ad, "ok": self.sonuc == "tamam", "durum": self.sonuc, "ozet": "özet", "kullanilan": None, "deneme": 1}

    def yokla(self, vault, isler, simdi):
        self.yoklamalar.append((vault, isler, simdi))
        return []

    def durum(self, ad):
        return self.durumlar.get(ad, {})

    def sil_durum(self, ad):
        self.silinen.append(ad)


class Ortam(unittest.TestCase):
    PLATFORM = "linux"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-zamanla-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = vault.init_vault(self.tmp / "v")
        self.motor, self.cagri, self.etkin, self.boz = Motor(), [], set(), lambda argv: False
        ev = str(self.tmp / "ev")
        for y in (mock.patch.dict(os.environ, {"HOME": ev, "USERPROFILE": ev, "XDG_CONFIG_HOME": str(self.tmp / "cfg"),
                                               "XDG_STATE_HOME": str(self.tmp / "st")}),
                  mock.patch.object(gece, "_PLATFORM", self.PLATFORM),
                  mock.patch.object(gece, "systemd_available", side_effect=lambda: self.ctl()),
                  mock.patch.object(zamanla.shutil, "which", side_effect=self.which),
                  mock.patch.object(zamanlayici, "_run", side_effect=self.calistir_sahte),
                  mock.patch.object(zamanlayici, "_uid", return_value=1000),
                  mock.patch.object(zamanla, "_kosu", return_value=self.motor),
                  mock.patch.object(cli.context, "utcnow", return_value=NOW),
                  mock.patch.object(cli.context, "_interactive_human", return_value=False)):
            y.start()
            self.addCleanup(y.stop)
        y = mock.patch.object(delegation, "_onay_al", return_value=False)
        self.onay = y.start()
        self.addCleanup(y.stop)
        # Tarayıcı sürücüsü ek pakettedir; bu testler yalnız onun varlığına bakar.
        self.surucu = mock.Mock(TarayiciHatasi=RuntimeError)
        self.surucu.finans_sitesi.side_effect = lambda s: "bank" in s
        y = mock.patch.object(web_surucu, "yukle", return_value=self.surucu)
        self.yukle = y.start()
        self.addCleanup(y.stop)

    def ctl(self):
        return "/sahte/systemctl"

    def which(self, ad, *a, **k):
        if ad in ("systemctl", *zamanla.AJANLAR, "agent-browser"):
            return f"/sahte/{ad}"
        return _WHICH(ad, *a, **k)

    def calistir_sahte(self, argv):
        """systemctl / schtasks / launchctl: etkin zamanlayıcıları tutar."""
        self.cagri.append(argv)
        if self.boz(argv):
            return 1
        son = Path(argv[-1]).name
        if "enable" in argv:
            self.etkin.add(son)
        elif "disable" in argv:
            self.etkin.discard(son)
        elif "is-enabled" in argv:
            return 0 if son in self.etkin else 1
        elif "/Create" in argv:
            self.etkin.add(argv[3])
        elif "/Query" in argv:
            return 0 if argv[3] in self.etkin else 1
        elif "/Delete" in argv:
            self.etkin.discard(argv[3])
        elif "bootstrap" in argv:
            self.etkin.add(son.removesuffix(".plist"))
        elif "bootout" in argv or "print" in argv:
            var = son in self.etkin
            if "bootout" in argv:
                self.etkin.discard(son)
            return 0 if var else 1
        return 0

    def cli(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["zamanla", *a, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def ekle(self, ad="rapor", *a, saat=("--saat", "08:30")):
        rc, out, err = self.cli("ekle", ad, *TEMEL, *saat, *a)
        self.assertEqual(rc, 0, err)
        return out

    def birim(self, ad):
        return self.tmp / "cfg" / "systemd" / "user" / f"bellek-zamanla-{ad}"


class Kayit(Ortam):
    def test_ekle_liste_sil(self):
        out = self.ekle("sabah-ozet")
        self.assertIn("zamanlayıcı systemd", out)
        is_ = zamanla.yukle()["sabah-ozet"]
        self.assertEqual(is_["takvim"], {"tur": "gunluk", "saatler": ["08:30"]})
        self.assertEqual({k: is_[k] for k in ("surum", "ajan", "mod", "model", "zincir", "on_betik", "web", "bildirim")},
                         {"surum": 2, "ajan": "claude", "mod": "oku", "model": None, "zincir": [], "on_betik": None,
                          "web": None, "bildirim": "hata"})
        self.assertFalse(str(zamanla.config_path()).startswith(str(self.root)), "iş listesi kasaya girmez")
        self.motor.durumlar["sabah-ozet"] = {"son_durum": "basarisiz", "son_ozet": "ağ yok", "son_bitis": NOW,
                                             "ariza": {"ozet": "ağ yok", "kez": 3}, "bildirimler": [{}], "yarim": False}
        rc, out, _ = self.cli("liste")
        for s in ("sabah-ozet: her gün 08:30", "sonraki 2026-12-", "BAŞARISIZ · ağ yok", "ARIZA: ağ yok (3 kez)",
                  "ARIZA: gönderilemeyen bildirim: 1"):
            self.assertIn(s, out)
        self.motor.durumlar.clear()
        out = self.cli("liste")[1]
        self.assertIn("son koşu: yok", out)
        self.assertNotIn("ARIZA", out)
        self.assertEqual(self.cli("sil", "sabah-ozet")[0], 0)
        self.assertEqual((zamanla.yukle(), self.motor.silinen, self.etkin), ({}, ["sabah-ozet"], set()))
        self.assertEqual(self.cli("sil", "sabah-ozet")[0], 1)
        self.onay.assert_not_called()

    def test_butun_secenekler(self):
        self.ekle("a", "--gun", "pzt,per", "--model", "opus", "--efor", "high", "--zincir",
                  "claude:opus, OpenCode:hesap/model, agy", "--bildirim", "sonuc", saat=("--saat", "18:00,09:00"))
        is_ = zamanla.yukle()["a"]
        self.assertEqual(is_["takvim"], {"tur": "haftalik", "gunler": [0, 3], "saatler": ["09:00", "18:00"]})
        self.assertEqual((is_["model"], is_["efor"], is_["bildirim"]), ("opus", "high", "sonuc"))
        self.assertEqual(is_["zincir"], ["opencode:hesap/model", "agy"], "ana halka yinelenmez")

    def test_gecersiz_girdiler(self):
        s = ("--saat", "08:00")
        for a in (["Kötü Ad", *TEMEL, *s], ["nobet", *TEMEL, *s], ["a", *TEMEL], ["a", *TEMEL, "--saat", "25:00"],
                  ["a", *TEMEL, "--her", "5"], ["a", "--istem", " ", "--ajan", "claude", *s],
                  ["a", *TEMEL, *s, "--tarih", "2026-12-18"], ["a", *TEMEL, *s, "--zincir", "gpt:x"],
                  ["a", *TEMEL, *s, "--model", "a b"], ["a", *TEMEL, *s, "--ajan", "opencode", "--efor", "high"],
                  ["a", *TEMEL, *s, "--web", "--site", ""], ["a", *TEMEL, *s, "--site", "ornek.com"], ["a", *TEMEL, *s, "--yetki", "tam"],
                  ["a", *TEMEL, *s, "--oturum", "x"], ["a", *TEMEL, *s, "--web", "--site", "ornek.com", "--yaz"],
                  ["a", *TEMEL, *s, "--web", "--site", "ornek.com", "--sure", "5"],
                  ["a", *TEMEL, *s, "--web", "--site", "ornek.com", "--oturum", "../x"],
                  ["a", *TEMEL, *s, "--web", "--site", "ornek.com", "--zincir", "agy"],
                  ["a", "--istem", "x", "--ajan", "agy", *s, "--web", "--site", "ornek.com"],
                  ["a", *TEMEL, *s, "--on-betik", "olmayan-program-xyz"], ["a", *TEMEL, *s, "--on-betik", '"yarım']):
            with self.subTest(a):
                self.assertEqual(self.cli("ekle", *a)[0], 2)
        self.assertEqual((zamanla.yukle(), self.cagri), ({}, []))
        self.onay.assert_not_called()
        for op in ("sil", "calistir", "dene", "duraklat", "surdur"):
            self.assertEqual(self.cli(op, "../kacak" if op == "sil" else "yok")[0], 2)

    def test_site_yalniz_alan_adi(self):
        from bellek.hosts import web_gorev
        self.assertEqual(zamanla.site_coz("Ornek.com., www.ornek.org:8443,ornek.com"), ["ornek.com", "www.ornek.org:8443"])
        self.assertEqual(zamanla.site_coz("Ornek.com.:8443"), web_gorev.siteleri_coz("Ornek.com.:8443"))
        self.assertTrue(zamanla.site_coz("çiçek.com")[0].startswith("xn--"))
        for s in ("https://ornek.com", "ornek.com/a", "ornek.com:0", "ornek.com:99999", "ornek.com:x",
                  "127.0.0.1", "::1", "localhost", "yazici.local", "*.ornek.com", "ornek", "a@example.com", "-a.com"):
            with self.subTest(s), self.assertRaises(zamanla.ZamanlaError):
                zamanla.site_coz(s)

    def test_web_oturum_alt_cizgi_ve_tek_kaynak_sinirlar(self):
        from bellek.hosts import web_gorev
        self.assertEqual((zamanla.SAYFA, zamanla.SAYFA_EN_AZ, zamanla.SAYFA_EN_COK),
                         (web_gorev.SAYFA_VARSAYILAN, web_gorev.SAYFA_EN_AZ, web_gorev.SAYFA_EN_COK))
        self.assertEqual((zamanla.SURE, zamanla.SURE_EN_AZ, zamanla.SURE_EN_COK),
                         (web_gorev.SURE_VARSAYILAN, web_gorev.SURE_EN_AZ, web_gorev.SURE_EN_COK))
        self.onay.return_value = True
        rc, _, err = self.cli("ekle", "altcizgi", *TEMEL, "--her", "60", "--web", "--site", "ornek.com:8443",
                              "--oturum", "is_hesabi_1", "--sayfa", "100", "--sure", "30")
        self.assertEqual(rc, 0, err)
        w = zamanla.yukle()["altcizgi"]["web"]
        self.assertEqual((w["oturum"], w["siteler"], w["sayfa"], w["sure_sn"]),
                         ("is_hesabi_1", ["ornek.com:8443"], 100, 30))
        for kotu in (("--sayfa", "101"), ("--sayfa", "0"), ("--sure", "29"), ("--sure", "3601"), ("--oturum", "_basta")):
            with self.subTest(kotu):
                self.assertEqual(self.cli("ekle", "k", *TEMEL, "--her", "60", "--web", "--site", "ornek.com", *kotu)[0], 2)

    def test_web_isi_surucu_ve_site_kuralina_bagli(self):
        a = ("ekle", "a", *TEMEL, "--saat", "08:00", "--web", "--site")
        self.assertEqual(self.cli(*a, "ornek.com,www.bir-bank.com")[0], 2)
        self.surucu.site_dogrula.side_effect = RuntimeError("geniş uzantı")
        self.assertEqual(self.cli(*a, "com.tr")[0], 2)
        self.yukle.side_effect = web_surucu.SurucuYok(web_surucu.YOK)
        self.assertEqual(self.cli(*a, "ornek.com")[0], 2)
        self.assertEqual(zamanla.yukle(), {})
        self.onay.assert_not_called()

    def test_eski_kayit(self):
        eski = {"istem": "x", "ajan": "claude", "mod": "yaz", "vault": str(self.root), "saat": "08:30"}
        y = zamanla.normalle(eski)
        self.assertEqual((y["surum"], y["takvim"], y["mod"]), (2, {"tur": "gunluk", "saatler": ["08:30"]}, "yaz"))
        self.assertNotIn("saat", y)
        self.assertEqual(eski["saat"], "08:30", "girdi değişmez")
        aralik = {**{k: v for k, v in eski.items() if k != "saat"}, "her_dk": 60}
        self.assertEqual(zamanla.normalle(aralik)["takvim"], {"tur": "aralik", "her_dk": 60})
        self.assertEqual(zamanla.normalle(y), y)
        w = zamanla.normalle({**y, "mod": "web", "web": {"siteler": ["ornek.com"], "sayfa": 5, "sure_sn": 60}})["web"]
        self.assertEqual((w["yetki"], w["oturum"], w["sayfa"]), ("oku", None, 5))
        for bozuk in ({}, [], {**eski, "saat": "x"}, {**y, "mod": "web"}, {**y, "mod": "tam"}):
            with self.subTest(bozuk), self.assertRaises(zamanla.ZamanlaError):
                zamanla.normalle(bozuk)
        zamanla._kaydet({"eski": eski, "kirik": {}})
        rc, out, _ = self.cli("liste")
        self.assertEqual(rc, 0)
        self.assertIn("kirik: okunamıyor", out)
        self.assertIn("zamanlayıcı kurulu değil", out)
        self.assertEqual(self.cli("calistir", "eski")[0], 0)
        self.assertEqual(self.motor.kosular[0][2]["surum"], 2, "motor her zaman 2. sürüm kayıt görür")

    def test_bozuk_liste_ustune_yazilmaz(self):
        self.ekle()
        zamanla.config_path().write_text("{yarım", encoding="utf-8", newline="")
        self.assertEqual(self.cli("ekle", "b", *TEMEL, "--her", "60")[0], 2)
        self.assertEqual(zamanla.config_path().read_text(encoding="utf-8"), "{yarım")


class Izin(Ortam):
    def onayli(self, *a, cevap=True):
        self.onay.reset_mock()
        self.onay.return_value = cevap
        rc, out, err = self.cli(*a)
        self.assertEqual(rc, 0 if cevap else 1, err)
        self.onay.assert_called_once()
        return self.onay.call_args.args[2]["metin"], out

    def test_ret_hicbir_sey_kurmaz(self):
        for a in (("--yaz",), ("--on-betik", sys.executable), ("--web", "--site", "ornek.com")):
            with self.subTest(a):
                self.onayli("ekle", "a", *TEMEL, "--her", "60", *a, cevap=False)
        self.assertEqual((zamanla.yukle(), self.cagri), ({}, []))

    def test_betik_argv_tam_gosterilir_ve_mutlaktir(self):
        betik = self.tmp / "takip et.py"
        betik.write_text("", encoding="utf-8", newline="")
        eski = os.getcwd()
        os.chdir(self.tmp)
        self.addCleanup(os.chdir, eski)
        metin, _ = self.onayli("ekle", "a", *TEMEL, "--her", "60", "--on-betik", f"'{sys.executable}' 'takip et.py' --x '$(id)'")
        argv = zamanla.yukle()["a"]["on_betik"]
        self.assertEqual(argv[2:], ["--x", "$(id)"])
        self.assertTrue(all(os.path.isabs(p) for p in argv[:2]))
        import shlex
        self.assertIn(shlex.join(argv), metin)

    def test_site_yazilmazsa_butun_siteler_ve_genisleme(self):
        metin, _ = self.onayli("ekle", "a", *TEMEL, "--saat", "08:00", "--web", "--yetki", "form")
        self.assertIn("bütün siteler", metin)
        genis = zamanla.yukle()["a"]
        self.assertEqual(genis["web"]["siteler"], ["*"])
        dar = {**genis, "web": {**genis["web"], "siteler": ["ornek.com"]}}
        self.assertFalse(any("site" in x for x in zamanla.genisleme(genis, dar)))
        self.assertTrue(any("*" in x or "bütün" in x for x in zamanla.genisleme(dar, genis)))

    def test_web_onay_metni_ve_liste(self):
        metin, out = self.onayli("ekle", "a", *TEMEL, "--her", "60", "--web", "--site", "ornek.com,ornek.org", "--yetki", "tam",
                                 "--oturum", "is-hesabi", "--sayfa", "7")
        for s in ("ornek.com, ornek.org", "web yetkisi: tam", "is-hesabi", "en çok 7 sayfa", "Durumu yaz"):
            self.assertIn(s, metin)
        self.assertIn("web yetkisi: tam", out)
        self.assertEqual(zamanla.yukle()["a"]["web"], {"siteler": ["ornek.com", "ornek.org"], "sayfa": 7, "sure_sn": 600,
                                                       "yetki": "tam", "oturum": "is-hesabi"})
        self.assertIn("yetki tam · oturum is-hesabi", self.cli("liste")[1])

    def test_hesapla_ya_da_formla_calisma_izni_otonomda_da_sorulur(self):
        def istek(**web):
            is_ = zamanla.normalle({"surum": 2, "istem": "x", "ajan": "claude", "mod": "web", "vault": "/k",
                                    "takvim": {"tur": "aralik", "her_dk": 60}, "web": {"siteler": ["ornek.com"], **web}})
            return zamanla.onay_istegi("a", is_)
        self.assertNotIn("duzey", istek())
        for w in ({"yetki": "form"}, {"yetki": "tam"}, {"oturum": "x"}):
            self.assertEqual(istek(**w)["duzey"], "pin")

    def test_yetkili_web_isi_onaylanan_haliyle_izlenir(self):
        """İş dosyası ev klasöründedir: elle genişletilen iş, onaylanan işin yerine geçmemeli."""
        def izinli():
            i = zamanla.is_oku("a")
            return zamanla.izin_var(self.root, "a", i)
        w = ("ekle", "a", *TEMEL, "--her", "60", "--web", "--site", "ornek.com")
        self.onayli(*w, "--yetki", "form", cevap=False)
        self.assertFalse((self.root / zamanla.IZIN_REL).exists())
        self.onayli(*w, "--yetki", "form")
        self.assertTrue(izinli())
        ham = json.loads(zamanla.config_path().read_text(encoding="utf-8"))
        for degis in ({"istem": "başka"}, {"on_betik": ["/bin/true"]}, {"model": "x"}, {"zincir": ["opencode"]},
                      {"web": {**ham["isler"]["a"]["web"], "yetki": "tam"}}, {"web": {**ham["isler"]["a"]["web"], "oturum": "o"}},
                      {"web": {**ham["isler"]["a"]["web"], "siteler": ["ornek.org"]}}):
            with self.subTest(degis):
                zamanla.config_path().write_text(json.dumps({**ham, "isler": {"a": {**ham["isler"]["a"], **degis}}}),
                                                 encoding="utf-8", newline="")
                self.assertFalse(izinli())
        self.onayli("surdur", "a")
        self.assertTrue(izinli())
        is_ = zamanla.is_oku("a")
        self.cli("sil", "a")
        self.assertFalse(zamanla.izin_var(self.root, "a", is_))
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(self.cli(*w, "--oturum", "o")[0], 0)
        self.assertTrue(izinli(), "kullanıcının kendi terminali de onaydır")

    def test_onay_izi_butun_onayli_isleri_kapsar_ve_pin_ayni_kalir(self):
        for ad, ek, pin in (("w-yaz", ("--yaz",), False), ("w-betik", ("--on-betik", sys.executable), False),
                            ("w-web", ("--web", "--site", "ornek.com"), False),
                            ("w-form", ("--web", "--site", "ornek.com", "--yetki", "form"), True)):
            with self.subTest(ad):
                self.onayli("ekle", ad, *TEMEL, "--her", "60", *ek)
                istek = self.onay.call_args.args[2]
                self.assertEqual(istek.get("duzey") == "pin", pin)
                is_ = zamanla.is_oku(ad)
                self.assertEqual(zamanla.pin_gerekir(is_), pin)
                self.assertTrue(zamanla.izin_var(self.root, ad, is_))
        # Eski kayıt (gorevler.json'da izi yok): izin_var False, listede arıza görünür; surdur onay ister ve izi yazar.
        (self.root / zamanla.IZIN_REL).unlink()
        for ad in ("w-yaz", "w-betik", "w-web"):
            self.assertFalse(zamanla.izin_var(self.root, ad, zamanla.is_oku(ad)))
        self.assertIn("onay kaydı yok", self.cli("liste")[1])
        self.onayli("surdur", "w-yaz", cevap=False)
        self.assertFalse(zamanla.izin_var(self.root, "w-yaz", zamanla.is_oku("w-yaz")))
        self.onayli("surdur", "w-yaz", cevap=True)
        self.assertTrue(zamanla.izin_var(self.root, "w-yaz", zamanla.is_oku("w-yaz")))
        # Salt okunura indirilen işin eski izi silinir.
        self.ekle("w-yaz")
        self.assertFalse(zamanla.izin_var(self.root, "w-yaz", {**zamanla.is_oku("w-yaz"), "mod": "yaz"}))

    def test_iz_yazilamazsa_zamanlayici_kurulu_kalmaz(self):
        self.onay.return_value = True
        with mock.patch.object(zamanla, "izin_yaz", side_effect=zamanla.ZamanlaError("sembolik bağ; onay kaydedilmedi")):
            rc, _, err = self.cli("ekle", "yeni", *TEMEL, "--her", "60", "--yaz")
        self.assertEqual(rc, 2)
        self.assertIn("iş kurulmadı", err)
        self.assertEqual((zamanla.yukle(), self.etkin), ({}, set()))
        # Var olan işin güncellemesinde iz yazılamazsa eski tanım ve zamanlayıcı korunur.
        self.ekle("mevcut")
        onceki = zamanla.yukle()
        with mock.patch.object(zamanla, "izin_yaz", side_effect=OSError("salt okunur")):
            rc, _, err = self.cli("ekle", "mevcut", *TEMEL, "--her", "60", "--yaz")
        self.assertEqual(rc, 2)
        self.assertIn("önceki tanım geçerli", err)
        self.assertEqual(zamanla.yukle(), onceki)
        self.assertEqual(self.etkin, {"bellek-zamanla-mevcut.timer", "bellek-zamanla-nobet.timer"})
        # İz yazılıp zamanlayıcı kurulumu düşerse onay izi de geri alınır.
        self.boz = lambda argv: "enable" in argv and "bellek-zamanla-geri" in argv[-1]
        rc, _, _ = self.cli("ekle", "geri", *TEMEL, "--her", "60", "--yaz")
        self.assertEqual(rc, 2)
        self.assertNotIn("geri", zamanla._izinler(self.root))

    def test_genisleyen_degisiklik_acikca_sorulur(self):
        w = ("ekle", "a", *TEMEL, "--her", "60", "--web", "--site")
        self.assertNotIn("GENİŞLİYOR", self.onayli(*w, "ornek.com")[0])
        metin = self.onayli(*w, "ornek.com,ornek.org", "--yetki", "form", "--oturum", "x", cevap=False)[0]
        for s in ("GENİŞLİYOR", "yeni site: ornek.org", "oku → form", "yok → x"):
            self.assertIn(s, metin)
        self.assertEqual(zamanla.yukle()["a"]["web"]["siteler"], ["ornek.com"], "ret eski tanımı bırakır")
        self.onayli(*w, "ornek.com,ornek.org", "--yetki", "form", "--oturum", "x")
        self.assertNotIn("GENİŞLİYOR", self.onayli(*w, "ornek.org", "--oturum", "x")[0])
        self.assertIn("kip web → yaz", self.onayli("ekle", "a", *TEMEL, "--her", "60", "--yaz")[0])

    def test_eski_yetki_kendiliginden_tasinmaz(self):
        self.onayli("ekle", "a", *TEMEL, "--her", "60", "--yaz")
        self.onay.reset_mock()
        self.ekle("a")
        self.onay.assert_not_called()
        self.assertEqual(zamanla.yukle()["a"]["mod"], "oku")

    def test_surdur_de_sorar_dene_sormaz(self):
        self.onayli("ekle", "a", *TEMEL, "--her", "60", "--yaz")
        self.onay.reset_mock()
        self.assertEqual(self.cli("duraklat", "a")[0], 0)
        self.assertEqual(self.cli("dene", "a")[0], 0)
        self.onay.assert_not_called()
        self.assertIn("yeniden başlatılsın mı", self.onayli("surdur", "a", cevap=False)[0])
        self.assertTrue(zamanla.yukle()["a"]["durakladi"])

    def test_insan_terminalinde_sorulmaz_ama_genisleme_yazilir(self):
        self.ekle("a")
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            rc, out, _ = self.cli("ekle", "a", *TEMEL, "--her", "60", "--yaz")
        self.assertEqual(rc, 0)
        self.assertIn("yetkisi genişledi: kip oku → yaz", out)
        self.onay.assert_not_called()

    def test_uzun_istemin_kesildigi_soylenir(self):
        is_ = zamanla.hazirla(self.root, "a", "x" * 3500 + "\u202e", simdi=zamanla.an(NOW), ajan="claude", her_dk=60, yaz=True)
        self.assertIn("501 karakteri daha var", zamanla.onay_istegi("a", is_)["metin"])


class Kurulum(Ortam):
    """Ortak kurulum davranışı; alt sınıflar aynı sınamaları öteki platformlarda koşar."""
    IS, NOBET, KUR = "bellek-zamanla-{}.timer", "bellek-zamanla-nobet.timer", "enable"

    def test_nobet_ilk_isle_kurulur_son_isle_kalkar(self):
        self.ekle("a")
        self.ekle("b")
        self.assertEqual(self.etkin, {self.IS.format("a"), self.IS.format("b"), self.NOBET})
        self.cli("sil", "a")
        self.assertEqual(self.etkin, {self.IS.format("b"), self.NOBET})
        self.cli("sil", "b")
        self.assertEqual(self.etkin, set())

    def test_yarim_kurulum_iz_birakmaz(self):
        for ad in ("a", "nobet"):
            with self.subTest(ad):
                hedef = Path(self.IS.format(ad)).stem if self.PLATFORM == "linux" else self.IS.format(ad)
                self.boz = lambda argv, hedef=hedef: self.KUR in argv and any(hedef in x for x in argv)
                rc, out, err = self.cli("ekle", "a", *TEMEL, "--her", "60")
                self.assertEqual((rc, out), (2, ""))
                self.assertIn("iş kurulmadı", err)
                self.assertEqual((zamanla.yukle(), self.etkin), ({}, set()))
        self.assertFalse(list((self.tmp / "cfg").rglob("bellek-zamanla-*")) + list((self.tmp / "ev").rglob("*.plist")))

    def test_basarisiz_degisiklik_eskiyi_geri_kurar(self):
        self.ekle("a")
        onceki = zamanla.yukle()
        say = []

        def boz(argv):
            if self.KUR in argv and not any("nobet" in a for a in argv):
                say.append(argv)
                return len(say) == 1
            return False
        self.boz = boz
        rc, _, err = self.cli("ekle", "a", *TEMEL, "--her", "60")
        self.assertEqual(rc, 2)
        self.assertIn("önceki tanım geçerli", err)
        self.assertEqual(zamanla.yukle(), onceki)
        self.assertEqual(self.etkin, {self.IS.format("a"), self.NOBET})
        self.boz = lambda argv: self.KUR in argv
        self.assertIn("ÇALIŞMAZ", self.cli("ekle", "a", *TEMEL, "--her", "60")[2])
        self.assertEqual(zamanla.yukle()["a"]["zamanlayici"], "yok")
        self.assertIn("ARIZA: zamanlayıcı kurulu değil", self.cli("liste")[1])

    def test_duraklat_surdur(self):
        self.ekle("a")
        self.cli("duraklat", "a")
        self.assertEqual(self.etkin, {self.NOBET})
        self.assertIn("duraklatıldı", self.cli("liste")[1])
        self.assertEqual(self.cli("calistir", "a")[0], 0)
        self.assertEqual(self.cli("yokla")[0], 0)
        self.assertEqual((self.motor.kosular, self.motor.yoklamalar), ([], []))
        self.assertEqual(self.cli("surdur", "a")[0], 0)
        self.assertIn(self.IS.format("a"), self.etkin)
        self.assertNotIn("durakladi", zamanla.yukle()["a"])


class KurulumMac(Kurulum):
    PLATFORM, IS, NOBET, KUR = "darwin", "com.bellek.zamanla.{}", "com.bellek.zamanla.nobet", "bootstrap"

    def test_degismeyen_nobet_yeniden_yuklenmez(self):
        self.ekle("a")
        self.cagri.clear()
        self.ekle("b")
        self.assertFalse([c for c in self.cagri if "bootout" in c and "nobet" in c[-1]], "süren nöbet öldürülmez")


class KurulumWindows(Kurulum):
    PLATFORM, IS, NOBET, KUR = "win32", "bellek-zamanla-{}", "bellek-zamanla-nobet", "/Create"

    def test_silinemeyen_gorevin_kaydi_durur(self):
        self.ekle("a")
        self.boz = lambda argv: "/Delete" in argv
        self.assertEqual(self.cli("sil", "a")[0], 2)
        self.assertIn("a", zamanla.yukle())


class SystemdBirimi(Ortam):
    def test_onfailure_yalniz_sablon_varsa(self):
        self.ekle("a")
        self.assertNotIn("OnFailure", self.birim("a").with_suffix(".service").read_text(encoding="utf-8"))
        (self.birim("a").parent / "hata-bildir@.service").write_text("", encoding="utf-8", newline="")
        self.ekle("a")
        for ad in ("a", "nobet"):
            self.assertIn("OnFailure=hata-bildir@%n.service\n\n[Service]",
                          self.birim(ad).with_suffix(".service").read_text(encoding="utf-8"))

    def test_eski_damga_etkinlestirmeden_once_silinir(self):
        self.ekle("a")
        isler = [c[2] for c in self.cagri if c[-1] == "bellek-zamanla-a.timer"]
        self.assertEqual(isler, ["stop", "clean", "enable"])

    def test_systemd_yoksa_acikca_soylenir(self):
        with mock.patch.object(gece, "systemd_available", return_value=None):
            out = self.ekle("a")
            self.assertIn("kendiliğinden ÇALIŞMAZ", out)
            self.assertIn("ARIZA: zamanlayıcı kurulu değil", self.cli("liste")[1])

    def test_sure_siniri(self):
        def sure(**k):
            return zamanla.sure_siniri(zamanla.hazirla(self.root, "a", "x", simdi=zamanla.an(NOW), ajan="claude", her_dk=60, **k))
        self.assertGreater(sure(), zamanla.ZAMAN_ASIMI)
        self.assertGreaterEqual(sure(zincir="claude:a,claude:b") - sure(), 2 * zamanla.ZAMAN_ASIMI)
        self.assertEqual(sure(on_betik=f"'{sys.executable}'") - sure(), zamanla.ON_BETIK_SURESI)
        w = {"web": True, "site": "ornek.com"}
        self.assertEqual(sure(**w, yetki="tam") - sure(**w, yetki="form"), zamanla.ONAY_BEKLEME)
        self.assertGreater(sure(**w, sure=3600), 3600)

    @unittest.skipUnless(_WHICH("systemd-analyze") and os.name == "posix", "systemd-analyze yok")
    def test_systemd_analyze_dogrular(self):
        """Boşluk, %, $ ve tırnak içeren yol; systemd'nin kendi ayrıştırıcısı."""
        kasa = self.tmp / "ka sa %h $HOME 'x'"
        kasa.mkdir()
        is_ = zamanla.hazirla(kasa, "a", "x", simdi=zamanla.an(NOW), ajan="claude", saat="09:00,18:30", gun="pzt,per")
        d = self.tmp / "birim"
        d.mkdir()
        yollar = []
        for t in (zamanla._tanim("a", is_), zamanla._nobet_tanimi({"a": is_})):
            for ek, metin in ((".service", zamanla.service_text(t)), (".timer", zamanla.timer_text(t))):
                yollar.append(d / f"bellek-zamanla-{t['ad']}{ek}")
                yollar[-1].write_text(metin, encoding="utf-8", newline="")
        r = subprocess.run(["systemd-analyze", "verify", "--user", "--man=no", *map(str, yollar)],
                           capture_output=True, text=True, encoding="utf-8",
                           env={**os.environ, "LC_ALL": "C", "XDG_RUNTIME_DIR": str(self.tmp)})
        self.assertNotIn(str(d), r.stderr)
        for y in yollar:  # geçici klasörün adı da "bellek-zamanla" içerir; başka birimlerin uyarısı bizi ilgilendirmez
            self.assertNotIn(y.name, r.stderr)


class Metinler(Ortam):
    def test_launchd_ve_windows(self):
        is_ = zamanla.hazirla(self.root, "a", "x", simdi=zamanla.an(NOW), ajan="claude", saat="08:30")
        t = zamanla._tanim("a", is_)
        pl = plistlib.loads(zamanla.plist_bytes(t))
        self.assertEqual(pl["StartCalendarInterval"], {"Hour": 8, "Minute": 30})
        self.assertIn("/sahte", pl["EnvironmentVariables"]["PATH"].split(":"))
        self.assertEqual(pl["ProgramArguments"][-2:], ["--vault", str(self.root.resolve())])
        x = zamanla.task_xml(t).decode("utf-16")
        self.assertIn("T08:30:00", x)
        self.assertIn(f"PT{zamanla.sure_siniri(is_)}S", x)
        self.assertIn(" zamanla calistir a --vault ", x)
        self.assertIn("PT15M", zamanla.task_xml(zamanla._nobet_tanimi({"a": is_})).decode("utf-16"))
        s = zamanla.service_text(t)
        self.assertIn("Environment=PATH=/sahte:", s)
        self.assertIn("SuccessExitStatus=75\n", s)


class Kosu(Ortam):
    def test_basarisiz_cikisi_yalniz_bildirilemeyince_alarm_verir(self):
        r = {"ad": "a", "durum": "basarisiz"}
        self.assertEqual(zamanla.cikis(r, zamanlayici=True), 75)
        self.assertEqual(zamanla.cikis({**r, "bildirim_bekleyen": 1}, zamanlayici=True), 1)
        self.assertEqual(zamanla.cikis(r, zamanlayici=False), 1)

    def test_cikis_kodlari_ve_tetik(self):
        self.ekle("a")
        for durum, kod in (("tamam", 0), ("atlandi", 0), ("basarisiz", 75), ("kota", 75), ("mesgul", 75)):
            self.motor.sonuc = durum
            self.assertEqual(self.cli("calistir", "a")[0], kod, durum)
        self.cli("dene", "a")
        self.assertEqual([k[3] for k in self.motor.kosular[-2:]], ["zamanlayici", "elle"])
        self.assertEqual(self.motor.kosular[0][0], self.root.resolve())

    def test_tek_seferlik_is_ertesi_yil_atlanir(self):
        self.ekle("a", "--tarih", "2026-12-26", saat=("--saat", "09:00"))
        zaman = datetime(2026, 12, 26, 9, 0, 5).timestamp()
        for fark, kosar in ((0, 1), (3 * 86400, 1), (-3600, 0), (365 * 86400, 0)):
            self.motor.kosular.clear()
            now = datetime.fromtimestamp(zaman + fark).astimezone().isoformat()
            self.assertEqual(zamanla.calistir(self.root, "a", now)["durum"], "tamam" if kosar else "atlandi")
            self.assertEqual(len(self.motor.kosular), kosar)

    def test_yokla_kasalara_ayirir_ve_hatada_surer(self):
        self.ekle("a")
        d = json.loads(zamanla.config_path().read_text(encoding="utf-8"))
        d["isler"]["b"] = {**d["isler"]["a"], "vault": str(self.tmp / "0-yok")}
        zamanla.config_path().write_text(json.dumps(d), encoding="utf-8", newline="")
        rc, _, err = self.cli("yokla")
        self.assertEqual(rc, 1)
        self.assertIn("kasa bulunamadı", err)
        (kasa, isler, simdi), = self.motor.yoklamalar
        self.assertEqual((kasa, list(isler), isler["a"]["baslangic"]), (self.root.resolve(), ["a"], NOW))
        self.assertEqual(simdi.timestamp(), zamanla.an(NOW).timestamp())
        self.assertEqual(self.cli("yokla")[0], 75, "aynı arıza aynı gün ikinci alarmı üretmez")
        d["isler"].pop("b")
        zamanla.config_path().write_text(json.dumps(d), encoding="utf-8", newline="")
        self.assertEqual(self.cli("yokla")[0], 0)
        self.assertFalse((self.tmp / "st" / "bellek" / "zamanla-nobet.json").exists())


if __name__ == "__main__":
    unittest.main()
