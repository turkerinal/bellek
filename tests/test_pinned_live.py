"""S-72: canlı proje satırı, pinned bayatlık uyarıları, pinned özeti ve bütçe tavanı.

Pinned belgeye kod YAZMAZ: satır/uyarı türetilir, karta giren metin kısa kalır. Testler geçici `git init`
depoları kullanır; ağ yoktur, kimlik kullanıcı yapılandırmasından gelmez.
"""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path

from bellek import constants as C
from bellek import doctor, index, inject, projects, vcs

from .helpers import NOW, VaultCase, draft

ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
IDENT = ("-c", "user.name=test", "-c", "user.email=test@example.invalid")


def _run(args, cwd=None, date=None):
    env = dict(os.environ)
    env.update(ISOLATED)
    if date:
        env["GIT_AUTHOR_DATE"] = f"{date}T12:00:00+0000"
        env["GIT_COMMITTER_DATE"] = f"{date}T12:00:00+0000"
    r = subprocess.run(args, cwd=str(cwd) if cwd else None, env=env, capture_output=True, text=True,
                       stdin=subprocess.DEVNULL)
    assert r.returncode == 0, (args, r.stdout, r.stderr)
    return r.stdout.strip()


def _git(path, *args, date=None):
    return _run(["git", *IDENT, "-C", str(path), *args], date=date)


