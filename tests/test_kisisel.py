"""Kişisel katman (0.77.0): kişiler, yıllık tarihler, rutinler — mevcut `fact` kaydı, yeni alan yok.

Bu dosyadaki bütün adlar ve tarihler uydurmadır; kişi varlıkları `kisi-ornek` önekini taşır (bkz. TestVerisi).
"""

import re
from datetime import date
from pathlib import Path

from bellek import constants as C
from bellek import index, inject, kisisel

from .helpers import NOW, VaultCase, draft

TODAY = date.fromisoformat(NOW[:10])  # 2026-11-12


def kisi(text, ad="ornek", attribute="not", tags=(), authored_by="user", **extra):
    ex = {"tags": list(tags), **extra}
    if authored_by == "user":
        ex["_user_verified"] = True
    return draft(text, entity=f"kisi-{ad}", attribute=attribute, authored_by=authored_by, extra=ex)


class Etiket(VaultCase):
    def test_yillik_ve_hatirlat(self):
        self.assertEqual(kisisel.yillik(["tarih", "yillik:03-14"]), (3, 14))
        self.assertEqual(kisisel.hatirlat(["hatirlat:7"]), 7)
        self.assertIsNone(kisisel.yillik(["yillik:13-01", "yillik:3-14"]))
        self.assertEqual(kisisel.yillik(["yillik:02-29"]), (2, 29))

    def test_bozuk_etiketler(self):
        self.assertEqual(kisisel.bozuk_etiketler(["yillik:02-30", "hatirlat:x", "yillik:01-01", "kisi"]),
                         ["yillik:02-30", "hatirlat:x"])

    def test_sonraki_tarih_ve_artik_yil(self):
        self.assertEqual(kisisel.sonraki(11, 20, TODAY), date(2026, 11, 20))
        self.assertEqual(kisisel.sonraki(1, 5, TODAY), date(2027, 1, 5))
        self.assertEqual(kisisel.sonraki(11, 12, TODAY), TODAY)
        self.assertEqual(kisisel.sonraki(2, 29, TODAY), date(2027, 2, 28))  # 2027 artık değil
        self.assertEqual(kisisel.sonraki(2, 29, date(2028, 1, 1)), date(2028, 2, 29))

    def test_ad_eslesmesi(self):
        adlar = ["ornek", "ornek-deneme", "al"]
        self.assertEqual(kisisel.adlar_gecen("Ornek'in doğum günü ne zaman?", adlar), ["ornek"])
        self.assertEqual(kisisel.adlar_gecen("ÖRNEK DENEME geldi", adlar), ["ornek", "ornek-deneme"])
        self.assertEqual(kisisel.adlar_gecen("Ornekler hazır", adlar), [])
        self.assertEqual(kisisel.adlar_gecen("al bunu", adlar), [])  # AD_MIN altı

    def test_gece_disi(self):
        self.assertTrue(kisisel.gece_disi({"entity": "kisi-ornek", "visibility": "internal", "tags": ""}))
        self.assertTrue(kisisel.gece_disi({"entity": "rutin", "visibility": "internal", "tags": ""}))
        self.assertTrue(kisisel.gece_disi({"entity": None, "visibility": "internal", "tags": "yillik:01-02"}))
        self.assertTrue(kisisel.gece_disi({"entity": "sunucu", "visibility": "private", "tags": ""}))
        self.assertFalse(kisisel.gece_disi({"entity": "sunucu", "visibility": "internal", "tags": "port"}))


