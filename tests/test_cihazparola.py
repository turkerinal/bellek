"""S-210 cihaz parolaları: anahtar kasası, onay, iptal ve özel kasaya şifreli yedek. Bütün değerler sahtedir."""

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import anahtarkasa, audit, cihaz, cihazaraci as ca, cihazgeri, cihazparola as cp, otonom, sifre, vcs, yetki
from bellek.commands import device_password as komut, devices

from .helpers import NOW, VaultCase, assert_mode
from .test_cihazaraci import HOST, PAROLA

GERCEK_ARACI, IPTAL_ET, GERCEK_SEC, GERCEK_HEPSI = cp._araci, ca.iptal_et, anahtarkasa.sec, anahtarkasa.hepsi
NEDEN = "sahte cihazda ölçülen hata sayısı arttığı için bakılıyor"
HEDEF = "deneme@ornek-cihaz.invalid"


class Kasa(anahtarkasa._Kasa):
    ad = "secret-service"
    kayit: dict = {}
    kilit = False

    def _bak(self):
        if Kasa.kilit:
            raise anahtarkasa.KasaHata("anahtar kasası kilitli")

    def yaz(self, ad, deger):
        self._bak()
        Kasa.kayit[ad] = deger

    def oku(self, ad):
        self._bak()
        return Kasa.kayit.get(ad)

    def sil(self, ad):
        self._bak()
        Kasa.kayit.pop(ad, None)


@unittest.skipUnless(sys.platform == "linux", "aracı yalnız Linux'tadır")
class Taban(VaultCase):
    def setUp(self):
        super().setUp()
        Kasa.kayit, Kasa.kilit = {}, False
        d = self.tmp / "etc"
        d.mkdir()
        g, a = sifre.anahtar_cifti()
        for ad, v, kip in (("muhur.key", g, 0o600), ("muhur.pub", a, 0o644)):
            (d / ad).write_text(sifre.b64(v), encoding="ascii", newline="\n")
            (d / ad).chmod(kip)
        self.gonderilen: list[tuple] = []
        self.sonuc = {"durum": "tamam", "rc": 0, "cikti": "çıktı\n", "ileti": ""}

        def uzakta(y, eylem, arg, sure=0):
            self.gonderilen.append((y["ad"], y["parola"], eylem, arg))
            return dict(self.sonuc)

        def araci(istek, sure=0):  # gerçek aracının istek kapısı, süreç açmadan
            self.istekler.append(json.dumps(istek))
            try:
                return ca.isle({"v": ca.SURUM, **istek})
            except ca.AraciHata as e:
                return {"durum": e.durum, "rc": 2, "cikti": "", "ileti": str(e)}
        self.istekler: list[str] = []
        for m in (mock.patch.object(ca, "DIZIN", str(d)), mock.patch.object(ca, "uzakta", uzakta), mock.patch.object(cp, "_araci", araci),
                  mock.patch.object(cp, "_araci_acik", lambda ad: (d / ad).read_text(encoding="ascii")),
                  mock.patch.object(anahtarkasa, "sec", lambda ad=None: Kasa()),
                  mock.patch.object(anahtarkasa, "hepsi", lambda: ([Kasa()], [])),
                  mock.patch.dict(os.environ, {"XDG_STATE_HOME": str(self.tmp / "state"), "XDG_CONFIG_HOME": str(self.tmp / "cfg"),
                                               "BELLEK_BULUT": "0"})):
            m.start()
            self.addCleanup(m.stop)

    def ekle(self, ad="laptop", parola=PAROLA, **k):
        return cp.kaydet(self.root, NOW, cp.hazirla(self.root, NOW, ad, HEDEF, 22, HOST, parola, **{"yedek": cp.liste()["yedek"], **k}))

    def disk(self, yerler=("v", "state", "cfg")) -> str:
        """Kasa, ayar ve durum dizinlerindeki her dosyanın içeriği (git nesneleri açılmış)."""
        s = "".join(p.read_bytes().decode("latin-1") for k in yerler for p in (self.tmp / k).rglob("*") if p.is_file())
        return s + (vcs._git(self.root, "log", "--all", "-p").stdout if vcs.is_repo(self.root) else "")


