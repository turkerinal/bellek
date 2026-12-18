"""Cihaz etiketleri ve özel kayıt kuralı; kişisel bilgi tarayıcısı (0.77.0 gizlilik düzeltmeleri).

S-163: kişiler, yıllık tarihler ve rutinler katmanı kaldırıldı. Bu dosyadaki bütün adlar ve tarihler uydurmadır;
kişi varlıkları `kisi-ornek` önekini taşır (bkz. TestVerisi).
"""

import re
from pathlib import Path

from bellek import constants as C
from bellek import index, inject, kisisel

from .helpers import NOW, VaultCase, draft


def kisi(text, ad="ornek", attribute="not", tags=(), authored_by="user", **extra):
    ex = {"tags": list(tags), **extra}
    if authored_by == "user":
        ex["_user_verified"] = True
    return draft(text, entity=f"kisi-{ad}", attribute=attribute, authored_by=authored_by, extra=ex)


class Kurallar(VaultCase):
    def test_gece_disi_yalniz_private(self):
        self.assertTrue(kisisel.gece_disi({"entity": "sunucu", "visibility": "private", "tags": ""}))
        self.assertFalse(kisisel.gece_disi({"entity": "kisi-ornek", "visibility": "internal", "tags": ""}))
        self.assertFalse(kisisel.gece_disi({"entity": None, "visibility": "internal", "tags": "yillik:01-02"}))
        self.assertTrue(kisisel.ozel_kayit_mi({"visibility": "private"}))
        self.assertFalse(kisisel.ozel_kayit_mi({"visibility": "internal", "entity": "rutin"}))
        self.assertEqual(kisisel.ozel_disi_sql("m").strip(), "AND m.visibility != 'private'")

    def test_kartta_kullanici_hakkinda_bolumu_yok(self):
        self.assertNotIn("Kullanıcı hakkında", [n for n, _ in inject.SECTIONS])
        self.assertAlmostEqual(sum(x for _, x in inject.SECTIONS), 1.0)
        self.assertGreaterEqual(C.get("card_budget_chars") * inject.SECTIONS[0][1], inject.PIN_SHARE_MAX)

    def test_cihaz_etiketi(self):
        self.assertEqual(kisisel.cihaz_etiketi("Laptop"), "cihaz:laptop")
        self.assertEqual(kisisel.cihazlar(["cihaz:a", "cihaz:A", "x", "cihaz:!"]), ["a"])
        with self.assertRaises(ValueError):
            kisisel.cihaz_etiketi("bozuk ad")


class Indeks(VaultCase):
    def test_etiketler_indekste(self):
        self.w(draft("Sunucu yedeği haftalık alınır.", entity="sunucu", attribute="yedek",
                     extra={"tags": ["yedek", "cihaz:laptop"]}))
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT tags FROM notes_meta WHERE entity='sunucu'").fetchone()
        finally:
            conn.close()
        self.assertEqual(row[0].split("\n"), ["yedek", "cihaz:laptop"])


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
    """Özet/UUID/base64 içindeki rastlantısal rakam dizisi ve sipariş numarası kart ya da kimlik sayılmaz;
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
    """Gece LLM turları `private` kayıt metnini sağlayıcıya göndermez (S-163: kişi kaydı artık sıradan `fact`)."""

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
            self.assertFalse(any("Gizli" in t for t in got), got)
