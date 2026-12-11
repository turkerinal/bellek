"""S-106: oturum kartında bekleyen dikkat satırı (öneriler, ders temel çizgisi, şüpheli kararlar).

Tasarım:
- Gece turu (`night.run`) ders ve karar denetim sayılarını türetilmiş `.index/dikkat.json` dosyasına yazar.
- Kart (`inject.build_card`) denetim işlevlerini ASLA çağırmaz: yalnız bu küçük JSON dosyasını okur ve
  `proposals/*.md` dizinini listeler (`.expired/` hariç).
- Bütçe içinde sayılır; kural ve tercihler önceliklidir (yer yoksa satır düşer ve sayılır).
- Yalnız oturum başı kartında görünür, tur başı bağlamda görünmez.
- `prefs.json` içinde `"dikkat": false` ile kapatılır (varsayılan açık).
"""

import json
import re
import unittest
from unittest import mock

from bellek import audit, constants as C, denetle, doctor, frontmatter, inject, night, views
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

TR = re.compile("[ğüşıöçĞÜŞİÖÇ]")


def _lesson(text: str, **kw):
    extra = {"pattern": "eski desen", "why_wrong": "soruna yol açar", **kw.pop("extra", {})}
    return draft(text, kind="lesson", extra=extra, **kw)


def _write_proposal(root, pid: str, *, expired: bool = False):
    sub = root / "proposals" / (".expired" if expired else "")
    sub.mkdir(parents=True, exist_ok=True)
    meta = {
        "id": pid,
        "action": "merge",
        "targets": ["2026-01-01-a"],
        "keep": "2026-01-02-b",
        "created": NOW,
        "expires_at": "2099-01-01T00:00:00Z",
        "evidence": [],
        "rationale": "benzer kayıt",
    }
    p = sub / f"{pid}.md"
    p.write_text(frontmatter.dump(meta, "# Öneri\n"), encoding="utf-8", newline="")
    return p


