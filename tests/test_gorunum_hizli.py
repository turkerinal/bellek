"""S-189: görünümler yalnız kullandıkları sütunları okur; sayfalar bütün sütunları okuyan eski yolla bayt bayt aynıdır.

Süre ölçülmez (makineye göre değişir): okunan satırda kullanılmayan alanın, özellikle gövdenin, olmadığı denetlenir.
"""

from __future__ import annotations

import unittest
from unittest import mock

from bellek import audit, frontmatter, index, textnorm, views

from .helpers import NOW, VaultCase, draft

SONRA = "2026-11-13T09:30:00Z"


class GorunumHizli(VaultCase):
    def setUp(self):
        super().setUp()
        self.saat = 0
        r = self.w(
            draft("Kısa yanıt sever", kind="preference", body="Gövde metni sayfaya girmez"),
            draft("Testsiz commit yapılmaz", kind="lesson", extra={"pattern": "testsiz commit", "why_wrong": "ana dal kırılır"}),
            draft("Yayın notunu yaz", kind="task", extra={"state": "open", "due": "2026-12-01", "owner": "ali"}),
            draft("Eski işi kapat", kind="task", extra={"state": "done", "evidence": ["commit:abc123"]}),
            draft("Depo olarak SQLite seçildi", kind="decision"),
            draft("Göç tamamlandı", kind="episode"),
            draft("Sunucu portu 2222", kind="fact"),
            draft("Gizli doğum günü 3 Mayıs", kind="fact", extra={"visibility": "private"}),
            draft("Gizli karar metni", kind="decision", extra={"visibility": "private"}),
        )
        for x in r:
            self.assertEqual(x.status, "written", x.reason)
        (self.tercih, self.ders, self.is_, self.biten, self.karar, self.oturum, self.olgu, *_) = r

    def durum(self, eylem: str, hedef: str) -> None:
        self.saat += 1
        (r,) = self.w(draft(f"{eylem} kararı {self.saat}", kind="decision",
                            extra={"action": eylem, "target": hedef, "reason_code": "deneme"}), now=f"2026-11-12T13:{self.saat:02d}:00Z")
        self.assertEqual(r.status, "written", r.reason)

    def sayfalar(self) -> dict[str, bytes]:
        cur = self.root / "current"
        return {p.relative_to(cur).as_posix(): p.read_bytes() for p in cur.rglob("*") if p.is_file()}

    def uret(self) -> dict[str, str]:
        """İki yolla üretir, eşitliği denetler ve sayfaları döndürür. `*`: 0.133.4'e kadarki sorgu."""
        with mock.patch.object(views, "_SUTUNLAR", ("*",)):
            self.assertIn("body", views._rows(self.root)[0][0], "karşılaştırma yolu bütün sütunları okumalı")
            views.build(self.root)
            eski, eski_recap = self.sayfalar(), views.recap(self.root, SONRA)
        for p in (self.root / "current").rglob("*.md"):
            p.unlink()
        views.build(self.root)
        yeni = self.sayfalar()
        self.assertEqual(yeni, eski)
        self.assertEqual(views.recap(self.root, SONRA), eski_recap)
        self.assertEqual(views.build(self.root)["written"], 0, "değişmeyen sayfa yeniden yazılmaz")
        return {k: v.decode("utf-8") for k, v in yeni.items()}

    def test_only_needed_columns_are_read(self):
        for r, _ in views._rows(self.root):
            self.assertEqual(tuple(r), views._SUTUNLAR)
        self.assertNotIn("body", views._SUTUNLAR)

    def test_page_contents(self):
        s = self.uret()
        gun = s[f"gunluk/{NOW[:10]}.md"]
        self.assertIn("- Kısa yanıt sever — [[notes/", s["kimlik.md"])
        self.assertIn("· global", s["kimlik.md"])
        self.assertIn("desen: testsiz commit · neden yanlış: ana dal kırılır", s["kurallar.md"])
        self.assertIn("- [ ] Yayın notunu yaz · open · vade 2026-12-01 · sahip ali", s["acik-isler.md"])
        self.assertIn("- [x] Eski işi kapat · done", s["acik-isler.md"])
        self.assertIn(f"- {NOW[:10]} · Depo olarak SQLite seçildi", s["kararlar.md"])
        self.assertIn("Göç tamamlandı", s["son-oturumlar.md"])
        self.assertIn("· fact · Sunucu portu 2222", gun)
        for ad, metin in s.items():
            self.assertNotIn("Gizli", metin, ad)
            self.assertNotIn("Gövde metni", metin, ad)

    def test_state_changes(self):
        gun = f"gunluk/{NOW[:10]}.md"
        self.durum("dispute", self.karar.id)
        s = self.uret()
        self.assertNotIn("SQLite", s["kararlar.md"])
        self.assertRegex(s[gun], r"SQLite seçildi — \S+ _\(disputed\)_")
        self.durum("restore", self.karar.id)
        s = self.uret()
        self.assertIn("SQLite", s["kararlar.md"])
        self.assertNotIn("_(disputed)_", s[gun])
        self.durum("archive", self.tercih.id)
        s = self.uret()
        self.assertNotIn("Kısa yanıt", s["kimlik.md"])
        self.assertRegex(s[gun], r"Kısa yanıt sever — \S+ _\(archived\)_")
        self.durum("restore", self.tercih.id)
        self.assertIn("Kısa yanıt", self.uret()["kimlik.md"])
        (yeni,) = self.w(draft("Depo olarak düz dosya seçildi", kind="decision", supersedes=[self.karar.id]), now="2026-11-12T14:00:00Z")
        self.assertEqual(yeni.status, "written", yeni.reason)
        s = self.uret()
        self.assertIn("düz dosya", s["kararlar.md"])
        self.assertNotIn("SQLite", s["kararlar.md"])
        self.assertRegex(s[gun], r"SQLite seçildi — \S+ _\(superseded\)_")
        self.durum("forget", self.olgu.id)
        self.durum("forget", self.oturum.id)
        for ad, metin in self.uret().items():
            self.assertNotIn("2222", metin, ad)
            self.assertNotIn("Göç tamamlandı", metin, ad)
        self.assertNotIn(self.oturum.id, [x["id"] for x in views.recap(self.root, SONRA)])

    def test_line_breaks_on_disk_stay_on_one_line(self):
        p = self.root / self.ders.path
        meta, govde = frontmatter.parse(p.read_text(encoding="utf-8"))
        kir = "\r\n## Sahte\x0b- [x] sahte\x85## Son"
        meta.update(text="Kural" + kir, pattern="desen" + kir, why_wrong="neden" + kir)
        veri = frontmatter.dump(meta, govde)
        p.write_text(veri, encoding="utf-8", newline="")
        audit.log_event(self.root, NOW, {"turn_id": "t", "op": "write", "id": self.ders.id, "path": self.ders.path,
                                         "content_hash": "-", "file_sha256": textnorm.sha256_text(veri), "policy_sha256": "-"})
        index.rebuild(self.root, NOW)
        s = self.uret()
        self.assertIn("## Sahte", s["kurallar.md"], "içerik kaybolmaz, yalnız yapı kurulamaz")
        for ad in ("kurallar.md", f"gunluk/{NOW[:10]}.md"):
            self.assertFalse([x for x in s[ad].splitlines() if x.startswith(("## ", "- [x] sahte"))], s[ad])

    def test_damaged_missing_and_extra_pages(self):
        self.uret()
        once, cur = self.sayfalar(), self.root / "current"
        (cur / "kararlar.md").write_text("bozuldu", encoding="utf-8", newline="")
        (cur / "kimlik.md").unlink()
        (cur / "gunluk/2020-01-01.md").write_text(f"# Günlük\n\n{views.MARK}\n", encoding="utf-8", newline="")
        (cur / "elle.md").write_text("kullanıcının notu\n", encoding="utf-8", newline="")
        r = views.build(self.root)
        self.assertEqual((r["written"], r["removed"]), (2, 1))
        self.assertEqual(self.sayfalar(), {**once, "elle.md": "kullanıcının notu\n".encode()})

    def test_recap_fields(self):
        by = {x["id"]: x for x in views.recap(self.root, SONRA)}
        self.assertEqual(set(by), {self.ders.id, self.is_.id, self.biten.id, self.karar.id, self.oturum.id})
        self.assertEqual(by[self.biten.id], {"created": NOW, "kind": "task", "id": self.biten.id, "text": "Eski işi kapat",
                                             "state": "active", "task_state": "done", "evidence": "commit:abc123"})
        self.assertEqual(views.recap(self.root, "2026-12-31T00:00:00Z"), [])


if __name__ == "__main__":
    unittest.main()
