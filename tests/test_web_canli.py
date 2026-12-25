"""Canlı web izleme (`web_canli`, `web_izle`, `bellek web izle`) güvenlik, dayanıklılık ve eşdeğerlik testleri."""

import contextlib
import http.client
import io
import json
import os
import re
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli
from bellek.commands import web as cmd_web_mod
from bellek.hosts import devir, web_canli, web_gorev, web_izle, zamanla_kosu as K

from .test_web_gorev import BITTI, KOK, SITE, SahteTarayici, Sayfa, j, oge, onay_kilidi

JPEG_A = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00A\xff\xd9"
JPEG_B = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00B\xff\xd9"


class CanliSahteTarayici(SahteTarayici):
    """`canli_baslat`/`canli_durdur`/`canli_kare` destekli sahte tarayıcı."""

    def __init__(self, sayfalar=None, *, ag_kafesi: bool = True, engellenen=None):
        super().__init__(sayfalar)
        self.ag_kafesi = ag_kafesi
        self.engellenen = list(engellenen or [])
        self.baslat_say = 0
        self.durdur_say = 0
        self.akis_acik = False
        self._kare: tuple[int, bytes] | None = None
        self.baslatildi = threading.Event()
        self.durduruldu = threading.Event()

    def canli_baslat(self) -> bool:
        self.baslat_say += 1
        if not self.ag_kafesi:
            return False
        self.akis_acik = True
        self.durduruldu.clear()
        self.baslatildi.set()
        return True

    def canli_durdur(self) -> None:
        self.durdur_say += 1
        self.akis_acik = False
        self.durduruldu.set()

    def canli_kare(self):
        return self._kare

    def kare_koy(self, sira: int, bayt: bytes) -> None:
        self._kare = (sira, bayt)


def _ham_http(port: int, yontem: str, yol: str, *, basliklar: dict[str, str] | None = None,
              host: str | None = None) -> tuple[int, dict[str, str], bytes]:
    """Host/Origin/yöntem denetimleri için ham HTTP/1.1 isteği."""
    s = socket.create_connection(("127.0.0.1", port), timeout=5.0)
    try:
        satirlar = [f"{yontem} {yol} HTTP/1.1"]
        if host is not None:
            satirlar.append(f"Host: {host}")
        else:
            satirlar.append(f"Host: 127.0.0.1:{port}")
        for k, v in (basliklar or {}).items():
            satirlar.append(f"{k}: {v}")
        satirlar.append("Connection: close")
        s.sendall(("\r\n".join(satirlar) + "\r\n\r\n").encode("latin-1"))
        veri = bytearray()
        while True:
            p = s.recv(65536)
            if not p:
                break
            veri.extend(p)
        bas, _, govde = bytes(veri).partition(b"\r\n\r\n")
        bas_satirlar = bas.decode("latin-1").split("\r\n")
        kod = int(bas_satirlar[0].split(" ")[1])
        hdrs: dict[str, str] = {}
        for ln in bas_satirlar[1:]:
            if ":" in ln:
                k, _, v = ln.partition(":")
                hdrs[k.strip().lower()] = v.strip()
        return kod, hdrs, govde
    finally:
        s.close()


def _giris_cerez(srv: web_izle.IzleSunucu) -> str:
    yol = srv.giris_adresi.split(f"127.0.0.1:{srv.port}", 1)[1]
    kod, hdrs, _ = _ham_http(srv.port, "GET", yol, basliklar={"Sec-Fetch-Site": "none"})
    assert kod == 303, (kod, hdrs)
    return hdrs["set-cookie"].split(";", 1)[0]