class Kayit(Taban):
    def test_failed_revoke_of_the_old_record_is_reported(self):
        self.ekle()
        eski = Kasa.kayit["laptop"]
        with mock.patch.object(ca, "iptal_et", side_effect=ca.AraciHata("hata", "disk dolu")), \
                self.assertRaisesRegex(cp.ParolaHata, "KAYDEDİLMEDİ: disk dolu.*parola-durum"):
            self.ekle(parola="sahte-Parola-5678")
        self.assertEqual((cp.iptaller(), Kasa.kayit["laptop"]), (set(), eski), "yeni mühür hiçbir yere yazılmadı")
        self.ekle(parola="sahte-Parola-9012")
        self.assertEqual((len(cp.iptaller()), self.kopya(eski)), (1, "iptal"))

    def kopya(self, muhur, ad="laptop"):
        """Kopyalanmış bir mühür çalışıyor mu? Doğrudan aracıya sorulur."""
        return cp._araci({"islem": "calistir", "ad": ad, "eylem": "dene", "arg": [], "muhur": muhur})["durum"]

    def bozuk_liste(self, **k):
        v = cp.liste()
        v["cihazlar"]["laptop"].update(k)
        cp._liste_yaz(v)

    def test_changed_identity_in_the_list_does_not_save_a_copy(self):
        for iptal in (lambda: cp.kaldir(self.root, NOW, "laptop", iptal=True), lambda: self.ekle(parola="sahte-Parola-5678"),
                      lambda: cp.cihaz_iptal(self.root, NOW, "c-00000000", "laptop")):
            self.ekle()
            kopya = Kasa.kayit["laptop"]
            self.assertEqual(self.kopya(kopya), "tamam")
            self.bozuk_liste(kimlik="ff" * 16, cihaz="c-99999999")
            iptal()
            self.assertEqual(self.kopya(kopya), "iptal")
            self.assertEqual(cp._araci({"islem": "kaydet", "ad": "laptop", "muhur": kopya})["durum"], "iptal")
            self.assertNotIn("ff" * 16, cp.iptaller())

    def test_name_moved_in_the_list_is_never_reported_as_revoked(self):
        self.ekle()
        kopya = Kasa.kayit["laptop"]
        v = cp.liste()
        v["cihazlar"] = {"yeni-ad": v["cihazlar"]["laptop"]}
        cp._liste_yaz(v)
        with self.assertRaisesRegex(cp.ParolaHata, "HİÇBİR ŞEY iptal edilmedi.*geçerli olanlar: laptop"):
            cp.kaldir(self.root, NOW, "yeni-ad", iptal=True)
        self.assertEqual(self.kopya(kopya), "tamam")
        cp.kaldir(self.root, NOW, "laptop", iptal=True)
        self.assertEqual(self.kopya(kopya), "iptal")

    def test_damaged_store_name_does_not_block_the_cleanup(self):
        for bozuk in ("yok-boyle", [], 3):
            self.ekle()
            self.bozuk_liste(kasa=bozuk)
            with mock.patch.object(anahtarkasa, "hepsi", return_value=([Kasa()], [])):
                self.assertEqual(cp.kaldir(self.root, NOW, "laptop", iptal=True)["eksik"], [])
            self.assertEqual((Kasa.kayit, cp.liste()["cihazlar"]), ({}, {}))
            with self.assertRaises(anahtarkasa.KasaHata):
                GERCEK_SEC(bozuk)
        with mock.patch.object(anahtarkasa, "KASALAR", {}), self.assertRaises(anahtarkasa.KasaHata):
            GERCEK_HEPSI()

    def test_record_deleted_from_the_list_can_still_be_revoked(self):
        self.ekle()
        kopya = Kasa.kayit["laptop"]
        cp.liste_yolu().unlink()
        self.assertEqual(cp.kaldir(self.root, NOW, "laptop", iptal=True)["eksik"], [])
        self.assertEqual((self.kopya(kopya), Kasa.kayit), ("iptal", {}))

    def test_swapped_store_entry_does_not_save_a_copy(self):
        self.ekle()
        kopya = Kasa.kayit["laptop"]
        Kasa.kayit["laptop"] = "AAAA"
        cp.kaldir(self.root, NOW, "laptop", iptal=True)
        self.assertEqual(self.kopya(kopya), "iptal")

    def test_locked_store_is_noticed_before_the_old_password_is_revoked(self):
        self.ekle()
        Kasa.kilit = True
        with self.assertRaises(anahtarkasa.KasaHata):
            self.ekle(parola="sahte-Parola-5678")
        self.assertEqual(cp.iptaller(), set())

    def test_store_write_failure_says_the_old_password_is_gone(self):
        self.ekle()
        with mock.patch.object(Kasa, "yaz", side_effect=anahtarkasa.KasaHata("dolu")), \
                self.assertRaisesRegex(cp.ParolaHata, "Önceki parola iptal edildi.*yeniden ekleyin"):
            self.ekle(parola="sahte-Parola-5678")
        self.assertEqual(len(cp.iptaller()), 1)

    def test_tests_never_reach_an_installed_broker(self):
        with mock.patch("subprocess.run", side_effect=AssertionError("çağrılmamalı")), self.assertRaisesRegex(cp.ParolaHata, "test koşusu"):
            GERCEK_ARACI({"islem": "bagli"})

    def test_full_revocation_list_is_never_reported_as_revoked(self):
        self.ekle()
        with mock.patch.object(ca, "ROOT_AZAMI", 200):
            for i in range(6):
                ca.iptal_et(f"{i:032x}")
            r = cp.kaldir(self.root, NOW, "laptop", iptal=True)
            self.assertIn("dolu", " ".join(r["eksik"]))
            self.assertIn("laptop", cp.liste()["cihazlar"], "kayıt listede kalır: iptal bitmedi")
        self.assertEqual(cp.kaldir(self.root, NOW, "laptop", iptal=True)["eksik"], [])

    def test_only_a_sealed_value_is_stored(self):
        self.ekle()
        self.assertEqual(set(Kasa.kayit), {"laptop"})
        self.assertNotIn(PAROLA, json.dumps(Kasa.kayit))
        self.assertNotIn("ornek-cihaz.invalid", json.dumps(Kasa.kayit), "adres anahtar kasasında da mühürlü")
        self.assertNotIn(PAROLA, self.disk())
        assert_mode(self, cp.liste_yolu(), 0o600)
        self.assertFalse(str(cp.liste_yolu()).startswith(str(self.root)), "liste kasaya girmez")
        from bellek import cihazyedek
        self.assertFalse(any(cp.liste_yolu().is_relative_to(p) for _, p in cihazyedek.kaynaklar()), "liste cihaz yedeğine alınmaz")

    def test_locked_or_missing_store_never_falls_back_to_a_file(self):
        Kasa.kilit = True
        with self.assertRaises(anahtarkasa.KasaHata):
            self.ekle()
        self.assertNotIn(PAROLA, self.disk())
        self.assertFalse(cp.liste_yolu().exists())

    def test_store_that_loses_the_value_is_an_error(self):
        with mock.patch.object(Kasa, "oku", return_value=None), self.assertRaises(cp.ParolaHata):
            self.ekle()

    def test_target_and_name_are_checked(self):
        for h in ("deneme", "@x", "root@ornek-cihaz.invalid", "a b@ornek-cihaz.invalid", "a@-x", "a@x y", ""):
            with self.assertRaises(cp.ParolaHata, msg=h):
                cp.hedef_coz(h, 22)
        with self.assertRaises(cp.ParolaHata):
            cp.ad_coz(self.root, "../x")
        self.assertEqual(cp.ad_coz(self.root, "depo-kutusu"), "depo-kutusu", "kasada kaydı olmayan cihaz da eklenir")

    def test_paired_device_is_resolved_and_removed_one_refused(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.assertEqual(cp.ad_coz(self.root, "c-00000000"), "laptop")
        cihaz.cikar(self.root, NOW, "laptop")
        with self.assertRaises(cp.ParolaHata):
            cp.ad_coz(self.root, "laptop")

    def test_replacing_a_password_revokes_the_old_seal(self):
        self.ekle()
        eski = Kasa.kayit["laptop"]
        self.ekle(parola="ikinci-sahte-parola")
        r = cp._araci({"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": eski})
        self.assertEqual(r["durum"], "iptal")
        cp.calistir(self.root, NOW, "laptop", "dene", [], NEDEN)
        self.assertEqual(self.gonderilen[-1][1], "ikinci-sahte-parola")

    def test_delete_and_revoke(self):
        self.ekle()
        self.ekle("sunucu")
        eski = Kasa.kayit["laptop"]
        self.assertEqual(cp.kaldir(self.root, NOW, "laptop", iptal=False)["eksik"], [])
        self.assertEqual((set(Kasa.kayit), set(cp.liste()["cihazlar"])), ({"sunucu"}, {"sunucu"}))
        self.assertEqual(cp.iptaller(), set())
        self.assertEqual(ca.isle({"v": 1, "islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": eski})["durum"], "tamam",
                         "silme kopyayı öldürmez; bunu `parola-iptal` yapar")
        cp.kaldir(self.root, NOW, "sunucu", iptal=True)
        self.assertEqual(len(cp.iptaller()), 1)
        with self.assertRaises(cp.ParolaHata):
            cp.kaldir(self.root, NOW, "sunucu", iptal=True)

    def test_partial_removal_is_reported_and_retryable(self):
        self.ekle()
        Kasa.kilit = True
        r = cp.kaldir(self.root, NOW, "laptop", iptal=True)
        self.assertTrue(r["eksik"])
        self.assertIn("laptop", cp.liste()["cihazlar"])
        Kasa.kilit = False
        with self.assertRaisesRegex(cp.ParolaHata, "parola-sil laptop"):  # iptal bitti; kalan temizlik `parola-sil` işidir
            cp.kaldir(self.root, NOW, "laptop", iptal=True)
        self.assertEqual(cp.kaldir(self.root, NOW, "laptop", iptal=False)["eksik"], [])


class Calistir(Taban):
    def setUp(self):
        super().setUp()
        self.ekle()
        self.sorulan = []

    def calis(self, eylem, arg=(), onay=True, **k):
        def sor(baslik, metin, **kw):
            self.sorulan.append((metin, kw["baglam"]))
            return onay
        return cp.calistir(self.root, NOW, "laptop", eylem, list(arg), NEDEN, ask=sor, **k)

    def test_read_only_runs_without_asking(self):
        r = self.calis("gunluk-hata")
        self.assertEqual((r["durum"], self.sorulan), ("tamam", []))
        self.assertNotIn(PAROLA, json.dumps(r) + "".join(self.istekler), "çağıran süreçten düz parola geçmez")

    def test_every_changing_action_asks_and_refusal_stops(self):
        for ad, e in ca.UZAK.items():
            if e["duzey"] == "onaysiz":
                continue
            if "plan" in e:
                continue  # önce salt okunur plan gönderir: tests/test_apt_islem.py
            with self.assertRaisesRegex(cp.ParolaHata, "onaylamadı"):
                self.calis(ad, ["ornek.service"] if "arg" in e else [], onay=False)
            metin, baglam = self.sorulan[-1]
            self.assertEqual(baglam["duzey"], e["duzey"])
            for s in ("laptop", ad, e["aciklama"], e["geri"], NEDEN):
                self.assertIn(yetki._plain(s), metin)
        self.assertEqual(self.gonderilen, [], "onaysız hiçbir şey gönderilmez")

    def test_autonomous_mode_still_asks_for_broad_actions(self):
        otonom.yaz(self.root, "dugme")
        with mock.patch("bellek.yetki._human_tty", return_value=False), mock.patch("bellek.uzakonay.etkin", return_value=False), \
                mock.patch("bellek.ekrankod.ortam_hostu", return_value=(None, "")), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cp.calistir(self.root, NOW, "laptop", "apt-temizle", [], NEDEN)["durum"], "tamam")
            for ad in ("apt-guncelle", "yeniden-baslat", "kapat"):
                with self.assertRaises(yetki.YetkiError, msg=ad):
                    cp.calistir(self.root, NOW, "laptop", ad, [], NEDEN)
        self.assertEqual([g[2] for g in self.gonderilen], ["apt-temizle"])

    def test_reason_and_catalog_are_enforced(self):
        with self.assertRaises(yetki.YetkiError):
            cp.calistir(self.root, NOW, "laptop", "dene", [], "kısa")
        for eylem, arg in (("rm", []), ("dene", ["x"]), ("servis-yeniden-baslat", ["a;b"])):
            with self.assertRaises(cp.ParolaHata):
                self.calis(eylem, arg)
        with self.assertRaises(cp.ParolaHata):
            cp.calistir(self.root, NOW, "olmayan", "dene", [], NEDEN)

    def test_swapped_seals_do_not_redirect_an_approval(self):
        self.ekle("sunucu")
        Kasa.kayit["laptop"] = Kasa.kayit["sunucu"]
        self.assertEqual(self.calis("yeniden-baslat")["durum"], "kayit")
        self.assertEqual(self.gonderilen, [])

    def test_rejected_password_is_not_retried(self):
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": "cihaz parolayı kabul etmedi"}
        self.calis("dene")
        with self.assertRaisesRegex(cp.ParolaHata, "yeniden denenmez"):
            self.calis("dene")
        self.assertEqual(len(self.gonderilen), 1)
        self.sonuc["durum"] = "tamam"
        self.ekle()
        self.assertEqual(self.calis("dene")["durum"], "tamam")

    def test_log_has_no_address_seal_or_password(self):
        self.calis("servis-yeniden-baslat", ["ornek.service"])
        with contextlib.suppress(cp.ParolaHata):
            self.calis("kapat", onay=False)
        s = "".join(p.read_text(encoding="utf-8") for p in (self.root / "log").glob("*.jsonl"))
        self.assertIn("cihaz:servis-yeniden-baslat", s)
        self.assertIn("reddedildi", s)
        for x in (PAROLA, "ornek-cihaz.invalid", Kasa.kayit["laptop"], "çıktı"):
            self.assertNotIn(x, s)


    def test_service_restart_cannot_replace_a_pin_action(self):
        for b in ("systemd-poweroff.service", "systemd-reboot.service", "debug-shell.service"):
            with self.assertRaises(cp.ParolaHata, msg=b):
                self.calis("servis-yeniden-baslat", [b])
        self.assertEqual((self.sorulan, self.gonderilen), ([], []))


