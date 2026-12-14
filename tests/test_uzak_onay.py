"""S-139 uzak onay: Telegram'dan iki aşamalı (düğme + PIN) onay. Sahte yönlendirici = soket istemcisi."""

import json
import os
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import uzakonay, yetki

from .uzak_ortam import kur_ortam

HIZLI_KDF = {"ad": "scrypt", "n": 2 ** 10, "r": 8, "p": 1}  # testte hızlı; gerçek kurulum 2**15
PIN = "kedi-7429-mavi"
SOHBET = 424242


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi/scrypt yok")
class Ortam(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        d = Path(self.td.name)
        self.q = kur_ortam(self, d)

    def kur(self, **kw):
        return uzakonay.kur([SOHBET], PIN, kdf=HIZLI_KDF, **kw)

    def istek_dosyasi(self, bekle=3.0) -> dict:
        son = time.time() + bekle
        while time.time() < son:
            for p in self.q.glob("istek-*.json"):
                return json.loads(p.read_text(encoding="utf-8"))
            time.sleep(0.02)
        raise AssertionError("istek dosyası yok")

    def yanit(self, ist, karar="evet", pin=PIN, sohbet=SOHBET, **degis):
        m = {"surum": 1, "id": ist["id"], "ozet_sha256": ist["ozet_sha256"], "karar": karar, "sohbet": sohbet}
        if pin is not None:
            m["pin"] = pin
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


class TestKurulum(Ortam):
    def test_varsayilan_kapali(self):
        self.assertFalse(uzakonay.etkin())
        with self.assertRaises(uzakonay.UzakOnayError):
            uzakonay.Istek("b", "m")

    def test_pin_duz_metin_saklanmaz_ve_dosya_0640(self):
        self.kur()
        p = uzakonay.ayar_yolu()
        self.assertNotIn(PIN, p.read_text(encoding="utf-8"))
        self.assertEqual(p.stat().st_mode & 0o777, 0o640)
        self.assertTrue(uzakonay.etkin())

    def test_zayif_pin_ret(self):
        for pin in ("1234", "aaaaaaaaaaaa1", "ab cd efgh 1234", "123456789012", "abcdefghijkl", "kedi-7429", ""):
            with self.assertRaises(uzakonay.UzakOnayError):
                uzakonay.kur([SOHBET], pin, kdf=HIZLI_KDF)

    def test_sohbet_gerekli(self):
        with self.assertRaises(uzakonay.UzakOnayError):
            uzakonay.kur([], PIN, kdf=HIZLI_KDF)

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


class TestIstek(Ortam):
    def setUp(self):
        super().setUp()
        self.kur()

    def test_iki_asama_onay(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("başlık", "rm -rf deneme", {"komut": "x"}, timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(ist["baglam"], {"komut": "x"})
        self.assertIn("cihaz", ist)
        self.assertEqual(self.yanit(ist)["sonuc"], "onaylandi")
        t.join(5)
        self.assertIs(s["v"], True)
        self.assertFalse(Path(ist["soket"]).exists())
        self.assertEqual(list(self.q.glob("istek-*.json")), [])
        self.assertIn("onaylandi", self.denetim())

    def test_ret_pin_istemez(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(self.yanit(ist, karar="hayir", pin=None)["sonuc"], "reddedildi")
        t.join(5)
        self.assertIs(s["v"], False)
        self.assertIn("reddedildi", self.denetim())

    def test_pinsiz_evet_gecersiz(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()
            t, s = self.arka_planda(lambda: self.yanit(ist, pin=None))
            self.assertIsNone(i.isle(3))
            t.join(5)
            self.assertEqual(s["v"]["sonuc"], "gecersiz")

    def test_yanlis_pin_deneme_sayisi_sonra_yanar(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=10))
        ist = self.istek_dosyasi()
        r1 = self.yanit(ist, pin="yanlis-pin-1")
        self.assertEqual(r1, {"sonuc": "yanlis_pin", "kalan_deneme": 2})
        self.assertEqual(self.yanit(ist, pin="yanlis-pin-2")["kalan_deneme"], 1)
        self.assertEqual(self.yanit(ist, pin="yanlis-pin-3")["kalan_deneme"], 0)
        t.join(5)
        self.assertIs(s["v"], False)
        # İstek yandı: doğru PIN bile artık geçmez (soket kapalı).
        self.assertEqual(self.yanit(ist)["sonuc"], "kapandi")

    def test_baska_istege_tasima_ve_yanlis_sohbet(self):
        with uzakonay.Istek("b", "m") as i:
            ist = self.istek_dosyasi()
            for degis in ({"ozet_sha256": "0" * 64}, {"id": "a" * 32}, {"sohbet": 1}, {"sohbet": True},
                          {"surum": 2}, {"karar": "belki"}):
                t, s = self.arka_planda(lambda d=degis: self.yanit(ist, **d))
                self.assertIsNone(i.isle(3))
                t.join(5)
                self.assertEqual(s["v"]["sonuc"], "gecersiz", degis)
            self.assertIsNone(i.karar)

    def test_yeniden_oynatma_red(self):
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(self.yanit(ist)["sonuc"], "onaylandi")
        t.join(5)
        self.assertEqual(self.yanit(ist)["sonuc"], "kapandi")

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

    def test_sure_dolunca_ret(self):
        saat = [1000.0]

        def ilerle():
            saat[0] += 400
            return saat[0]
        with uzakonay.Istek("b", "m", saat=ilerle) as i:
            self.assertIsNone(i.bekle())
        self.assertIn("suresi_doldu", self.denetim())

    def test_ozet_icerige_bagli(self):
        with uzakonay.Istek("b", "komut A") as a:
            ia = self.istek_dosyasi()
            a.kapat()
        with uzakonay.Istek("b", "komut B") as b:
            ib = self.istek_dosyasi()
            self.assertNotEqual(ia["ozet_sha256"], ib["ozet_sha256"])
            self.assertEqual(b.ozet, ib["ozet_sha256"])
            icerik = {k: ib[k] for k in ("surum", "id", "baslik", "metin", "baglam", "cihaz", "olusturma", "bitis")}
            self.assertEqual(uzakonay.ozet_hesapla(icerik), ib["ozet_sha256"])

    def test_kilit_bes_hata(self):
        for _ in range(2):
            t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=10))
            ist = self.istek_dosyasi()
            for n in range(3):
                r = self.yanit(ist, pin=f"yanlis-{n}-xyz")
                if r["sonuc"] == "kilitli":
                    break
            t.join(5)
        self.assertTrue(uzakonay.kilitli_mi())
        t, s = self.arka_planda(lambda: uzakonay.sor("b", "m", timeout=5))
        ist = self.istek_dosyasi()
        self.assertEqual(self.yanit(ist)["sonuc"], "kilitli")  # doğru PIN bile kilitliyken geçmez
        t.join(5)
        self.assertIs(s["v"], False)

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

    def test_yalniz_uzak_kanal(self):
        with mock.patch.object(yetki, "_human_tty", return_value=False):
            t, s = self.arka_planda(lambda: yetki.ask_consent("b", "metin", timeout=5, baglam={"tur": "yetki"}))
            ist = self.istek_dosyasi()
            self.assertEqual(ist["baglam"], {"tur": "yetki"})
            self.yanit(ist)
            t.join(8)
        self.assertIs(s["v"], True)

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
            self.yanit(ist, karar="hayir", pin=None)
            t.join(8)
        self.assertIs(s["v"], False)
        self.assertEqual(kapandi, [1])

    def test_sure_dolarsa_ret(self):
        with mock.patch.object(yetki, "_human_tty", return_value=False), \
                mock.patch.object(yetki, "ONAY_TIMEOUT", 1):
            self.assertFalse(yetki.ask_consent("b", "m", timeout=1))


if __name__ == "__main__":
    unittest.main()


from .test_secret_commit import put, tracked  # noqa: E402
from .test_guard import run_cli  # noqa: E402
from .test_vcs import VcsCase  # noqa: E402


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi/scrypt yok")
class TestCommitOnaylaIkiAsama(VcsCase):
    """Telegram düğmesi (1. aşama) uzak onay açıksa yetmez: özet + PIN (2. aşama) istenir."""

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
        uzakonay.kur([SOHBET], PIN, kdf=HIZLI_KDF)

    def _calistir(self, karar, pin=PIN):
        def yanitlayici():
            son = time.time() + 5
            while time.time() < son:
                for p in self.q.glob("istek-*.json"):
                    ist = json.loads(p.read_text(encoding="utf-8"))
                    self.assertIn(".env", ist["metin"])
                    self.assertEqual(ist["baglam"]["yollar"], [".env"])
                    m = {"surum": 1, "id": ist["id"], "ozet_sha256": ist["ozet_sha256"], "karar": karar,
                         "sohbet": SOHBET, "pin": pin}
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

    def test_pin_ile_onay(self):
        put(self.root, ".env", "X=1\n")
        rc, y = self._calistir("evet")
        self.assertEqual(y["sonuc"], "onaylandi")
        self.assertEqual(rc, 0)
        self.assertIn(".env", tracked(self.root))

    def test_ret_commit_etmez(self):
        put(self.root, ".env", "X=1\n")
        rc, y = self._calistir("hayir", pin=None)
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
        # `unshare -rm` içinde /etc örtülüp ayar gizlenebilir: dosyanın görünmemesi "kurulu değil" demek değildir.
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
                mock.patch("getpass.getpass", return_value=PIN), \
                mock.patch.object(uzakonay, "KDF", HIZLI_KDF), \
                mock.patch.dict(os.environ, {"XDG_STATE_HOME": ""}), mock.patch("builtins.print"):
            self.assertEqual(cli_mod.main(["uzak-onay", "kur"]), 0)
        self.assertEqual(uzakonay.ayar()["sohbetler"], [111])
