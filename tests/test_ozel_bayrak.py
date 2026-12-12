"""Çok cihaz P4: özel kayıt bayrağı (ozel_kayit: hayir; misafir cihazda varsayılan).

Özel kayıt kapalı cihazda private ve kişisel katman kayıtları (kişi, rutin, tarih, `yillik:`) aramaya, karta, tur
bağlamına ve iş listesine girmez. Tek-dal modunda (varsayılan) davranış bugünküyle aynıdır. Adlar uydurmadır.
"""

import contextlib
import importlib.util
import io
import json
import unittest
from pathlib import Path

from bellek import cli, inject, kisisel, recall

from .helpers import NOW, VaultCase, draft
from .test_cihaz_kart import sahte_cihaz

_YOL = Path(__file__).resolve().parents[1] / "scripts" / "yayin_gizlilik.py"
_spec = importlib.util.spec_from_file_location("yayin_gizlilik_p4", _YOL)
yg = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yg)


def kul(text, **kw):
    ex = {"_user_verified": True, **kw.pop("extra", {})}
    return draft(text, authored_by="user", extra=ex, **kw)


class Suzgec(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(kul("Sunucu yedeği her gece üçte alınır.", entity="sunucu", attribute="yedek"),
               kul("Yedek diskinin gizli konumu dolapta.", entity="disk", attribute="konum",
                   extra={"visibility": "private"}),
               kul("Ornek yedek anahtarını taşır.", entity="kisi-ornek", attribute="yedek"),
               kul("Pazar sabahı yedek kontrolü yapılır.", entity="rutin", attribute="yedek"),
               kul("Yedek yıldönümü 14 Kasım.", entity="olay", attribute="yedek",
                   extra={"tags": ["yillik:11-14"]}))
        # "yedek" nadir terim olsun diye ilgisiz kayıtlar (açık sorguda tek terimin df/N tavanı var).
        self.w(*(kul(f"Dolgu kaydı numara {i} {w} hakkında.", entity=f"dolgu-{i}", attribute="not")
                 for i, w in enumerate(("elma", "armut", "kiraz", "erik", "incir", "ayva", "dut", "nar", "kavun",
                                        "karpuz", "limon", "portakal"))))

    def ara(self, **kw):
        res = recall.search(self.root, "yedek", scope="global", now=NOW, mode="explicit", log=False, vector=False, **kw)
        return sorted(h.text for h in res.hits)

    def test_tek_dal_bugunku_gibi(self):
        bugun, bugun_ozel = self.ara(), self.ara(include_private=True)
        with sahte_cihaz(mod="tek-dal", ozel=False):
            self.assertEqual(self.ara(), bugun)
            self.assertEqual(self.ara(include_private=True), bugun_ozel)
        self.assertEqual(len(bugun), 4)  # private dışı her şey
        self.assertEqual(len(bugun_ozel), 5)

    def test_ozel_kapali_arama(self):
        with sahte_cihaz(ozel=False):
            self.assertEqual(self.ara(), ["Sunucu yedeği her gece üçte alınır."])
            self.assertEqual(self.ara(include_private=True), ["Sunucu yedeği her gece üçte alınır."])

    def test_ozel_izinli_dalli_cihaz_degismez(self):
        bugun = self.ara()
        with sahte_cihaz(ozel=True):
            self.assertEqual(self.ara(), bugun)

    def test_sql_ve_satir_kurali_ayni(self):
        conn = __import__("bellek.index", fromlist=["index"]).connect(self.root)
        try:
            hepsi = conn.execute("SELECT * FROM notes_meta WHERE action IS NULL AND kind='fact'").fetchall()
            kalan = {r["id"] for r in conn.execute(
                "SELECT id FROM notes_meta WHERE action IS NULL AND kind='fact' " + kisisel.ozel_disi_sql())}
        finally:
            conn.close()
        self.assertEqual(kalan, {r["id"] for r in hepsi if not kisisel.ozel_kayit_mi(r)})
        self.assertEqual(len(kalan), 13)  # sunucu + 12 dolgu

    def test_kart_ve_tur_baglami(self):
        bugun = inject.build_card(self.root, "global", now=NOW).text
        self.assertIn("People: ornek", bugun)
        self.assertIn("(11-14)", bugun)
        with sahte_cihaz(ozel=False):
            kart = inject.build_card(self.root, "global", now=NOW).text
            text, _ = inject.prompt_context(self.root, "Ornek yedek için ne dedi?", "global", now=NOW,
                                            session="s1", turn_id="t1")
        self.assertNotIn("People:", kart)
        self.assertNotIn("(11-14)", kart)
        self.assertNotIn("Ornek yedek anahtarını", text)
        self.assertNotIn("gizli konumu", text)
        self.assertNotIn("Pazar sabahı", text)


class IsListesi(VaultCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main([*args, "--vault", str(self.root)]), 0)
        return out.getvalue()

    def test_private_is_misafirde_listelenmez(self):
        self.w(draft("Açık iş", kind="task", extra={"state": "open"}),
               draft("Özel iş", kind="task", extra={"state": "open", "visibility": "private"}))
        bugun = sorted(r["text"] for r in json.loads(self.cli("task", "list", "--json")))
        self.assertEqual(bugun, ["Açık iş", "Özel iş"])
        with sahte_cihaz(mod="tek-dal", ozel=False):
            self.assertEqual(sorted(r["text"] for r in json.loads(self.cli("task", "list", "--json"))), bugun)
        with sahte_cihaz(ozel=False):
            self.assertEqual([r["text"] for r in json.loads(self.cli("task", "list", "--json"))], ["Açık iş"])


class YayinCihazKimligi(unittest.TestCase):
    def test_gercek_kimlik_bulgu(self):
        gercek = "c-" + "3f9a" + "07b2"  # betik kendi test dosyasında bulgu üretmesin diye parçalı
        self.assertIn("cihaz kimliği", yg.satir_tara(f"master: {gercek}", []))
        self.assertIn("cihaz kimliği", yg.satir_tara(f'"{gercek}"', []))

    def test_yer_tutucu_ve_benzerleri_bulgu_degil(self):
        for satir in ("c-00000000", "cihaz-ornek-a", "abc-" + "3f9a07b2", "c-" + "3f9a07b2" + "9", "c-" + "3F9A07B2",
                      "c-" + "3f9a07b2" + "-x"):
            self.assertNotIn("cihaz kimliği", yg.satir_tara(satir, []), satir)


if __name__ == "__main__":
    unittest.main()
