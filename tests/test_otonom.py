"""S-150: otonom mod. Onay soran işler, kanal olmasa da (SSH, ajanın uzak kipi, kendi ajanın) sormadan yapılır; mod
kapalıyken davranış aynen kalır. Ağ yok: Telegram bildirimi taklit edilir."""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest import mock

from bellek import cli, duzey, gate, otonom, yetki

from .helpers import NOW, VaultCase
from .test_iste import Ortam


class _Kanalsiz(VaultCase):
    """Masaüstü yok, insan terminali yok, Telegram yok: bugünkü uzak sunucu."""

    def setUp(self):
        super().setUp()
        for m in (mock.patch.dict(os.environ, {}, clear=False), mock.patch("bellek.yetki._human_tty", return_value=False),
                  mock.patch("bellek.uzakonay.etkin", return_value=False)):
            m.start()
            self.addCleanup(m.stop)
        for k in ("DISPLAY", "WAYLAND_DISPLAY"):
            os.environ.pop(k, None)

    def sor(self, duzey_, **baglam):
        return yetki.ask_consent("başlık", "metin", timeout=1, root=self.root,
                                 baglam={"tur": "iste", "duzey": duzey_, "komut": "rm -rf build", **baglam})


class TestOnayBogazi(_Kanalsiz):
    def test_kapaliyken_kanal_yoksa_eskisi_gibi_hata(self):
        self.assertIsNone(otonom.ayar(self.root))
        with self.assertRaises(yetki.YetkiError):
            self.sor(duzey.DUGME)

    def test_dugme_modu_tek_dokunusu_sormadan_onaylar_pini_sorar(self):
        otonom.yaz(self.root, "dugme")
        self.assertTrue(self.sor(duzey.DUGME))
        with self.assertRaises(yetki.YetkiError):
            self.sor(duzey.PIN)

    def test_eski_pin_degeri_dugme_sayilir_pin_yine_sorulur(self):
        # S-166: `pin` düzeyi kaldırıldı; eski ayar tek dokunuşu açar, PIN düzeyi her zaman sorulur.
        pol = gate.load_policy_file(self.root)
        pol["otonom"] = "pin"
        (self.root / "policy.json").write_text(json.dumps(pol), encoding="utf-8", newline="\n")
        self.assertEqual(otonom.ayar(self.root), "dugme")
        self.assertTrue(self.sor(duzey.DUGME))
        with self.assertRaises(yetki.YetkiError):
            self.sor(duzey.PIN)
        with self.assertRaises(otonom.OtonomError):
            otonom.yaz(self.root, "pin")

    def test_kasasiz_cagri_kapsam_disi(self):
        otonom.yaz(self.root, "dugme")
        with self.assertRaises(yetki.YetkiError):
            yetki.ask_consent("b", "m", timeout=1, root=None, baglam={"tur": "iste", "duzey": duzey.DUGME})

    def test_pencere_acilmaz(self):
        otonom.yaz(self.root, "dugme")
        os.environ["DISPLAY"] = ":0"
        with mock.patch("subprocess.Popen") as popen:
            self.assertTrue(self.sor(duzey.DUGME))
        popen.assert_not_called()

    def test_iz_sayaca_yazilir_sirlar_maskelenir(self):
        otonom.yaz(self.root, "dugme")
        self.assertTrue(self.sor(duzey.DUGME, komut="curl -H 'Authorization: token ghp_" + "a" * 36 + "' x"))
        son = otonom.son_onaylar(self.root)
        self.assertEqual(len(son), 1)
        self.assertEqual((son[0]["tur"], son[0]["duzey"]), ("iste", "dugme"))
        self.assertNotIn("ghp_" + "a" * 36, json.dumps(son))

    def test_bozuk_ya_da_bilinmeyen_deger_modu_acmaz(self):
        pol = gate.load_policy_file(self.root)
        pol["otonom"] = "hepsi"
        (self.root / "policy.json").write_text(json.dumps(pol), encoding="utf-8", newline="\n")
        self.assertIsNone(otonom.ayar(self.root))
        (self.root / "policy.json").write_text("{bozuk", encoding="utf-8", newline="\n")
        self.assertIsNone(otonom.ayar(self.root))
        with self.assertRaises(otonom.OtonomError):
            otonom.yaz(self.root, "hepsi")

    def test_root_katalogu_kasayi_gecirir(self):
        otonom.yaz(self.root, "dugme")  # resmi depodan paket tek dokunuştur
        with mock.patch.object(yetki, "enabled", return_value=["resmi-paket-kur"]), \
                mock.patch.object(yetki, "available", return_value=True), \
                mock.patch.object(yetki, "onay_required", return_value=True), \
                mock.patch.object(yetki, "paket_plani", return_value=[]), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=0)) as run:
            self.assertEqual(yetki.run("resmi-paket-kur", self.root, NOW, neden="jq komutu yok, betik onu çağırıyor; resmi depodan kurulacak", extra=["jq"]), 0)
        self.assertEqual(run.call_args[0][0][:2], ["sudo", "-n"])


