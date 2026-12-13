"""Eşitlenen kasada başka cihazın dosyasına bağlı kayıt "bayat kaynak" sayılmaz; bu makinede silinmiş dosya sayılır."""

from pathlib import Path
from unittest import mock

from bellek import doctor, doktorbakim, index, inject

from .helpers import NOW, VaultCase, draft


class BaskaCihazKaynak(VaultCase):
    def setUp(self):
        super().setUp()
        self.ev = self.tmp / "ev" / "bu"          # bu makinenin ev dizini
        (self.ev / "projeler" / "a").mkdir(parents=True)
        self.yerel = self.ev / "projeler" / "a" / "not.md"
        self.yerel.write_text("Port 2222.\n", encoding="utf-8", newline="")
        self.p = mock.patch.object(Path, "home", return_value=self.ev)
        self.p.start()
        self.addCleanup(self.p.stop)

    def _yaz(self, path: Path, text: str):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Port 2222.\n", encoding="utf-8", newline="")
        (r,) = self.w(draft(text, source={"type": "file", "ref": str(path), "quote": "Port 2222."}))
        return r.id

    def test_baska_cihazin_dosyasi_orana_girmez(self):
        uzak = self.tmp / "ev" / "laptop" / "projeler" / "b" / "ayar.md"   # yazan makinenin evi
        uid = self._yaz(uzak, "Laptoptaki proje portu 2222.")
        self._yaz(self.yerel, "Yerel proje portu 2222.")
        import shutil
        shutil.rmtree(self.tmp / "ev" / "laptop")   # bu makinede o ev dizini hiç yok
        self.yerel.unlink()                         # bu makinede proje var, dosya silinmiş: gerçek çürüme
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            ref = conn.execute("SELECT source_ref FROM notes_meta WHERE id=?", (uid,)).fetchone()["source_ref"]
            self.assertTrue(index.source_elsewhere(ref))
            self.assertFalse(index.source_elsewhere(str(self.yerel)))
            self.assertFalse(index.source_elsewhere("notes/2026/11/a.md"))   # kasa içi yol
            self.assertEqual([r["id"] for r in doktorbakim.stale_rows(conn) if r["id"] == uid], [])
            self.assertEqual(doktorbakim.stale_ratio(conn)[1:], (1, 1))
        finally:
            conn.close()
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["source_status"].get("baska_cihaz"), 1)
        self.assertEqual(rep["info"]["stale_ratio"], 1.0)

    def test_kartta_baska_cihaz_kaynagi_missing_denmez(self):
        uzak = self.tmp / "ev" / "laptop" / "notlar" / "tanisma.md"
        path = uzak
        path.parent.mkdir(parents=True)
        path.write_text("Selamlama: günaydın.\n", encoding="utf-8", newline="")
        (r,) = self.w(draft("Selamlama: kullanıcıya günaydın de.", kind="preference",
                            source={"type": "file", "ref": str(path), "quote": "Selamlama: günaydın."}))
        import shutil
        shutil.rmtree(self.tmp / "ev" / "laptop")
        index.catch_up(self.root, NOW)
        text = inject.build_card(self.root, "global", now=NOW, record_omitted=False).text
        line = next(ln for ln in text.splitlines() if "günaydın de" in ln)
        self.assertIn("(source: on another device)", line)
        self.assertNotIn("source: missing", line)
