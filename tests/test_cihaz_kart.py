"""Çok cihaz P4: `cihaz:<ad>` etiketi, `task --cihaz` ve kartta "bu cihaz için" işareti.

P1 (`bellek.cihaz`) yerine `SahteCihaz` kullanılır; modülün kimlik(), mod(root), ozel_izinli(root) arayüzünü taklit
eder. Bütün cihaz adları uydurmadır (`cihaz-ornek-a`), kimlikler yer tutucudur (`c-00000000`).
"""

import contextlib
import io
import sys
import types
import unittest
from unittest import mock

import bellek
from bellek import cli, inject, kisisel

from .helpers import NOW, VaultCase, draft


@contextlib.contextmanager
def sahte_cihaz(mod="dalli", ad="cihaz-ornek-a", kid="c-00000000", ozel=True, hata=None):
    """`bellek.cihaz` modülünü geçici olarak taklit eder (P1 birleşmiş olsa da gerçeğinin yerine geçer).
    `hata`: "mod" | "ozel" | "kimlik" — o işlev istisna atar."""
    m = types.ModuleType("bellek.cihaz")

    def _mod(root):
        if hata == "mod":
            raise OSError("bozuk policy")
        return mod

    def _ozel(root):
        if hata == "ozel":
            raise OSError("okunamadı")
        return ozel

    def _kimlik():
        if hata == "kimlik":
            raise OSError("kimlik yok")
        return {"id": kid, "ad": ad}

    m.mod, m.ozel_izinli, m.kimlik = _mod, _ozel, _kimlik
    m.rol = lambda root: "uydu"
    m.yonetici_mi = lambda root: False
    eski = getattr(bellek, "cihaz", None)
    with mock.patch.dict(sys.modules, {"bellek.cihaz": m}):
        bellek.cihaz = m
        try:
            yield m
        finally:
            if eski is None:
                del bellek.cihaz
            else:
                bellek.cihaz = eski


def is_(text, cihaz=None, **extra):
    ex = {"state": "open", **extra}
    if cihaz:
        ex["tags"] = [kisisel.cihaz_etiketi(cihaz)]
    return draft(text, kind="task", extra=ex)


class Etiket(unittest.TestCase):
    def test_cihaz_etiketi(self):
        self.assertEqual(kisisel.cihaz_etiketi("Cihaz-Ornek-A"), "cihaz:cihaz-ornek-a")
        self.assertEqual(kisisel.cihaz_etiketi("c-00000000"), "cihaz:c-00000000")
        # P1 ile aynı ad kuralı: nokta, alt çizgi, büyük harf (küçültülür), misafir etiketi ve eski özet kimliği.
        for ad, etiket in (("Ev.PC", "cihaz:ev.pc"), ("cihaz_ornek_b", "cihaz:cihaz_ornek_b"), ("duet-web", "cihaz:duet-web"),
                           ("cihaz-0000000000", "cihaz:cihaz-0000000000")):
            self.assertEqual(kisisel.cihaz_etiketi(ad), etiket)
        for bozuk in ("", ".a", "a b", "a/b", "ş", "x" * 33):
            with self.assertRaises(ValueError, msg=bozuk):
                kisisel.cihaz_etiketi(bozuk)
        self.assertLessEqual(len(kisisel.cihaz_etiketi("x" * 32)), 40)  # şema: etiket ≤40

    def test_cihazlar_yalniz_gecerli(self):
        self.assertEqual(kisisel.cihazlar(["cihaz:b", "cihaz:a", "cihaz:a", "cihaz:A B", "yillik:01-01"]), ["a", "b"])

    def test_baglam_tek_dal_ve_p1_yok(self):
        self.assertFalse(kisisel.cihaz_baglami("/yok").dalli)  # P1 yoksa (ya da gerçeği tek-dal) boş bağlam
        with sahte_cihaz(mod="tek-dal", ozel=False):
            b = kisisel.cihaz_baglami("/yok")
            self.assertFalse(b.dalli)
            self.assertFalse(b.ozel_kapali)
            self.assertIsNone(b.hedef({"tags": "cihaz:cihaz-ornek-a"}))

    def test_nokta_ve_buyuk_harfli_ad_eslesir(self):
        with sahte_cihaz(ad="Ev.PC_1"):
            b = kisisel.cihaz_baglami("/yok")
        self.assertEqual(b.hedef({"tags": kisisel.cihaz_etiketi("ev.pc_1")}), "bu")

    def test_baglam_hedef(self):
        with sahte_cihaz():
            b = kisisel.cihaz_baglami("/yok")
        self.assertEqual(b.hedef({"tags": "cihaz:cihaz-ornek-a"}), "bu")
        self.assertEqual(b.hedef({"tags": "cihaz:c-00000000"}), "bu")  # kimlikle de eşleşir
        self.assertEqual(b.hedef({"tags": "x\ncihaz:cihaz-ornek-b"}), "baska")
        self.assertIsNone(b.hedef({"tags": "x"}))

    def test_baglam_hatalari(self):
        with sahte_cihaz(hata="mod", ozel=False):
            self.assertFalse(kisisel.cihaz_baglami("/yok").ozel_kapali)  # mod bilinmiyor: bugünkü davranış
        with sahte_cihaz(hata="ozel"):
            self.assertTrue(kisisel.cihaz_baglami("/yok").ozel_kapali)  # gizlilikte kuşkuda gösterme
        with sahte_cihaz(hata="kimlik"):
            b = kisisel.cihaz_baglami("/yok")
            self.assertTrue(b.dalli)
            self.assertEqual(b.hedef({"tags": "cihaz:cihaz-ornek-a"}), "baska")