class KartBolumu(VaultCase):
    def card(self, **kw):
        return inject.build_card(self.root, "global", now=NOW, **kw)

    def test_yaklasan_tarih_en_yakini_once(self):
        self.w(kisi("Ornek Kisi'nin doğum günü 20 Kasım.", attribute="dogum-gunu", tags=["tarih", "yillik:11-20"]),
               kisi("Deneme Kisi'nin doğum günü 13 Kasım.", ad="ornek-deneme", attribute="dogum-gunu",
                    tags=["tarih", "yillik:11-13"]))
        text = self.card().text
        sec = text.split("## " + inject.SECTION_TITLES[inject.USER_SECTION], 1)[1]
        lines = [ln for ln in sec.splitlines() if ln.startswith("- [")]
        self.assertRegex(lines[0], r"tomorrow \(11-13\): Deneme")
        self.assertRegex(lines[1], r"in 8 days \(11-20\): Ornek")
        self.assertIn("People: ornek · ornek-deneme", sec)
        self.assertIn("Never record their health", sec)

    def test_pencere_disi_tarih_gosterilmez_hatirlat_genisletir(self):
        self.w(kisi("Uzak tarih 1 Ocak.", attribute="yildonumu", tags=["yillik:01-01"]),
               kisi("Hatırlatmalı tarih 5 Ocak.", ad="ornek-iki", attribute="yildonumu",
                    tags=["yillik:01-05", "hatirlat:60"]))
        text = self.card().text
        self.assertNotIn("Uzak tarih", text)
        self.assertIn("in 54 days (01-05): Hatırlatmalı", text)

    def test_en_cok_n_tarih(self):
        n = C.get("card_dates_max")
        for i in range(n + 2):
            self.w(kisi(f"Tarih numara {i}.", ad=f"ornek-k{i}", attribute="dogum-gunu",
                        tags=[f"yillik:11-{13 + i:02d}"]))
        card = self.card()
        dates = [ln for ln in card.text.splitlines() if re.search(r"\(11-\d\d\): Tarih", ln)]
        self.assertEqual(len(dates), n)
        self.assertGreaterEqual(card.omitted_budget, 2)

    def test_ajan_ve_private_kayit_karta_girmez(self):
        self.w(kisi("Ajan tarih 13 Kasım.", ad="ornek-ajan", attribute="dogum-gunu", tags=["yillik:11-13"],
                    authored_by="agent"),
               kisi("Gizli tarih 14 Kasım.", ad="ornek-gizli", attribute="dogum-gunu", tags=["yillik:11-14"],
                    visibility="private"))
        text = self.card().text
        self.assertNotIn("Ajan tarih", text)
        self.assertNotIn("Gizli tarih", text)
        self.assertNotIn(inject.SECTION_TITLES[inject.USER_SECTION], text)

    def test_bos_bolum_basilmaz_ve_butce_korunur(self):
        self.assertNotIn(inject.SECTION_TITLES[inject.USER_SECTION], self.card().text)
        for i in range(40):
            self.w(kisi(f"Kisi {i} kullanıcının tanıdığı.", ad=f"ornek-uzun-bir-ad-{i}"))
        card = self.card(budget=1200)
        self.assertLessEqual(len(card.text), 1200)
        line = next(ln for ln in card.text.splitlines() if ln.startswith("People: "))
        self.assertLessEqual(len(line), inject.PEOPLE_LINE_MAX)
        self.assertRegex(line, r"\(\+\d+\)")

    def test_paylar_toplami_bir(self):
        self.assertAlmostEqual(sum(s for _, s in inject.SECTIONS), 1.0)
        # Varsayılan kartta sabit notların tavanı değişmedi (0,22 × 8.400 > 1.800).
        self.assertGreaterEqual(C.get("card_budget_chars") * inject.SECTIONS[0][1], inject.PIN_SHARE_MAX)

    def test_dokum_toplami_tutar(self):
        self.w(kisi("Ornek Kisi'nin doğum günü 20 Kasım.", attribute="dogum-gunu", tags=["yillik:11-20"]))
        card = self.card()
        b = inject.breakdown(card)
        self.assertEqual(b["header"] + b["headings"] + b["prefix"] + b["item_text"] + b["more_lines"]
                         + b["separators"], b["total"])
        self.assertIn(inject.USER_SECTION, b["sections"])

    def test_anahtarli_yeni_yazim_eskisini_gecersiz_kilar(self):
        self.w(kisi("Ornek Kisi'nin doğum günü 20 Kasım.", attribute="dogum-gunu", tags=["yillik:11-20"]))
        self.w(kisi("Ornek Kisi'nin doğum günü 21 Kasım.", attribute="dogum-gunu", tags=["yillik:11-21"]),
               now="2026-11-12T13:00:00Z")
        text = self.card().text
        self.assertNotIn("20 Kasım", text)
        self.assertIn("in 9 days (11-21)", text)


