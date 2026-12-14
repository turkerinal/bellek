"""Tur ekinin kesinliği: paya sığmayan konu aramanın yerini yemez.

Ölçüm (2026-12-14, gerçek mesajlar yeniden oynatıldı): kalabalık bir konunun adı geçince kuralları bütçenin tamamını
alıyor, arama hiç kayıt döndüremiyordu.
"""
from bellek import constants as C
from bellek import inject
from tests.helpers import NOW, VaultCase, draft


def kural(metin, konu):
    return draft(metin, kind="preference", extra={"topic": konu})


class KalabalikKonu(VaultCase):
    KONULAR = ["yazıcı kartuşu", "bahçe sulaması", "kahve siparişi", "kış lastiği", "fatura arşivi", "kitap listesi",
               "spor takvimi", "boya numunesi", "yedek anahtar", "balkon çiçeği", "kargo takibi", "pil değişimi"]

    def setUp(self):
        super().setUp()
        self.kurallar = [self.w(kural(f"Atölye içinde {k} " + "ayrıntısı " * 25 + f"ayrı tutulur {n}", "atolye"))[0].id
                         for n, k in enumerate(self.KONULAR * 2)]
        self.kayit = self.w(draft("Lehim istasyonu sıcaklığı atölye denemesinde 340 derece ölçüldü."))[0].id

    def ek(self, mesaj, oturum="s"):
        return inject.prompt_context(self.root, mesaj, "global", now=NOW, session=oturum, turn_id="t")

    def eklenen(self, oturum="s"):
        from bellek import index
        conn = index.connect(self.root)
        try:
            return inject.session_injected_ids(conn, oturum)
        finally:
            conn.close()

    def test_sigmayan_konu_aramanin_yerini_almaz(self):
        self.ek("atölye lehim istasyonu sıcaklığı kaçtı")
        ids = self.eklenen()
        self.assertIn(self.kayit, ids)
        self.assertLessEqual(len(ids & set(self.kurallar)), C.get("recall_limit"))

    def test_sigmayan_konunun_ilgili_kurali_gelir(self):
        self.ek("atölye için kargo takibi nasıl olacak")
        ilgili = {i for i, k in zip(self.kurallar, self.KONULAR * 2) if k == "kargo takibi"}
        self.assertTrue(self.eklenen() & ilgili)

    def test_ilgisiz_mesajda_sigmayan_konu_bosuna_eklenmez(self):
        txt, st = self.ek("atölye nasıl gidiyor")
        self.assertEqual(self.eklenen() & set(self.kurallar), set())
        self.assertEqual(st["topics_omitted"], len(self.kurallar))
        self.assertIn(f"(+{len(self.kurallar)} more related records not shown", txt)  # D6: sessizce düşmez
        self.assertLess(len(txt), 120)  # kayıt yokken uzun üstbilgi basılmaz

    def test_sigan_konu_eskisi_gibi_tam_gelir(self):
        a = self.w(kural("Varsayılan boyut orta olsun", "tezgah"))[0].id
        b = self.w(kural("Cila bitince bir gün beklenir", "tezgah"))[0].id
        self.ek("tezgah ile şu işi yap")
        self.assertLessEqual({a, b}, self.eklenen())

    def test_kalan_kurallar_sigacak_kadar_azalinca_da_dokulmez(self):
        # Boyut, oturumda gösterilmiş olanlar dahil bütün konudan hesaplanır; yoksa sonraki turlarda kalanlar dökülürdü.
        from bellek import index
        conn = index.connect(self.root)
        try:
            metin = {r["id"]: r["text"] for r in conn.execute("SELECT id, text FROM notes_meta")}
            gorulen = self.kurallar[:-3]
            inject.record_injection(conn, NOW, "s", "t0", [(i, f"- [{i}] {metin[i]}") for i in gorulen], metin)
        finally:
            conn.close()
        self.ek("atölye nasıl gidiyor")
        self.assertEqual(self.eklenen() & set(self.kurallar[-3:]), set())

    def test_kart_satiri_tam_gelme_sozu_vermez_ve_uzamaz(self):
        # Uzayan konu satırı, sınırdaki kartlardan birer kaydı dışarı itiyordu (ölçüm: 136 kartın 3'ü).
        eski = "they arrive in full when the topic comes up"
        yeni = "related ones arrive when the topic comes up"
        self.assertIn(yeni, inject.TOPIC_LINE)
        self.assertLessEqual(len(yeni), len(eski))
