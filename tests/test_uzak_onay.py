"""S-139/S-142 uzak onay: Telegram'dan onay (tek dokunuş: düğme; root ve geri alınamaz işler: PIN tuş takımı).

Motor mesajı kendisi gönderir (sahte Telegram); anahtar yalnız düğmede durur. Sahte yönlendirici = soket istemcisi."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import uzak_telegram, uzakonay, yetki

from .uzak_ortam import DOGRU_PIN, TOKEN, kur_ortam, pin_kur

SOHBET = 424242


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi yok")
class Ortam(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = Path(self.td.name)
        self.q = kur_ortam(self, d)

    def kur(self, **kw):
        return uzakonay.kur([SOHBET], TOKEN, **kw)

    def istek_dosyasi(self, bekle=3.0) -> dict:
        son = time.time() + bekle
        while time.time() < son:
            for p in self.q.glob("istek-*.json"):
                try:
                    return json.loads(p.read_text(encoding="utf-8"))
                except ValueError:
                    pass
            time.sleep(0.02)
        raise AssertionError("istek dosyası yok")

    def yanit(self, ist, karar="evet", anahtar=None, sohbet=SOHBET, **degis):
        if anahtar is None:
            anahtar = self.tg.anahtar(ist["id"], "h" if karar == "hayir" else "e")
        m = {"surum": 2, "id": ist["id"], "karar": karar, "anahtar": anahtar, "sohbet": sohbet}
        m.update(degis)
        return uzakonay.yanit_gonder(ist["soket"], m)

    def arka_planda(self, fn):
        sonuc = {}
        t = threading.Thread(target=lambda: sonuc.setdefault("v", fn()), daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        return t, sonuc

    def denetim(self):
        p = self.q / "denetim.jsonl"
        return [json.loads(x)["olay"] for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []

    def dosyalardaki_her_sey(self) -> str:
        out = ""
        for p in Path(self.td.name).rglob("*"):
            if p.is_file():
                out += p.read_bytes().decode("utf-8", "replace")
        return out


class TestKurulum(Ortam):
    def test_varsayilan_kapali(self):
        self.assertFalse(uzakonay.etkin())
        with self.assertRaises(uzakonay.UzakOnayError):
            uzakonay.Istek("b", "m")

    def test_ayar_0640_ve_token_ciktida_yok(self):
        res = self.kur()
        self.assertNotIn("token", res)
        self.assertEqual(uzakonay.ayar_yolu().stat().st_mode & 0o777, 0o640)
        self.assertTrue(uzakonay.etkin())
        self.assertNotIn(TOKEN, json.dumps(uzakonay.durum()))

    def test_gecersiz_token_ret(self):
        for t in ("", "abc", "123:kisa", "123456789:AAAA AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA", None):
            with self.assertRaises(uzakonay.UzakOnayError):
                uzakonay.kur([SOHBET], t)

    def test_sohbet_gerekli(self):
        with self.assertRaises(uzakonay.UzakOnayError):
            uzakonay.kur([], TOKEN)

    def test_kapat(self):
        self.kur()
        self.assertTrue(uzakonay.kapat())
        self.assertFalse(uzakonay.etkin())

    def test_bozuk_ayar_kapali_sayilir(self):
        self.kur()
        p = uzakonay.ayar_yolu()
        v = json.loads(p.read_text(encoding="utf-8"))
        v["sohbetler"] = ["x"]
        p.write_text(json.dumps(v), encoding="utf-8", newline="")
        self.assertFalse(uzakonay.etkin())

    def test_eski_pinli_ayar_kapali_ve_uyarir(self):
        p = Path(uzakonay.AYAR_YOLU)
        p.write_text(json.dumps({"surum": 1, "etkin": True, "sohbetler": [SOHBET], "kdf": {"ad": "scrypt"},
                                 "dogrulayici": "00"}), encoding="utf-8", newline="")
        p.chmod(0o640)
        self.assertFalse(uzakonay.etkin())
        d = uzakonay.durum()
        self.assertTrue(d["eski_surum"])
        self.assertFalse(d["guvenilmez"])

    def test_yonlendirici_token_dosyasi(self):
        y = Path(self.td.name) / "ev" / ".config" / "telegram-yonlendirici" / "token"
        y.parent.mkdir(parents=True)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": ""}):
            self.assertIsNone(uzakonay.yonlendirici_token())
            y.write_text(TOKEN + "\n", encoding="utf-8", newline="\n")
            self.assertEqual(uzakonay.yonlendirici_token(), TOKEN)
            y.write_text("bozuk", encoding="utf-8", newline="\n")
            self.assertIsNone(uzakonay.yonlendirici_token())


class TestDugme(Ortam):
    """Basit onaylar: yalnız ✅ Onayla."""

    def setUp(self):
        super().setUp()
        self.kur()

    def test_mesaj_motordan_gider_dugme_ile_onay(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("başlık", "senkron aç", {"tur": "onay"}, timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(ist["seviye"], "dugme")
        self.assertEqual(len(self.tg.mesajlar), 1)
        m = self.tg.mesajlar[0]
        self.assertEqual(m["sohbet"], SOHBET)
        self.assertIn("başlık", m["metin"])
        self.assertEqual([e for e, _ in m["dugmeler"]], ["✅ Onayla", "❌ Reddet"])
        self.assertTrue(all(len(cb.encode()) <= 64 for _, cb in m["dugmeler"]))
        self.assertEqual(self.yanit(ist)["sonuc"], "onaylandi")
        t.join(5)
        self.assertIs(s["v"], True)
        self.assertFalse(Path(ist["soket"]).exists())
        self.assertEqual(list(self.q.glob("istek-*.json")), [])
        self.assertIn("onaylandi", self.denetim())
        self.assertIn("Onaylandı", self.tg.duzenlemeler[-1]["metin"])

    def test_anahtar_dosyada_ve_sokette_yok(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()
            hepsi = self.dosyalardaki_her_sey()
            self.assertNotIn(self.tg.anahtar(ist["id"], "e"), hepsi)
            self.assertNotIn(self.tg.anahtar(ist["id"], "h"), hepsi)
            self.assertNotIn(TOKEN, json.dumps(ist))
            i.kapat()

    def test_ret(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(self.yanit(ist, karar="hayir")["sonuc"], "reddedildi")
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertIn("reddedildi", self.denetim())

    def test_anahtarsiz_ya_da_yanlis_anahtar_onaylamaz(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()
            dogru_h = self.tg.anahtar(ist["id"], "h")
            for anahtar in ("", "x" * 22, dogru_h, 5):
                t, s = self.arka_planda(lambda a=anahtar: self.yanit(ist, anahtar=a))
                self.assertIsNone(i.isle(3))
                t.join(5)
                self.assertIn(s["v"]["sonuc"], ("gecersiz", "kilitli"), anahtar)
            self.assertIsNone(i.karar)

    def test_baska_istege_tasima_ve_yanlis_sohbet(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()
            for degis in ({"id": "a" * 32}, {"sohbet": 1}, {"sohbet": True}, {"surum": 1}, {"karar": "belki"}):
                t, s = self.arka_planda(lambda d=degis: self.yanit(ist, **d))
                self.assertIsNone(i.isle(3))
                t.join(5)
                self.assertEqual(s["v"]["sonuc"], "gecersiz", degis)
            self.assertIsNone(i.karar)

    def test_baska_istegin_anahtari_gecmez(self):
        with uzakonay.Istek("b", "A") as a:
            ia = self.istek_dosyasi()
            anahtar_a = self.tg.anahtar(ia["id"], "e")
            a.kapat()
        with uzakonay.Istek("b", "B") as b:
            ib = self.istek_dosyasi()
            t, s = self.arka_planda(lambda: self.yanit(ib, anahtar=anahtar_a))
            self.assertIsNone(b.isle(3))
            t.join(5)
            self.assertEqual(s["v"]["sonuc"], "gecersiz")

    def test_yeniden_oynatma_red(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=5))
        ist = self.istek_dosyasi()
        anahtar = self.tg.anahtar(ist["id"])
        self.assertEqual(self.yanit(ist, anahtar=anahtar)["sonuc"], "onaylandi")
        t.join(5)
        self.assertEqual(self.yanit(ist, anahtar=anahtar)["sonuc"], "kapandi")

    def test_eski_onay_suresi_dolmus(self):
        saat = [1000.0]
        with uzakonay.Istek("b", "m", saat=lambda: saat[0]) as i:
            ist = self.istek_dosyasi()
            saat[0] += uzakonay.OMUR_VARSAYILAN + 1
            t, s = self.arka_planda(lambda: self.yanit(ist))
            self.assertIsNone(i.isle(1))
            t.join(5)
            self.assertIsNone(i.karar)
            self.assertTrue(i.kapali)

    def test_sure_dolunca_ret_ve_mesaj_duzenlenir(self):
        saat = [1000.0]

        def ilerle():
            saat[0] += 400
            return saat[0]
        with uzakonay.Istek("b", "m", saat=ilerle) as i:
            self.assertIsNone(i.bekle())
        self.assertIn("suresi_doldu", self.denetim())
        self.assertIn("Kapandı", self.tg.duzenlemeler[-1]["metin"])

    def test_gonderilemezse_denetime_yazilir(self):
        self.tg.basarisiz = True
        with uzakonay.Istek("b", "m"):
            pass
        self.assertIn("gonderilemedi", self.denetim())

    def test_ozet_icerige_bagli(self):
        with uzakonay.Istek("b", "komut A") as a:
            ia = self.istek_dosyasi()
            a.kapat()
        with uzakonay.Istek("b", "komut B") as b:
            ib = self.istek_dosyasi()
            self.assertNotEqual(ia["ozet_sha256"], ib["ozet_sha256"])
            self.assertEqual(b.ozet, ib["ozet_sha256"])
            icerik = {k: ib[k] for k in ("surum", "id", "baslik", "metin", "baglam", "cihaz", "seviye", "olusturma",
                                         "bitis")}
            self.assertEqual(uzakonay.ozet_hesapla(icerik), ib["ozet_sha256"])

    def test_soket_ve_dizin_izinleri(self):
        with uzakonay.Istek("b", "m"):
            ist = self.istek_dosyasi()
            self.assertEqual(os.stat(ist["soket"]).st_mode & 0o077, 0)
            self.assertEqual(self.q.stat().st_mode & 0o077, 0)

    def test_cop_veri_cokertmez(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()

            def cop():
                c = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                c.connect(ist["soket"])
                c.sendall(b"\xff\xfe{bozuk\n")
                v = c.recv(200)
                c.close()
                return v
            t, s = self.arka_planda(cop)
            self.assertIsNone(i.isle(3))
            t.join(5)
            self.assertIn(b"gecersiz", s["v"])


class TestPin(Ortam):
    """PIN düzeyi (S-144): Onayla'dan sonra motorun tuş takımı; PIN'i root yardımcısı (burada sahte) doğrular."""

    ROOT = {"tur": "yetki", "eylem": "sistem-guncelle"}

    def setUp(self):
        super().setUp()
        self.kur()
        pin_kur(self)

    def bas(self, ist, girilen, **kw):
        return [self.yanit(ist, anahtar=k, **kw) for k in self.tg.tuslar(girilen)]

    def test_seviye(self):
        self.assertEqual(uzakonay.seviye_bul(self.ROOT), "pin")
        self.assertEqual(uzakonay.seviye_bul({"tur": "iste", "duzey": "pin"}), "pin")
        for b in ({"tur": "onay"}, {"tur": "cihaz"}, {"tur": "commit_onayla"}, {}, None, {"tur": ["yetki"]},
                  {"tur": "yetki", "eylem": "resmi-paket-kur"}):
            self.assertEqual(uzakonay.seviye_bul(b), "dugme", b)

    def test_tus_takimiyla_onay_pin_hicbir_yerde_yok(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("root", "pacman -Syu", self.ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.assertEqual(ist["seviye"], "pin")
        self.assertEqual(self.yanit(ist), {"sonuc": "pin_istendi", "kalan_deneme": 3})
        r = self.bas(ist, DOGRU_PIN)
        self.assertEqual([x["sonuc"] for x in r], ["tus"] * 6 + ["onaylandi"])
        self.assertEqual(r[2], {"sonuc": "tus", "hane": 3})
        t.join(5)
        self.assertIs(s["v"], True)
        hepsi = self.dosyalardaki_her_sey() + json.dumps(self.tg.mesajlar + self.tg.duzenlemeler) + json.dumps(r)
        self.assertNotIn(DOGRU_PIN, hepsi)
        self.assertTrue(any("PIN ekranı kapandı" in d["metin"] for d in self.tg.duzenlemeler))

    def test_onayla_tek_basina_yetmez_ve_sonuc_kisa(self):
        with uzakonay.Istek("b", "m", self.ROOT) as i:
            ist = self.istek_dosyasi()
            t, _ = self.arka_planda(lambda: self.yanit(ist))
            self.assertIsNone(i.isle(3))
            t.join(5)
            for e, cb in self.tg.mesajlar[-1]["dugmeler"]:
                self.assertLessEqual(len(cb.encode()), 64, e)  # Telegram callback_data sınırı

    def test_tuslar_istege_ozel_ve_rastgele(self):
        with uzakonay.Istek("b", "m", self.ROOT) as i:
            ist = self.istek_dosyasi()
            goruldu = []
            for _ in range(uzakonay.TUS_EKRANI):
                t, s = self.arka_planda(lambda: self.yanit(ist))
                i.isle(3)
                t.join(5)
                self.assertEqual(s["v"]["sonuc"], "pin_istendi")
                goruldu += self.tg.tuslar("0123456789")
            self.assertEqual(len(goruldu), len(set(goruldu)))
            self.assertNotIn(goruldu[0], i._tuslar)  # eski ekranın tuşları geçersiz
            t, s = self.arka_planda(lambda: self.yanit(ist))
            i.isle(3)
            t.join(5)
            self.assertEqual(s["v"]["sonuc"], "gecersiz")

    def test_yanlis_pin_uc_kez_yakar(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", self.ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.yanit(ist)
        self.assertEqual(self.bas(ist, "111222")[-1], {"sonuc": "yanlis_pin", "kalan_deneme": 2})
        self.assertEqual(self.bas(ist, "12")[-1]["kalan_deneme"], 1)
        self.assertEqual(self.bas(ist, "999888")[-1]["kalan_deneme"], 0)
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertEqual(self.yanit(ist)["sonuc"], "kapandi")

    def test_sil_tusu(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", self.ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.yanit(ist)
        sil = next(cb.split("|")[3] for e, cb in self.tg.mesajlar[-1]["dugmeler"] if e == "⌫")
        self.yanit(ist, anahtar=self.tg.tuslar("7")[0])
        self.assertEqual(self.yanit(ist, anahtar=sil)["hane"], 0)
        self.assertEqual(self.bas(ist, DOGRU_PIN)[-1]["sonuc"], "onaylandi")
        t.join(5)
        self.assertIs(s["v"], True)

    def test_baska_sohbet_ve_uydurma_tus_gecmez(self):
        uzakonay.kur([SOHBET, 777], TOKEN)
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", self.ROOT, timeout=10))
        ist = self.istek_dosyasi()
        self.yanit(ist)
        self.assertEqual({x["sonuc"] for x in self.bas(ist, DOGRU_PIN, sohbet=777)}, {"gecersiz"})
        self.assertEqual(self.yanit(ist, anahtar="y" * 22)["sonuc"], "gecersiz")
        self.assertEqual(self.yanit(ist, karar="kod", kod="1234")["sonuc"], "gecersiz")  # eski protokol
        self.assertEqual(self.yanit(ist, karar="hayir")["sonuc"], "reddedildi")
        t.join(5)
        self.assertIs(s["v"], False)

    def test_pin_kurulu_degilse_uzak_istek_acilmaz(self):
        with mock.patch("bellek.pin.kurulu", return_value=False):
            with self.assertRaisesRegex(uzakonay.UzakOnayError, "PIN kurulu değil"):
                uzakonay.Istek("b", "m", self.ROOT)
            with uzakonay.Istek("b", "m", {"tur": "onay"}):
                pass
        self.assertEqual(len(self.tg.mesajlar), 1)

    def test_uydurma_anahtar_kanali_kilitler(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=10))
        ist = self.istek_dosyasi()
        sonuc = [self.yanit(ist, anahtar=f"{n}" * 22)["sonuc"] for n in range(5)]
        self.assertEqual(sonuc, ["gecersiz"] * 4 + ["kilitli"])
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertTrue(uzakonay.kilitli_mi())


class TestUzunMetin(Ortam):
    """Onay metni sessizce kesilmez (önceki sürüm duyuruyu 3000, kaydı 4000 karakterde kesiyordu)."""

    def setUp(self):
        super().setUp()
        self.kur()

    def test_hepsi_parcalarda_dugme_sonda(self):
        metin = "\n".join(f"satır {n} " + "x" * 80 for n in range(100)) + "\nrm -rf SONDAKI"
        with uzakonay.Istek("b", metin, {"tur": "onay"}) as i:
            self.assertEqual(i.icerik["metin"], metin)
            m = self.tg.mesajlar
            self.assertGreater(len(m), 2)
            self.assertTrue(all(len(x["metin"]) <= 4096 for x in m))
            govde = "".join(x["metin"].split("\n", 1)[1] if x is not m[-1] else x["metin"] for x in m)
            self.assertIn(metin, govde)
            self.assertEqual([bool(x["dugmeler"]) for x in m], [False] * (len(m) - 1) + [True])

    def test_sinir_asilirsa_acilmaz(self):
        with self.assertRaisesRegex(uzakonay.UzakOnayError, "çok uzun"):
            uzakonay.Istek("b", "x" * (uzakonay.METIN_AZAMI + 1), {"tur": "onay"})
        self.assertEqual(self.tg.mesajlar, [])

    def test_satirsiz_metin_de_kayipsiz(self):
        self.assertEqual("".join(uzakonay.parcala("a" * 9001)), "a" * 9001)


class TestTelegramIstemci(unittest.TestCase):
    """Ağ çağrısı yapılmadan: token denetimi ve gövde biçimi."""

    def test_token_bicimi(self):
        self.assertTrue(uzak_telegram.token_gecerli(TOKEN))
        for t in ("", None, "1:2", TOKEN + "/../x", TOKEN.replace(":", "")):
            self.assertFalse(uzak_telegram.token_gecerli(t), t)

    def test_gonder_govdesi(self):
        cagri = {}

        def sahte(token, yontem, govde, zaman_asimi):
            cagri.update(token=token, yontem=yontem, govde=govde)
            return {"message_id": 7}
        with mock.patch.object(uzak_telegram, "_cagir", sahte):
            self.assertEqual(uzak_telegram.gonder(TOKEN, 5, "metin", [("✅ Onayla", "uo2|x|e|k")]), 7)
        self.assertEqual(cagri["yontem"], "sendMessage")
        self.assertEqual(cagri["govde"]["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "uo2|x|e|k")
        self.assertNotIn("parse_mode", cagri["govde"])
        self.assertIs(cagri["govde"]["protect_content"], True)  # ajan belirteçle iletip okuyamasın

    def test_uzun_metin_kesilmez_gonderilmez(self):
        with mock.patch.object(uzak_telegram, "_cagir", side_effect=AssertionError("gönderildi")):
            self.assertIsNone(uzak_telegram.gonder(TOKEN, 5, "x" * 4097))

    def test_gecersiz_tokenla_ag_yok(self):
        with mock.patch.object(uzak_telegram.urllib.request, "urlopen", side_effect=AssertionError("ağ")):
            self.assertIsNone(uzak_telegram.gonder("bozuk", 5, "m"))


class TestAskConsent(Ortam):
    """yetki.ask_consent: masaüstü/terminal yoksa yalnız uzak; varsa ilk gelen kazanır."""

    def setUp(self):
        super().setUp()
        self.kur()
        e = mock.patch.dict(os.environ, {}, clear=False)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)

    def test_yalniz_uzak_kanal_root_pinle(self):
        pin_kur(self)
        with mock.patch.object(yetki, "_human_tty", return_value=False):
            t, s = self.arka_planda(lambda: yetki.ask_consent("b", "metin", timeout=5, baglam={"tur": "yetki"}))
            ist = self.istek_dosyasi()
            self.assertEqual(self.yanit(ist)["sonuc"], "pin_istendi")
            for k in self.tg.tuslar(DOGRU_PIN):
                r = self.yanit(ist, anahtar=k)
            self.assertEqual(r["sonuc"], "onaylandi")
            t.join(8)
        self.assertIs(s["v"], True)

    def _pencere_taklidi(self, yanitlar):
        """Sahte kdialog: her açılışta sıradaki (çıkış kodu, yazılan). Komutları döndürür."""
        import io
        cmds, sira = [], iter(yanitlar)

        class Proc:
            def __init__(self, cmd, **k):
                cmds.append(cmd)
                self.rc, yazi = next(sira)
                self.stdout = io.BytesIO(yazi.encode())

            def poll(self):
                return self.rc
        os.environ["DISPLAY"] = ":0"
        for m in (mock.patch.object(yetki, "_DIALOGS", ("/usr/bin/kdialog",)),
                  mock.patch.object(yetki.os, "access", return_value=True),
                  mock.patch.object(yetki.subprocess, "Popen", Proc)):
            m.start()
            self.addCleanup(m.stop)
        return cmds

    def test_masaustunde_pin_kutusu(self):
        uzakonay.kapat()
        pin_kur(self)
        cmds = self._pencere_taklidi([(0, "111222\n"), (0, DOGRU_PIN + "\n")])
        self.assertTrue(yetki.ask_consent("b", "rm -rf /x", timeout=5, baglam={"tur": "yetki"}))
        self.assertTrue(all("--password" in c for c in cmds))
        self.assertIn("Yanlış PIN (2 deneme kaldı)", cmds[1][-1])
        self.assertNotIn(DOGRU_PIN, json.dumps(cmds))

    def test_masaustunde_vazgecmek_ret(self):
        uzakonay.kapat()
        pin_kur(self)
        self._pencere_taklidi([(1, "")])
        self.assertFalse(yetki.ask_consent("b", "m", timeout=5, baglam={"tur": "yetki"}))

    def test_pin_kurulu_degilken_pencere_uyarir_uzak_kapali(self):
        cmds = self._pencere_taklidi([(0, "")])
        with mock.patch("bellek.pin.kurulu", return_value=False):
            self.assertTrue(yetki.ask_consent("b", "m", timeout=5, baglam={"tur": "yetki"}))
        self.assertIn("--warningyesno", cmds[0])
        self.assertIn("PIN kurulu değil", " ".join(cmds[0]))
        self.assertEqual(self.tg.mesajlar, [])

    def test_uzak_kapaliyken_eski_davranis(self):
        uzakonay.kapat()
        with mock.patch.object(yetki, "_human_tty", return_value=False):
            with self.assertRaises(yetki.YetkiError):
                yetki.ask_consent("b", "m", timeout=1)

    def test_pencere_once_gelirse_uzak_istek_kapanir(self):
        os.environ["DISPLAY"] = ":0"

        class Proc:
            def __init__(self, *a, **k):
                self.n = 0

            def poll(self):
                self.n += 1
                return 0 if self.n > 2 else None

            def terminate(self):
                pass
        with mock.patch.object(yetki, "_DIALOGS", ("/bin/sh",)), \
                mock.patch.object(yetki.subprocess, "Popen", Proc):
            self.assertTrue(yetki.ask_consent("b", "m", timeout=5))
        self.assertEqual(list(self.q.glob("istek-*.json")), [])
        self.assertIn("ekrandan_yanitlandi", self.denetim())

    def test_uzak_once_gelirse_pencere_kapatilir(self):
        os.environ["DISPLAY"] = ":0"
        kapandi = []

        class Proc:
            def __init__(self, *a, **k):
                pass

            def poll(self):
                return None if not kapandi else -15

            def terminate(self):
                kapandi.append(1)

            def wait(self, timeout=None):
                return -15
        with mock.patch.object(yetki, "_DIALOGS", ("/bin/sh",)), \
                mock.patch.object(yetki.subprocess, "Popen", Proc):
            t, s = self.arka_planda(lambda: yetki.ask_consent("b", "m", timeout=5))
            ist = self.istek_dosyasi()
            self.yanit(ist, karar="hayir")
            t.join(8)
        self.assertIs(s["v"], False)
        self.assertEqual(kapandi, [1])

    def test_sure_dolarsa_ret(self):
        with mock.patch.object(yetki, "_human_tty", return_value=False), \
                mock.patch.object(yetki, "ONAY_TIMEOUT", 1):
            self.assertFalse(yetki.ask_consent("b", "m", timeout=1))


from .test_secret_commit import put, tracked  # noqa: E402
from .test_guard import run_cli  # noqa: E402
from .test_vcs import VcsCase  # noqa: E402


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi yok")
class TestCommitOnaylaUzak(VcsCase):
    """Telegram'daki commit düğmesi uzak onay açıksa yetmez: bellek'in kendi gönderdiği onay düğmesi istenir."""

    def setUp(self):
        super().setUp()
        from bellek import vcs
        from .helpers import NOW, draft
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        d = Path(self._td.name)
        self.q = kur_ortam(self, d)
        uzakonay.kur([SOHBET], TOKEN)

    def _calistir(self, karar):
        def yanitlayici():
            son = time.time() + 5
            while time.time() < son:
                for p in self.q.glob("istek-*.json"):
                    try:
                        ist = json.loads(p.read_text(encoding="utf-8"))
                    except ValueError:
                        continue
                    self.assertIn(".env", ist["metin"])
                    self.assertEqual(ist["baglam"]["yollar"], [".env"])
                    self.assertEqual(ist["seviye"], "dugme")
                    m = {"surum": 2, "id": ist["id"], "karar": karar, "sohbet": SOHBET,
                         "anahtar": self.tg.anahtar(ist["id"], "h" if karar == "hayir" else "e")}
                    return uzakonay.yanit_gonder(ist["soket"], m)
                time.sleep(0.02)
        sonuc = {}
        t = threading.Thread(target=lambda: sonuc.setdefault("v", yanitlayici()), daemon=True)
        t.start()
        with mock.patch.object(cli_mod, "_interactive_human", return_value=False), \
                mock.patch.object(cli_mod, "_agent_env", return_value=False), \
                mock.patch.object(cli_mod, "_agent_ancestor", return_value=None):
            rc = run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--kimlik", str(SOHBET),
                         "--vault", str(self.root))
        t.join(5)
        return rc, sonuc.get("v")

    def test_dugme_ile_onay(self):
        put(self.root, ".env", "X=1\n")
        rc, y = self._calistir("evet")
        self.assertEqual(y["sonuc"], "onaylandi")
        self.assertEqual(rc, 0)
        self.assertIn(".env", tracked(self.root))

    def test_ret_commit_etmez(self):
        put(self.root, ".env", "X=1\n")
        rc, y = self._calistir("hayir")
        self.assertEqual(y["sonuc"], "reddedildi")
        self.assertEqual(rc, 1)
        self.assertNotIn(".env", tracked(self.root))

    def test_guvenilmez_ayar_tek_dugmeye_dusmez(self):
        put(self.root, ".env", "X=1\n")
        os.chmod(uzakonay.AYAR_YOLU, 0o666)
        rc, _ = self._calistir("evet")
        self.assertEqual(rc, 1)
        self.assertNotIn(".env", tracked(self.root))

    def test_ad_alani_dogrulanamazsa_tek_dugmeye_dusmez(self):
        put(self.root, ".env", "X=1\n")
        os.unlink(uzakonay.AYAR_YOLU)
        with mock.patch.object(uzakonay, "_ilk_ad_alani", return_value=False):
            rc, _ = self._calistir("evet")
        self.assertEqual(rc, 1)
        self.assertNotIn(".env", tracked(self.root))

    def test_kurulu_degilse_tek_dugme_calisir(self):
        put(self.root, ".env", "X=1\n")
        os.unlink(uzakonay.AYAR_YOLU)
        rc, _ = self._calistir("evet")
        self.assertEqual(rc, 0)
        self.assertIn(".env", tracked(self.root))

    def test_ajan_ortami_hala_ret(self):
        put(self.root, ".env", "X=1\n")
        with mock.patch.object(cli_mod, "_interactive_human", return_value=False), \
                mock.patch.object(cli_mod, "_agent_env", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", ".env", "--kanal", "telegram", "--kimlik", "1",
                                     "--vault", str(self.root)), 1)
        self.assertEqual(list(self.q.glob("istek-*.json")), [])


class TestCliVeKapi(unittest.TestCase):
    def test_kur_ajandan_ret(self):
        with mock.patch.object(cli_mod, "_interactive_human", return_value=False):
            self.assertEqual(cli_mod.main(["uzak-onay", "kur", "--sohbet", "5"]), 1)
            self.assertEqual(cli_mod.main(["uzak-onay", "kapat"]), 1)

    def test_ayar_dosyasi_sir_sayilir(self):
        from bellek import shellgate
        bul = shellgate.secret_access("cat ~/.config/bellek/uzak-onay.json", "/tmp")
        self.assertEqual([b["sinif"] for b in bul], ["sir_okuma"])
        bul = shellgate.secret_access("cat /etc/bellek-uzak-onay.json", "/tmp")
        self.assertEqual([b["sinif"] for b in bul], ["sir_okuma"])


from bellek import cli as cli_mod  # noqa: E402


class TestSohbetSecimi(Ortam):
    """`kur` bilinen sohbetleri numaralı listeler; seçim kullanıcınındır, liste yalnız öneridir."""

    def yonlendirici_durumu(self, veri):
        p = Path(self.td.name) / "ev" / ".local" / "state" / "telegram-yonlendirici" / "durum.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(veri), encoding="utf-8", newline="\n")
        return p

    def test_yonlendirici_mevcut_ve_eski_ayar_listelenir(self):
        self.yonlendirici_durumu({"chat_id": 111, "offset": 5})
        self.kur()
        eski = uzakonay.eski_ayar_yolu()
        eski.parent.mkdir(parents=True, exist_ok=True)
        eski.write_text(json.dumps({"sohbetler": [111, 333, True, 0, "x"]}), encoding="utf-8", newline="\n")
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}):
            liste = uzakonay.bilinen_sohbetler()
        self.assertEqual([s for s, _ in liste], [111, SOHBET, 333])
        self.assertIn("yönlendirici", liste[0][1])
        self.assertIn("eski", liste[0][1])

    def test_bozuk_ya_da_bagli_dosya_yok_sayilir(self):
        p = self.yonlendirici_durumu({"chat_id": True})
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}):
            self.assertEqual(uzakonay.bilinen_sohbetler(), [])
            gercek = Path(self.td.name) / "gercek.json"
            gercek.write_text(json.dumps({"chat_id": 999}), encoding="utf-8", newline="\n")
            p.unlink()
            p.symlink_to(gercek)
            self.assertEqual(uzakonay.bilinen_sohbetler(), [])

    def sec(self, adaylar, girdi):
        with mock.patch("builtins.input", return_value=girdi), mock.patch("builtins.print"):
            return cli_mod._uzak_onay_sohbet_sec(adaylar)

    def test_secim_kurallari(self):
        a = [(111, "y"), (222, "z")]
        self.assertEqual(self.sec(a, ""), [111])
        self.assertEqual(self.sec(a, "2"), [222])
        self.assertEqual(self.sec(a, "1, 2, 1"), [111, 222])
        self.assertEqual(self.sec(a, "987654321"), [987654321])
        self.assertEqual(self.sec(a, "-100123"), [-100123])
        self.assertEqual(self.sec(a, "3"), [3])  # listede yoksa elle yazılmış kimlik sayılır
        self.assertIsNone(self.sec(a, "abc"))
        self.assertEqual(self.sec([], "555"), [555])
        self.assertIsNone(self.sec([], ""))

    def test_kur_listeden_secer(self):
        self.yonlendirici_durumu({"chat_id": 111})
        with mock.patch.object(cli_mod, "_interactive_human", return_value=True), \
                mock.patch("builtins.input", return_value="1"), \
                mock.patch.object(uzakonay, "yonlendirici_token", return_value=TOKEN), \
                mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}), mock.patch("builtins.print"):
            self.assertEqual(cli_mod.main(["uzak-onay", "kur"]), 0)
        self.assertEqual(uzakonay.ayar()["sohbetler"], [111])
