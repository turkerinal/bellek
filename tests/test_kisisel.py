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


# --- 0.77.0 gizlilik düzeltmeleri -------------------------------------------------------------------------
# Numaralar kamuya açık örneklerdir: Visa test kartı, IBAN standart örneği, sağlama toplamı tutan uydurma kimlik.
KART = "4111 1111 1111 1111"
IBAN = "GB82 WEST 1234 5698 7654 32"
TCKN = "10000000146"


class Tarayici(VaultCase):
    def test_desenler_tam_duzeyde_yakalar(self):
        from bellek import secretscan
        self.assertEqual(secretscan.scan(f"kart {KART}"), ["card_number"])
        self.assertEqual(secretscan.scan(f"hesap {IBAN}"), ["iban"])
        self.assertEqual(secretscan.scan(f"kimlik {TCKN}"), ["tc_kimlik"])

    def test_saglama_tutmayan_ve_benzer_sayilar_yakalanmaz(self):
        from bellek import secretscan
        for s in ("4111 1111 1111 1112", "GB83 WEST 1234 5698 7654 32", "10000000147",
                  "1700000000123", "05321234567", "0000 0000 0000 0000", "sürüm 2026.11.12"):
            self.assertEqual(secretscan.scan(s), [], s)

    def test_kesin_duzey_kaynak_kodda_alarm_vermez(self):
        from bellek import secretscan
        self.assertEqual(secretscan.scan(f"{KART} {IBAN} {TCKN}", level="kesin"), [])

    def test_kayit_yazimi_reddedilir_deger_basilmaz(self):
        (r,) = self.w(kisi(f"Ornek'in hesabı {IBAN}.", attribute="hesap"))
        self.assertEqual(r.status, "rejected", r)
        self.assertIn("iban", r.reason)
        self.assertNotIn("WEST", r.reason)
        self.assertEqual(self.notes(), [])

    def test_maskeleme(self):
        from bellek import secretscan
        out = secretscan.redact(f"kart {KART} bitti")
        self.assertNotIn("1111", out)
        self.assertIn("[GIZLI]", out)


class SayiYanlisAlarm(VaultCase):
    """S-136: özet/UUID/base64 içindeki rastlantısal rakam dizisi ve sipariş numarası kart ya da kimlik sayılmaz;
    gerçek kart yazımları yakalanmaya devam eder. Eskiden kaydın `source.hash` değeri binde bir reddediliyordu."""

    def test_belirtec_icindeki_rakam_dizisi_yakalanmaz(self):
        from bellek import secretscan
        for s in ("9f4111111111111111e0", "a10000000146b", "68537664-5177-4955-8acd-b00b7375b986",
                  "x/4111111111111111+y", "4111111111111111-son"):
            self.assertEqual(secretscan.scan(s), [], s)

    def test_kaynak_ozeti_kaydi_reddettirmez(self):
        from bellek import secretscan
        meta = {"text": "Zeplin sunucusu 2222 portunda dinler.",
                "source": {"type": "file", "hash": "3c9f4111111111111111e0a10000000146b7d2"}}
        self.assertEqual(secretscan.scan_record(meta), [])

    def test_rastgele_ozetlerde_alarm_yok(self):
        import hashlib
        from bellek import secretscan
        hits = [h for h in (hashlib.sha256(str(i).encode()).hexdigest() for i in range(20000)) if secretscan.scan(h)]
        self.assertEqual(hits, [])

    def test_ag_onegi_ve_gruplama(self):
        from bellek import secretscan
        # Luhn tutuyor ama hiçbir kart ağının öneki değil; karışık ayraç ve yarım gruplama kart yazımı değil.
        for s in ("2000000000000006", "4111 1111-1111 1111", "41111111-1111-1111"):
            self.assertEqual(secretscan.scan(s), [], s)
        for s in ("5105 1051 0510 5100", "5105-1051-0510-5100", "kart 4111111111111111'dir", "kart 4111111111111111-12/27"):
            self.assertEqual(secretscan.scan(s), ["card_number"], s)

    def test_siparis_baglami(self):
        from bellek import secretscan
        self.assertEqual(secretscan.scan("sipariş no 4111111111111111"), [])
        self.assertEqual(secretscan.scan("Kargo takip: 5105105105105100"), [])
        # Gruplu yazım ve kart sözcüğü bağlamı geçersiz kılar.
        self.assertEqual(secretscan.scan("takip no 4111 1111 1111 1111"), ["card_number"])
        self.assertEqual(secretscan.scan("sipariş kartı 4111111111111111"), ["card_number"])
        self.assertEqual(secretscan.scan(f"sipariş 1\nkart {KART.replace(' ', '')}"), ["card_number"])