@unittest.skipUnless(web_canli.destekleniyor(), "AF_UNIX gerekli")
class WebCanliGuvenlikTesti(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="bc-")
        self.addCleanup(self.td.cleanup)
        self.dizin = Path(self.td.name) / "w"
        self.dizin.mkdir(mode=0o700)

    def test_soket_izinleri_yetkisiz_uid_ve_olu_soket_temizligi(self):
        # Ölü soket oluştur
        olu = self.dizin / "dead0001.sock"
        s_olu = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s_olu.bind(str(olu))
        s_olu.close()
        self.assertTrue(olu.exists())

        t = CanliSahteTarayici()
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku",
                                  dizin=self.dizin, kapatma_gecikme=0.1)
        self.assertTrue(c.baslat())
        self.addCleanup(c.kapat)

        # Ölü soket temizlenmiş, dizin 0700, canlı soket 0600 olmalı
        self.assertFalse(olu.exists())
        self.assertEqual(self.dizin.stat().st_mode & 0o777, 0o700)
        self.assertIsNotNone(c.yol)
        self.assertEqual(c.yol.stat().st_mode & 0o777, 0o600)

        # Yetkisiz uid (SO_PEERCRED uyuşmuyor) -> 0 baytla hemen kapanır
        with mock.patch.object(web_canli, "peer_uid", return_value=os.getuid() + 1):
            self.assertIsNone(web_canli.oku_durum(c.yol))

        # Aynı uid -> kayıt döner ve akış açılmamıştır (durum sorgusu stream başlatmaz)
        d = web_canli.oku_durum(c.yol)
        self.assertIsNotNone(d)
        self.assertEqual(d["kayit"]["is_adi"], "tek seferlik")
        self.assertEqual(t.baslat_say, 0)

    def test_sembolik_bag_izlenmez(self):
        hedef = Path(self.td.name) / "gercek"
        hedef.mkdir(mode=0o700)
        bag = Path(self.td.name) / "bag"
        os.symlink(hedef, bag)
        t = CanliSahteTarayici()
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku", dizin=bag)
        self.assertFalse(c.baslat())
        self.assertEqual(list(hedef.iterdir()), [])

        # Klasör içindeki sembolik bağ soket de atlanır ve silinmez
        bag_sok = self.dizin / "abcdef12.sock"
        os.symlink("/nonexistent/x", bag_sok)
        self.assertEqual(web_canli.listele(self.dizin), [])
        self.assertTrue(bag_sok.is_symlink())

    def test_yavas_ve_kopan_izleyici_kosuyu_bozmaz_ve_akis_kapanir(self):
        t = CanliSahteTarayici()
        t.kare_koy(1, JPEG_A)
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku",
                                  dizin=self.dizin, kapatma_gecikme=0.15)
        self.assertTrue(c.baslat())
        self.addCleanup(c.kapat)

        # Yavaş / hiç okumayan izleyici + normal izleyici
        yavas = web_canli.abone_baglan(c.kosu_no, dizin=self.dizin)
        self.assertTrue(t.baslatildi.wait(2.0))
        self.assertTrue(t.akis_acik)

        # Hemen kopsa da koşu bozulmaz ve 5 sn içinde (burada ~0.15 sn) akış durur
        t0 = time.monotonic()
        yavas.close()
        self.assertTrue(t.durduruldu.wait(2.0))
        self.assertLess(time.monotonic() - t0, 5.0)
        self.assertFalse(t.akis_acik)
        # Koşu olay yazmaya sorunsuz devam eder
        c.olay("sayfa", "Sonraki sayfa", url=KOK)
        d = web_canli.oku_durum(c.yol)
        self.assertEqual(d["olaylar"][-1]["ozet"], "Sonraki sayfa")

    def test_acma_surerken_ayrilan_izleyici_akisi_acik_birakmaz(self):
        t = CanliSahteTarayici()
        asil, basladi, birak = t.canli_baslat, threading.Event(), threading.Event()

        def yavas():
            basladi.set()
            birak.wait(5)
            return asil()
        t.canli_baslat = yavas
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=["ornek.com"], yetki="oku", kapatma_gecikme=0.05)
        c._izleyici_ekle()
        self.assertTrue(basladi.wait(3))
        c._izleyici_cikar()
        birak.set()
        self.assertTrue(t.durduruldu.wait(3), "akış açık kaldı")
        self.assertFalse(t.akis_acik)
        c.kapat()

    def test_olay_siniri_200_diske_yazilmaz_ve_metin_temizlenir(self):
        t = CanliSahteTarayici()
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku", dizin=self.dizin)
        self.assertTrue(c.baslat())
        self.addCleanup(c.kapat)
        for i in range(250):
            c.olay("oku", f"Adım {i}\nSahte\x1b[31m\u202e", url=KOK)
        d = web_canli.oku_durum(c.yol)
        self.assertEqual(len(d["olaylar"]), 200)
        self.assertEqual(d["olaylar"][0]["no"], 51)
        self.assertEqual(d["olaylar"][-1]["no"], 250)
        self.assertNotIn("\n", d["olaylar"][-1]["ozet"])
        self.assertNotIn("\u202e", d["olaylar"][-1]["ozet"])
        # Dizin altında yalnız tek `.sock` dosyası var; diske olay dosyası yazılmadı
        self.assertEqual([p.name for p in self.dizin.iterdir()], [f"{c.kosu_no}.sock"])


