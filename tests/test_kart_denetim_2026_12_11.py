"""Denetim 2026-12-11: kartta vadesi geçmiş iş işareti ve kanca episode'larının gerçek oturum notunu itmemesi."""

from bellek import constants as C
from bellek import inject

from .helpers import NOW, VaultCase, draft


class KartGecikme(VaultCase):
    def test_vadesi_gecmis_is_isaretlenir(self):
        self.w(draft("Faturayı öde", kind="task", extra={"state": "open", "due": "2026-11-10"}),
               draft("Raporu gönder", kind="task", extra={"state": "open", "due": "2026-11-20"}))
        text = inject.build_card(self.root, "global", now=NOW).text
        gec = next(ln for ln in text.splitlines() if "Faturayı öde" in ln)
        ileri = next(ln for ln in text.splitlines() if "Raporu gönder" in ln)
        self.assertIn("due 2026-11-10 · overdue", gec)
        self.assertNotIn("overdue", ileri)

    def test_bugun_vadeli_is_gecikmis_sayilmaz(self):
        self.w(draft("Bugünkü iş", kind="task", extra={"state": "open", "due": NOW[:10]}))
        text = inject.build_card(self.root, "global", now=NOW).text
        self.assertNotIn("overdue", text)


class KartKancaEpisode(VaultCase):
    def test_kanca_episodelari_gercek_notu_itmez(self):
        n = C.get("card_recent_episodes")
        self.w(draft("Gerçek oturum: yedekleme planı konuşuldu", kind="episode", authored_by="agent"),
               now="2026-11-10T12:00:00Z")
        for i in range(n + 1):
            self.w(draft(f"Oturum {i}: 1 dosya değişti, hafıza kaydı yazılmadı", kind="episode", authored_by="hook"),
                   now=f"2026-11-11T12:0{i}:00Z")
        text = inject.build_card(self.root, "global", now=NOW).text
        self.assertIn("Gerçek oturum: yedekleme planı", text)
