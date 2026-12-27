"""S-197 uydu onayı: uydudaki istek terminalden ya da ana cihazın Telegram sohbetinden; ilk gelen geçer.

Ağ ve SSH yok: iki "cihaz" aynı süreçte ayrı dizinlerdir, aracı uyduyla SSH yerine borular
üzerinden, `dinle` iş parçacığıyla konuşur. İmzalar gerçek ssh-keygen ile atılır ve doğrulanır."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import kutu, uyduonay, uzakonay, yetki

from .uzak_ortam import TOKEN, dokum_kapatma, kur_ortam

SOHBET = 424242
CID, CID2 = "c-aaaaaaaa", "c-bbbbbbbb"
PIN = {"tur": "cihaz", "duzey": "pin", "komut": "is izin bellek"}


class SahteSurec:
    """`Role`ün gördüğü SSH süreci: uydudaki `dinle`ye borularla bağlı."""

    def __init__(self, uydu_ayari):
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        self.stdin, self.stdout = os.fdopen(w1, "wb"), os.fdopen(r2, "rb")
        cikis = os.fdopen(w2, "w", encoding="utf-8")

        def yaz(m):
            cikis.write(json.dumps(m) + "\n")
            cikis.flush()

        def calis():
            try:
                uyduonay.dinle(r1, yaz, aralik=0.02)
            except (BrokenPipeError, ValueError):
                pass
            finally:
                os.close(r1)
                with contextlib.suppress(OSError):
                    cikis.close()
        self.t = threading.Thread(target=calis, daemon=True)
        self.t.start()

    def terminate(self):
        pass

    def wait(self, _=None):
        self.t.join(5)
        return 0


@unittest.skipUnless(uzakonay.destekleniyor() and shutil.which("ssh-keygen"), "Unix soketi ya da ssh-keygen yok")
class Ortam(unittest.TestCase):
    """Ana cihazın Telegram ayarı `ayar()`, uydununki `uyduonay.ayar()` olarak sürer; kuyruk dizini ortaktır."""

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = Path(td.name)
        e = mock.patch.dict(os.environ)
        e.start()
        self.addCleanup(e.stop)
        os.environ.pop("BELLEK_UZAK_ONAY", None)  # test paketi kapatır
        self.q = kur_ortam(self, self.d)
        dokum_kapatma(self)
        uzakonay.kur([SOHBET], TOKEN)
        self.acik = uyduonay.anahtar_olustur()
        self.ana = uzakonay.ayar()
        self.uydu_ayari = {"surum": 3, "etkin": True, "tur": "uydu", "cihaz": CID, "ad": "uydu-1", "anahtar": self.acik,
                           "omur_sn": 600}
        m = mock.patch.object(uyduonay, "ayar", lambda: self.uydu_ayari)
        m.start()
        self.addCleanup(m.stop)
        self.kayit = {"cihaz": CID, "ad": "uydu-1", "ssh": "u@uydu.example", "kimlik": "/k", "bellek": "/b"}

    def istek(self, metin="komut izni açılsın", baglam=None, **kw):
        i = uyduonay.UyduIstek("bellek — komut izni", metin, baglam or PIN, komut="bellek is izin bellek --gonderen ana",
                               dizin="/kasa", **kw)
        self.addCleanup(i.kapat)
        return i

    def imzali(self, i, karar="evet", cihaz=CID, ozet=None, iid=None):
        imza = uyduonay._imzala(cihaz, iid or i.id, ozet or i.ozet, karar)
        return {"surum": 3, "id": i.id, "karar": karar, "imza": imza}

    def ver(self, i, m):
        return i._degerlendir(m)[0]

    def role(self, kayit=None):
        r = uyduonay.Role(kayit or self.kayit)
        with contextlib.suppress(AttributeError):
            r._de = lambda *a: self.gunluk.append(" ".join(map(str, a)))
        self.gunluk = []
        m = mock.patch.object(uyduonay, "_popen", lambda *a, **k: SahteSurec(self.uydu_ayari))
        m.start()
        self.sonuc = {}
        t = threading.Thread(target=lambda: self.sonuc.setdefault("v", r.baglan()), daemon=True)

        def bitir():
            r.dur.set()
            t.join(5)
            m.stop()
        self.addCleanup(bitir)
        t.start()
        return r

    def bekle(self, kosul, sn=8.0):
        son = time.time() + sn
        while time.time() < son:
            v = kosul()
            if v:
                return v
            time.sleep(0.02)
        raise AssertionError("zaman doldu")

    def yerel(self):
        """Ana cihazın sohbete sorduğu istek dosyası."""
        def bul():
            for p in self.q.glob("istek-*.json"):
                with contextlib.suppress(OSError, ValueError):
                    v = json.loads(p.read_text(encoding="utf-8"))
                    if "cihaz_id" not in v and any(v["id"] in cb for x in self.tg.mesajlar for _, cb in x["dugmeler"]):
                        return v
        return self.bekle(bul)

    def bas(self, v, tur="e", kod=None):
        m = {"surum": 2, "id": v["id"], "karar": "hayir" if tur == "h" else "evet", "anahtar": self.tg.anahtar(v["id"], tur),
             "sohbet": SOHBET}
        if kod is not None:
            m.update(karar="kod", kod=kod)
        return uzakonay.yanit_gonder(v["soket"], m)

    def son_kod(self):
        return self.bekle(lambda: next((x["metin"].split("Onay kodu: ")[1][:4] for x in reversed(self.tg.mesajlar)
                                        if "Onay kodu: " in x["metin"]), None))

    def arka(self, i):
        out = {}
        t = threading.Thread(target=lambda: out.setdefault("v", i.bekle(15)), daemon=True)
        t.start()
        self.addCleanup(t.join, 5)
        return t, out


class TestImza(Ortam):
    def test_dogru_karar_bir_kez_gecer(self):
        i = self.istek()
        m = self.imzali(i)
        t, out = self.arka(i)
        self.assertEqual(uzakonay.yanit_gonder(i.soket_yolu, m)["sonuc"], "onaylandi")
        t.join(5)
        self.assertIs(out["v"], True)
        self.assertEqual(uzakonay.yanit_gonder(i.soket_yolu, m)["sonuc"], "kapandi")  # tekrar: aynı istek
        self.assertEqual(self.ver(i, m), "kapandi")

    def test_tekrar_baska_istekte_gecmez(self):
        a, b = self.istek(), self.istek()
        m = self.imzali(a)
        self.assertEqual(self.ver(b, m), "gecersiz")
        self.assertEqual(self.ver(b, {**m, "id": b.id}), "gecersiz")

    def test_sahte(self):
        i = self.istek()
        m = self.imzali(i)
        for bozuk in ({"imza": None}, {"imza": ""}, {"imza": "x"}, {"imza": m["imza"].replace("A", "B", 5)}, {"surum": 2},
                      {"karar": "kod"}, {"karar": True}):
            self.assertEqual(self.ver(i, {**m, **bozuk}), "gecersiz", bozuk)
        for cop in (None, [], "evet"):
            self.assertEqual(self.ver(i, cop), "gecersiz")
        self.assertIsNone(i.karar)

    def test_baska_anahtarin_imzasi(self):
        i = self.istek()
        with mock.patch.object(uyduonay, "anahtar_yolu", lambda: self.d / "saldirgan"):
            uyduonay.anahtar_olustur()
            m = self.imzali(i)
        self.assertIn("SSH SIGNATURE", m["imza"])
        self.assertEqual(self.ver(i, m), "gecersiz")

    def test_baska_amacla_atilmis_imza(self):
        i = self.istek()
        with mock.patch.object(uyduonay, "AMAC", "git"):
            m = self.imzali(i)
        self.assertEqual(self.ver(i, m), "gecersiz")

    def test_ret_imzasi_onaya_cevrilemez(self):
        i = self.istek()
        self.assertEqual(self.ver(i, {**self.imzali(i, "hayir"), "karar": "evet"}), "gecersiz")
        self.assertEqual(self.ver(i, self.imzali(i, "hayir")), "reddedildi")

    def test_yanlis_cihaz(self):
        i = self.istek()
        self.assertEqual(self.ver(i, self.imzali(i, cihaz=CID2)), "gecersiz")

    def test_suresi_gecmis(self):
        t = [1000.0]
        i = self.istek(saat=lambda: t[0])
        m = self.imzali(i)
        t[0] += 601
        self.assertEqual(self.ver(i, m), "suresi_doldu")
        self.assertIsNone(i.bekle(1))

    def test_degistirilmis_komut(self):
        i = self.istek()
        v = {**i.icerik, "komut": "bellek durum"}
        self.assertEqual(self.ver(i, self.imzali(i, ozet=uzakonay.ozet_hesapla(v))), "gecersiz")

    def test_alindi_onay_degildir(self):
        i = self.istek()
        self.assertEqual(self.ver(i, {"surum": 3, "id": i.id, "karar": "alindi"}), "alindi")
        self.assertTrue(i.ulasti)
        self.assertIsNone(i.karar)


class TestAyar(Ortam):
    def oku(self, **degis):
        v = {k: x for k, x in {**self.uydu_ayari, **degis}.items() if x is not None}
        with mock.patch.object(uzakonay, "_guvenilir_oku", lambda: json.dumps(v).encode()):
            return AYAR()

    def test_gecerli_ve_bozuk(self):
        self.assertEqual(self.oku()["cihaz"], CID)
        for b in ({"surum": 2}, {"etkin": 1}, {"tur": None}, {"cihaz": "../x"}, {"ad": "a\nb"}, {"anahtar": "ssh-rsa AAAA"},
                  {"anahtar": self.acik + '\nx ssh-ed25519 AAAA'}):
            self.assertIsNone(self.oku(**b), b)

    def test_uydu_ayari_telegram_ayari_sayilmaz(self):
        with mock.patch.object(uzakonay, "_guvenilir_oku", lambda: json.dumps(self.uydu_ayari).encode()):
            self.assertIsNone(uzakonay.ayar())
            self.assertTrue(uzakonay.etkin())
            d = uzakonay.durum()
        self.assertFalse(d["guvenilmez"])
        self.assertEqual(d["uydu"]["ad"], "uydu-1")

    def test_kur_sir_yazmaz(self):
        with mock.patch.object(uyduonay, "ayar", AYAR):
            uyduonay.kur(self.acik + " yorum", CID, "uydu-1")
            ham = Path(uzakonay.AYAR_YOLU).read_text(encoding="utf-8")
            self.assertNotIn(TOKEN, ham)
            self.assertNotIn("PRIVATE", ham)
            with self.assertRaises(uzakonay.UzakOnayError):
                uyduonay.kur("ssh-ed25519 kisa", CID, "uydu-1")

    def test_uydu_kaydi(self):
        for b in ({"ssh": "-oProxyCommand=x@y"}, {"ssh": "u@h;id"}, {"kimlik": "goreli"}, {"cihaz": "x"}, {"bellek": "/a\nb"}):
            with self.assertRaises(uzakonay.UzakOnayError):
                uyduonay.uydu_yaz({**self.kayit, **b})
        uyduonay.uydu_yaz(self.kayit)
        uyduonay.uydu_yaz({**self.kayit, "ssh": "u@yeni.example"})
        self.assertEqual([u["ssh"] for u in uyduonay.uydular()], ["u@yeni.example"])
        self.assertTrue(uyduonay.uydu_sil("uydu-1"))
        self.assertEqual(uyduonay.anahtar_yolu().stat().st_mode & 0o777, 0o600)


class TestKapi(unittest.TestCase):
    def test_ajan_imza_anahtarini_kullanamaz(self):
        from bellek import kabuksinif
        k = "~/.config/bellek/uydu-onay/"
        for s in (f"ssh-keygen -Y sign -f {k}id_ed25519 -n x v", f"cat {k}id_ed25519", f"cp {k}* /tmp/", f"cat {k}id_*"):
            (b,) = [x for x in kabuksinif.evaluate(s, "/") if x["sinif"] == "sir_sizdirma"]
            self.assertTrue(kabuksinif.zorla(Path("/"), b), s)
            self.assertIn("uydu-onay", kabuksinif.deny_text(b))
        for s in (f"cat {k}id_ed25519.pub", f"ls {k}", f"cat {k}uydular.json"):
            self.assertEqual(kabuksinif.evaluate(s, "/"), [], s)


class TestUctanUca(Ortam):
    def test_telegramdan_kodla_onay(self):
        i = self.istek()
        t, out = self.arka(i)
        self.role()
        v = self.yerel()
        soru = next(x["metin"] for x in self.tg.mesajlar if x["dugmeler"])
        self.assertIn("uydu-1", soru)
        self.assertIn("bellek is izin bellek --gonderen ana", soru)
        self.bekle(lambda: i.ulasti)
        self.assertEqual(v["seviye"], "kod")
        self.assertEqual(self.bas(v)["sonuc"], "kod_gonderildi")  # düğme tek başına onay değildir
        self.assertNotIn("v", out)
        self.assertEqual(self.bas(v, kod=self.son_kod())["sonuc"], "onaylandi")
        t.join(8)
        self.assertIs(out["v"], True)
        self.bekle(lambda: any("doğruladı" in x["metin"] for x in self.tg.duzenlemeler))
        self.assertEqual(list(self.q.glob("istek-*.json")), [])
        hepsi = "".join(p.read_text(encoding="utf-8", errors="replace") for p in self.q.iterdir() if p.is_file())
        self.assertNotIn("SSH SIGNATURE", hepsi)
        self.assertNotIn(TOKEN, hepsi)

    def test_telegramdan_ret(self):
        i = self.istek(baglam={"tur": "cihaz", "duzey": "dugme"})
        t, out = self.arka(i)
        self.role()
        self.assertEqual(self.bas(self.yerel(), "h")["sonuc"], "reddedildi")
        t.join(8)
        self.assertIs(out["v"], False)

    def test_terminal_once_gelirse_telegram_kapanir(self):
        i = self.istek()
        t, _ = self.arka(i)
        self.role()
        v = self.yerel()
        i.kapat("ekrandan_yanitlandi")
        self.bekle(lambda: any("ekranından yanıtlandı" in x["metin"] for x in self.tg.duzenlemeler))
        self.assertEqual(self.bas(v)["sonuc"], "kapandi")

    def test_onay_gec_kalirsa_soylenir(self):
        """Terminal yanıtı ile Telegram onayı yarışırsa: uydu kabul etmez, kullanıcıya "onaylandı" denip bırakılmaz."""
        i = self.istek(baglam={"tur": "cihaz", "duzey": "dugme"})
        self.arka(i)
        self.role()
        with mock.patch.object(uzakonay, "yanit_gonder", side_effect=_araya_gir(i, uzakonay.yanit_gonder)):
            v = self.yerel()
            self.assertEqual(self.bas(v)["sonuc"], "onaylandi")
            self.bekle(lambda: any("geçmedi" in x["metin"] for x in self.tg.mesajlar))
        self.assertIsNone(i.karar)

    def test_kuyruk_dosyasi_degistirilirse_sorulmaz(self):
        i = self.istek()
        v = json.loads(i.dosya.read_text(encoding="utf-8"))
        v["komut"] = "bellek durum"
        i.dosya.write_text(json.dumps(v), encoding="utf-8", newline="")
        self.role()
        self.bekle(lambda: any("özeti" in x for x in self.gunluk))
        self.assertEqual(self.tg.mesajlar, [])

    def test_kuyruk_ozetiyle_degistirilirse_onay_gecmez(self):
        i = self.istek(baglam={"tur": "cihaz", "duzey": "dugme"})
        v = json.loads(i.dosya.read_text(encoding="utf-8"))
        v["komut"] = "bellek durum"
        v["ozet_sha256"] = uzakonay.ozet_hesapla({k: v[k] for k in uyduonay._ALANLAR})
        i.dosya.write_text(json.dumps(v), encoding="utf-8", newline="")
        t, out = self.arka(i)
        self.role()
        self.bas(self.yerel())
        self.bekle(lambda: any("geçmedi" in x["metin"] for x in self.tg.mesajlar))
        self.assertIsNone(i.karar)
        self.assertNotIn("v", out)

    def test_beklenmeyen_cihaz_baglantisi(self):
        self.istek()
        self.role({**self.kayit, "cihaz": CID2})
        self.bekle(lambda: "v" in self.sonuc)
        self.assertFalse(self.sonuc["v"])
        self.assertEqual(self.tg.mesajlar, [])

    def test_seviye_dusurulemez(self):
        i = self.istek()
        v = {**i.icerik, "seviye": "dugme"}
        v["ozet_sha256"] = uzakonay.ozet_hesapla(v)
        r = uyduonay.Role(self.kayit)
        r._yolla = lambda m: True
        r._sor({"istek": v, "kalan_sn": 60})
        (yerel, _), = r.acik.values()
        self.addCleanup(yerel.kapat)
        self.assertEqual(yerel.seviye, "kod")

    def test_olu_surecin_istegi_ve_mesaj_yagmuru(self):
        i = self.istek()
        i.sock.close()  # pencere kapatıldı: dosya geride kaldı
        if Path("/proc/net/unix").exists():
            self.assertEqual(uyduonay._bekleyen_istekler(), {})
        for _ in range(5):
            self.istek()
        self.role()
        self.bekle(lambda: any("açık sorusu" in x for x in self.gunluk))
        self.assertEqual(sum(bool(x["dugmeler"]) for x in self.tg.mesajlar), uyduonay.ACIK_ISTEK_AZAMI)

    def test_baglanti_kopunca_onay_yok(self):
        i = self.istek()
        r = self.role()
        self.yerel()
        r.dur.set()
        self.bekle(lambda: any("bağlantısı kapandı" in x["metin"] for x in self.tg.duzenlemeler))
        self.assertIsNone(i.karar)


def _araya_gir(i, asil):
    def f(soket, m, *a):
        if soket == i.soket_yolu and m.get("karar") == "evet":
            i.kapat("ekrandan_yanitlandi")
        return asil(soket, m, *a)
    return f


class KutuSureci:
    """SSH yerine kasa kutusu: ana ve uydu ayrı durum dizinleri; pompa imzalı kutunun taşıdığını taşır (S-198)."""

    def __init__(self, d, gecikme=0.0):
        self.ana, self.uydu, self.gecikme = d / "k-ana", d / "k-uydu", gecikme
        r1, w1 = os.pipe()
        r2, w2 = os.pipe()
        self.stdin, self.stdout = os.fdopen(w1, "wb"), os.fdopen(r2, "rb")
        self.dur = threading.Event()
        with kutu.degistir(self.uydu) as v:
            v["esler"]["c-anaanaan"] = {}

        def yaz(m):
            os.write(w2, (json.dumps(m) + "\n").encode())

        def tasi(a, b, cid):
            v = kutu.durum_oku(a)
            kutu._json_yaz(kutu._es_yolu(b, cid), {"cihaz": cid, **{x: v[x] for x in kutu._BOLUMLER}})

        def pompa():
            while not self.dur.wait(self.gecikme or 0.02):
                tasi(self.ana, self.uydu, "c-anaanaan")
                kutu.onaylari_esle(self.uydu)
                tasi(self.uydu, self.ana, CID)

        def kopru():
            try:
                kutu.onay_koprusu(self.ana, CID, r1, yaz, aralik=0.02)
            except BrokenPipeError:
                pass
            finally:
                os.close(r1)
                os.close(w2)
        self.t = [threading.Thread(target=f, daemon=True) for f in (pompa, kopru)]
        for t in self.t:
            t.start()

    def terminate(self):
        self.dur.set()

    def wait(self, _=None):
        self.dur.set()
        for t in self.t:
            t.join(5)
        return 0


class TestKutudan(Ortam):
    def role(self, gecikme=0.0):
        os.environ["XDG_STATE_HOME"] = str(self.d / "durum")
        self.surec = KutuSureci(self.d, gecikme)
        with mock.patch.dict(globals(), {"SahteSurec": lambda _: self.surec}):
            r = super().role({**self.kayit, "ssh": "kasa"})
            self.bekle(lambda: r.p)
        return r

    def test_kayit_ve_komut(self):
        k = uyduonay.uydu_dogrula({"cihaz": CID, "ad": "uydu-1", "ssh": "kasa", "bellek": "/b"})
        self.assertEqual(uyduonay.Role(k).komut, ["/b", "kutu", "onay-koprusu", CID])

    def test_kodla_onay_ssh_siz(self):
        i = self.istek()
        t, out = self.arka(i)
        self.role(gecikme=0.4)
        v = self.yerel()
        self.assertEqual(self.bas(v)["sonuc"], "kod_gonderildi")
        self.assertEqual(self.bas(v, kod=self.son_kod())["sonuc"], "onaylandi")
        t.join(10)
        self.assertIs(out["v"], True)
        self.bekle(lambda: any("doğruladı" in x["metin"] for x in self.tg.duzenlemeler))
        # Sonuçlanan istek ve kararı kutuda kalmaz.
        self.bekle(lambda: not kutu.durum_oku(self.surec.uydu)["onay"])

    def test_ret(self):
        i = self.istek(baglam={"tur": "cihaz", "duzey": "dugme"})
        t, out = self.arka(i)
        self.role()
        self.assertEqual(self.bas(self.yerel(), "h")["sonuc"], "reddedildi")
        t.join(8)
        self.assertIs(out["v"], False)

    def test_kutuya_konan_sahte_karar_gecmez(self):
        i = self.istek(baglam={"tur": "cihaz", "duzey": "dugme"})
        t, out = self.arka(i)
        self.role()
        self.yerel()
        with kutu.degistir(self.surec.ana) as d:
            d["karar"][i.id] = {"surum": 3, "id": i.id, "karar": "evet", "imza": "x", "kime": CID}
        self.bekle(lambda: kutu.durum_oku(self.surec.uydu)["onay_sonuc"].get(i.id))
        self.assertEqual(kutu.durum_oku(self.surec.uydu)["onay_sonuc"][i.id]["sonuc"], "gecersiz")
        self.assertIsNone(i.karar)

    def test_sir_tasiyan_istek_depoya_yazilmaz(self):
        self.istek(metin="anahtar ghp_" + "a1B2" * 9)
        self.role()
        time.sleep(0.5)
        self.assertEqual(kutu.durum_oku(self.surec.uydu)["onay"], {})
        self.assertEqual(self.tg.mesajlar, [])


class TestSoru(Ortam):
    """`yetki.ask_consent`: uyduda terminal ve Telegram yan yana."""

    def setUp(self):
        super().setUp()
        m = mock.patch.object(uzakonay, "ayar", lambda: None)  # burası uydu: Telegram ayarı yok
        m.start()
        self.addCleanup(m.stop)

    def istek_bul(self):
        def bul():
            for p in self.q.glob("istek-*.json"):
                with contextlib.suppress(OSError, ValueError):
                    return json.loads(p.read_text(encoding="utf-8"))
        return self.bekle(bul)

    def sor(self, tty, okunan=None):
        out = {}
        r, w = os.pipe()
        giris = os.fdopen(r, "r", encoding="utf-8")
        cikis = io.StringIO()

        def calis():
            try:
                with mock.patch.object(yetki, "_human_tty", lambda: tty), mock.patch.object(sys, "stdin", giris), \
                        mock.patch.object(sys, "stdout", cikis):
                    out["v"] = yetki.ask_consent("bellek — komut izni", "izin açılsın. Onaylıyor musunuz?", timeout=15, baglam=PIN)
            except yetki.YetkiError as e:
                out["v"] = e
        t = threading.Thread(target=calis, daemon=True)
        t.start()
        self.addCleanup(giris.close)
        self.addCleanup(os.close, w)
        self.addCleanup(t.join, 5)
        return t, out, w, cikis

    def karar(self, v, k="evet"):
        imza = uyduonay._imzala(CID, v["id"], v["ozet_sha256"], k)
        return uzakonay.yanit_gonder(v["soket"], {"surum": 3, "id": v["id"], "karar": k, "imza": imza})["sonuc"]

    def test_terminalde_beklerken_telegram(self):
        t, out, _, _ = self.sor(True)
        self.assertEqual(self.karar(self.istek_bul()), "onaylandi")
        t.join(5)
        self.assertIs(out["v"], True)

    def test_terminal_kodu_aynen_calisir_ve_oteki_kapanir(self):
        t, out, w, cikis = self.sor(True)
        v = self.istek_bul()
        kod = self.bekle(lambda: "Onay kodu" in cikis.getvalue() and cikis.getvalue().split(": ")[1][:4])
        os.write(w, f"{kod}\n".encode())
        t.join(5)
        self.assertIs(out["v"], True)
        self.assertEqual(self.karar(v), "kapandi")

    def test_terminal_yok_araci_yok_acik_hata(self):
        with mock.patch.object(uyduonay.UyduIstek, "ulasma_bekle", lambda self, sn=0: False):
            t, out, _, _ = self.sor(False)
            t.join(5)
        self.assertIsInstance(out["v"], yetki.YetkiError)

    def test_terminal_yok_telegramdan(self):
        t, out, _, _ = self.sor(False)
        v = self.istek_bul()
        uzakonay.yanit_gonder(v["soket"], {"surum": 3, "id": v["id"], "karar": "alindi"})
        self.assertEqual(self.karar(v), "onaylandi")
        t.join(5)
        self.assertIs(out["v"], True)

    def test_komut_gizli_bilgi_tasimaz(self):
        gizli = "ghp_" + "a1B2c3D4e5" * 3 + "a1B2c3"
        with mock.patch.object(sys, "argv", ["bellek", "write", "--text", gizli]):
            self.assertNotIn(gizli, uyduonay.surec_komutu())


AYAR = uyduonay.ayar

if __name__ == "__main__":
    unittest.main()