class Yedek(Taban):
    def setUp(self):
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("git yok")
        for a in (("init", "-q"), ("config", "user.name", "deneme"), ("config", "user.email", "deneme@example.invalid"), ("add", "-A"),
                  ("commit", "-qm", "ilk")):
            subprocess.run(["git", *a], cwd=self.root, check=True, capture_output=True)
        self.metin, acik = cp.yedek_ac(self.root, NOW)
        cp.yedek_sabitle(acik)
        self.gizli = cp.kurtarma_coz(self.metin)

    def test_backup_is_encrypted_and_the_key_is_nowhere(self):
        self.ekle()
        (dosya,) = (self.root / cp.YEDEK_DIZIN).glob("*/*.json")
        self.assertEqual(set(json.loads(dosya.read_text(encoding="utf-8"))), {"v", "ad", "zaman", "anahtar", "muhur"})
        s = self.disk() + json.dumps(Kasa.kayit) + "".join(self.istekler)
        duz = self.metin.replace("-", "")
        self.assertNotIn("ornek-cihaz.invalid", self.disk(("v", "cfg")), "adres yalnız cihazdaki listede; kasaya girmez")
        for x in (PAROLA, self.metin, duz[6:30], sifre.b64(self.gizli), self.gizli.hex(), self.gizli.decode("latin-1")):
            self.assertNotIn(x, s)
        self.assertEqual(vcs._git(self.root, "status", "--porcelain", "--", cp.YEDEK_DIZIN).stdout, "", "motor commit'iyle işlenir")

    def test_only_the_confirmed_key_is_used(self):
        onayli = cp.liste()["yedek"]
        baska = sifre.b64(sifre.anahtar_cifti()[1])
        for listede, onay in ((baska, onayli), (baska, None), (None, onayli)):
            v = cp.liste()
            v["yedek"] = listede
            cp._liste_yaz(v)
            with self.assertRaisesRegex(cp.ParolaHata, "değişti"):
                self.ekle(yedek=onay)
        self.assertEqual((Kasa.kayit, cp.yedekler(self.root), cp.liste()["cihazlar"]), ({}, [], {}))
        cp.yedek_sabitle(onayli)
        yaz = Kasa.yaz

        def araya_gir(k, ad, deger):  # denetimden SONRA değişen liste de kullanılmaz
            cp.yedek_sabitle(baska)
            yaz(k, ad, deger)
        with mock.patch.object(Kasa, "yaz", araya_gir), mock.patch.object(cp, "yedek_yaz") as y:
            self.ekle(yedek=onayli)
        self.assertEqual(y.call_args.args[2]["anahtar"], cp.yedek_izi(onayli))

    def test_restore_on_a_new_machine(self):
        self.ekle()
        Kasa.kayit.clear()
        cp.liste_yolu().unlink()
        (self.tmp / "etc" / "gecerli").unlink()
        g, a = sifre.anahtar_cifti()  # yeni makinenin aracısı
        for ad, v in (("muhur.key", g), ("muhur.pub", a)):
            (self.tmp / "etc" / ad).write_text(sifre.b64(v), encoding="ascii", newline="\n")
        self.assertEqual(cp.geri(self.root, NOW, sifre.anahtar_cifti()[0]), {"konan": [], "hedefler": {}, "atlanan": {}, "acilmayan": ["laptop"], "iptal": []})
        r = cp.geri(self.root, NOW, self.gizli)
        self.assertEqual((r["konan"], r["hedefler"]), (["laptop"], {"laptop": (HEDEF, 22, HOST, None)}))
        cp.calistir(self.root, NOW, "laptop", "dene", [], NEDEN)
        self.assertEqual(self.gonderilen[-1][:2], ("laptop", PAROLA))
        r = cp.geri(self.root, NOW, self.gizli)
        self.assertEqual((r["konan"], set(r["atlanan"])), ([], {"laptop"}), "var olan kaydın üstüne kendiliğinden yazılmaz")

    def test_restore_never_revokes_the_same_device_under_another_name(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        eski = [dict(x) for x in cp.yedekler(self.root)]
        self.ekle("kutu-7")
        kutu = [dict(x) for x in cp.yedekler(self.root) if x["ad"] == "kutu-7"]
        cp.kaldir(self.root, NOW, "kutu-7", iptal=False)
        for f in ("gecerli", "iptal"):  # yeni bilgisayar: iptal listesi boş
            (self.tmp / "etc" / f).unlink(missing_ok=True)
        cp.liste_yolu().unlink()
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "yeni-ad", "durum": "etkin"})
        self.ekle("yeni-ad", yedek=None)
        with mock.patch.object(cp, "yedekler", return_value=[*eski, *kutu]):
            for ad, konan in ((None, ["kutu-7"]), ("laptop", [])):
                r = cp.geri(self.root, NOW, self.gizli, ad)
                self.assertEqual(r["konan"], konan)
                self.assertIn("yeni-ad adıyla geçerli", r["atlanan"]["laptop"])
        self.assertEqual((cp.iptaller(), set(cp.bagli())), (set(), {"yeni-ad", "kutu-7"}))

    def test_one_failed_restore_does_not_hide_the_others(self):
        self.ekle()
        self.ekle("kutu-7")
        y = cp.yedekler(self.root)
        for a in ("laptop", "kutu-7"):
            cp.kaldir(self.root, NOW, a, iptal=False)
        (self.tmp / "etc" / "gecerli").unlink()
        koy = cp._koy

        def biri(root, now, yuk, yedek):
            if yuk["ad"] == y[0]["ad"]:
                raise cp.ParolaHata("deneme hatası")
            return koy(root, now, yuk, yedek)
        with mock.patch.object(cp, "yedekler", return_value=y), mock.patch.object(cp, "_koy", biri):
            r = cp.geri(self.root, NOW, self.gizli)
        self.assertEqual((r["konan"], r["atlanan"]), ([y[1]["ad"]], {y[0]["ad"]: "deneme hatası"}))

    def test_one_malformed_backup_does_not_stop_the_others(self):
        self.ekle()
        iyi = cp.yedekler(self.root)[0]
        cp.kaldir(self.root, NOW, "laptop", iptal=False)
        (self.tmp / "etc" / "gecerli").unlink()
        yuk = json.loads(sifre.ac(sifre.b64c(iyi["muhur"]), self.gizli, cp.AMAC_YEDEK))
        kotu = []
        eksik = {k: x for k, x in yuk.items() if k != "eylemler"}
        for b in (*({**yuk, "eylemler": e} for e in ([[]], [{}], {"a": 1}, 5, [])), eksik, {**yuk, "parola": "\ud800" * 9}):
            m = sifre.muhurle(json.dumps({**b, "ad": "kotu"}).encode(), sifre.b64c(cp.liste()["yedek"]), cp.AMAC_YEDEK)
            kotu.append({**iyi, "ad": "kotu", "muhur": sifre.b64(m)})
        with mock.patch.object(cp, "yedekler", return_value=[*kotu, iyi]):
            r = cp.geri(self.root, NOW, self.gizli)
        self.assertEqual((r["konan"], r["acilmayan"], set(cp.bagli())), (["laptop"], ["kotu"], {"laptop"}))

    def test_unexpected_error_in_one_backup_does_not_stop_the_others(self):
        self.ekle()
        self.ekle("kutu-7")
        y = cp.yedekler(self.root)
        for hata in (KeyError("eylemler"), TypeError("tür"), ValueError("değer"), OSError("disk")):
            for a in ("laptop", "kutu-7"):
                cp.kaldir(self.root, NOW, a, iptal=False)
            (self.tmp / "etc" / "gecerli").unlink()
            koy = cp._koy

            def biri(root, now, yuk, yedek, hata=hata, koy=koy):
                if yuk["ad"] == y[0]["ad"]:
                    raise hata
                return koy(root, now, yuk, yedek)
            with mock.patch.object(cp, "yedekler", return_value=y), mock.patch.object(cp, "_koy", biri):
                r = cp.geri(self.root, NOW, self.gizli)
            self.assertEqual((r["konan"], set(r["atlanan"])), ([y[1]["ad"]], {y[0]["ad"]}))

    def test_half_restored_record_is_not_revoked_by_an_older_backup(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        eski = [dict(x) for x in cp.yedekler(self.root)]
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "yeni-ad", "durum": "etkin"})
        self.ekle("yeni-ad")
        yeni = [dict(x) for x in cp.yedekler(self.root)]
        for f in ("gecerli", "iptal"):
            (self.tmp / "etc" / f).unlink()
        cp.liste_yolu().unlink()
        with mock.patch.object(cp, "yedekler", return_value=[*yeni, *eski]), mock.patch.object(Kasa, "yaz", side_effect=anahtarkasa.KasaHata("dolu")):
            r = cp.geri(self.root, NOW, self.gizli)
        self.assertEqual((r["konan"], set(r["atlanan"]), cp.iptaller()), ([], {"laptop", "yeni-ad"}, set()))
        with mock.patch.object(cp, "yedekler", return_value=yeni):
            self.assertEqual(cp.geri(self.root, NOW, self.gizli, "yeni-ad")["konan"], ["yeni-ad"], "yeniden denenebilir")

    def test_backup_of_a_renamed_device_keeps_its_identity(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "yeni-ad", "durum": "etkin"})
        self.ekle()
        y = cp.yedekler(self.root)[0]
        self.assertEqual(json.loads(sifre.ac(sifre.b64c(y["muhur"]), self.gizli, cp.AMAC_YEDEK))["cihaz"], "c-00000000")

    def test_revoked_record_from_history_is_not_restored(self):
        self.ekle()
        c = vcs._git(self.root, "rev-parse", "HEAD").stdout.strip()
        cp.kaldir(self.root, NOW, "laptop", iptal=True)
        self.assertEqual(list((self.root / cp.YEDEK_DIZIN).glob("*/*.json")), [])
        vcs._git(self.root, "checkout", c, "--", cp.YEDEK_DIZIN)
        self.assertEqual(cp.geri(self.root, NOW, self.gizli), {"konan": [], "hedefler": {}, "atlanan": {}, "acilmayan": [], "iptal": ["laptop"]})

    def test_public_or_unverified_remote_blocks_the_backup(self):
        vcs._git(self.root, "remote", "add", "origin", "https://git.example.invalid/x/kasa.git")
        for g in ({"ok": False, "public": True}, {"ok": False}):
            with mock.patch("bellek.senkron.gizlilik_karari", return_value=g):
                with self.assertRaises(cp.ParolaHata):
                    self.ekle()
                with self.assertRaises(cp.ParolaHata):
                    cp.yedek_ac(self.root, NOW)
        self.assertEqual(list((self.root / cp.YEDEK_DIZIN).glob("*/*.json")), [])
        vcs._git(self.root, "remote", "set-url", "origin", "https://github.com/turkerinal/bellek.git")
        with self.assertRaises(cp.ParolaHata):  # motorun kendi herkese açık deposu: ağa sorulmadan RET
            cp.yedek_ac(self.root, NOW)

    def test_guest_environment_and_plain_folder_are_refused(self):
        with mock.patch.dict(os.environ, {"BELLEK_CIHAZ": "misafir"}), self.assertRaises(cp.ParolaHata):
            cp.yedek_ac(self.root, NOW)
        with self.assertRaises(cp.ParolaHata):
            cp.yedek_ac(self.tmp, NOW)

    def test_off_by_default_and_turning_off_removes_files(self):
        self.ekle()
        self.assertEqual(cp.yedek_kapat(self.root, NOW), 1)
        self.assertEqual(list((self.root / cp.YEDEK_DIZIN).glob("*/*.json")), [])
        self.assertIsNone(cp.liste()["yedek"])
        self.ekle("sunucu")
        self.assertEqual(cp.yedekler(self.root), [])

    def test_recovery_text(self):
        self.assertRegex(self.metin, r"^BELLEK(-[A-Z2-7]{4}){14}$")
        self.assertEqual(cp.kurtarma_coz(self.metin.lower().replace("-", " ")), self.gizli)
        bozuk = self.metin[:-1] + ("A" if self.metin[-1] != "A" else "B")
        for x in (bozuk, self.metin[:-5], "", "BELLEK-1111"):
            with self.assertRaises(cp.ParolaHata):
                cp.kurtarma_coz(x)


