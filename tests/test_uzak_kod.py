"""S-146 uzak onay: PIN düzeyindeki işler Telegram'dan, isteğe özel rastgele 4 haneli kodla onaylanır.

PIN kurulması GEREKMEZ. Kodu motor kendisi, yalnız yetkili sohbete gönderir; ajana (araç çıktısı, günlük, dosya, soket
yanıtı) hiçbir yerden verilmez. Kod: tek kullanımlık, kısa ömürlü, isteğe ve sohbete bağlı, istek başına 3 deneme,
sabit zamanlı karşılaştırma. Telegram'a iletilemezse onay çıkmaz (fail closed)."""

import contextlib
import hmac
import io
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from bellek import pin, uzakonay, yetki

from .test_uzak_onay import Ortam, SOHBET

ROOT = {"tur": "yetki", "eylem": "sistem-guncelle"}


class SahteSaat:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def gorunur(kod: str, metin: str) -> bool:
    """Kod, başka bir sözcüğün (kimlik, anahtar, özet) içinde değil, kendi başına geçiyor mu?"""
    return re.search(rf"(?<![0-9A-Za-z_-]){kod}(?![0-9A-Za-z_-])", metin) is not None


class KodOrtam(Ortam):
    def setUp(self):
        super().setUp()
        self.kur()
        # PIN yardımcısı yok: akış PIN'e hiç dayanmamalı.
        m = mock.patch.object(pin, "yardimci_guvenilir", lambda: False)
        m.start()
        self.addCleanup(m.stop)
        self.dokum = []
        m = mock.patch.object(pin, "_dokumu_kapat", lambda: self.dokum.append(1))  # gerçek prctl test sürecini körleştirir
        m.start()
        self.addCleanup(m.stop)

    def istekler(self) -> list[dict]:
        out = []
        for p in sorted(self.q.glob("istek-*.json")):
            with contextlib.suppress(ValueError):
                out.append(json.loads(p.read_text(encoding="utf-8")))
        return out

    def kod_mesaji(self, iid: str) -> dict | None:
        for m in reversed(self.tg.mesajlar):
            if "Onay kodu" in m["metin"] and any(f"|{iid}|" in cb for _, cb in m["dugmeler"]):
                return m
        return None

    def kod(self, iid: str) -> str:
        m = self.kod_mesaji(iid)
        self.assertIsNotNone(m, "kod mesajı gönderilmedi")
        return re.search(r"Onay kodu: (\d{4})", m["metin"]).group(1)

    def yanlis(self, kod: str) -> str:
        return next(f"{n:04d}" for n in range(10000) if f"{n:04d}" != kod)

    def yaz(self, ist, kod, anahtar, **kw):
        return self.yanit(ist, karar="kod", kod=kod, anahtar=anahtar, **kw)

    def tus(self, ist, girilen):
        return [self.yanit(ist, anahtar=k) for k in self.tg.tuslar(girilen)]


