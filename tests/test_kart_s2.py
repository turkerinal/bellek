"""İkinci denetim 2026-12-12: kartta uzun süredir güncellenmeyen vadesiz iş yaşıyla işaretlenir."""

from datetime import date, timedelta

from bellek import constants as C
from bellek import inject

from .helpers import NOW, VaultCase, draft


def _gun_once(n: int) -> str:
    return (date.fromisoformat(NOW[:10]) - timedelta(days=n)).isoformat() + "T09:00:00Z"


class BayatIs(VaultCase):
    def satir(self, metin: str) -> str:
        # Proje kartı: global kartta eski vadesiz iş satırı yok, yalnız sayı satırında sayılır (kart sadeleştirme).
        text = inject.build_card(self.root, "projx", now=NOW).text
        return next(ln for ln in text.splitlines() if metin in ln)

    def test_eski_vadesiz_is_yasiyla_isaretlenir(self):
        n = C.get("card_stale_task_days")
        self.w(draft("Eski iş", kind="task", extra={"state": "open", "scope": "projx"}), now=_gun_once(n + 3))
        self.assertIn(f"· open {n + 3}d, still current?", self.satir("Eski iş"))

    def test_yeni_vadesiz_is_isaretlenmez(self):
        n = C.get("card_stale_task_days")
        self.w(draft("Taze iş", kind="task", extra={"state": "open", "scope": "projx"}), now=_gun_once(n - 1))
        self.assertNotIn("still current", self.satir("Taze iş"))

    def test_vadeli_is_yas_isareti_almaz(self):
        n = C.get("card_stale_task_days")
        self.w(draft("Vadeli eski iş", kind="task", extra={"state": "open", "due": "2099-01-01", "scope": "projx"}), now=_gun_once(n + 10))
        ln = self.satir("Vadeli eski iş")
        self.assertNotIn("still current", ln)
        self.assertIn("due 2099-01-01", ln)

    def test_okunamayan_tarih_isaretsiz(self):
        self.assertIsNone(inject._gun_farki("bozuk", NOW[:10]))
        self.assertEqual(inject._gun_farki(NOW, NOW[:10]), 0)