class AttentionNotice(VaultCase):
    def test_line_appears_with_open_proposals_and_ignores_expired(self):
        _write_proposal(self.root, "dup-review-1")
        _write_proposal(self.root, "dup-review-2")
        _write_proposal(self.root, "dup-review-3")
        _write_proposal(self.root, "dup-review-expired", expired=True)
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("Attention:", card.text)
        self.assertIn("3 open proposals (`./bellek proposals list`)", card.text)
        self.assertIn("Tell the user once and ask before acting.", card.text)
        self.assertNotIn("4 open proposals", card.text)
        self.assertEqual(card.attention, next(ln for ln in card.text.splitlines() if ln.startswith("Attention:")))
        self.assertFalse(card.attention_omitted)
        self.assertLessEqual(len(card.attention), 200)
        self.assertEqual(TR.findall(card.attention), [])
        # Kart dökümü (S-88) toplamı hâlâ kart uzunluğuna birebir eşit olmalı.
        b = inject.breakdown(card)
        self.assertEqual(
            b["header"] + b["headings"] + b["prefix"] + b["item_text"] + b["more_lines"] + b["separators"],
            b["total"],
        )
        self.assertEqual(b["total"], len(card.text))

    def test_line_appears_with_suspicious_decisions_after_night_run(self):
        self.w(draft("Kaldırılan `bellek calisma-alani ac` komutu kullanıldı.", kind="decision"))
        night.run(self.root, NOW)
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("Attention:", card.text)
        self.assertIn("1 suspicious decision (`./bellek karar denetle`)", card.text)
        self.assertLessEqual(len(card.attention), 200)

    def test_manual_audit_refreshes_stale_counts(self):
        # Gece turu şüpheli karar saydıktan sonra kullanıcı kaydı düzeltip denetimi elle koşarsa kart
        # bir sonraki gece turunu beklemeden güncel sayıyı göstermeli.
        (bad,) = self.w(draft("Kaldırılan `bellek calisma-alani ac` komutu kullanıldı.", kind="decision"))
        night.run(self.root, NOW)
        self.assertIn("suspicious decision", inject.build_card(self.root, "global", now=NOW).text)
        self.w(draft("yanlış", kind="decision", extra={"action": "dispute", "target": bad.id, "reason_code": "wrong"}))
        from bellek import cli
        with mock.patch("sys.stdout"):
            cli.main(["karar", "denetle", "--vault", str(self.root)])
        self.assertNotIn("suspicious decision", inject.build_card(self.root, "global", now=NOW).text)

    def test_line_appears_for_lessons_only_when_above_existing_baseline(self):
        self.w(
            _lesson("Yedekleme bitmeden sunucu yeniden başlatılmaz."),
            _lesson("Paket kaldırırken bağımlılık ağacı denetlenir."),
        )
        # Temel çizgi yokken gece turu sayı yazar ama kartta ders uyarısı çıkmaz.
        night.run(self.root, NOW)
        data = json.loads((self.root / night.DIKKAT_REL).read_text(encoding="utf-8"))
        self.assertEqual(data["ders_sorun"], 2)
        self.assertIsNone(data["ders_baseline"])
        self.assertNotIn("Attention:", inject.build_card(self.root, "global", now=NOW).text)

        # Temel çizgi 2 iken sorun 2 -> eşikte, uyarı yok.
        denetle.write_baseline(self.root, kanitsiz=2, kanit_kayip=0, now=NOW)
        night.run(self.root, NOW)
        self.assertNotIn("Attention:", inject.build_card(self.root, "global", now=NOW).text)

        # Temel çizgi 1 iken sorun 2 -> 1 ders temel çizgi üstünde -> kartta görünür.
        denetle.write_baseline(self.root, kanitsiz=1, kanit_kayip=0, now=NOW)
        night.run(self.root, NOW)
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("1 lesson over baseline (`./bellek ders denetle`)", card.text)
        self.assertLessEqual(len(card.attention), 200)

    def test_absent_when_nothing_pending(self):
        self.w(draft("Kullanıcı kısa yanıt sever.", kind="preference"))
        night.run(self.root, NOW)
        self.assertTrue((self.root / night.DIKKAT_REL).is_file())
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertNotIn("Attention:", card.text)
        self.assertEqual(card.attention, "")
        self.assertFalse(card.attention_omitted)

    def test_absent_when_prefs_dikkat_false(self):
        _write_proposal(self.root, "dup-review-1")
        self.w(draft("Kaldırılan `bellek calisma-alani ac` komutu kullanıldı.", kind="decision"))
        night.run(self.root, NOW)
        # Varsayılan açık: satır görünür.
        self.assertTrue(views.load_prefs(self.root)["dikkat"])
        self.assertIn("Attention:", inject.build_card(self.root, "global", now=NOW).text)

        # prefs.json "dikkat": false -> satır çıkmaz; mod değişikliği ayarı korur.
        (self.root / "prefs.json").write_text(json.dumps({"dikkat": False}), encoding="utf-8", newline="")
        self.assertFalse(views.load_prefs(self.root)["dikkat"])
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertNotIn("Attention:", card.text)
        self.assertEqual(card.attention, "")
        self.assertFalse(card.attention_omitted)

        views.save_prefs(self.root, "ekonomik")
        self.assertFalse(views.load_prefs(self.root)["dikkat"], "mod değişimi dikkat=false ayarını silmemeli")

    def test_corrupt_index_dikkat_file_is_fail_open_and_counted(self):
        p = self.root / ".index" / "dikkat.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        for bad in ("{bozuk json", "[]", json.dumps({"ts": NOW, "ders_sorun": "iki", "ders_baseline": None, "karar_suphe": 1})):
            p.write_text(bad, encoding="utf-8", newline="")
            before = len(audit.read_counters(self.root))
            card = inject.build_card(self.root, "global", now=NOW)
            self.assertNotIn("Attention:", card.text)
            self.assertEqual(card.attention, "")
            new = audit.read_counters(self.root)[before:]
            self.assertTrue(
                any(c["name"] == "failopen_total" and c["labels"].get("where") == "card:dikkat" for c in new),
                f"bozuk dikkat.json sayılmalı: {bad!r} -> {new}",
            )

    def test_budget_full_card_drops_attention_and_keeps_rules(self):
        # Kartı tercih ve derslerle doldur.
        for i in range(45):
            self.w(
                draft(f"Tercih {i}: " + "uzun tercih kuralı " * 8, kind="preference"),
                now=f"2026-01-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )
        for i in range(30):
            self.w(
                _lesson(f"Ders {i}: " + "uzun kural metni " * 8),
                now=f"2026-02-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )

        # Önce dikkat olmadan kartta hangi kurallar sığıyor ölç.
        base = inject.build_card(self.root, "global", now=NOW)
        base_rules = [nid for nid, _ in base.items]
        self.assertGreater(base.omitted_budget, 0, "kart gerçekten dolu olmalı")

        # Şimdi açık öneri + şüpheli karar ekle.
        _write_proposal(self.root, "dup-review-1")
        _write_proposal(self.root, "dup-review-2")
        p = self.root / night.DIKKAT_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"ts": NOW, "ders_sorun": 0, "ders_baseline": None, "karar_suphe": 2}),
            encoding="utf-8", newline=""
        )

        # Bol bütçede dikkat satırı görünür.
        roomy = inject.build_card(self.root, "global", budget=40000, now=NOW)
        self.assertIn("Attention:", roomy.text)
        self.assertFalse(roomy.attention_omitted)

        # Dolu (varsayılan) kartta dikkat satırı düşer, sayılır ve tek bir kural/tercih bile dışarı itilmez.
        before = len(audit.read_counters(self.root))
        full = inject.build_card(self.root, "global", now=NOW)
        self.assertLessEqual(len(full.text), C.get("card_budget_chars"))
        self.assertNotIn("Attention:", full.text)
        self.assertEqual(full.attention, "")
        self.assertTrue(full.attention_omitted)
        self.assertEqual([nid for nid, _ in full.items], base_rules, "dikkat satırı hiçbir kuralı/tercihi itmemeli")
        self.assertEqual(full.returned + full.omitted_budget, full.candidates)
        new = audit.read_counters(self.root)[before:]
        self.assertTrue(
            any(c["name"] == "omitted_total" and c["labels"].get("where") == "card:dikkat" for c in new),
            f"düşen dikkat satırı omitted_total ile sayılmalı: {new}",
        )

    def test_night_run_writes_derived_counts(self):
        self.w(
            _lesson("Kanıtsız ders bir."),
            _lesson("Kanıtsız ders iki."),
            draft("Kaldırılan `bellek calisma-alani ac` eklendi.", kind="decision"),
        )
        denetle.write_baseline(self.root, kanitsiz=1, kanit_kayip=0, now=NOW)
        res = night.run(self.root, NOW)
        p = self.root / night.DIKKAT_REL
        self.assertTrue(p.is_file(), ".index/dikkat.json gece turunda yazılmalı")
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["ts"], NOW)
        self.assertEqual(data["ders_sorun"], 2)
        self.assertEqual(data["ders_baseline"], 1)
        self.assertEqual(data["karar_suphe"], 1)
        self.assertEqual(res["dikkat"], data)

    def test_card_build_never_calls_denetle_functions(self):
        p = self.root / night.DIKKAT_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(
            json.dumps({"ts": NOW, "ders_sorun": 3, "ders_baseline": 1, "karar_suphe": 1}),
            encoding="utf-8", newline=""
        )
        _write_proposal(self.root, "dup-review-1")
        with mock.patch.object(denetle, "ders_denetle", side_effect=AssertionError("ders_denetle çağrılmamalı")), \
                mock.patch.object(denetle, "karar_denetle", side_effect=AssertionError("karar_denetle çağrılmamalı")):
            card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("Attention:", card.text)
        self.assertIn("1 open proposal", card.text)
        self.assertIn("2 lessons over baseline", card.text)
        self.assertIn("1 suspicious decision", card.text)
        self.assertLessEqual(len(card.attention), 200)

    def test_appears_at_session_start_only_not_on_user_prompt(self):
        self.w(draft("Kuvars gözlemevi portu 4444 olarak seçildi.", kind="fact"))
        _write_proposal(self.root, "dup-review-1")
        start = json.loads(hook.handle(
            "claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"}, None, NOW
        ))
        self.assertIn("Attention:", start["hookSpecificOutput"]["additionalContext"])
        self.assertIn("1 open proposal", start["hookSpecificOutput"]["additionalContext"])

        turn = json.loads(hook.handle(
            "claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                                  "prompt": "Kuvars gözlemevi portu kaçtı?"}, None, NOW
        ))
        self.assertNotIn("Attention:", json.dumps(turn, ensure_ascii=False))

    def test_doctor_keeps_info_line_and_handles_all_three_items_under_200_chars(self):
        self.w(
            _lesson("Kanıtsız ders."),
            draft("Kaldırılan `bellek calisma-alani ac` eklendi.", kind="decision"),
        )
        rep = doctor.check(self.root, NOW)
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["info"]["denetle"]["ders_kanitsiz"], 1)
        self.assertEqual(rep["info"]["denetle"]["karar_suphe"], 1)
        line = inject.format_attention(proposals=14, ders_over=2, karar_suphe=1)
        self.assertLessEqual(len(line), 200, line)
        self.assertEqual(TR.findall(line), [])

    def test_attention_appears_when_rules_fit_but_tasks_overflow(self):
        # Gerçek vault durumu: tüm tercih ve dersler sığar, kalan bütçeyi çok sayıda açık iş doldurur.
        # Dikkat satırı yine görünmeli, kural/tercih düşmemeli, bütçe aşılmamalı.
        (p,) = self.w(draft("Yanıtlar kısa ve net olsun.", kind="preference"))
        (l,) = self.w(_lesson("Yedekleme sonrası doğrulama koşulur."))
        for i in range(60):
            self.w(
                draft(f"Açık iş {i}: " + "görev açıklaması " * 10, kind="task", extra={"state": "open"}),
                now=f"2026-03-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )
        _write_proposal(self.root, "dup-review-1")
        _write_proposal(self.root, "dup-review-2")
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        self.assertIn("Attention:", card.text)
        self.assertIn("2 open proposals", card.text)
        ids = {nid for nid, _ in card.items}
        self.assertIn(p.id, ids)
        self.assertIn(l.id, ids)
        self.assertEqual(card.sections["Kullanıcı ve tercihler"]["omitted"], 0)
        self.assertEqual(card.sections["Kurallar ve dersler"]["omitted"], 0)
        self.assertEqual(card.returned + card.omitted_budget, card.candidates)

    def test_prefs_cli_dikkat_toggle_and_validation(self):
        import contextlib
        import io
        from bellek import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["prefs", "--dikkat", "off", "--vault", str(self.root), "--json"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertFalse(json.loads(out.getvalue())["dikkat"])
        self.assertFalse(views.load_prefs(self.root)["dikkat"])

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["prefs", "--dikkat", "on", "--vault", str(self.root), "--json"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertTrue(json.loads(out.getvalue())["dikkat"])
        self.assertTrue(views.load_prefs(self.root)["dikkat"])

        (self.root / "prefs.json").write_text(json.dumps({"dikkat": "hayir"}), encoding="utf-8", newline="")
        with self.assertRaises(ValueError):
            views.load_prefs(self.root)
        self.assertTrue(inject.dikkat_enabled(self.root), "bozuk prefs kartı düşürmez, açık sayılır")

    def test_night_run_dikkat_error_is_fail_open(self):
        before = len(audit.read_counters(self.root))
        with mock.patch.object(denetle, "ders_denetle", side_effect=RuntimeError("denetle patladı")), \
                mock.patch("sys.stderr"):
            res = night.run(self.root, NOW)
        self.assertIsNone(res["dikkat"])
        self.assertFalse((self.root / night.DIKKAT_REL).exists())
        new = audit.read_counters(self.root)[before:]
        self.assertTrue(
            any(c["name"] == "failopen_total" and c["labels"].get("where") == "night:dikkat" for c in new),
            new,
        )


if __name__ == "__main__":
    unittest.main()
