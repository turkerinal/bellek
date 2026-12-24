"""Web görevlerinin ağ sınırı: adres kuralları, süzgeç vekili, kafes (tarayıcısız)."""

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from bellek.hosts import tarayici_vekil as ag


class AdresKurallari(unittest.TestCase):
    def test_gecerli_adres_duzeltilir(self):
        for ham, duz in [("https://Ornek.COM", "https://ornek.com/"), ("http://ornek.com:80/a?b=1#c", "http://ornek.com/a?b=1#c"),
                         ("https://ornek.com.:443/x", "https://ornek.com/x"), ("https://ornek.com:8443", "https://ornek.com:8443/"),
                         ("https://çiçek.com/ş", "https://xn--iek-1lab.com/%C5%9F"), ("https://ornek.com?q=a", "https://ornek.com/?q=a"),
                         ("https://ＯＲＮＥＫ.com/", "https://ornek.com/")]:
            self.assertEqual(ag.url_ayir(ham)[3], duz, ham)

    def test_hileli_adres_reddedilir(self):
        for ham in ["", "ornek.com", "ftp://ornek.com/", "file:///etc/passwd", "javascript:alert(1)", "data:text/html,x",
                    "https://ornek.com@kotu.com/", "https://ornek.com:pw@kotu.com/", "https://ornek.com\\@kotu.com/",
                    "https:\\\\kotu.com", "https://kotu.com\\.ornek.com/", "https://ornek.com%2ekotu.com/", "https:///kotu.com",
                    "https://127.0.0.1/", "https://2130706433/", "https://0x7f.1/", "https://127.1/", "https://[::1]/",
                    "https://ornek.com:0/", "https://ornek.com:99999/", "https://ornek.com:80:80/", "https://ornek.com:8a/",
                    "https://localhost/", "https://yazici/", "https://nas.local/", "https://a.internal/", "https://or nek.com/",
                    "https://ornek.com/a\nb", "https://ornek.com/\u202egnp", "https://faß.de/", "https://a..com/", "https://-a.com/",
                    "https://ornek.com/" + "a" * 5000, "https://①②⑦.0.0.1/", "https://ornek。com@kotu.com"]:
            with self.subTest(ham[:60]), self.assertRaises(ag.AdresHatasi):
                ag.url_ayir(ham)

    def test_liste_tam_alan_ya_da_alt_alan(self):
        s = ag.SiteListesi(["ornek.com", "baska.org:8443"])
        for host, port, beklenen in [("ornek.com", 443, True), ("www.ornek.com", 80, True), ("ORNEK.com.", 443, True),
                                     ("kotuornek.com", 443, False), ("ornek.com.kotu.net", 443, False), ("ornek.com", 22, False),
                                     ("baska.org", 8443, True), ("baska.org", 443, False), ("xn--rnek-5qa.com", 443, False),
                                     ("127.0.0.1", 443, False), ("", 443, False)]:
            self.assertEqual(s.izinli(host, port), beklenen, host)

    def test_gecersiz_liste(self):
        for kotu in ([], None, [""], ["com"], ["*.ornek.com"], ["https://ornek.com"], ["10.0.0.1"], ["localhost"], ["a.com", "x y.com"]):
            with self.subTest(kotu), self.assertRaises(ag.AdresHatasi):
                ag.SiteListesi(kotu)

    def test_herkese_acik_uzanti_site_sayilmaz(self):
        for ad in ("com.tr", "gov.tr", "edu.tr", "bel.tr", "k12.tr", "co.uk", "ac.uk", "com.br", "co.jp", "github.io", "GitHub.io.",
                   "blogspot.com", "blogspot.com.tr", "pages.dev", "vercel.app", "s3.amazonaws.com", "com.tr:443"):
            with self.subTest(ad), self.assertRaises(ag.AdresHatasi):
                ag.SiteListesi([ad])
        for ad in ("sbb.gov.tr", "kamuilan.sbb.gov.tr", "biri.github.io", "bbc.co.uk", "web.de", "go.com", "t.co", "biri.blogspot.com"):
            self.assertEqual(ag.SiteListesi([ad]).adlar, [ad])

    def test_alt_kume(self):
        buyuk = ag.SiteListesi(["ornek.com"])
        self.assertTrue(ag.SiteListesi(["a.ornek.com"]).alt_kume(buyuk))
        self.assertFalse(ag.SiteListesi(["ornek.com", "kotu.com"]).alt_kume(buyuk))
        self.assertFalse(ag.SiteListesi(["ornek.com:8080"]).alt_kume(buyuk))

    def test_ozel_ip_reddedilir(self):
        for ip in ["127.0.0.1", "10.1.2.3", "172.16.0.1", "192.168.1.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                   "255.255.255.255", "198.18.0.1", "192.0.2.1", "::1", "::", "fe80::1", "fe80::1%eth0", "fc00::1", "ff02::1",
                   "::ffff:127.0.0.1", "::ffff:10.0.0.1", "2002:7f00:1::", "2002:c0a8:101::", "64:ff9b::7f00:1", "64:ff9b::a00:1",
                   "2001:db8::1", "2001:0:5ef5:79fb::1", "sacma"]:
            self.assertFalse(ag.ip_acik(ip), ip)
        for ip in ["93.184.216.34", "1.1.1.1", "2606:4700::1111", "::ffff:1.1.1.1", "64:ff9b::101:101"]:
            self.assertTrue(ag.ip_acik(ip), ip)


