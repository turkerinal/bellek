"""Sorgu ve kayıt aynı sözcüğün başka çekimini taşıyınca otomatik arama kaydı bulur; dil tablosu yoktur.

Ek budayıcı yalnız Türkçedir. Çekim, uzun ortak başla tanınır ve sorgu teriminin alternatifidir: kapının saydığı terim
sayısı değişmez, asıl sözcüğü taşıyan kayıt önde kalır.
"""

from unittest import mock

from bellek import constants as C
from bellek import index, recall
from bellek.retrieval import terms as T

from .helpers import NOW, VaultCase, draft


class Cekim(VaultCase):
    def _yaz(self, *metinler):
        return [self.w(draft(m))[0].id for m in metinler]

    def _ara(self, q, mode="strict"):
        return [h.id for h in recall.search(self.root, q, scope="global", now=NOW, log=False, vector=False, mode=mode).hits]

    def test_dillerde_cekim_farki_bulunur(self):
        vakalar = (("Databases are replicated to the second region.", "database replication"),
                   ("Die Rechnungen werden monatlich verschickt.", "Rechnung verschicken"),
                   ("Les traductions sont relues par deux personnes.", "traduction personne"),
                   ("Договоры подписывает директор.", "подписание договора директором"),
                   ("Las facturas se archivan cada trimestre.", "archivar factura"))
        idler = self._yaz(*(m for m, _ in vakalar))
        for (_, q), i in zip(vakalar, idler, strict=True):
            with self.subTest(q):
                self.assertEqual(self._ara(q)[:1], [i])

    def test_asil_sozcuk_cekimin_onunde(self):
        cekim, asil = self._yaz("Database replicated nightly offsite.", "Database replication nightly offsite.")
        self.assertEqual(self._ara("database replication"), [asil, cekim])

    def test_aciklama_cekimi_yakin_anlamdan_ayirir(self):
        self._yaz("Databases are replicated to the second region.")
        ex = recall.search(self.root, "database replication", scope="global", now=NOW, log=False, vector=False,
                           explain=True).hits[0].explain
        self.assertEqual(ex["cekim"]["replication"], ["replicatet"])  # dizindeki sadeleşmiş biçim
        self.assertNotIn("yakin_anlam", ex)

    def test_tek_ortak_cekim_iki_terimli_kapiyi_gecmez(self):
        self._yaz("Contracts are archived in the basement.")
        self.assertEqual(self._ara("contrast of the monitor"), [])

    def test_kisa_ve_rakamli_terim_cekim_almaz(self):
        self._yaz("Station gpt5turbo1 alpha.", "Status gpt5turbo2 beta.")
        conn = index.connect(self.root)
        try:
            self.assertEqual(T.cekim_alternatifleri(conn, ["stat", "gpt5turbo3"]), {})
        finally:
            conn.close()

    def test_uzak_akraba_oran_esiginde_elenir(self):
        self._yaz("International shipping internationalization guide.")
        conn = index.connect(self.root)
        try:
            self.assertEqual(T.cekim_alternatifleri(conn, ["internet"]), {})
            with mock.patch.dict(C.CONSTANTS["cekim_onek_orani"], {"value": 0.3}):
                self.assertTrue(T.cekim_alternatifleri(conn, ["internet"]))
            with mock.patch.dict(C.CONSTANTS["cekim_onek_min"], {"value": 99}):
                self.assertEqual(T.cekim_alternatifleri(conn, ["internationale"]), {})
        finally:
            conn.close()

    def test_uzun_mesajda_calismaz(self):
        self._yaz("Databases are replicated.")
        conn = index.connect(self.root)
        try:
            self.assertIn("replication", T.cekim_alternatifleri(conn, ["replication"]))
            uzun = ["replication"] + [f"dolgu{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(C.get("cekim_terim_ust"))]
            self.assertEqual(T.cekim_alternatifleri(conn, uzun), {})
        finally:
            conn.close()