@unittest.skipUnless(web_canli.destekleniyor(), "AF_UNIX gerekli")
class WebIzleHttpGuvenlikTesti(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(prefix="bi-")
        self.addCleanup(self.td.cleanup)
        self.dizin = Path(self.td.name) / "w"
        self.dizin.mkdir(mode=0o700)

    def test_belirtec_cerez_host_origin_sec_fetch_post_ve_basliklar(self):
        srv = web_izle.IzleSunucu(dizin=self.dizin, bosta_sure=60.0)
        url = srv.baslat()
        self.addCleanup(srv.kapat)
        yol = url.split(f"127.0.0.1:{srv.port}", 1)[1]

        # 1) Çerezsiz erişim ret
        kod, hdrs, _ = _ham_http(srv.port, "GET", "/")
        self.assertEqual(kod, 403)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")

        # 2) Yanlış belirteç ret
        kod, _, _ = _ham_http(srv.port, "GET", "/giris/yanlis-belirtec")
        self.assertEqual(kod, 403)

        # 3) Yanlış Host ret (DNS rebinding / localhost / IPv6)
        for kotu_host in (f"localhost:{srv.port}", f"evil.example:{srv.port}", f"[::1]:{srv.port}", "127.0.0.1:9999"):
            kod, _, _ = _ham_http(srv.port, "GET", yol, host=kotu_host)
            self.assertEqual(kod, 403, kotu_host)

        # 4) Yanlış Origin ve Sec-Fetch-Site ret
        kod, _, _ = _ham_http(srv.port, "GET", yol, basliklar={"Origin": "http://evil.example"})
        self.assertEqual(kod, 403)
        kod, _, _ = _ham_http(srv.port, "GET", yol, basliklar={"Origin": "null"})
        self.assertEqual(kod, 403)
        kod, _, _ = _ham_http(srv.port, "GET", yol, basliklar={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(kod, 403)
        kod, _, _ = _ham_http(srv.port, "GET", yol, basliklar={"Sec-Fetch-Site": "same-site"})
        self.assertEqual(kod, 403)

        # 5) POST / PUT / DELETE / HEAD / OPTIONS / bilinmeyen yöntem ret (405)
        for yontem in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD", "FOOBAR"):
            kod, hdrs, _ = _ham_http(srv.port, yontem, "/")
            self.assertEqual(kod, 405, yontem)
            self.assertEqual(hdrs.get("allow"), "GET")
            self.assertEqual(hdrs.get("cache-control"), "no-store")

        # 6) Geçerli belirteç -> 303 + HttpOnly SameSite=Strict çerez; ikinci kez aynı belirteç -> 403
        kod, hdrs, _ = _ham_http(srv.port, "GET", yol, basliklar={"Sec-Fetch-Site": "none"})
        self.assertEqual(kod, 303)
        self.assertEqual(hdrs.get("location"), "/")
        set_c = hdrs.get("set-cookie", "")
        self.assertIn("HttpOnly", set_c)
        self.assertIn("SameSite=Strict", set_c)
        self.assertIn("Path=/", set_c)
        cerez = set_c.split(";", 1)[0]

        kod2, _, _ = _ham_http(srv.port, "GET", yol)
        self.assertEqual(kod2, 403, "tek kullanımlık belirteç ikinci kez çalışmamalı")

        # 7) Geçerli çerezle `/api/isler` yalnız same-origin Sec-Fetch-Site kabul eder
        kod, _, _ = _ham_http(srv.port, "GET", "/api/isler",
                              basliklar={"Cookie": cerez, "Sec-Fetch-Site": "none"})
        self.assertEqual(kod, 403)
        kod, _, _ = _ham_http(srv.port, "GET", "/api/isler",
                              basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-site"})
        self.assertEqual(kod, 403)
        kod, hdrs, govde = _ham_http(srv.port, "GET", "/api/isler",
                                     basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(kod, 200)
        self.assertEqual(json.loads(govde)["kosular"], [])

        # 8) Ana sayfa sıkı nonce'lı CSP, dış kaynak yok, eylem/onay düğmesi yok
        kod, hdrs, html_b = _ham_http(srv.port, "GET", "/", basliklar={"Cookie": cerez, "Sec-Fetch-Site": "none"})
        self.assertEqual(kod, 200)
        csp = hdrs.get("content-security-policy", "")
        m = re.search(r"script-src 'nonce-([^']+)'", csp)
        self.assertIsNotNone(m, csp)
        nonce = m.group(1)
        self.assertIn(f"style-src 'nonce-{nonce}'", csp)
        self.assertIn("default-src 'none'", csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertEqual(hdrs.get("cache-control"), "no-store")
        self.assertEqual(hdrs.get("x-frame-options"), "DENY")
        self.assertEqual(hdrs.get("referrer-policy"), "no-referrer")
        html = html_b.decode("utf-8")
        self.assertNotIn("<button", html.lower())
        self.assertNotIn("http://", html)
        self.assertNotIn("https://", html)
        self.assertNotIn("innerHTML", html)
        self.assertIn("textContent", html)

    def test_xss_sayfa_basligi_ve_hedef_guvenle_aktarilir(self):
        xss_hedef = "</script><script>alert('hedef')</script>"
        xss_baslik = "<script>alert(1)</script><img src=x onerror=alert(2)>"
        t = CanliSahteTarayici()
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku",
                                  dizin=self.dizin, kapatma_gecikme=0.1)
        self.assertTrue(c.baslat())
        self.addCleanup(c.kapat)
        c.olay("sayfa", f"Sayfa açıldı: {xss_baslik}", url=KOK, baslik=xss_baslik)

        srv = web_izle.IzleSunucu(hedef=xss_hedef, dizin=self.dizin, bosta_sure=60.0)
        srv.baslat()
        self.addCleanup(srv.kapat)
        cerez = _giris_cerez(srv)

        kod, _, html_b = _ham_http(srv.port, "GET", "/", basliklar={"Cookie": cerez})
        self.assertEqual(kod, 200)
        html = html_b.decode("utf-8")
        # Hedef JSON bloğundan `</script>` ile kaçamaz
        self.assertNotIn("</script><script>alert", html)

        kod, _, govde = _ham_http(srv.port, "GET", "/api/isler",
                                  basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(kod, 200)
        isler = json.loads(govde)["kosular"]
        self.assertEqual(isler[0]["baslik"], xss_baslik)

    def test_sse_canli_kare_ve_sayfa_kapaninca_akis_durur(self):
        t = CanliSahteTarayici()
        t.kare_koy(1, JPEG_A)
        c = web_canli.CanliSunucu(tarayici=t, ajan="claude", siteler=[SITE], yetki="oku",
                                  dizin=self.dizin, kapatma_gecikme=0.15)
        self.assertTrue(c.baslat())
        self.addCleanup(c.kapat)

        srv = web_izle.IzleSunucu(dizin=self.dizin, bosta_sure=60.0)
        srv.baslat()
        self.addCleanup(srv.kapat)
        cerez = _giris_cerez(srv)

        # SSE'ye bağlan -> akış başlar, durum ve kare olayı gelir, /api/kare JPEG döndürür
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn.request("GET", f"/api/akis?kosu={c.kosu_no}", headers={
            "Host": f"127.0.0.1:{srv.port}", "Cookie": cerez, "Sec-Fetch-Site": "same-origin",
        })
        resp = conn.getresponse()
        self.assertEqual(resp.status, 200)
        self.assertTrue(t.baslatildi.wait(2.0))

        # event: durum ve event: kare satırlarını oku
        okunan = b""
        son = time.monotonic() + 4.0
        while time.monotonic() < son and b"event: kare" not in okunan:
            okunan += resp.readline()
        self.assertIn(b"event: durum", okunan)
        self.assertIn(b"event: kare", okunan)

        kod, hdrs, bayt = _ham_http(srv.port, "GET", f"/api/kare?kosu={c.kosu_no}&s=1",
                                    basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-origin"})
        self.assertEqual(kod, 200)
        self.assertEqual(hdrs.get("content-type"), "image/jpeg")
        self.assertEqual(bayt, JPEG_A)

        # Sayfa kapanınca (SSE bağlantısı kapanınca) akış durur
        resp.close()
        conn.close()
        self.assertTrue(t.durduruldu.wait(3.0))
        self.assertFalse(t.akis_acik)

    def test_izleyicisiz_sunucu_bosta_sure_sonra_kapanir(self):
        srv = web_izle.IzleSunucu(dizin=self.dizin, bosta_sure=0.25)
        srv.baslat()
        self.addCleanup(srv.kapat)
        self.assertTrue(srv._bitti.wait(3.0), "boşta kalan izleme sunucusu kapanmadı")


@unittest.skipUnless(web_canli.destekleniyor(), "AF_UNIX gerekli")
class KosuEntegrasyonVeEsdegerlikTesti(unittest.TestCase):
    def setUp(self):
        onay_kilidi(self)
        self.td = tempfile.TemporaryDirectory(prefix="bw-")
        self.addCleanup(self.td.cleanup)
        self.dizin = Path(self.td.name) / "w"
        self.dizin.mkdir(mode=0o700)

    def _kos_senaryo(self, tarayici, *, yetki="tam", onay=None, is_adi=None, oturum=None,
                     istem="GIZLI_GOREV_991 fiyat ne?", adim_bekle: float = 0.0, dizin=None):
        yanitlar = [
            j("oku"),
            j("ara", ref="e2", metin="GIZLI_ARAMA_772"),
            j("islem", ref="e3", metin="GIZLI_FORM_YAZI_883", aciklama="Gönder"),
            j("tikla", ref="e1"),
            BITTI,
        ]
        sira = list(yanitlar)

        def sahte_run(to, task, **k):
            if adim_bekle:
                time.sleep(adim_bekle)
            y = sira.pop(0) if sira else BITTI
            return devir.Sonuc(to, "terminal", True, y, None, 0, 0.05, {"tokens": {"input": 5, "output": 2}})

        with mock.patch.object(devir, "run", sahte_run):
            return web_gorev.calistir(
                istem, ajan="claude", siteler=[SITE], tarayici=tarayici, yetki=yetki, onay=onay,
                oturum=oturum, is_adi=is_adi, _canli_dizin=dizin if dizin is not None else self.dizin,
            )

    def _tarayici_kur(self, *, ag_kafesi: bool = True, eski_surucu: bool = False):
        sayfalar = {
            KOK: Sayfa(KOK, "Ana", "Hoş geldiniz.", [
                oge("e1", ad="Haberler", hedef="/haber?s=1"),
                oge("e2", "searchbox", "Ara"),
                oge("e3", "button", "Satın al"),
            ]),
            KOK + "haber?s=1": Sayfa(KOK + "haber?s=1", "Haber", "Fiyat 42 lira.", []),
        }
        if eski_surucu:
            t = SahteTarayici(sayfalar)
            t.sinif = {"Satın al": "geri_alinamaz"}
            t.alanlar = [{"ad": "Tutar", "deger": "GIZLI_ALAN_DEGERI_554"}]
            return t
        t = CanliSahteTarayici(sayfalar, ag_kafesi=ag_kafesi, engellenen=["cdn.kotu.example"])
        t.sinif = {"Satın al": "geri_alinamaz"}
        t.alanlar = [{"ad": "Tutar", "deger": "GIZLI_ALAN_DEGERI_554"}]
        return t

    def test_izlenen_ve_izlenmeyen_ayni_kosu_sonucu_ayni_ve_gizli_veri_sizmaz(self):
        # 1) İzlenmeyen koşu
        t1 = self._tarayici_kur()
        r_izlenmeyen = self._kos_senaryo(t1, onay=lambda e: True, oturum="gizli_oturum_445")
        self.assertEqual(t1.baslat_say, 0)

        # 2) İzlenen koşu: ayrı iş parçacığından web_izle üzerinden bağlanıp kare ve olayları al
        t2 = self._tarayici_kur()
        t2.kare_koy(1, JPEG_A)
        onay_goruldu = threading.Event()
        onay_devam = threading.Event()
        gorulen_paketler = []
        gorulen_kare = []

        def onay_fn(e):
            onay_goruldu.set()
            onay_devam.wait(3.0)
            return True

        srv = web_izle.IzleSunucu(dizin=self.dizin, bosta_sure=30.0)
        srv.baslat()
        self.addCleanup(srv.kapat)
        cerez = _giris_cerez(srv)

        def izleyici():
            son = time.monotonic() + 5.0
            kosu_no = None
            while time.monotonic() < son and not kosu_no:
                kod, _, g = _ham_http(srv.port, "GET", "/api/isler",
                                      basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-origin"})
                if kod == 200:
                    ks = json.loads(g)["kosular"]
                    if ks:
                        kosu_no = ks[0]["kosu_no"]
                        break
                time.sleep(0.03)
            if not kosu_no:
                return
            conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
            try:
                conn.request("GET", f"/api/akis?kosu={kosu_no}", headers={
                    "Host": f"127.0.0.1:{srv.port}", "Cookie": cerez, "Sec-Fetch-Site": "same-origin",
                })
                resp = conn.getresponse()
                while True:
                    satir = resp.readline()
                    if not satir:
                        break
                    if satir.startswith(b"data: "):
                        d = json.loads(satir[6:].decode("utf-8"))
                        if "kayit" in d:
                            gorulen_paketler.append(d)
                            if d["kayit"].get("durum") == "onay_bekliyor":
                                t2.baslatildi.wait(2.0)
                                t2.kare_koy(2, JPEG_B)
                        elif "sira" in d and not gorulen_kare:
                            kod, _, kb = _ham_http(srv.port, "GET", f"/api/kare?kosu={kosu_no}&s={d['sira']}",
                                                   basliklar={"Cookie": cerez, "Sec-Fetch-Site": "same-origin"})
                            if kod == 200:
                                gorulen_kare.append(kb)
                                if onay_goruldu.is_set():
                                    onay_devam.set()
            finally:
                conn.close()

        iz_ip = threading.Thread(target=izleyici, daemon=True)
        iz_ip.start()
        r_izlenen = self._kos_senaryo(t2, onay=onay_fn, oturum="gizli_oturum_445", adim_bekle=0.08)
        onay_devam.set()
        iz_ip.join(timeout=5.0)

        # İzlenen ve izlenmeyen eylem ve sonuç kayıtları BİREBİR aynı olmalı
        def ozetle(r):
            eyl = [{k: v for k, v in e.items() if k != "zaman"} for e in r.extra["eylemler"]]
            return (r.ok, r.text, r.exit_code, r.extra["sayfalar"], r.extra["kaynaklar"],
                    r.extra["onay_bekleyen"], r.extra["onay_reddedilen"], r.extra["engellenen"],
                    r.extra["adim"], r.extra["yan_etki"], eyl)

        self.assertEqual(ozetle(r_izlenen), ozetle(r_izlenmeyen))
        self.assertGreaterEqual(t2.baslat_say, 1)
        self.assertTrue(gorulen_kare and gorulen_kare[0].startswith(b"\xff\xd8\xff"))
        self.assertTrue(gorulen_paketler)

        # Gizli veriler ASLA canlı izleme akışına girmez
        tum_izleme = json.dumps(gorulen_paketler, ensure_ascii=False)
        for gizli in ("GIZLI_GOREV_991", "gizli_oturum_445", "GIZLI_FORM_YAZI_883",
                      "GIZLI_ARAMA_772", "GIZLI_ALAN_DEGERI_554"):
            self.assertNotIn(gizli, tum_izleme)
        turler = {o["tur"] for p in gorulen_paketler for o in p.get("olaylar", [])}
        self.assertTrue({"sayfa", "oku", "eylem", "onay_bekliyor", "engellenen", "bitis"} <= turler, turler)

    def test_eski_surucu_ve_kafessiz_kip_ve_soket_acilamamasi(self):
        # 1) Eski sürücü (`canli_*` metotları yok) -> koşu sorunsuz, neden yazılır
        t_eski = self._tarayici_kur(eski_surucu=True)
        self.assertFalse(hasattr(t_eski, "canli_baslat"))
        c_eski = web_canli.CanliSunucu(tarayici=t_eski, ajan="claude", siteler=[SITE], yetki="oku", dizin=self.dizin)
        self.assertTrue(c_eski.baslat())
        try:
            d = web_canli.oku_durum(c_eski.yol)
            self.assertFalse(d["kayit"]["goruntu"]["destekli"])
            self.assertEqual(d["kayit"]["goruntu"]["neden"], web_canli.NEDEN_ESKI_SURUCU)
        finally:
            c_eski.kapat()
        r_eski = self._kos_senaryo(t_eski, yetki="oku")
        self.assertTrue(r_eski.ok)

        # 2) Kafessiz kip -> görüntü hiç açılmaz, nedeni yazılır
        t_kafessiz = self._tarayici_kur(ag_kafesi=False)
        c_kaf = web_canli.CanliSunucu(tarayici=t_kafessiz, ajan="claude", siteler=[SITE], yetki="oku", dizin=self.dizin)
        self.assertTrue(c_kaf.baslat())
        try:
            s = web_canli.abone_baglan(c_kaf.kosu_no, dizin=self.dizin)
            tip, veri = web_canli.mesaj_oku(s)
            s.close()
            self.assertEqual(tip, web_canli.TIP_DURUM)
            g = json.loads(veri)["kayit"]["goruntu"]
            self.assertFalse(g["destekli"])
            self.assertIn("kafesi kapalı", g["neden"].lower())
            self.assertEqual(t_kafessiz.baslat_say, 0)
        finally:
            c_kaf.kapat()

        # 3) Soket açılamaması -> koşu aynen sürer
        t_hata = self._tarayici_kur()
        with mock.patch.object(web_canli.CanliSunucu, "baslat", side_effect=OSError("izin yok")):
            r_hata = self._kos_senaryo(t_hata, yetki="oku")
        self.assertTrue(r_hata.ok)

    def test_sureli_zaman_asiminda_soket_ve_is_parcaciklari_kapanir(self):
        bekle = threading.Event()
        acildi = threading.Event()
        canli_ref = []
        orijinal_baslat = web_canli.CanliSunucu.baslat

        def izli_baslat(self_c):
            ok = orijinal_baslat(self_c)
            canli_ref.append(self_c)
            acildi.set()
            return ok

        t = self._tarayici_kur()

        def yavas_run(to, task, **k):
            bekle.wait(10.0)
            return devir.Sonuc(to, "terminal", True, BITTI, None, 0, 0.1, {})

        temizle = []
        try:
            with mock.patch.object(web_canli.CanliSunucu, "baslat", izli_baslat), \
                 mock.patch.object(devir, "run", yavas_run), \
                 self.assertRaises(K._SureDoldu):
                K._sureli(
                    lambda: web_gorev.calistir("x", ajan="claude", siteler=[SITE], tarayici=t,
                                               _canli_dizin=self.dizin, _temizle=temizle),
                    0.35, None, temizle=temizle,
                )
            self.assertTrue(acildi.is_set())
            self.assertEqual(len(canli_ref), 1)
            self.assertEqual(list(self.dizin.glob("*.sock")), [], "süre aşımında soket kapanmalıydı")
            self.assertTrue(canli_ref[0]._kapali)
            self.assertIsNone(canli_ref[0]._kabul_ip)
        finally:
            bekle.set()

    def test_zamanlanmis_is_yolu_is_adini_bildirir(self):
        gorulen_ad = []
        t = self._tarayici_kur()

        def sahte_run(to, task, **k):
            ks = web_canli.listele(self.dizin)
            if ks:
                gorulen_ad.append((ks[0]["is_adi"], ks[0]["zamanlanmis"]))
            return devir.Sonuc(to, "zamanla", True, BITTI, None, 0, 0.05, {})

        is_ = {"mod": "web", "ajan": "claude", "istem": "Yeni haber var mı?",
               "web": {"siteler": [SITE], "sayfa": 5, "sure_sn": 60, "yetki": "oku", "oturum": None}}

        # `zamanla_kosu._dagit` -> `web_gorev.calistir(..., is_adi=...)` bağlantısını gerçek `web_gorev` ile sına
        orijinal_calistir = web_gorev.calistir

        def sar_calistir(*a, **kw):
            kw["tarayici"] = t
            kw["_canli_dizin"] = self.dizin
            return orijinal_calistir(*a, **kw)

        with mock.patch.object(web_gorev, "calistir", sar_calistir), \
             mock.patch.object(devir, "run", sahte_run):
            res = K._dagit(Path(self.td.name), is_, ("claude", None, None), "istem", 120, None, is_adi="sabah-haber")
        self.assertTrue(res.ok)
        self.assertEqual(gorulen_ad, [("sabah-haber", True)])


class WebIzleCliTesti(unittest.TestCase):
    def setUp(self):
        onay_kilidi(self)

    def test_izle_ayri_sozcukle_taninir_tirnakli_gorev_kalir(self):
        self.assertTrue(cmd_web_mod._izle_komutu(["izle"]))
        self.assertTrue(cmd_web_mod._izle_komutu(["izle", "sabah-haber"]))
        self.assertFalse(cmd_web_mod._izle_komutu(["izle haberleri ve özetle"]))
        self.assertFalse(cmd_web_mod._izle_komutu(["izle"], site=["ornek.com"]))

        # Tırnaklı görev `bellek web "izle haberleri" --site ornek.com` -> `_izle` değil görev yolu
        with mock.patch.object(cmd_web_mod, "_izle", side_effect=AssertionError("görev izle sayılmamalı")), \
             mock.patch.object(cmd_web_mod, "_hata", return_value=99), \
             mock.patch("shutil.which", return_value=None):
            rc = cli.main(["web", "izle haberleri", "--site", "ornek.com"])
        self.assertEqual(rc, 99)

    def test_af_unix_yoksa_acik_hata(self):
        err = io.StringIO()
        with mock.patch.object(web_canli, "destekleniyor", return_value=False), \
             contextlib.redirect_stderr(err):
            rc = cli.main(["web", "izle"])
        self.assertEqual(rc, 1)
        self.assertIn("AF_UNIX", err.getvalue())

    @unittest.skipUnless(web_canli.destekleniyor(), "AF_UNIX gerekli")
    def test_json_listeyi_basar_ve_acma_tarayiciyi_engeller(self):
        out = io.StringIO()
        sahte_liste = [{"kosu_no": "abc123", "is_adi": "haber", "durum": "calisiyor", "siteler": [SITE]}]
        with mock.patch.object(web_canli, "listele", return_value=sahte_liste), \
             contextlib.redirect_stdout(out):
            rc = cli.main(["web", "izle", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["kosular"], sahte_liste)

        # `--acma` ile tarayıcı açılmaz; insan terminali + ekran varken `--acma` yoksa açılır
        for acma, acilmali in ((True, False), (False, True)):
            acilan = []
            sahte_srv = mock.Mock()
            sahte_srv.baslat.return_value = "http://127.0.0.1:45678/giris/tok"
            out = io.StringIO()
            argv = ["web", "izle", *(["--acma"] if acma else [])]
            with mock.patch.object(web_izle, "IzleSunucu", return_value=sahte_srv), \
                 mock.patch.object(cmd_web_mod.ctx, "_interactive_human", return_value=True), \
                 mock.patch.object(cmd_web_mod, "_ekran_var", return_value=True), \
                 mock.patch.object(cmd_web_mod.webbrowser, "open_new_tab", side_effect=lambda u: acilan.append(u)), \
                 contextlib.redirect_stdout(out):
                rc = cli.main(argv)
            self.assertEqual(rc, 0)
            self.assertIn("http://127.0.0.1:45678/giris/tok", out.getvalue())
            self.assertEqual(bool(acilan), acilmali)


if __name__ == "__main__":
    unittest.main()