class TestKodAkisi(KodOrtam):
    def test_pin_kurulu_olmadan_istek_acilir_ve_seviye_kod(self):
        self.assertEqual(uzakonay.seviye_bul(ROOT), "kod")
        with uzakonay.Istek("b", "m", ROOT):
            ist = self.istek_dosyasi()
        self.assertEqual(ist["seviye"], "kod")

    def test_onayla_tek_basina_onaylamaz(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=2))
        ist = self.istek_dosyasi()
        self.assertEqual(self.yanit(ist), {"sonuc": "kod_gonderildi", "kalan_deneme": 3})
        t.join(8)
        self.assertIs(s["v"], False)  # kod girilmedi: süre bitince RET

    def test_dogru_kod_yazilinca_bir_kez_onaylar(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        self.assertRegex(kod, r"^\d{4}$")
        self.assertEqual(self.yaz(ist, kod, anahtar)["sonuc"], "onaylandi")
        t.join(5)
        self.assertIs(s["v"], True)
        self.assertEqual(self.yaz(ist, kod, anahtar)["sonuc"], "kapandi")  # tekrar kullanılamaz
        self.assertEqual(list(self.q.glob("istek-*.json")), [])

    def test_tus_takimiyla_onay(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.yanit(ist)
        r = self.tus(ist, self.kod(ist["id"]))
        self.assertEqual([x["sonuc"] for x in r], ["tus"] * 4 + ["onaylandi"])
        t.join(5)
        self.assertIs(s["v"], True)

    def test_yanlis_kod_reddedilir_uc_yanlista_istek_iptal(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        k = self.yanlis(kod)
        self.assertEqual(self.yaz(ist, k, anahtar), {"sonuc": "yanlis_kod", "kalan_deneme": 2})
        self.assertEqual(self.yaz(ist, k, anahtar), {"sonuc": "yanlis_kod", "kalan_deneme": 1})
        self.assertEqual(self.yaz(ist, k, anahtar), {"sonuc": "yanlis_kod", "kalan_deneme": 0})
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertEqual(self.yaz(ist, kod, anahtar)["sonuc"], "kapandi")  # doğru kod bile artık geçmez

    def test_kaba_kuvvet_toplam_uc_deneme_klavye_ve_yazi_ortak(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        k = self.yanlis(kod)
        sonuclar = [self.tus(ist, k)[-1]["sonuc"], self.yaz(ist, k, anahtar)["sonuc"], self.yaz(ist, k, anahtar)["sonuc"]]
        self.assertEqual(sonuclar, ["yanlis_kod"] * 3)
        # 4. deneme doğru koddur ama hak bitti
        self.assertEqual(self.yaz(ist, kod, anahtar)["sonuc"], "kapandi")
        t.join(5)
        self.assertIs(s["v"], False)

    def test_onayla_yeniden_basmak_kodu_yenilemez_deneme_hakki_dolmaz_yenilenmez(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        self.yaz(ist, self.yanlis(kod), anahtar)
        n = len(self.tg.mesajlar)
        self.assertEqual(self.yanit(ist, anahtar=anahtar)["sonuc"], "kod_gonderildi")
        self.assertEqual(len(self.tg.mesajlar), n)  # yeni kod yok
        self.assertEqual(self.kod(ist["id"]), kod)
        self.assertEqual(self.yaz(ist, self.yanlis(kod), anahtar)["kalan_deneme"], 1)  # hak sıfırlanmadı
        self.yanit(ist, karar="hayir")
        t.join(5)
        self.assertIs(s["v"], False)

    def test_reddet_her_zaman_calisir(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.yanit(ist)
        self.assertEqual(self.yanit(ist, karar="hayir")["sonuc"], "reddedildi")
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertEqual(self.yanit(ist, karar="hayir")["sonuc"], "kapandi")

    def test_kodsuz_yazilan_ya_da_anahtarsiz_kod_gecmez(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        # Onayla'ya basılmadan kod adımı yok
        self.assertEqual(self.yaz(ist, "1234", anahtar)["sonuc"], "gecersiz")
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        # kodu bilen ama Onayla anahtarını bilmeyen
        self.assertEqual(self.yaz(ist, kod, "y" * 22)["sonuc"], "gecersiz")
        self.assertEqual(self.yaz(ist, kod, self.tg.anahtar(ist["id"], "h"))["sonuc"], "gecersiz")
        self.assertEqual(self.yaz(ist, "12345", anahtar)["sonuc"], "yanlis_kod")  # biçimsiz de hak yakar
        self.assertEqual(self.yaz(ist, None, anahtar)["sonuc"], "yanlis_kod")
        self.yanit(ist, karar="hayir")
        t.join(5)
        self.assertIs(s["v"], False)

    def test_baska_sohbetten_kod_gecmez(self):
        uzakonay.kur([SOHBET, 777], __import__("tests.uzak_ortam", fromlist=["TOKEN"]).TOKEN)
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        self.assertEqual(self.yaz(ist, kod, anahtar, sohbet=777)["sonuc"], "gecersiz")
        self.assertEqual(self.tus(ist, kod)[-1]["sonuc"], "onaylandi")  # doğru sohbet hâlâ geçer
        t.join(5)
        self.assertIs(s["v"], True)


class TestKodSuresi(KodOrtam):
    def test_kod_suresi_dolunca_dogru_kod_gecmez_ve_istek_iptal(self):
        saat = SahteSaat()
        with uzakonay.Istek("b", "m", ROOT, saat=saat) as i:
            ist = self.istek_dosyasi()
            anahtar = self.tg.anahtar(ist["id"])
            t, s = self.arka_planda(lambda: self.yanit(ist, anahtar=anahtar))
            i.isle(3)
            t.join(5)
            kod = self.kod(ist["id"])
            saat.t += uzakonay.KOD_OMUR + 1
            t, s = self.arka_planda(lambda: self.yaz(ist, kod, anahtar))
            i.isle(3)
            t.join(5)
            self.assertIn(s["v"]["sonuc"], ("suresi_doldu", "kapandi"))  # istek zaten iptal: doğru kod geçmez
            self.assertIs(i.karar, False)
        self.assertEqual(list(self.q.glob("istek-*.json")), [])

    def test_kod_durumu_sure_asimi_tek_kullanim_deneme(self):
        d = uzakonay.KodDurumu()
        self.assertEqual(d.dene("1234", 0), "yok")
        d.yeni("1234", 100.0)
        self.assertEqual(d.dene("1234", 100.0), "suresi_doldu")
        self.assertTrue(d.sure_bitti)
        self.assertEqual(d.dene("1234", 1.0), "yok")  # süre dolunca kod silinir
        d = uzakonay.KodDurumu()
        d.yeni("1234", 100.0)
        self.assertEqual(d.dene("1234", 1.0), "dogru")
        self.assertEqual(d.dene("1234", 2.0), "yok")  # tek kullanım
        d = uzakonay.KodDurumu()
        d.yeni("1234", 100.0)
        self.assertEqual([d.dene(x, 1.0) for x in ("0000", None, "12345")], ["yanlis"] * 3)
        self.assertEqual(d.dene("1234", 1.0), "yok")  # 3 yanlıştan sonra doğru kod da ölü
        self.assertNotIn("1234", repr(d))

    def test_sure_kendiliginden_isle_icinde_iptal_eder(self):
        saat = SahteSaat()
        with uzakonay.Istek("b", "m", ROOT, saat=saat) as i:
            ist = self.istek_dosyasi()
            t, _ = self.arka_planda(lambda: self.yanit(ist))
            i.isle(3)
            t.join(5)
            saat.t += uzakonay.KOD_OMUR + 1
            self.assertIs(i.isle(0.05), False)
            self.assertTrue(i.kapali)
        self.assertIn("kod_suresi_doldu", self.denetim())
        self.assertTrue(any("kapandı" in d["metin"] for d in self.tg.duzenlemeler))

    def test_kod_omru_bes_dakika_ya_da_daha_kisa(self):
        self.assertLessEqual(uzakonay.KOD_OMUR, 300)
        self.assertEqual(uzakonay.KOD_DENEME, 3)


class TestKodRastgele(KodOrtam):
    def test_kriptografik_uretim_ve_sifir_dolgusu(self):
        with mock.patch.object(uzakonay.secrets, "randbelow", return_value=7) as rb:
            self.assertEqual(uzakonay.kod_uret(), "0007")
        rb.assert_called_once_with(10000)
        kodlar = {uzakonay.kod_uret() for _ in range(300)}
        self.assertGreater(len(kodlar), 200)
        self.assertTrue(all(re.fullmatch(r"\d{4}", k) for k in kodlar))

    def test_her_istek_baska_kod_ve_baska_istegin_kodu_gecmez(self):
        with mock.patch.object(uzakonay, "kod_uret", side_effect=["1111", "2222"]):
            ta, sa = self.arka_planda(lambda: uzakonay.sor("a", "ma", ROOT, timeout=10))
            tb, sb = self.arka_planda(lambda: uzakonay.sor("b", "mb", ROOT, timeout=10))
            son = __import__("time").time() + 3
            while len(self.istekler()) < 2 and __import__("time").time() < son:
                __import__("time").sleep(0.02)
            a, b = self.istekler()
            ka, kb = self.tg.anahtar(a["id"]), self.tg.anahtar(b["id"])
            self.yanit(a, anahtar=ka)
            self.yanit(b, anahtar=kb)
            kod_a, kod_b = self.kod(a["id"]), self.kod(b["id"])
            self.assertNotEqual(kod_a, kod_b)
            self.assertEqual(self.yaz(a, kod_b, ka)["sonuc"], "yanlis_kod")  # B'nin kodu A'yı onaylamaz
            self.assertEqual(self.yaz(a, kod_a, kb)["sonuc"], "gecersiz")  # B'nin anahtarı A'da geçmez
            self.assertEqual(self.yaz(a, kod_a, ka)["sonuc"], "onaylandi")
            self.assertEqual(self.yaz(b, kod_b, kb)["sonuc"], "onaylandi")
        ta.join(5)
        tb.join(5)

    def test_karsilastirma_sabit_zamanli(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        gercek = hmac.compare_digest
        cagrilar = []

        def casus(a, b):
            cagrilar.append((a, b))
            return gercek(a, b)
        with mock.patch.object(uzakonay.hmac, "compare_digest", casus):
            self.yaz(ist, kod, anahtar)
        self.assertTrue(any(kod in (a, b) or kod.encode() in (a, b) for a, b in cagrilar))
        t.join(5)


class TestKodGizlilik(KodOrtam):
    def test_kod_ajanin_gorebilecegi_hicbir_yerde_yok(self):
        err, out = io.StringIO(), io.StringIO()
        yanitlar = []
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
            t, s = self.arka_planda(lambda: uzakonay.sor("b", "kritik iş", ROOT, timeout=10))
            ist = self.istek_dosyasi()
            anahtar = self.tg.anahtar(ist["id"])
            yanitlar.append(self.yanit(ist, anahtar=anahtar))
            kod = self.kod(ist["id"])
            yanitlar.append(self.yaz(ist, self.yanlis(kod), anahtar))
            yanitlar.append(self.yaz(ist, kod, anahtar))
            t.join(5)
        self.assertIs(s["v"], True)
        hepsi = (self.dosyalardaki_her_sey() + json.dumps(yanitlar) + err.getvalue() + out.getvalue()
                 + json.dumps(self.tg.duzenlemeler) + json.dumps(ist) + repr(s))
        self.assertFalse(gorunur(kod, hepsi))
        for m in self.tg.mesajlar:  # kod YALNIZ kod mesajında, o da yetkili sohbette
            if gorunur(kod, m["metin"]):
                self.assertEqual(m["sohbet"], SOHBET)
                self.assertIn("Onay kodu", m["metin"])
        self.assertEqual(sum(gorunur(kod, m["metin"]) for m in self.tg.mesajlar), 1)
        # kapanışta kod mesajı düzenlenir: kod sohbet geçmişinde kalmaz
        kod_mid = self.kod_mesaji(ist["id"])["id"]
        self.assertTrue(any(d["id"] == kod_mid and not gorunur(kod, d["metin"]) for d in self.tg.duzenlemeler))
        self.assertTrue(all(not gorunur(kod, json.dumps(d["dugmeler"])) for d in self.tg.mesajlar))
        self.assertTrue(self.dokum)  # kodu tutan süreç dökülemez yapıldı

    def test_denetim_kayitlarinda_kod_yok(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=10))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.yanit(ist, anahtar=anahtar)
        kod = self.kod(ist["id"])
        self.yaz(ist, kod, anahtar)
        t.join(5)
        ham = (self.q / "denetim.jsonl").read_text(encoding="utf-8")
        self.assertFalse(gorunur(kod, ham))
        self.assertIn("kod_gonderildi", self.denetim())

    def test_istek_dosyasi_ve_soket_yaniti_kodsuz_ve_motor_kod_degiskeni_tutulmaz(self):
        with uzakonay.Istek("b", "m", ROOT) as i:
            ist = self.istek_dosyasi()
            self.assertNotIn("kod", {k for k in ist if k not in ("seviye", "baglam")})
            self.assertEqual(i.icerik["seviye"], "kod")


class TestTelegramYokken(KodOrtam):
    def test_telegram_ulasmazsa_istek_ulasti_degil_ve_ask_consent_acik_hata(self):
        self.tg.basarisiz = True
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DISPLAY", None)
            os.environ.pop("WAYLAND_DISPLAY", None)
            with mock.patch.object(yetki, "_human_tty", return_value=False):
                with self.assertRaisesRegex(yetki.YetkiError, "Telegram"):
                    yetki.ask_consent("b", "m", timeout=2, baglam=ROOT)
        self.assertIn("gonderilemedi", self.denetim())
        self.assertEqual(self.tg.mesajlar, [])

    def test_kod_mesaji_gitmezse_onay_yok(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", ROOT, timeout=2))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.tg.basarisiz = True  # Onayla sonrası kod mesajı gitmiyor
        self.assertEqual(self.yanit(ist, anahtar=anahtar)["sonuc"], "gecersiz")
        for n in ("0000", "1234", "9999"):
            self.assertNotEqual(self.yaz(ist, n, anahtar)["sonuc"], "onaylandi")
        t.join(8)
        self.assertIs(s["v"], False)

    def test_pinsiz_dugmeyle_gecis_kapali(self):
        """Eski davranış: PIN düzeyinde Onayla'ya basmak onaylıyordu / PIN yoksa istek hiç açılmıyordu."""
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", {"tur": "iste", "duzey": "pin"}, timeout=2))
        ist = self.istek_dosyasi()
        self.assertNotEqual(self.yanit(ist)["sonuc"], "onaylandi")
        t.join(8)
        self.assertIs(s["v"], False)


class TestAskConsentKod(KodOrtam):
    def setUp(self):
        super().setUp()
        e = mock.patch.dict(os.environ, {}, clear=False)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)

    def test_yalniz_uzak_kanal_kodla(self):
        with mock.patch.object(yetki, "_human_tty", return_value=False):
            t, s = self.arka_planda(lambda: yetki.ask_consent("b", "metin", timeout=5, baglam=ROOT))
            ist = self.istek_dosyasi()
            self.assertEqual(ist["seviye"], "kod")
            self.yanit(ist)
            self.assertEqual(self.tus(ist, self.kod(ist["id"]))[-1]["sonuc"], "onaylandi")
            t.join(8)
        self.assertIs(s["v"], True)

    def test_pin_kuruluyken_de_telegram_kodla_calisir(self):
        from .uzak_ortam import pin_kur
        pin_kur(self)
        m = mock.patch.object(pin, "yardimci_guvenilir", lambda: True)
        m.start()
        self.addCleanup(m.stop)
        with mock.patch.object(yetki, "_human_tty", return_value=False):
            t, s = self.arka_planda(lambda: yetki.ask_consent("b", "metin", timeout=5, baglam=ROOT))
            ist = self.istek_dosyasi()
            self.assertEqual(ist["seviye"], "kod")
            self.yanit(ist)
            self.assertEqual(self.tus(ist, self.kod(ist["id"]))[-1]["sonuc"], "onaylandi")
            t.join(8)
        self.assertIs(s["v"], True)

    def test_pin_yardimcisi_isteyen_root_komutu_telegramdan_sorulmaz(self):
        """`bellek iste` root komutu doğrulanmış PIN'i root yardımcısına verir: Telegram kodu bunu sağlayamaz."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.object(yetki, "_human_tty", return_value=False):
            with self.assertRaises(yetki.YetkiError):
                yetki.ask_consent("b", "m", timeout=2, baglam={**ROOT, "root_pin": True})
        self.assertEqual(self.tg.mesajlar, [])

    def test_pencere_uyarisi_pin_zorunlu_demez(self):
        self.assertNotIn("./bellek pin kur", yetki._PIN_YOK)
        self.assertIn("kod", yetki._PIN_YOK.lower())