class TestKomut(_Kanalsiz):
    def cli(self, *a, insan=True):
        with mock.patch.object(cli.context, "_interactive_human", return_value=insan):
            return cli.main([*a, "--vault", str(self.root)])

    def test_kullanici_terminalinden_ac_kapat(self):
        self.assertEqual(self.cli("otonom", "ac"), 0)
        self.assertEqual(otonom.ayar(self.root), "dugme")
        self.assertEqual(self.cli("otonom", "ac", "--pin"), 0)  # eski bayrak yok sayılır
        self.assertEqual(otonom.ayar(self.root), "dugme")
        self.assertEqual(self.cli("otonom", "durum"), 0)
        self.assertEqual(self.cli("otonom", "kapat", insan=False), 0)  # kapatmak onaysız
        self.assertIsNone(otonom.ayar(self.root))
        self.assertNotIn("otonom", gate.load_policy_file(self.root))

    def test_ajan_kendi_acamaz_kanal_yoksa(self):
        self.assertEqual(self.cli("otonom", "ac", insan=False), 1)
        self.assertIsNone(otonom.ayar(self.root))

    def test_ajan_istegi_insan_onaylarsa_acilir(self):
        with mock.patch("bellek.yetki.ask_consent", return_value=True) as sor:
            self.assertEqual(self.cli("otonom", "ac", insan=False), 0)
        self.assertEqual(sor.call_args.kwargs["baglam"]["duzey"], "pin")
        self.assertEqual(otonom.ayar(self.root), "dugme")

    def test_doctor_bilgi_satiri(self):
        otonom.yaz(self.root, "dugme")
        with mock.patch("builtins.print") as pr:
            self.cli("doctor")
        self.assertIn("otonom mod AÇIK", " ".join(str(c.args[0]) for c in pr.call_args_list if c.args))

    def test_kurulum_bayragi_var_olan_kasada_ajandan_acmaz(self):
        with mock.patch.object(cli.context, "_interactive_human", return_value=False):
            cli._setup_otonom(self.root, "pin", True)
            self.assertIsNone(otonom.ayar(self.root))
            cli._setup_otonom(self.root, "pin", False)
        self.assertEqual(otonom.ayar(self.root), "dugme")


class TestIste(Ortam):
    """Uçtan uca: kapının yönlendirdiği `bellek iste` kanal yokken de çalışır."""

    def setUp(self):
        super().setUp()
        m = mock.patch("bellek.uzakonay.etkin", return_value=False)
        m.start()
        self.addCleanup(m.stop)

    def test_hedefi_belirsiz_silme_tek_dokunus_modunda_sorulur(self):
        from bellek import iste
        b = 'rm -rf "$COZULMEZ/yok-boyle-bir-sey"'
        self.assertEqual(self.hazirla(b)["duzey"], duzey.PIN)  # S-157
        for mod in (None, "dugme"):  # S-166: PIN düzeyi otonom modda da sorulur
            otonom.yaz(self.root, mod)
            with self.assertRaises(iste.IsteError):
                self.calistir(b)

    def test_yasak_otonomda_da_yasak(self):
        from bellek import iste
        otonom.yaz(self.root, "dugme")
        with self.assertRaises(iste.IsteError):  # kasa deposu yalnız `bellek senkron` yolundan gönderilir
            iste.calistir(["git", "push", "origin", "main"], str(self.root), self.root, "gerekli", NOW)

    def test_kapi_yonergesi_beklemeyi_soylemez(self):
        k = duzey.Karar()
        k.ekle(duzey.DUGME, "deneme")
        self.assertIn("10 minutes", duzey.iste_yonergesi(k, "ls", self.root))
        otonom.yaz(self.root, "dugme")
        metin = duzey.iste_yonergesi(k, "ls", self.root)
        self.assertIn("Autonomous mode is on", metin)
        self.assertIn(" iste ", metin)
        k.ekle(duzey.PIN, "pin işi")
        self.assertIn("enter the code sent to them", duzey.iste_yonergesi(k, "ls", self.root))
