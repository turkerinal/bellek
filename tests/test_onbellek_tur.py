"""Tur bağlamı yalnız bu oturumda henüz gösterilmemiş kayıtları taşır (2026-12-07 önbellek ölçümü);
içeriği değişen ya da yerine yazılan kayıt yeni sayılır, sonraki turların başlığı önceki kayıtların geçerli kaldığını söyler."""

import unittest

from bellek import constants as C
from bellek import index, inject

from .helpers import NOW, VaultCase, draft


class DiffTurn(VaultCase):
    def test_superseded_record_counts_as_new(self):
        (old,) = self.w(draft("Mandalina sezonu kasımda başlar."))
        t1, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="1")
        self.assertIn("kasımda", t1)
        self.w(draft("Mandalina sezonu ekimde başlar.", supersedes=[old.id]), now="2026-11-02T00:00:00Z")
        t2, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="2")
        self.assertIn("ekimde", t2, "yerine yazılan kayıt yeni sayılır")
        self.assertNotIn("kasımda", t2)

    def test_same_id_changed_text_counts_as_new(self):
        (r,) = self.w(draft("Mandalina sezonu kasımda başlar."))
        t1, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="1")
        self.assertIn("kasımda", t1)
        t2, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="2")
        self.assertEqual(t2, "", "değişmeyen kayıt tekrar gönderilmez")
        # Aynı kimlikte metin değişti (ör. bakım/yeniden kurma): model eski metni gördü, yenisi gönderilmeli.
        conn = index.connect(self.root)
        try:
            conn.execute("UPDATE notes_meta SET text=? WHERE id=?", ("Mandalina sezonu aralıkta başlar.", r.id))
            conn.commit()
        finally:
            conn.close()
        t3, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="3")
        self.assertIn("aralıkta", t3)

    def test_later_turn_header_says_earlier_records_still_apply(self):
        self.w(draft("Mandalina sezonu kasımda başlar."), draft("Portakal sezonu aralıkta başlar."))
        t1, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="1")
        self.assertNotIn("still apply", t1, "ilk listede önceki kayıt yok")
        t2, _ = inject.prompt_context(self.root, "portakal sezonu", "global", now=NOW, session="s", turn_id="2")
        self.assertIn("Portakal", t2)
        self.assertNotIn("Mandalina", t2)
        self.assertIn("still apply", t2.splitlines()[0])
        self.assertLessEqual(len(t2), C.get("recall_budget_chars"))


if __name__ == "__main__":
    unittest.main()
