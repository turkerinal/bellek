"""Web görevi döngüsü + GERÇEK tarayıcı + yerel sahte giriş sitesi. Model sahtedir; ağ yalnız 127.0.0.1'dir.

`test_web_gorev` sahte sürücü, `test_tarayici` sahte görev döngüsü kullanır; ikisinin arasındaki uyumsuzluk ancak burada görülür."""

import json
import re
import unittest
from unittest import mock

from bellek.hosts import devir, web_gorev

from . import test_tarayici as tt


def _ref(istem: str, ad: str) -> str:
    """Modelin yapacağı gibi öğe kimliğini son gösterilen sayfadan bulur."""
    satir = [s for s in istem.splitlines() if ad in s and re.search(r"\be\d+\b", s)]
    return re.search(r"\be\d+\b", satir[-1]).group()


class WebUctanUca(tt.Oturumlu):
    # Üst sınıfın kendi testleri burada yinelenmesin.
    test_giris_saklanir_gorevde_kullanilir_sizmaz = None
    test_onaysiz_gonderim_sifir_ve_tek_kullanimlik_onay = None

    def kos(self, adimlar, *, yetki, onay=None, sayfa="islemler", oturum="is"):
        sira = [*adimlar, lambda i: {"eylem": "bitti", "yanit": "bitti", "kaynaklar": []}]
        self.istemler = []

        def run(to, task, **k):
            self.istemler.append(k["prompt"])
            y = sira.pop(0) if len(sira) > 1 else sira[0]
            return devir.Sonuc(to, "terminal", True, json.dumps(y(k["prompt"])), None, 0, 0.1, {})
        self.site.gelen.clear()
        with mock.patch.object(devir, "run", run), \
                self.sinif()(["iyi.test"], oturum=oturum, yetki=yetki, sayfa_siniri=30) as t:
            return web_gorev.calistir(f"http://iyi.test/{sayfa} sayfasına bak", ajan="claude", siteler=["iyi.test"],
                                      tarayici=t, yetki=yetki, onay=onay, oturum=oturum)

    @staticmethod
    def islem(ad, metin=None):
        return lambda i: {"eylem": "islem", "ref": _ref(i, ad), **({"metin": metin} if metin else {})}

    def test_yetkiler_ve_onay(self):
        self.ac()
        dene = [self.islem("Satın al"), self.islem("Tamam")]
        for yetki, onay in (("oku", None), ("form", None), ("tam", None), ("tam", lambda e: False)):
            with self.subTest(yetki=yetki, onay=onay is not None):
                r = self.kos(dene, yetki=yetki, onay=onay)
                self.assertEqual(self.postlar(), [])
                self.assertFalse(r.extra["yan_etki"])
                self.assertEqual(len(r.extra["onay_reddedilen" if onay else "onay_bekleyen"]), 2)
        sorulan = []
        r = self.kos([self.islem("Adet", "3"), self.islem("Satın al")], yetki="tam",
                     onay=lambda e: sorulan.append(e) or True)
        self.assertEqual([g["govde"] for g in self.site.istekler(y="POST")], ["adet=3"], r)
        self.assertEqual(len(sorulan), 1)
        self.assertIn('«Adet»: "3"', web_gorev.onay_metni(sorulan[0]))
        self.assertEqual([(e["onayli"], e["sonuc"]) for e in r.extra["eylemler"]], [(False, "yapildi"), (True, "yapildi")])

    def test_onay_beklerken_sayfa_degisirse_yapilmaz(self):
        self.ac()
        eski = self.site.yollar["/islemler"]
        self.site.yollar["/islemler"] = lambda h: (
            '<title>İş</title><form method="post" action="/siparis"><input name="adet" aria-label="Adet" value="1">'
            "<button>Satın al</button></form><script>setTimeout(()=>{document.querySelector('input').value='900'},3000)</script>")
        self.addCleanup(self.site.yollar.__setitem__, "/islemler", eski)

        def onay(e):
            import time
            time.sleep(5)
            return True
        r = self.kos([self.islem("Satın al")], yetki="tam", onay=onay)
        self.assertEqual(self.postlar(), [])
        self.assertFalse(r.extra["yan_etki"])

    def test_oturum_dusunce_durur(self):
        """Giriş sayfasına düşen koşu modele sorulmadan biter ve yeniden giriş ister."""
        self.ac()
        self.site.yollar["/hesap"] = (302, {"Location": "/girisyap"}, "")
        r = self.kos([], yetki="oku", sayfa="hesap")
        self.assertFalse(r.ok)
        self.assertEqual((r.extra.get("oturum_sorunu"), self.istemler), ("suresi_doldu", []))
        self.assertIn("bellek web oturum ac is", r.text)

    def test_modele_cerez_ve_parola_gitmez(self):
        self.ac()
        self.kos([], yetki="oku", sayfa="hesap")
        self.assertIn("Hoş geldin", self.istemler[0])
        for gizli in (tt.CEREZ, tt.ACIK, "sahteparola"):
            self.assertNotIn(gizli, "".join(self.istemler))
        self.assertEqual(self.site.istekler(host="kotu.test"), [])


if __name__ == "__main__":
    unittest.main()