class TaskKomutu(VaultCase):
    def cli(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*args, "--vault", str(self.root)])
        self.assertEqual(rc, code, err.getvalue())
        return out.getvalue(), err.getvalue()

    def liste(self, *extra):
        import json
        return json.loads(self.cli("task", "list", "--json", *extra)[0])

    def test_add_set_done_etiketi_korur(self):
        self.cli("task", "add", "Yedek diskini kontrol et", "--cihaz", "Cihaz-Ornek-A")
        self.cli("task", "add", "Etiketsiz iş")
        rows = {r["text"]: r for r in self.liste()}
        self.assertEqual(rows["Yedek diskini kontrol et"]["cihaz"], ["cihaz-ornek-a"])
        self.assertNotIn("cihaz", rows["Etiketsiz iş"])
        tid = rows["Yedek diskini kontrol et"]["id"]
        self.cli("task", "set", tid, "--state", "waiting")
        (r,) = [r for r in self.liste() if r["text"] == "Yedek diskini kontrol et"]
        self.assertEqual((r["task_state"], r["cihaz"]), ("waiting", ["cihaz-ornek-a"]))
        self.cli("task", "set", r["id"], "--state", "open", "--cihaz", "cihaz-ornek-b")
        (r,) = [r for r in self.liste() if r["text"] == "Yedek diskini kontrol et"]
        self.assertEqual(r["cihaz"], ["cihaz-ornek-b"])
        self.cli("task", "done", r["id"])
        (r,) = [r for r in self.liste("--all") if r["text"] == "Yedek diskini kontrol et"]
        self.assertEqual((r["task_state"], r["cihaz"]), ("done", ["cihaz-ornek-b"]))

    def test_list_cihaz_suzgeci_ve_metin(self):
        self.cli("task", "add", "A işi", "--cihaz", "cihaz-ornek-a")
        self.cli("task", "add", "B işi", "--cihaz", "cihaz-ornek-b")
        self.assertEqual([r["text"] for r in self.liste("--cihaz", "cihaz-ornek-a")], ["A işi"])
        out, _ = self.cli("task", "list")
        self.assertIn("A işi · cihaz cihaz-ornek-a", out)

    def test_gecersiz_ad_yazmaz(self):
        _, err = self.cli("task", "add", "Bozuk", "--cihaz", "bozuk ad", code=2)
        self.assertIn("geçersiz cihaz adı", err)
        self.assertEqual(self.notes(), [])


class Kart(VaultCase):
    def card(self):
        return inject.build_card(self.root, "global", now=NOW, short_ids=False).text

    def isler(self, text):
        sec = text.split("## " + inject.SECTION_TITLES["Açık işler"], 1)[1].split("\n## ", 1)[0]
        return [ln for ln in sec.splitlines() if ln.startswith("- [")]

    def setUp(self):
        super().setUp()
        self.w(is_("Etiketsiz iş", due="2026-11-20"),
               is_("Başka cihazın işi", cihaz="cihaz-ornek-b", due="2026-11-13"),
               is_("Bu cihazın işi", cihaz="cihaz-ornek-a", due="2026-11-30"))

    def test_tek_dal_kart_bugunku_gibi(self):
        bugun = self.card()
        with sahte_cihaz(mod="tek-dal"):
            self.assertEqual(self.card(), bugun)
        lines = self.isler(bugun)
        self.assertIn("Başka cihazın işi", lines[0])  # vade sırası, işaret yok
        self.assertNotIn("device", bugun)

    def test_dalli_bu_cihaz_once_baskasi_kartta_yok(self):
        # Kart sadeleştirme: başka cihaza bırakılan iş (vadesi geçmiş olsa da) kartta yer tutmaz; yalnız sayılır.
        with sahte_cihaz():
            text = self.card()
        lines = self.isler(text)
        self.assertIn(f"{inject.FOR_THIS_DEVICE} Bu cihazın işi", lines[0])
        self.assertIn("Etiketsiz iş", lines[1])
        self.assertNotIn("device", lines[1])
        self.assertEqual(len(lines), 2)
        self.assertNotIn("Başka cihazın işi", text)
        self.assertIn(inject.OTHER_TASKS_LINE.format(n=1, baska=" (1 assigned to other devices)"), text)

    def test_kimlikle_eslesir(self):
        with sahte_cihaz(ad="cihaz-ornek-c", kid="c-00000000"):
            self.w(is_("Kimliğe bırakılan iş", cihaz="c-00000000"))
            lines = self.isler(self.card())
        self.assertIn(f"{inject.FOR_THIS_DEVICE} Kimliğe bırakılan iş", lines[0])


if __name__ == "__main__":
    unittest.main()