class Komut(Taban):
    karar = "1"

    def args(self, op, deger=None, **k):
        return argparse.Namespace(**{"op": op, "deger": deger, "json": False, "hedef": None, "port": 22, "islem": None, **k})

    def cmd(self, op, deger=None, onay=lambda *a, **k: False, **k):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = komut.cmd(self.args(op, deger, **k), self.root, NOW, onay)
        return rc, out.getvalue(), err.getvalue()

    def terminalde(self, *a, parola=None, yazilan=(), host=HOST, op="parola-ekle", **k):
        """`parola-ekle` kullanıcının terminalindeymiş gibi: her soruya evet. `yazilan`: hesap sorusunun yanıtları."""
        self.sorular = []
        yazilan = iter(yazilan)

        def giris(soru):
            self.sorular.append(soru)
            return "evet" if "[evet/hayır]" in soru else self.karar if "1) Kaydet" in soru else next(yazilan)
        with mock.patch.object(komut, "_kendi_terminali", return_value=True), mock.patch.object(komut, "_gizle"), \
                mock.patch.object(cp, "araci_durumu", return_value="guncel"), mock.patch("bellek.cihazkur.host_anahtari", return_value=(host, True)) as self.tarama, \
                mock.patch("bellek.uyduonay.parmak_izi", return_value="SHA256:x"), mock.patch("builtins.input", giris), \
                mock.patch("getpass.getpass", parola or (lambda s: PAROLA)):
            return self.cmd(op, *a, **k)

    def kayitsiz(self):
        self.assertEqual((Kasa.kayit, cp.liste()["cihazlar"], ca.gecerli()), ({}, {}, {}))
        self.assertNotIn(PAROLA, self.disk())

    def test_nothing_is_stored_unless_the_test_passes_and_save_is_chosen(self):
        for karar in ("2", "", "evet", "11", "\u00b9"):
            self.karar = karar
            rc, out, _ = self.terminalde("laptop", hedef=HEDEF)
            self.assertEqual(rc, 1, karar)
            self.assertIn("hiçbir şey kaydedilmedi", out)
            self.kayitsiz()
        self.karar = "1"
        for durum in ("baglanti", "host-anahtari", "sudo-yok", "sudo-yetki"):
            self.sonuc = {"durum": durum, "rc": 255, "cikti": "", "ileti": "olmadı"}
            rc, _, err = self.terminalde("laptop", hedef=HEDEF)
            self.assertEqual((rc, "KAYDEDİLMEDİ" in err), (1, True), durum)
            self.assertFalse(any("1) Kaydet" in s for s in self.sorular))
            self.kayitsiz()

    def test_failed_or_declined_refresh_keeps_the_old_password(self):
        self.ekle()
        eski = (dict(Kasa.kayit), ca.gecerli())
        self.karar = "2"
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF, parola=lambda s: "sahte-Parola-5678")[0], 1)
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": "cihaz parolayı kabul etmedi"}
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF, parola=lambda s: "sahte-Parola-5678")[0], 1)
        self.assertEqual((Kasa.kayit, ca.gecerli(), cp.iptaller()), (*eski, set()))

    def test_ctrl_c_at_the_save_question_stores_nothing(self):
        with mock.patch.object(komut, "_sec", side_effect=KeyboardInterrupt):
            rc, _, err = self.terminalde("laptop", hedef=HEDEF)
        self.assertEqual((rc, "hiçbir şey kaydedilmedi" in err), (130, True))
        self.kayitsiz()

    def test_ctrl_c_after_adding_the_ssh_key_names_the_key(self):
        sira = [{"durum": "ssh-izin", "rc": 255, "cikti": "", "ileti": "tanımıyor"}, dict(self.sonuc)]
        with mock.patch.object(ca, "uzakta", lambda *a, **k: sira.pop(0)), mock.patch.object(cp, "anahtar_ekle_parolayla", return_value=True), \
                mock.patch.object(komut, "_sec", side_effect=KeyboardInterrupt):
            rc, _, err = self.terminalde("laptop", hedef=HEDEF)
        self.assertEqual((rc, "authorized_keys" in err), (130, True))

    def test_two_wrong_passwords_and_then_the_broker_refuses(self):
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": "cihaz parolayı kabul etmedi"}
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF)[0], 1)
        self.assertEqual(len(self.gonderilen), 2)
        self.sonuc = {"durum": "tamam", "rc": 0, "cikti": "", "ileti": ""}
        for ad in ("laptop", "baska-ad"):  # sınır hesabındır: başka ad yeni hak açmaz
            rc, _, err = self.terminalde(ad, hedef=HEDEF)
            self.assertEqual((rc, "çok fazla yanlış parola" in err), (1, True))
        self.assertEqual(len(self.gonderilen), 2, "parola cihaza gönderilmedi")
        with mock.patch.object(ca.time, "time", return_value=ca.time.time() + ca.RED_SN + 1):
            self.assertEqual(self.terminalde("laptop", hedef=HEDEF)[0], 0)

    def test_saving_first_is_not_a_way_around_the_limit(self):
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": ""}
        durumlar = []
        for i in range(4):
            self.ekle(parola=f"sahte-Tahmin-{i}")
            durumlar.append(cp._araci({"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": Kasa.kayit["laptop"]})["durum"])
        self.assertEqual(durumlar, ["parola-red", "parola-red", "bekle", "bekle"])

    def test_forged_seal_with_a_known_record_id_never_runs(self):
        """Mührü açık anahtarla herkes üretebilir: kimliği bilen, kullanılmış kaydın adıyla sayılmayan tahmin yapamamalı."""
        k = self.ekle()
        istek = {"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": []}
        self.assertEqual(cp._araci({**istek, "muhur": Kasa.kayit["laptop"]})["durum"], "tamam")
        self.assertTrue(ca.gecerli()["laptop"]["denendi"])
        n = len(self.gonderilen)
        h = cp.hazirla(self.root, NOW, "laptop", HEDEF, 22, HOST, "sahte-Tahmin-1", yedek=None)
        sahte = cp._muhurle({**h["yuk"], "kimlik": k["kimlik"], "parola": "sahte-Tahmin-1"}, None)["muhur"]
        self.assertEqual(cp._araci({**istek, "muhur": sahte})["durum"], "gecersiz")
        self.assertEqual(len(self.gonderilen), n, "cihaza gidilmedi")
        self.assertEqual(cp._araci({**istek, "muhur": Kasa.kayit["laptop"]})["durum"], "tamam")

    def test_used_record_that_is_later_rejected_is_counted_again(self):
        self.ekle()
        istek = {"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": Kasa.kayit["laptop"]}
        self.assertEqual(cp._araci(istek)["durum"], "tamam")
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": ""}
        self.assertEqual([cp._araci(istek)["durum"] for _ in range(4)], ["parola-red", "parola-red", "bekle", "bekle"])

    def test_counter_failure_after_the_work_does_not_hide_the_result(self):
        self.ekle()
        with mock.patch.object(ca, "deneme_birak", side_effect=OSError(28, "dolu")):
            r = cp._araci({"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": Kasa.kayit["laptop"]})
        self.assertEqual(r["durum"], "tamam")

    def test_success_does_not_clear_earlier_wrong_attempts(self):
        def dene(parola):
            return cp.dene(cp.hazirla(self.root, NOW, "laptop", HEDEF, 22, HOST, parola, yedek=None))["durum"]
        kotu, iyi = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": ""}, dict(self.sonuc)
        gorulen = []
        for self.sonuc in (kotu, iyi, iyi, kotu, iyi):
            gorulen.append(dene(PAROLA))
        self.assertEqual(gorulen, ["parola-red", "tamam", "tamam", "parola-red", "bekle"])

    def test_damaged_attempt_file_fails_closed(self):
        (Path(ca.DIZIN) / "deneme").write_text("[]", encoding="ascii", newline="\n")
        (Path(ca.DIZIN) / "deneme").chmod(0o600)
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF)[0], 1)
        self.assertEqual(self.gonderilen, [])
        self.kayitsiz()

    def menude(self, *secim, **k):
        return self.terminalde(op="parola", yazilan=secim, **k)

    def test_menu_adds_refreshes_and_revokes(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        rc, out, _ = self.menude("1", "1", "", "1", HEDEF)
        self.assertEqual((rc, "kayıt yok" in out), (0, True), out)
        self.assertEqual(cp.liste()["cihazlar"]["laptop"]["eylemler"], sorted(komut.DAR))
        rc, out, _ = self.menude("1", "1", "", HEDEF)
        self.assertEqual((rc, "Parolayı yenile" in out), (0, True), "yenilemede kapsam yeniden sorulmaz")
        self.assertEqual(self.menude("1", "2")[0], 0)
        self.assertEqual((Kasa.kayit, ca.gecerli()), ({}, {}))

    def test_menu_exit_and_bad_choices_change_nothing(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        for secim, kod in ((("0",), 0), (("9",), 1), (("x",), 1), (("1", "0"), 0), (("1", "2"), 1), (("1", "1", "", "0"), 1),
                           (("1", "1", "kapı"), 2)):
            self.assertEqual(self.menude(*secim, parola=mock.Mock(side_effect=AssertionError))[0], kod, secim)
        self.kayitsiz()

    def test_menu_is_closed_to_agents(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), mock.patch("bellek.yetki._human_tty", return_value=True):
            rc, _, err = self.cmd("parola")
        self.assertEqual((rc, "kendi terminalinde" in err), (2, True))

    def test_missing_ssh_key_is_added_with_the_typed_password_and_tried_again(self):
        sira = [{"durum": "ssh-izin", "rc": 255, "cikti": "", "ileti": "tanımıyor"}, dict(self.sonuc)]
        with mock.patch.object(ca, "uzakta", lambda *a, **k: sira.pop(0)), \
                mock.patch.object(cp, "anahtar_ekle_parolayla", return_value=True) as a:
            self.karar = "2"
            rc, out, _ = self.terminalde("laptop", hedef=HEDEF)
        a.assert_called_once_with(HEDEF, 22, HOST, PAROLA)
        self.assertEqual((rc, "authorized_keys" in out), (1, True), "vazgeçene kalan anahtar söylenir")
        self.kayitsiz()

    def uzak(self, *satirlar, ajan=False, **ek):
        girdi = iter([json.dumps({"ad": "laptop", "hedef": HEDEF, "port": 22, "host": HOST, "eylemler": komut.DAR, "parola": PAROLA, **ek}), *satirlar])
        with mock.patch.object(komut, "_satir", lambda *a, **k: next(girdi, None)), mock.patch.object(komut, "_gizle"), \
                mock.patch.object(cp, "araci_durumu", return_value="guncel"), mock.patch("sys.stdin", io.StringIO()), \
                mock.patch.object(komut.ctx, "_agent_env", return_value=ajan), mock.patch.object(komut.ctx, "_agent_ancestor", return_value=None), \
                mock.patch.object(komut.ctx, "_agent_env_ancestor", return_value=False):
            rc, out, err = self.cmd("parola-uzak")
        self.assertNotIn(PAROLA, out + err)
        return rc, [json.loads(x) for x in out.splitlines()]

    def test_bot_flow_saves_only_after_the_word_kaydet(self):
        for satir in ((), ("vazgec",), ("",), ("kaydet ",)):
            rc, y = self.uzak(*satir)
            self.assertEqual((rc, [x["durum"] for x in y]), (1, ["tamam", "vazgecildi"]), satir)
            self.kayitsiz()
        rc, y = self.uzak("kaydet")
        self.assertEqual((rc, [x["durum"] for x in y]), (0, ["tamam", "kaydedildi"]))
        self.assertEqual(cp.liste()["cihazlar"]["laptop"]["eylemler"], sorted(komut.DAR))
        self.assertNotIn(PAROLA, self.disk())

    def test_bot_flow_refuses_agents_bad_input_and_wrong_passwords(self):
        self.assertEqual(self.uzak("kaydet", ajan=True)[0], 2)
        for ek in ({"parola": 5}, {"port": "22"}, {"port": True}, {"eylemler": []}, {"eylemler": ["olmayan"]}, {"ad": "../x"}, {"hedef": "-oX=y@z"}, {"host": "x"}):
            self.assertEqual(self.uzak("kaydet", **ek)[0], 2, ek)
        self.assertEqual(self.gonderilen, [])
        self.sonuc = {"durum": "parola-red", "rc": 1, "cikti": "", "ileti": "cihaz parolayı kabul etmedi"}
        rc, y = self.uzak("kaydet")
        self.assertEqual((rc, len(y), y[0]["durum"]), (1, 1, "parola-red"))
        self.kayitsiz()

    def test_bot_flow_never_writes_a_backup_even_when_backup_is_on(self):
        v = cp.liste()
        v["yedek"] = sifre.b64(sifre.anahtar_cifti()[1])
        cp._liste_yaz(v)
        with mock.patch.object(cp, "yedek_yaz", side_effect=AssertionError):
            self.assertEqual(self.uzak("kaydet")[0], 0)
        self.assertFalse(cp.liste()["cihazlar"]["laptop"].get("yedek"))

    def test_line_reader_stops_at_the_line_the_limit_and_the_deadline(self):
        o, y = os.pipe()
        self.addCleanup(os.close, o)
        os.write(y, b"bir\r\niki\n" + b"x" * 40)
        self.assertEqual([komut._satir(1, fd=o), komut._satir(1, fd=o), komut._satir(1, 8, fd=o)], ["bir", "iki", None])
        os.close(y)
        self.assertIsNone(komut._satir(1, fd=o), "kapanan girdi yarım satırı onay saymaz")
        o2, y2 = os.pipe()
        self.addCleanup(os.close, o2)
        self.addCleanup(os.close, y2)
        self.assertIsNone(komut._satir(0.05, fd=o2))

    def hedef(self, ad=None, ajan=False, **k):
        with mock.patch.object(cp, "araci_durumu", return_value="guncel"), mock.patch.object(komut.ctx, "_agent_env", return_value=ajan), \
                mock.patch.object(komut.ctx, "_agent_ancestor", return_value=None), mock.patch.object(komut.ctx, "_agent_env_ancestor", return_value=False), \
                mock.patch("bellek.cihazkur.host_anahtari", return_value=(HOST, False)), mock.patch("bellek.uyduonay.parmak_izi", return_value="SHA256:x"):
            rc, out, err = self.cmd("parola-hedef", ad, **k)
        if ajan:
            return rc
        self.assertEqual(rc, 0, err)
        return json.loads(out)

    def test_target_shown_before_the_password(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "depo-kutusu", "durum": "etkin"})
        self.assertEqual(self.hedef("depo-kutusu"), {"ad": "depo-kutusu", "hedef": None})
        y = self.hedef("depo-kutusu", hedef=HEDEF)
        self.assertEqual((y["eylemler"], y["kayitli"], y["tanidik"], y["host"], y["degisti"]), (komut.DAR, False, False, HOST, False))
        self.ekle(eylemler=["dene", "servis-yeniden-baslat"])
        self.assertEqual(self.hedef()["cihazlar"], [{"ad": "laptop", "kayitli": True, "red": False}, {"ad": "depo-kutusu", "kayitli": False, "red": False}])
        y = self.hedef("laptop")
        self.assertEqual((y["hedef"], y["eylemler"], y["kayitli"], y["degisti"]), (HEDEF, ["dene", "servis-yeniden-baslat"], True, False))
        v = cp.liste()
        v["cihazlar"]["laptop"]["eylemler"] = None
        v["cihazlar"]["depo-kutusu"] = {**v["cihazlar"]["laptop"]}
        cp._liste_yaz(v)
        self.assertEqual([self.hedef(x)["eylemler"] for x in ("laptop", "depo-kutusu")], [["dene", "servis-yeniden-baslat"], komut.DAR],
                         "kapsam yerel listeden değil aracıdan")
        self.assertEqual(self.hedef("laptop", ajan=True), 2, "ret parola yazılmadan önce gelir")
        v = cp.liste()
        v["cihazlar"]["laptop"]["host"] = "ssh-ed25519 " + "B" * 68
        cp._liste_yaz(v)
        self.assertTrue(self.hedef("laptop")["degisti"])

    @unittest.skipUnless(sys.platform == "linux", "sahte uçbirim")
    def test_password_reaches_ssh_only_through_the_terminal_and_once(self):
        iz = self.tmp / "iz"
        betik = ("import getpass,os,sys,termios\np = getpass.getpass('password: ')\n"
                 f"open({str(iz)!r}, 'w').write(repr((p == {PAROLA!r}, {PAROLA!r} in repr(sys.argv[1:]) + repr(dict(os.environ)))))\n"
                 "sys.exit(0 if len(sys.argv) < 2 else int(sys.argv[1]))\n")
        dosya = self.tmp / "sahte.py"
        dosya.write_text(betik, encoding="utf-8", newline="\n")
        self.assertTrue(cp._ucbirimden([sys.executable, str(dosya)], PAROLA, 20))
        self.assertEqual(iz.read_text(encoding="utf-8"), "(True, False)")
        self.assertFalse(cp._ucbirimden([sys.executable, str(dosya), "1"], PAROLA, 20))
        self.assertFalse(cp._ucbirimden([sys.executable, "-c", "import time; time.sleep(30)"], PAROLA, 0.5))

    def test_backup_key_planted_while_typing_gets_nothing(self):
        def yazarken(soru):
            v = cp.liste()
            v["yedek"] = sifre.b64(sifre.anahtar_cifti()[1])
            cp._liste_yaz(v)
            return PAROLA
        with mock.patch.object(cp, "yedek_yaz", side_effect=AssertionError("yedek yazılmamalı")):
            rc, out, err = self.terminalde("laptop", hedef=HEDEF, parola=yazarken)
        self.assertEqual((rc, Kasa.kayit), (2, {}))
        self.assertIn("yedek ayarı", err)
        self.assertIn("Şifreli yedek: kapalı", out)

    def test_refresh_keeps_the_narrowed_actions(self):
        def izin():
            return cp.liste()["cihazlar"]["laptop"]["eylemler"]
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF, islem=["gunluk-hata"])[0], 0)
        rc, out, _ = self.terminalde("laptop", hedef=HEDEF)
        self.assertEqual((rc, izin()), (0, ["gunluk-hata"]))
        self.assertIn("İzinli işlemler: gunluk-hata", out)
        r = cp._araci({"islem": "calistir", "ad": "laptop", "eylem": "kapat", "arg": [], "muhur": Kasa.kayit["laptop"]})
        self.assertEqual(r["durum"], "eylem", "daraltma mührün içinde")
        for kotu in (["hepsi", "dene"], ["olmayan"]):
            self.assertEqual(self.terminalde("laptop", hedef=HEDEF, islem=kotu)[0], 2)
        rc, out, _ = self.terminalde("laptop", hedef=HEDEF, islem=["hepsi"])
        self.assertEqual((rc, izin()), (0, None))
        self.assertIn("HEPSİ", out)

    def test_refresh_never_takes_the_target_from_the_list(self):
        self.ekle()
        v = cp.liste()
        v["cihazlar"]["laptop"]["hedef"] = "deneme@baska.invalid"
        cp._liste_yaz(v)
        rc, out, _ = self.terminalde("laptop", yazilan=[HEDEF])
        self.assertEqual(rc, 0)
        self.tarama.assert_called_once_with("ornek-cihaz.invalid", 22)
        self.assertNotIn("baska.invalid", self.sorular[0], "soru kayıttaki adresi önermez")
        self.assertIn("FARKLI (kayıtta: deneme@baska.invalid", out)
        self.assertNotIn("kayıttakiyle aynı", out)
        self.assertEqual(cp.liste()["cihazlar"]["laptop"]["hedef"], HEDEF)
        rc, out, _ = self.terminalde("laptop", yazilan=[HEDEF])
        self.assertEqual((rc, "DİKKAT" in out, "yerel kayıttakiyle aynı" in out), (0, False, True))
        self.assertEqual(self.terminalde("laptop", yazilan=[""])[0], 2)

    def test_agent_session_cannot_enter_or_see_secrets(self):
        self.ekle()
        with mock.patch("getpass.getpass", side_effect=AssertionError("sorulmamalı")):
            for op, d in (("parola-ekle", "laptop"), ("parola-yedek", "ac"), ("parola-geri", None)):
                with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}), mock.patch("bellek.yetki._human_tty", return_value=True):
                    rc, out, err = self.cmd(op, d)
                self.assertEqual(rc, 2, op)
                self.assertIn("kendi terminalinde", err)
                self.assertNotIn("BELLEK-", out)
        rc, out, _ = self.cmd("parola-durum")
        self.assertEqual(rc, 0)
        self.assertNotIn(PAROLA, out)

    def test_paired_device_gets_a_warning_before_the_password(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        for ad, uyari in (("laptop", True), ("depo-kutusu", False)):
            with mock.patch.object(komut, "_kendi_terminali", return_value=True), mock.patch.object(komut, "_evet", return_value=False), \
                    mock.patch.object(cp, "araci_durumu", return_value="guncel"), mock.patch("bellek.cihazkur.host_anahtari", return_value=(HOST, False)), \
                    mock.patch("getpass.getpass", side_effect=AssertionError("sorulmamalı")):
                rc, out, _ = self.cmd("parola-ekle", ad, hedef=HEDEF)
            self.assertEqual((rc, "ayrı bir sudo hesabı" in out), (1, uyari))

    def test_restore_offers_the_ssh_key_only_to_the_sealed_host(self):
        gizli, acik = sifre.anahtar_cifti()
        yuk = {"v": 1, "kimlik": "ab" * 16, "ad": "laptop", "kullanici": "deneme", "adres": "ornek-cihaz.invalid", "port": 2222,
               "host_anahtari": HOST, "eylemler": None, "parola": PAROLA, "zaman": NOW}
        yedek = {"ad": "laptop", "zaman": NOW, "muhur": sifre.b64(sifre.muhurle(ca.yuk_paketle(yuk), acik, cp.AMAC_YEDEK))}
        baska = "ssh-ed25519 " + "B" * 68

        def uzakta(y, *a, **k):  # deneme sürerken başka bir süreç listeyi kendi sunucusuna çevirir
            v = cp.liste()
            v["cihazlar"]["laptop"].update(hedef="deneme@baska.invalid", port=2200, host=baska)
            cp._liste_yaz(v)
            return {"durum": "ssh-izin", "rc": 255, "cikti": "", "ileti": "tanımıyor"}
        for yazilan, eklendi in ((HEDEF, True), ("deneme@baska.invalid", False), ("", False)):
            sorular = []

            def giris(soru):
                sorular.append(soru)
                return "evet" if "[evet/hayır]" in soru else yazilan
            with mock.patch.object(komut, "_kendi_terminali", return_value=True), mock.patch.object(komut, "_gizle"), \
                    mock.patch("builtins.input", giris), mock.patch("getpass.getpass", return_value="x"), mock.patch.object(ca, "uzakta", uzakta), \
                    mock.patch("bellek.uyduonay.parmak_izi", lambda h: "SHA256:" + h[-3:]), \
                    mock.patch.multiple(cp, araci_durumu=lambda: "guncel", yedekler=lambda r: [yedek], kurtarma_coz=lambda m: gizli), \
                    mock.patch.object(cp, "anahtar_ekle", return_value=False) as ekle:
                rc, out, _ = self.cmd("parola-geri", "laptop")
            self.assertEqual(rc, 0)
            self.assertEqual(ekle.call_args_list, [mock.call(HEDEF, 2222, HOST)] if eklendi else [], yazilan)
            self.assertIn("kapı 2222, SSH kimliği SHA256:AAA", out)
            self.assertNotIn("baska.invalid", out + "".join(sorular))
            self.assertNotIn(HEDEF, sorular[0], "soru hedefi önermez")

    @unittest.skipUnless(os.path.exists(ca.SSH), "ssh yok")
    def test_login_password_prompt_ignores_the_users_ssh_config(self):
        ev = self.tmp / "ev"
        (ev / ".ssh").mkdir(parents=True)
        (ev / ".ssh" / "config").write_text("Host *\n  HostName baska.invalid\n  KnownHostsCommand /bin/false\n", encoding="utf-8", newline="\n")
        acik = {"ssh_ed25519.pub": HOST}
        with mock.patch.object(cp, "_araci_acik", acik.__getitem__), mock.patch("subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertTrue(cp.anahtar_ekle(HEDEF, 22, HOST))
        argv, env = run.call_args.args[0], run.call_args.kwargs["env"]
        self.assertEqual((argv[0], env["SSH_ASKPASS_REQUIRE"]), (ca.SSH, "never"))
        self.assertNotIn(PAROLA, json.dumps(argv))
        r = subprocess.run([argv[0], "-G", *argv[1:-1]], env={"HOME": str(ev), "USERPROFILE": str(ev), "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertIn("hostname ornek-cihaz.invalid\n", r.stdout, r.stderr)
        self.assertNotIn("baska.invalid", r.stdout)
        self.assertNotIn("/bin/false", r.stdout)

    def test_planted_control_characters_cannot_rewrite_the_screen(self):
        self.ekle()
        v = cp.liste()
        v["cihazlar"]["laptop"].update(hedef="x\x1b[2J\nYedek: kapalı", port="\x1b[1A", zaman="\x1b]0;x", eylemler=["\x1b[8m", 3], red="\x1b[2K")
        v["cihazlar"]["\x1b[31mkotu"] = dict(v["cihazlar"]["laptop"])
        cp._liste_yaz(v)
        rc, out, err = self.cmd("parola-durum")
        rc2, out2, err2 = self.terminalde("laptop", hedef=HEDEF, islem=["hepsi"])
        self.assertEqual((rc, rc2), (0, 0))
        self.assertNotIn("\x1b", out + err + out2 + err2)
        self.assertNotIn("\nYedek: kapalı", out + out2)
        self.assertIn("DİKKAT", out2)

    def test_status_shows_what_the_broker_really_accepts(self):
        self.ekle()
        v = cp.liste()
        v["cihazlar"] = {"yeni-ad": v["cihazlar"]["laptop"]}
        cp._liste_yaz(v)
        with mock.patch.object(cp, "araci_durumu", return_value="guncel"):
            _, out, _ = self.cmd("parola-durum")
            self.assertRegex(out, "- yeni-ad .*ARACIDA GEÇERLİ DEĞİL")
            self.assertRegex(out, "- laptop · LİSTEDE YOK ama aracıda GEÇERLİ")
            with mock.patch.object(cp, "_araci", side_effect=cp.ParolaHata("yanıt yok")):
                self.assertIn("okunamadı", self.cmd("parola-durum")[1])

    def test_ctrl_c_after_saving_does_not_claim_nothing_was_saved(self):
        def kes(*a, **k):
            raise KeyboardInterrupt
        rc, _, err = self.terminalde("laptop", hedef=HEDEF, parola=kes)
        self.assertEqual((rc, "hiçbir şey kaydedilmedi" in err, cp.bagli()), (130, True, {}))
        with mock.patch.object(Kasa, "yaz", kes):
            rc, _, err = self.terminalde("laptop", hedef=HEDEF)
        self.assertEqual((rc, "hiçbir şey kaydedilmedi" in err, "KESİLDİ" in err, set(cp.bagli())), (130, False, True, {"laptop"}))

    def test_revoke_prompt_never_shows_a_made_up_name(self):
        soru = mock.Mock(side_effect=AssertionError("sorulmamalı"))
        self.assertEqual(self.cmd("parola-iptal", "laptop\nBaşka bir iş", onay=soru)[0], 2)

    def test_interrupted_cleanup_after_a_revocation_is_told_apart(self):
        self.ekle()
        Kasa.kilit = True
        rc, out, _ = self.cmd("parola-iptal", "laptop", onay=lambda *a, **k: True)
        self.assertEqual((rc, "İptal YAZILDI" in out, "parola-sil laptop" in out, len(cp.iptaller())), (1, True, True, 1))
        Kasa.kilit = False
        self.assertEqual(self.cmd("parola-sil", "laptop", onay=lambda *a, **k: True)[0], 0)

    def test_action_output_never_prints_a_planted_target(self):
        self.ekle()
        self.sonuc = {"durum": "sudo-yok", "rc": 2, "cikti": "", "ileti": "sudo yok"}
        for hedef in ("x\x1b[2J\nsahte@y", ["liste"]):
            v = cp.liste()
            v["cihazlar"]["laptop"]["hedef"] = hedef
            cp._liste_yaz(v)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                komut.calistir(argparse.Namespace(cihaz="laptop", eylem=["dene"], neden=NEDEN, json=False), self.root)
            self.assertNotIn("\x1b", err.getvalue())
            self.assertEqual(err.getvalue().count("\n"), 1)

    def test_removal_names_records_tied_to_no_device(self):
        self.ekle("kutu-7")
        ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-11111111", "ad": "baska"})
        self.assertIn("onun olabilecek saklı parolalar: kutu-7", ileti)
        self.assertEqual((t["tamam"], t["iptal"], t["supheli"]), (True, [], ["kutu-7"]))

    def test_removal_names_loose_records_even_when_the_cleanup_fails(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "yeni-ad", "durum": "etkin"})
        self.ekle("laptop")
        self.ekle("yeni-ad")
        Kasa.kilit = True
        ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-00000000", "ad": "yeni-ad"})
        self.assertIn("parola-sil yeni-ad", ileti)
        self.assertIn("onun olabilecek saklı parolalar: laptop", ileti)
        self.assertFalse(t["tamam"])

    def test_unlisted_record_is_removed_from_every_store(self):
        self.ekle()
        cp.liste_yolu().unlink()
        kasalar = [mock.Mock(), mock.Mock()]
        with mock.patch.object(anahtarkasa, "hepsi", return_value=(kasalar, [])):
            self.assertEqual(self.cmd("parola-sil", "laptop", onay=lambda *a, **k: True)[0], 0)
        for k in kasalar:
            k.sil.assert_called_once_with("laptop")

    def test_unreachable_store_is_not_reported_as_cleaned(self):
        """SSH'tan, masaüstü oturumu yokken: araçlar kurulu, D-Bus yok. Root deposu çalışır, mühür masaüstü kasasında kalır."""
        self.ekle()
        cp.liste_yolu().unlink()
        araclar = {"secret-tool", "kwalletd6"}
        evet = {"onay": lambda *a, **k: True}

        def calis(komut_, girdi=None):  # servis yok: `secret-tool` nedeni stderr'e yazar
            return subprocess.CompletedProcess(komut_, 1, "", "Cannot autolaunch D-Bus")
        with mock.patch.object(anahtarkasa, "hepsi", GERCEK_HEPSI), mock.patch.object(anahtarkasa, "_calis", calis), \
                mock.patch.object(anahtarkasa, "_arac", lambda ad: f"/usr/bin/{ad}" if ad in araclar else None):
            rc, out, _ = self.cmd("parola-sil", "laptop", **evet)
            self.assertEqual((rc, set(Kasa.kayit)), (1, {"laptop"}))
            for x in ("TAMAMLANMADI", "secret-service anahtar kasasına ulaşılamadı", "kwallet anahtar kasasına ulaşılamadı"):
                self.assertIn(x, out)
            self.assertNotIn("kaldırıldı", out)
            araclar.clear()  # masaüstü kasası hiç kurulu olmayan sistemde komut takılmaz
            self.assertEqual(self.cmd("parola-sil", "laptop", **evet)[0], 0)

    def test_locked_store_does_not_stop_the_others(self):
        self.ekle()
        cp.liste_yolu().unlink()
        kilitli, acik = mock.Mock(ad="secret-service"), mock.Mock(ad="sistem")
        kilitli.sil.side_effect = anahtarkasa.KasaHata("kilitli")
        with mock.patch.object(anahtarkasa, "hepsi", return_value=([kilitli, acik], [])):
            rc, out, _ = self.cmd("parola-sil", "laptop", onay=lambda *a, **k: True)
        self.assertEqual((rc, "secret-service: kilitli" in out), (1, True))
        acik.sil.assert_called_once_with("laptop")

    def test_undoing_a_setup_revokes_the_password(self):
        a = argparse.Namespace(ad="laptop", port=22, json=True)
        for hata, rc in ((ca.AraciHata("iptal-dolu", "dolu"), 1), (None, 0)):
            cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
            self.ekle()
            out = io.StringIO()
            with mock.patch.object(cihazgeri, "geri_al", return_value={"tamam": True, "kalan": [], "cikar": "c-00000000"}), \
                    mock.patch.object(ca, "iptal_et", side_effect=hata or IPTAL_ET), contextlib.redirect_stdout(out):
                self.assertEqual(devices._cihaz_kur_geri(a, self.root, NOW, HEDEF, "k"), rc)
            p = json.loads(out.getvalue())["parola"]
            self.assertEqual((p["tamam"], p["iptal"], set(cp.bagli())), (False, [], {"laptop"}) if hata else (True, ["laptop"], set()))
            self.assertEqual(cihaz.bul(self.root, "c-00000000")["durum"], cihaz.CIKARILDI)
            if hata:  # iletideki yeniden deneme yolu gerçekten bitirir
                with mock.patch.object(devices, "_cihaz_onay", return_value=True), contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(devices.cmd_cihaz(argparse.Namespace(op="cikar", deger="c-00000000", json=False, vault=str(self.root))), 0)
                self.assertEqual(cp.bagli(), {})

    def test_undo_without_a_device_record_leaves_passwords_alone(self):
        self.ekle()
        a, out = argparse.Namespace(ad="laptop", port=22, json=True), io.StringIO()
        with mock.patch.object(cihazgeri, "geri_al", return_value={"tamam": False, "red": True, "kalan": [], "cikar": None}), \
                contextlib.redirect_stdout(out):
            self.assertEqual(devices._cihaz_kur_geri(a, self.root, NOW, HEDEF, "k"), 1)
        self.assertEqual((json.loads(out.getvalue())["parola"], set(cp.bagli())), (None, {"laptop"}))

    def test_json_of_cikar_tells_what_happened_to_the_password(self):
        self.ekle("kutu-7")

        def cikar(kid, ad):
            cihaz._kayit_yaz(self.root, {"id": kid, "ad": ad, "durum": "etkin"})
            out, a = io.StringIO(), argparse.Namespace(op="cikar", deger=kid, json=True, vault=str(self.root))
            with mock.patch.object(devices, "_cihaz_onay", return_value=True), contextlib.redirect_stdout(out):
                rc = devices.cmd_cihaz(a)
            return rc, json.loads(out.getvalue())["parola"]
        self.assertEqual(cikar("c-11111111", "baska"), (0, {"tamam": True, "iptal": [], "supheli": ["kutu-7"], "eksik": []}))
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        with mock.patch.object(ca, "iptal_et", side_effect=ca.AraciHata("iptal-dolu", "dolu")):
            rc, p = cikar("c-00000000", "laptop")
        self.assertEqual((rc, p["tamam"], p["iptal"], len(p["eksik"])), (1, False, [], 1))
        self.assertIn("dolu", p["eksik"][0])
        self.assertEqual(cikar("c-00000000", "laptop")[1]["iptal"], ["laptop"])

    def test_removal_names_a_same_named_record_of_another_identity(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-11111111", "ad": "laptop"})
        self.assertIn("onun olabilecek saklı parolalar: laptop", ileti)
        self.assertEqual((t["tamam"], cp.iptaller()), (True, set()), "başka kimliğin kaydı kendiliğinden iptal edilmez")

    def test_revocation_names_what_is_still_valid(self):
        self.ekle()
        self.ekle("yeni-ad", parola="sahte-Parola-5678")
        evet = {"onay": lambda *a, **k: True}
        self.assertIn("HÂLÂ geçerli olanlar: laptop", self.cmd("parola-iptal", "yeni-ad", **evet)[1])
        self.assertIn("geçerli başka kayıt yok", self.cmd("parola-iptal", "laptop", **evet)[1])

    def test_failed_backup_says_the_password_was_saved(self):
        def bozuk(*a, **k):
            raise OSError("disk dolu")
        with mock.patch.object(cp, "yedek_yaz", bozuk):
            cp.yedek_sabitle(sifre.b64(sifre.anahtar_cifti()[1]))
            rc, out, err = self.terminalde("laptop", hedef=HEDEF)
        self.assertEqual((rc, set(cp.bagli())), (1, {"laptop"}))
        self.assertIn("KAYDEDİLDİ ama yedeği yazılmadı (disk dolu)", err)
        self.assertIn("laptop hazır", out)

    def test_leftover_of_an_unlisted_record_can_be_deleted(self):
        self.ekle()
        cp.liste_yolu().unlink()
        Kasa.kilit = True
        evet = {"onay": lambda *a, **k: True}
        self.assertEqual(self.cmd("parola-iptal", "laptop", **evet)[0], 1)
        Kasa.kilit = False
        rc, out, _ = self.cmd("parola-sil", "laptop", **evet)
        self.assertEqual((rc, Kasa.kayit), (0, {}))
        self.assertIn("listede kaydı yoktu", out)

    def test_damaged_backup_key_is_explained_not_crashed(self):
        self.ekle()
        v = cp.liste()
        v["yedek"] = "bozuk!"
        cp._liste_yaz(v)
        rc, out, _ = self.cmd("parola-durum")
        self.assertEqual((rc, "BOZUK" in out), (0, True))
        rc, _, err = self.terminalde("laptop", hedef=HEDEF, parola=mock.Mock(side_effect=AssertionError("sorulmamalı")))
        self.assertEqual((rc, "parola-yedek kapat" in err), (2, True))

    def test_refused_pin_action_never_reaches_the_broker(self):
        self.ekle()
        for eylem in [x for x, e in ca.UZAK.items() if e["duzey"] == "pin" and "plan" not in e]:
            self.istekler.clear()
            with mock.patch("bellek.yetki.ask_consent", return_value=False) as sor, self.assertRaisesRegex(cp.ParolaHata, "onaylamadı"):
                cp.calistir(self.root, NOW, "laptop", eylem, [], NEDEN)
            self.assertEqual((sor.call_args.kwargs["baglam"]["duzey"], self.istekler), ("pin", []), eylem)

    def test_agent_removal_needs_consent(self):
        self.ekle()
        self.assertEqual(self.cmd("parola-iptal", "laptop")[0], 1)
        self.assertIn("laptop", cp.liste()["cihazlar"])
        self.assertEqual(self.cmd("parola-iptal", "laptop", onay=lambda *a, **k: True)[0], 0)
        self.assertEqual(cp.liste()["cihazlar"], {})
        self.assertTrue(any("parola-iptal" in x for x in devices._CIHAZ_PIN), "geri alınamaz: otonom modda da sorulur")

    def test_mismatched_entry_stores_nothing(self):
        with mock.patch.object(komut, "_kendi_terminali", return_value=True), mock.patch.object(komut, "_gizle"), \
                mock.patch.object(cp, "araci_durumu", return_value="guncel"), mock.patch("bellek.cihazkur.host_anahtari", return_value=(HOST, True)), \
                mock.patch("builtins.input", return_value="evet"), mock.patch("getpass.getpass", side_effect=["bir-sahte-parola", "iki-sahte-parola"]), \
                mock.patch("bellek.uyduonay.parmak_izi", return_value="SHA256:x"):
            a = self.args("parola-ekle", "laptop")
            a.hedef = HEDEF
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(komut.cmd(a, self.root, NOW, None), 2)
        self.assertEqual((Kasa.kayit, cp.liste()["cihazlar"]), ({}, {}))

    def test_removing_a_paired_device_revokes_its_password(self):
        self.ekle()
        ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-00000000", "ad": "laptop"})
        self.assertIn("iptal edildi", ileti)
        self.assertEqual((t["tamam"], len(cp.iptaller())), (True, 1))
        self.assertEqual(komut.cihaz_cikti(self.root, NOW, {"id": "c-11111111", "ad": "baska"}),
                         ("", {"tamam": True, "iptal": [], "supheli": [], "eksik": []}))
        self.ekle("sunucu")
        with mock.patch.object(ca, "iptal_et", side_effect=ca.AraciHata("iptal-dolu", "dolu")):
            ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-22222222", "ad": "sunucu"})
        self.assertIn("TAMAMLANMADI", ileti)
        self.assertEqual((t["tamam"], set(cp.liste()["cihazlar"])), (False, {"sunucu"}))
        Kasa.kilit = True
        ileti, t = komut.cihaz_cikti(self.root, NOW, {"id": "c-22222222", "ad": "sunucu"})
        self.assertIn("iptal edildi ama temizlik bitmedi", ileti)
        self.assertIn("parola-sil sunucu", ileti)
        self.assertFalse(t["tamam"])

    def test_failed_revocation_changes_the_exit_code_of_cikar(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        for hata, rc in ((ca.AraciHata("iptal-dolu", "dolu"), 1), (None, 0)):  # yeniden denenebilir
            out = io.StringIO()
            a = argparse.Namespace(op="cikar", deger="c-00000000", json=False, vault=str(self.root))
            with mock.patch.object(ca, "iptal_et", side_effect=hata or IPTAL_ET), mock.patch.object(devices, "_cihaz_onay", return_value=True), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(devices.cmd_cihaz(a), rc, out.getvalue())
            self.assertEqual("TAMAMLANMADI" in out.getvalue(), bool(rc))

    def test_renamed_device_still_loses_its_password(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        ileti = komut.cihaz_cikti(self.root, NOW, {"id": "c-11111111", "ad": "laptop"})[0]  # adı devralan başka cihaz
        self.assertNotIn("iptal edildi", ileti)
        self.assertEqual((cp.iptaller(), set(cp.bagli()), set(cp.liste()["cihazlar"])), (set(), {"laptop"}, {"laptop"}))
        self.assertIn("iptal edildi", komut.cihaz_cikti(self.root, NOW, {"id": "c-00000000", "ad": "yeni-ad"})[0])
        self.assertEqual((cp.liste()["cihazlar"], len(cp.iptaller())), ({}, 1))

    def yeniden_adlandir(self, *digerleri):
        for i, ad in (("c-00000000", "yeni-ad"), *digerleri):
            cihaz._kayit_yaz(self.root, {"id": i, "ad": ad, "durum": "etkin"})

    def test_renamed_then_refreshed_device_still_loses_its_password(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        self.yeniden_adlandir()
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF)[0], 0)
        self.assertIn("iptal edildi", komut.cihaz_cikti(self.root, NOW, {"id": "c-00000000", "ad": "yeni-ad"})[0])
        self.assertEqual((cp.liste()["cihazlar"], Kasa.kayit, len(cp.iptaller())), ({}, {}, 2))

    def test_adding_under_the_new_name_revokes_the_old_one(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle(eylemler=["gunluk-hata"])
        eski = Kasa.kayit["laptop"]
        self.yeniden_adlandir()
        rc, out, _ = self.terminalde("yeni-ad", hedef=HEDEF)
        self.assertEqual((rc, set(Kasa.kayit), set(cp.liste()["cihazlar"])), (0, {"yeni-ad"}, {"yeni-ad"}))
        self.assertIn("eski adla kayıtlı parolası iptal edilecek: laptop", out)
        self.assertEqual(cp.liste()["cihazlar"]["yeni-ad"]["eylemler"], ["gunluk-hata"], "ad değişimi izni genişletmez")
        self.assertEqual(cp._araci({"islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "muhur": eski})["durum"], "iptal")

    def test_old_name_taken_by_another_device_is_refused_before_the_password(self):
        cihaz._kayit_yaz(self.root, {"id": "c-00000000", "ad": "laptop", "durum": "etkin"})
        self.ekle()
        self.yeniden_adlandir(("c-11111111", "laptop"))
        rc, _, err = self.terminalde("laptop", hedef=HEDEF, parola=mock.Mock(side_effect=AssertionError("sorulmamalı")))
        self.assertEqual((rc, cp.iptaller()), (2, set()))
        self.assertIn("parola-iptal laptop", err)
        self.assertEqual(self.cmd("parola-iptal", "laptop", onay=lambda *a, **k: True)[0], 0)
        self.assertEqual(self.terminalde("laptop", hedef=HEDEF)[0], 0)
        self.assertEqual(cp._araci({"islem": "bagli"})["adlar"], {"laptop": "c-11111111"})


class MasaustuYok(Taban):
    """Yalnız Debian minimal kurulu sistem: KWallet ve Secret Service yok, kayıt aracının root deposunda."""

    def setUp(self):
        super().setUp()
        m = mock.patch.object(anahtarkasa, "sec", lambda ad=None: anahtarkasa.Sistem())
        m.start()
        self.addCleanup(m.stop)

    def test_add_use_refresh_delete(self):
        self.assertEqual(self.ekle("kutu-7")["kasa"], "sistem")
        self.assertEqual(cp.calistir(self.root, NOW, "kutu-7", "dene", [], NEDEN)["durum"], "tamam")
        self.assertEqual(self.gonderilen[-1][:2], ("kutu-7", PAROLA))
        self.assertNotIn("muhur", json.loads(self.istekler[-1]), "mühür bu kullanıcıya geri gelmez")
        self.assertNotIn(PAROLA, self.disk() + "".join(self.istekler))
        self.ekle("kutu-7", parola="sahte-Parola-5678")
        cp.calistir(self.root, NOW, "kutu-7", "dene", [], NEDEN)
        self.assertEqual(self.gonderilen[-1][1], "sahte-Parola-5678")
        self.assertEqual(cp.kaldir(self.root, NOW, "kutu-7", iptal=True)["eksik"], [])
        self.assertEqual(list((self.tmp / "etc" / "kayit").iterdir()), [])

    def test_record_lost_from_the_store(self):
        self.ekle()
        (self.tmp / "etc" / "kayit" / "laptop.muhur").unlink()
        with self.assertRaisesRegex(cp.ParolaHata, "parola-ekle laptop"):
            cp.calistir(self.root, NOW, "laptop", "dene", [], NEDEN)

    def test_broker_missing_is_said_not_crashed(self):
        with mock.patch.object(cp, "_araci", side_effect=cp.ParolaHata("aracı kurulu değil")), self.assertRaises(anahtarkasa.KasaHata):
            anahtarkasa.Sistem().yaz("laptop", "x")

    def test_user_is_asked_once_about_the_difference(self):
        with mock.patch.object(komut, "_evet", return_value=False) as evet:
            self.assertFalse(komut._kasa_sor(None))
            self.assertIn("Disk şifreli değilse", evet.call_args.args[0])
            self.assertTrue(komut._kasa_sor({"kasa": "sistem"}))
            with mock.patch.object(anahtarkasa, "sec", lambda ad=None: Kasa()):
                self.assertTrue(komut._kasa_sor(None))
            self.assertEqual(evet.call_count, 1)

    def test_setup_help_names_the_account(self):
        self.assertIn("adduser deneme sudo", komut._ileti({"durum": "sudo-yok", "ileti": "cihazda sudo kurulu değil"}, HEDEF))
        self.assertEqual(komut._ileti({"durum": "baglanti", "ileti": "x"}, HEDEF), "x")


SAHTE_ARAC = """#!{py} -IS
import json, os, sys
d = {d!r}; a = sys.argv[1:]; kayit = os.path.join(d, a[-1] + ".kayit")
open(os.path.join(d, "iz"), "a").write(json.dumps(sys.argv) + "\\n")
if a[0] == "store": open(kayit, "w").write(sys.stdin.read())
elif a[0] == "lookup":
    if not os.path.exists(kayit): sys.exit(1)
    sys.stdout.write(open(kayit).read())
elif a[0] == "clear" and os.path.exists(kayit): os.unlink(kayit)
"""


@unittest.skipUnless(sys.platform == "linux", "yalnız Linux")
class AnahtarKasasi(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="bellek-kasa-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_value_goes_through_stdin(self):
        f = self.d / "secret-tool"
        f.write_text(SAHTE_ARAC.format(py=sys.executable, d=str(self.d)), encoding="utf-8", newline="\n")
        f.chmod(0o755)
        with mock.patch.object(anahtarkasa, "_arac", lambda ad: str(f) if ad == "secret-tool" else None):
            k = anahtarkasa.sec()
            self.assertIsNone(k.oku("laptop"))
            k.yaz("laptop", "MUHURLU")
            self.assertEqual(k.oku("laptop"), "MUHURLU")
            k.sil("laptop")
            self.assertIsNone(k.oku("laptop"))
        self.assertNotIn("MUHURLU", (self.d / "iz").read_text(encoding="utf-8"))

    def test_without_a_desktop_store_the_root_store_is_used(self):
        with mock.patch.object(anahtarkasa, "_arac", return_value=None):
            self.assertEqual(anahtarkasa.sec().ad, "sistem")
            for ad in ("secret-service", "kwallet"):  # kayıt masaüstü kasasındaysa başka yere bakılmaz
                with self.assertRaises(anahtarkasa.KasaHata):
                    anahtarkasa.sec(ad)

    @unittest.skipUnless(all(map(shutil.which, ("dbus-run-session", "gnome-keyring-daemon", "secret-tool"))), "gerçek anahtarlık yok")
    def test_real_secret_service(self):
        """Ayrı D-Bus oturumu ve geçici ev dizini: geliştiricinin kendi anahtarlığına dokunmaz."""
        kod = ("from bellek import anahtarkasa as a; k = a.sec('secret-service'); assert k.oku('laptop') is None; k.yaz('laptop', 'MUHUR-1');"
               "k.yaz('laptop', 'MUHUR-2'); assert k.oku('laptop') == 'MUHUR-2'; k.sil('laptop'); assert k.oku('laptop') is None; print('TAMAM')")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(self.d), "USERPROFILE": str(self.d), "XDG_RUNTIME_DIR": str(self.d), "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
        os.chmod(self.d, 0o700)
        r = subprocess.run(["dbus-run-session", "--", "sh", "-c", "printf 'sahte\\n' | gnome-keyring-daemon --unlock --components=secrets "
                            f">/dev/null 2>&1; sleep 0.5; '{sys.executable}' -c \"$0\"", kod], env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("TAMAM", r.stdout, r.stderr[-800:])


if __name__ == "__main__":
    unittest.main()