class TurBasi(VaultCase):
    def test_ad_gecince_kisinin_kayitlari_gelir(self):
        self.w(kisi("Ornek kullanıcının kuzeni.", attribute="yakinlik"),
               kisi("Deneme kullanıcının iş arkadaşı.", ad="ornek-iki", attribute="yakinlik"))
        text, stats = inject.prompt_context(self.root, "Ornek'e ne alsam?", "global", now=NOW, session="s1",
                                            turn_id="t1")
        self.assertIn("(person ornek) Ornek kullanıcının kuzeni.", text)
        self.assertNotIn("iş arkadaşı", text)
        self.assertEqual(stats["people"], ["ornek"])
        # Oturumda bir kez: ikinci turda yeniden gelmez.
        text2, _ = inject.prompt_context(self.root, "Ornek için bir fikir daha", "global", now=NOW, session="s1",
                                         turn_id="t2")
        self.assertNotIn("(person ornek)", text2)

    def test_private_kisi_kaydi_gelmez(self):
        self.w(kisi("Ornek hakkında gizli bir not.", attribute="not", visibility="private"))
        text, _ = inject.prompt_context(self.root, "Ornek nasıl?", "global", now=NOW, session="s1", turn_id="t1")
        self.assertNotIn("gizli bir not", text)


class Indeks(VaultCase):
    def test_etiketler_indekste(self):
        self.w(kisi("Ornek Kisi'nin doğum günü 20 Kasım.", attribute="dogum-gunu", tags=["tarih", "yillik:11-20"]))
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT tags FROM notes_meta WHERE entity='kisi-ornek'").fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0].split("\n"), ["tarih", "yillik:11-20"])


class TestVerisi(VaultCase):
    """Açık depo kuralı: testlerdeki her kişi varlığı uydurma `kisi-ornek` önekini taşır."""

    def test_test_verisindeki_kisi_varliklari_ornek_onekli(self):
        here = Path(__file__).resolve().parent
        bad = []
        for p in sorted(here.rglob("*")):
            if p.suffix not in (".py", ".md", ".json", ".jsonl") or not p.is_file():
                continue
            txt = p.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"kisi-(?!ornek)[a-z0-9][a-z0-9-]*", txt):
                bad.append(f"{p.relative_to(here)}: {m.group(0)}")
        self.assertEqual(bad, [])


class Doktor(VaultCase):
    def test_bozuk_etiket_uyarilir(self):
        from bellek import doctor
        self.w(kisi("Ornek Kisi'nin doğum günü 30 Şubat.", attribute="dogum-gunu", tags=["yillik:02-30"]))
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any(w.startswith("kişisel etiket: 1 kayıtta") for w in rep["warnings"]), rep["warnings"])
        self.assertEqual(rep["info"]["kisisel_bozuk_etiket"][0]["tags"], ["yillik:02-30"])

    def test_gecerli_etiket_uyarilmaz(self):
        from bellek import doctor
        self.w(kisi("Ornek Kisi'nin doğum günü 29 Şubat.", attribute="dogum-gunu", tags=["yillik:02-29", "hatirlat:3"]))
        rep = doctor.check(self.root, NOW)
        self.assertFalse(any(w.startswith("kişisel etiket") for w in rep["warnings"]))