class YankiSunucu:
    """İlk satırı kaydedip kısa yanıt veren TCP sunucusu."""

    def __init__(self, yanit=b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok"):
        self.yanit, self.gelen = yanit, []
        self.s = socket.create_server(("127.0.0.1", 0))
        self.port = self.s.getsockname()[1]
        threading.Thread(target=self._don, daemon=True).start()

    def _don(self):
        while True:
            try:
                c, _ = self.s.accept()
            except OSError:
                return
            with c:
                self.gelen.append(c.recv(65536))
                c.sendall(self.yanit)


class VekilTesti(unittest.TestCase):
    def setUp(self):
        self.sunucu = YankiSunucu()
        self.addCleanup(self.sunucu.s.close)
        self.cozulen = []

    def vekil(self, ip="127.0.0.1", **kw):
        def coz(host, _port):
            self.cozulen.append(host)
            return [(x, self.sunucu.port) for x in ([ip] if isinstance(ip, str) else ip)]
        kw.setdefault("denetle", lambda x: x == "127.0.0.1")
        v = ag.Vekil(ag.SiteListesi(["ornek.com"]), coz=coz, **kw)
        d = socket.create_server(("127.0.0.1", 0))
        v.baslat(d)
        self.addCleanup(v.kapat)
        return v, d.getsockname()[1]

    def iste(self, port, veri: bytes) -> bytes:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(veri)
            cikti = b""
            while b"\r\n\r\n" not in cikti or not cikti.endswith((b"ok", b"de", b"degil", b"gerekli", b"baglanilamadi")):
                b = s.recv(65536)
                if not b:
                    break
                cikti += b
                if cikti.endswith(b"200 OK\r\n\r\n"):
                    s.sendall(b"selam")
            return cikti

    def test_http_ve_connect_izinliye_gider(self):
        v, port = self.vekil()
        c = self.iste(port, b"GET http://www.ornek.com/a?b HTTP/1.1\r\nHost: www.ornek.com\r\nProxy-Authorization: x\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertTrue(self.sunucu.gelen[0].startswith(b"GET /a?b HTTP/1.1\r\n"))
        self.assertNotIn(b"proxy", self.sunucu.gelen[0].lower())
        self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n")
        self.assertEqual(self.sunucu.gelen[1], b"selam")
        self.assertEqual(v.engellenen, [])

    def test_liste_disi_cozulmez_ve_yalniz_ad_kaydedilir(self):
        v, port = self.vekil()
        for istek in (b"CONNECT kotu.com:443 HTTP/1.1\r\n\r\n", b"GET http://kotu.com/gizli?cerez=1 HTTP/1.1\r\n\r\n",
                      b"CONNECT ornek.com:22 HTTP/1.1\r\n\r\n", b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
                      b"GET http://ornek.com@kotu.com/ HTTP/1.1\r\n\r\n", b"GET https://ornek.com/ HTTP/1.1\r\n\r\n",
                      b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n"):
            self.assertIn(b" 403 ", self.iste(port, istek).split(b"\r\n")[0], istek)
        self.assertEqual((self.sunucu.gelen, self.cozulen), ([], []))
        self.assertIn("kotu.com", v.engellenen)
        self.assertNotIn("cerez", " ".join(v.engellenen))

    def test_ozel_adrese_cozulen_izinli_ad_reddedilir(self):
        for ip in ("127.0.0.1", "192.168.1.1", ["93.184.216.34", "10.0.0.1"]):
            _v, port = self.vekil(ip=ip, denetle=ag.ip_acik)
            self.assertIn(b" 403 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        self.assertEqual(self.sunucu.gelen, [])

    def test_kimliksiz_istek_reddedilir(self):
        _v, port = self.vekil(kimlik=("a", "b"))
        self.assertIn(b" 407 ", self.iste(port, b"CONNECT ornek.com:443 HTTP/1.1\r\n\r\n"))
        c = self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\nProxy-Authorization: Basic YTpi\r\n\r\n")
        self.assertTrue(c.startswith(b"HTTP/1.1 200"))
        self.assertNotIn(b"YTpi", self.sunucu.gelen[0])

    def test_bayt_tavani_baglantilari_keser(self):
        self.sunucu.yanit = b"HTTP/1.1 200 OK\r\n\r\n" + b"x" * 200_000
        v, port = self.vekil(bayt_tavani=50_000)
        self.iste(port, b"GET http://ornek.com/ HTTP/1.1\r\n\r\n")
        self.assertTrue(v.asildi)


@unittest.skipIf(os.name == "nt", "kafes yalnız POSIX")
class KafesTesti(unittest.TestCase):
    def ac(self, ayrik, omur=60):
        kok = tempfile.mkdtemp(prefix="bellek-kafes-")
        os.mkdir(kok + "/ev")
        try:
            k = ag.Kafes(kok, {"PATH": "/usr/bin:/bin"}, omur, ayrik=ayrik)
        except ag.KafesHatasi as e:
            self.skipTest(str(e))
        self.addCleanup(k.kapat)
        return kok, k

    def test_ag_yalniz_vekile_acik(self):
        kok, k = self.ac(True)
        d = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(d.close)
        betik = ("import socket,sys\n"
                 "for ip,p in ((%r,%d),(%r,%d),('1.1.1.1',443)):\n"
                 "  s=socket.socket(); s.settimeout(3)\n"
                 "  try: s.connect((ip,p)); print('acik')\n"
                 "  except OSError: print('kapali')\n" % ("127.0.0.1", k.port, "127.0.0.1", d.getsockname()[1]))
        r = k.calistir([sys.executable, "-I", "-c", betik], 20)
        self.assertEqual(r["cikti"].split(), ["acik", "kapali", "kapali"], r)
        with self.assertRaises(OSError):  # vekilin kapısı da dışarıdan görünmez
            socket.create_connection(("127.0.0.1", k.port), timeout=2)

    def test_sure_ve_cikti_siniri(self):
        for ayrik in (True, False):
            _kok, k = self.ac(ayrik)
            self.assertTrue(k.calistir(["/bin/sleep", "30"], 0.3)["zaman"])
            self.assertTrue(k.calistir([sys.executable, "-I", "-c", "while 1: print('x'*9999)"], 20, tavan=100_000)["buyuk"])
            self.assertEqual(k.calistir(["/bin/echo", "tamam"], 5)["cikti"], "tamam\n")

    def _bitti(self, kok):
        son = time.monotonic() + 15
        while time.monotonic() < son and (ag.surecleri_bul(kok) or os.path.exists(kok)):
            time.sleep(0.1)
        self.assertEqual((ag.surecleri_bul(kok), os.path.exists(kok)), ([], False))

    def test_kapaninca_arka_plan_sureci_ve_klasor_kalmaz(self):
        for ayrik in (True, False):
            kok, k = self.ac(ayrik)
            k.calistir(["/bin/sh", "-c", "setsid sleep 300 >/dev/null 2>&1 &"], 5)
            self.assertTrue(ag.surecleri_bul(kok))
            k.kapat()
            self._bitti(kok)

    def test_omur_dolunca_kendiliginden_kapanir(self):
        kok, _k = self.ac(True, omur=1)
        self._bitti(kok)

    def test_ana_surec_sigkill_ile_olurse_temizlenir(self):
        for ayrik in (True, False):
            kok = tempfile.mkdtemp(prefix="bellek-kafes-")
            os.mkdir(kok + "/ev")
            betik = ("import sys,time;sys.path.insert(0,%r)\nfrom bellek.hosts import tarayici_vekil as ag\n"
                     "k=ag.Kafes(%r,{'PATH':'/usr/bin:/bin'},100,ayrik=%r)\n"
                     "k.calistir(['/bin/sh','-c','setsid sleep 300 >/dev/null 2>&1 &'],5)\nprint('hazir',flush=True);time.sleep(60)"
                     % (str(Path(__file__).resolve().parents[1]), kok, ayrik))
            p = subprocess.Popen([sys.executable, "-c", betik], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
            hazir = p.stdout.readline().strip()
            p.kill()
            p.wait()
            p.stdout.close()
            if hazir != "hazir":
                self.skipTest("kafes açılamadı")
            self._bitti(kok)


if __name__ == "__main__":
    unittest.main()