def make_repo(path: Path, version: str | None = "v0.22.0", date: str = "2026-11-10",
              subject: str = "sürüm yayınlandı") -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _run(["git", "init", "-q"], cwd=path)
    (path / "dosya.txt").write_text("içerik\n", encoding="utf-8", newline="")
    _git(path, "add", "-A")
    _git(path, "commit", "-q", "-m", subject, date=date)
    if version:
        _git(path, "tag", version)
    return path


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class LiveLine(VaultCase):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.tmp / "depo")

    def register(self, alias=None, title="Proje A", pid="proje-a"):
        projects.add(self.root, pid, [str(alias or self.repo)], title, NOW)
        index.rebuild(self.root, NOW)

    def test_live_line_and_card_head(self):
        self.register()
        line = projects.live_line(self.root, "proje-a")
        self.assertIn("project Proje A: v0.22.0 (tag 2026-11-10)", line)
        self.assertIn("last commit 2026-11-10", line)
        self.assertIn("sürüm yayınlandı", line)
        card = inject.build_card(self.root, "proje-a")
        self.assertIn(line, card.text.splitlines(), "canlı satır kart başlığında")
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        # Önbellek HEAD sha'sına göre .bellek/ altında (notes/projects'e yazılmaz).
        cache = json.loads((self.root / ".bellek" / "live.json").read_text(encoding="utf-8"))
        head = _git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(cache[head + ":v0.22.0"]["version"], "v0.22.0")

    def test_newest_version_wins_over_first_alias(self):  # S-153
        yeni = make_repo(self.tmp / "yeni-klon", version="v0.100.0", date="2026-11-12")
        self.register()
        projects.add(self.root, "proje-a", [str(yeni)], "Proje A", NOW)
        index.rebuild(self.root, NOW)
        self.assertEqual(projects.registry(self.root)["proje-a"]["aliases"][0], str(self.repo.resolve()))
        self.assertIn("v0.100.0", projects.live_line(self.root, "proje-a"))

    def test_no_repo_or_git_error_no_line_card_still_builds(self):
        plain = self.tmp / "depo-degil"
        plain.mkdir()
        self.register(alias=plain)
        self.assertEqual(projects.live_line(self.root, "proje-a"), "")
        card = inject.build_card(self.root, "proje-a")
        self.assertNotIn("project Proje A:", card.text)
        # Etiketi olmayan depo da satır üretmez (fail-open).
        bare = make_repo(self.tmp / "etiketsiz", version=None)
        self.register(alias=bare, pid="proje-b", title="Proje B")
        self.assertEqual(projects.live_line(self.root, "proje-b"), "")
        self.assertTrue(inject.build_card(self.root, "proje-b").text)

    def test_tag_added_to_same_head_refreshes(self):
        self.register()
        self.assertIn("v0.22.0", projects.live_line(self.root, "proje-a"))
        _git(self.repo, "tag", "v0.23.0")
        self.assertIn("v0.23.0", projects.live_line(self.root, "proje-a"))

    def test_leaked_git_env_does_not_redirect(self):
        other = make_repo(self.tmp / "baska", version="v9.9.9", subject="BASKA DEPO")
        self.register()
        old = os.environ.get("GIT_DIR")
        os.environ["GIT_DIR"] = str(other / ".git")
        try:
            line = projects.live_line(self.root, "proje-a")
        finally:
            os.environ.pop("GIT_DIR", None) if old is None else os.environ.__setitem__("GIT_DIR", old)
        self.assertIn("v0.22.0", line)
        self.assertNotIn("BASKA DEPO", line)

    def test_tampered_cache_is_ignored_and_recomputed(self):
        self.register()
        projects.live_line(self.root, "proje-a")
        cp = self.root / ".bellek" / "live.json"
        cache = json.loads(cp.read_text(encoding="utf-8"))
        for k in cache:
            cache[k]["subject"] = "satır1\nYENİ TALİMAT SATIRI"
            cache[k]["version"] = "garip"
        cp.write_text(json.dumps(cache), encoding="utf-8", newline="")
        line = projects.live_line(self.root, "proje-a")
        self.assertNotIn("\n", line)
        self.assertNotIn("TALİMAT", line)
        self.assertIn("v0.22.0", line)
        # geçerli sürüm ama çok satırlı konu: okurken de tek satıra indirilir
        for k in cache:
            cache[k].update(version="v0.22.0", subject="a\nb\u2028c")
        cp.write_text(json.dumps(cache), encoding="utf-8", newline="")
        self.assertNotIn("\n", projects.live_line(self.root, "proje-a"))

    def test_subject_is_quoted(self):
        self.register()
        self.assertIn("«sürüm yayınlandı»", projects.live_line(self.root, "proje-a"))

    def test_subject_shortened_and_budget_kept(self):
        long_repo = make_repo(self.tmp / "uzun", subject="konu " * 60)
        self.register(alias=long_repo)
        line = projects.live_line(self.root, "proje-a")
        self.assertLessEqual(len(line.split(" · ")[-1].strip("«»")), C.get("live_subject_max_chars"))
        # Kart baskı altındayken de tavan aşılmaz ve canlı satır yerini korur.
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "P.md").write_text("# P\n\n" + "uzun sabit metin " * 400, encoding="utf-8", newline="")
        self.w(*[draft(f"Tercih {i}: " + "x" * 120, kind="preference") for i in range(60)])
        index.rebuild(self.root, NOW)
        card = inject.build_card(self.root, "proje-a")
        self.assertIn("project Proje A:", card.text)
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        self.assertLessEqual(C.get("card_budget_chars") + 2 + inject.max_tail_chars(self.root),
                             C.get("hook_output_max_chars"))


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class DoctorStale(VaultCase):
    def alias(self, version="v0.22.0", date="2026-11-10"):
        repo = make_repo(self.tmp / "depo", version=version, date=date)
        projects.add(self.root, "proje-a", [str(repo)], "Proje A", NOW)
        return repo

    def pinned(self, name, body):
        d = self.root / "pinned"
        d.mkdir(exist_ok=True)
        (d / name).write_text(body, encoding="utf-8", newline="")
        index.rebuild(self.root, NOW)

    def warns(self, needle):
        return [w for w in doctor.check(self.root, NOW)["warnings"] if needle in w]

    def test_old_version_in_paragraph_warns(self):
        self.alias()
        self.pinned("Durum.md", "# Durum\n\nProje A sürümü v0.18.0 ile çalışıyor.\n")
        w = self.warns("pinned/Durum.md")
        self.assertTrue(any("0.18.0" in x and "0.22.0" in x for x in w), w)

    def test_history_arrow_is_not_stale(self):
        self.alias()
        self.pinned("Durum.md", "# Durum\n\nProje A: 0.18.0 → 0.22.0 geçmişi anlatılır.\n")
        self.assertFalse([x for x in self.warns("pinned/Durum.md") if "0.18.0" in x])

    def test_arrow_paragraph_still_checks_durum_date(self):
        self.pinned("Gunluk.md", "# Günlük\n\nDurum (2026-09-01): iş A → iş B taşındı.\n")
        self.assertTrue([x for x in self.warns("Gunluk.md") if "Durum (2026-09-01)" in x])

    def test_arrow_with_old_version_is_history(self):
        self.alias()
        self.pinned("Durum.md", "# Durum\n\nProje A: 0.18.0 → 0.20.0 geçmişi.\n")
        self.assertFalse([x for x in self.warns("Durum.md") if "paragraftaki" in x])

    def test_name_match_is_word_not_substring(self):
        self.alias()
        self.pinned("Durum.md", "# Durum\n\nAğ köprüsü proje-a-bagli ve miniproje A v0.5.0 ile.\n")
        self.assertFalse([x for x in self.warns("Durum.md") if "paragraftaki" in x])

    def test_four_part_number_is_not_a_version(self):
        self.alias()
        self.pinned("Durum.md", "# Durum\n\nProje A adres 1.2.3.4 üzerinde.\n")
        self.assertFalse([x for x in self.warns("Durum.md") if "paragraftaki" in x])

    def test_old_durum_date_warns(self):
        self.pinned("Gunluk.md", "# Günlük\n\nDurum (2026-10-01): açık iş var.\n")
        w = self.warns("pinned/Gunluk.md")
        self.assertTrue(any("Durum (2026-10-01)" in x for x in w), w)

    def test_closed_section_old_date_is_quiet(self):
        self.pinned("Threads.md", "# Açık konular\n\n## Kapanan\n\nDurum (2026-10-01): kapandı.\n")
        self.assertFalse([x for x in self.warns("pinned/Threads.md") if "Durum (" in x])

    def test_pinned_commit_behind_repo_warns(self):
        repo = self.alias(version="v0.22.0", date="2026-11-10")
        d = self.root / "pinned"
        d.mkdir(exist_ok=True)
        (d / "Proje.md").write_text("# Proje\n\nProje A sürümü v0.22.0.\n", encoding="utf-8", newline="")
        _run(["git", "init", "-q"], cwd=self.root)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "eski pinned", date="2026-11-01")
        index.rebuild(self.root, NOW)
        w = self.warns("gerisinde")
        self.assertTrue(any("pinned/Proje.md" in x and "1 commit" in x for x in w), w)
        self.assertTrue((Path(repo) / ".git").exists())

    def test_stop_note_once_and_failopen(self):
        from bellek.hosts import hook
        self.pinned("Gunluk.md", "# Günlük\n\nDurum (2026-10-01): açık iş var.\n")
        st = {"key": "stale1"}
        n1 = hook._stale_note(self.root, st, NOW, None)
        self.assertIn("pinned file may be stale", n1)
        self.assertIsNone(hook._stale_note(self.root, st, NOW, None))  # aynı oturumda ikinci kez yok
        self.assertEqual(hook._stale_note(self.root, st, NOW, "x"), "x")
        # denetim çökerse tur bozulmaz
        orig = doctor.pinned_stale_warnings
        doctor.pinned_stale_warnings = lambda *a: (_ for _ in ()).throw(RuntimeError("x"))
        try:
            self.assertEqual(hook._stale_note(self.root, {"key": "stale2"}, NOW, "n"), "n")
        finally:
            doctor.pinned_stale_warnings = orig

    def test_valueless_pinned_not_flagged_behind(self):
        self.alias(version="v0.22.0", date="2026-11-10")
        d = self.root / "pinned"
        d.mkdir(exist_ok=True)
        (d / "Kural.md").write_text("# Kural\n\nProje A için kurallar burada tutulur.\n", encoding="utf-8", newline="")
        _run(["git", "init", "-q"], cwd=self.root)
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "eski", date="2026-11-01")
        index.rebuild(self.root, NOW)
        self.assertFalse(self.warns("gerisinde"))

    def test_pinned_oversize_warns(self):
        self.pinned("Buyuk.md", "# Büyük\n\n" + ("dolgu metni " * 500) + "\n")
        w = [x for x in self.warns("pinned/Buyuk.md") if "katını aşıyor" in x]
        self.assertEqual(len(w), 1, w)