class GeceDislamasi(VaultCase):
    """Gece LLM turları kişisel ve `private` kayıt metnini sağlayıcıya göndermez."""

    def ciftler(self):
        self.w(draft("Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."))
        self.w(draft("Sunucu yedeği her gece restic ile alınır.", source={"type": "tool", "ref": "b1"}),
               now="2026-11-12T13:00:00Z")
        self.w(draft("Ornek pazar günleri saat onda yüzmeye gider ve dönüşte kahve içer.", entity="kisi-ornek",
                     attribute="rutin-a"))
        self.w(draft("Ornek pazar günleri yüzmeye gider.", entity="kisi-ornek", attribute="rutin-b",
                     source={"type": "tool", "ref": "b2"}), now="2026-11-12T13:00:00Z")
        self.w(draft("Gizli proje kodu her gece saat ikide derlenir ve imzalanır.", extra={"visibility": "private"}))
        self.w(draft("Gizli proje kodu her gece derlenir.", extra={"visibility": "private"},
                     source={"type": "tool", "ref": "b3"}), now="2026-11-12T13:00:00Z")

    def test_benzerlik_adaylari(self):
        from bellek import similar
        self.ciftler()
        conn = index.connect(self.root)
        try:
            hepsi = similar.pairs(conn, 0.3)
            gece = similar.pairs(conn, 0.3, gece_disi=True)
        finally:
            conn.close()
        metin = lambda ps: " ".join(p[k]["text"] for p in ps for k in ("older", "newer"))
        self.assertIn("yüzmeye", metin(hepsi))
        self.assertIn("Gizli proje", metin(hepsi))
        self.assertNotIn("yüzmeye", metin(gece))
        self.assertNotIn("Gizli proje", metin(gece))
        self.assertIn("restic", metin(gece), "kişisel olmayan çift aday kalmalı")

    def test_run_llm_istemi(self):
        import json
        from bellek import llm, night
        self.ciftler()
        bodies = []

        def fetch(path, body):
            bodies.append(json.dumps(body, ensure_ascii=False))
            return {"choices": [{"message": {"content": json.dumps({"etiket": "farkli", "guven": 0.9})}}]}

        night.run_llm(self.root, "2026-11-12T14:00:00Z", cfg=llm.Config(fetch=fetch))
        sent = "\n".join(bodies)
        self.assertIn("restic", sent, "kişisel olmayan çift yine sorulmalı")
        self.assertNotIn("yüzmeye", sent)
        self.assertNotIn("Gizli proje", sent)

    def test_doktor_bakimi_kiyas_kayitlari(self):
        from bellek import doktorbakim
        self.w(draft("Yedek sunucusu restic deposu haftalık budanır ve doğrulanır.", entity="sunucu"))
        self.w(draft("Yedek sunucusu restic deposu artık günlük budanır ve doğrulanır.", entity="sunucu",
                     source={"type": "tool", "ref": "c1"}),
               draft("Ornek yedek sunucusu restic deposu budanır diye sordu ve doğrulanır dedi.", entity="kisi-ornek",
                     attribute="soru", source={"type": "tool", "ref": "c2"}),
               draft("Gizli yedek sunucusu restic deposu budanır ve doğrulanır.", extra={"visibility": "private"},
                     source={"type": "tool", "ref": "c3"}),
               now="2026-11-12T13:00:00Z")
        conn = index.connect(self.root)
        try:
            state = index.validity(conn)
            rec = conn.execute("SELECT * FROM notes_meta WHERE text LIKE '%haftalık%'").fetchone()
            newer = [r["text"] for r in doktorbakim._newer(conn, rec, state)]
            recent = [r["text"] for r in doktorbakim._recent(conn, "Yedek sunucusu", "", "2026-01-01")]
        finally:
            conn.close()
        for got in (newer, recent):
            self.assertTrue(any("günlük" in t for t in got), got)
            self.assertFalse(any("Ornek" in t or "Gizli" in t for t in got), got)