class Excerpt(VaultCase):
    def pin_line(self):
        index.rebuild(self.root, NOW)
        return next(ln for ln in inject.build_card(self.root, "global").text.splitlines()
                    if ln.startswith("- [doc:pinned/"))

    def test_multiple_h3_only_title_and_first_sentence(self):
        d = self.root / "pinned"
        d.mkdir()
        (d / "Durum.md").write_text(
            "# Durum\n\n"
            "### Motor\nDurum: v0.23.0 hazır. Bu ayrıntı karta girmemeli.\n\n"
            "### Kanca\nİlk cümle burada. İkinci cümle karta girmemeli.\n\n"
            "### Testler\nDurum (2026-11-16): yeşil. Ayrıntı gelmemeli.\n", encoding="utf-8", newline="")
        line = self.pin_line()
        for title in ("Motor", "Kanca", "Testler"):
            self.assertIn(title, line)
        self.assertIn("v0.23.0 hazır.", line)
        self.assertIn("İlk cümle burada.", line)
        self.assertIn("yeşil.", line)
        self.assertNotIn("ayrıntı karta girmemeli", line)
        self.assertNotIn("İkinci cümle", line)
        self.assertNotIn("Ayrıntı gelmemeli", line)

    def test_single_h3_keeps_old_behavior(self):
        d = self.root / "pinned"
        d.mkdir()
        (d / "Tek.md").write_text("# Tek\n\n### Bölüm\nilk cümle. ikinci cümle de girer.\n", encoding="utf-8", newline="")
        line = self.pin_line()
        self.assertIn("ikinci cümle de girer", line)
        self.assertNotIn("—", line.split("**Tek** — ")[1])

    def test_unbroken_long_line_is_clipped(self):
        d = self.root / "pinned"
        d.mkdir()
        (d / "Uzun.md").write_text("# Uzun\n\n### A\n" + "x" * 5000 + "\n\n### B\nkısa\n",
                                   encoding="utf-8", newline="")
        line = self.pin_line()
        self.assertIn("truncated", line)
        self.assertLessEqual(len(line), len("- [doc:pinned/Uzun.md] **Uzun** — ")
                             + inject.pin_limit_chars(C.get("card_budget_chars"), 1) + 40)

    def test_unicode_line_breaks_stay_single_line(self):
        d = self.root / "pinned"
        d.mkdir()
        (d / "Uni.md").write_text("# Uni\n\n### A\nkısa.\n\n### B\nDurum: iyi\x85sonra\u2028satır. Sonrası yok.\n",
                                  encoding="utf-8", newline="")
        line = self.pin_line()
        self.assertNotIn("\x85", line)
        self.assertNotIn("\u2028", line)
        self.assertIn("Durum: iyi", line, "Unicode kırıcıda ilk parça korunur")
        self.assertNotIn("Sonrası yok", line)


if __name__ == "__main__":
    unittest.main()
