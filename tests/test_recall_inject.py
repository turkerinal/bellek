"""Recall muhasebesi (Ö4), bütçe (D6), kapsam, tie-break, enjeksiyon tavanı (Ö5)."""

import random
import unittest

from bellek import constants as C
from bellek import inject, projects, recall, textnorm

from .helpers import NOW, VaultCase, draft


class Fold(unittest.TestCase):
    def test_turkish_fold(self):
        self.assertEqual(textnorm.terms("ışık"), textnorm.terms("IŞIK"))
        self.assertEqual(textnorm.terms("ışığı"), textnorm.terms("ışık"))
        self.assertEqual(textnorm.fold_tr("İstanbul"), "istanbul")
        self.assertEqual(textnorm.terms("aramada"), textnorm.terms("aramanın"))
        for w in ("durum", "proje", "karar", "nedenleri"):
            self.assertTrue(textnorm.terms(w), w)


class IdTokens(VaultCase):
    """S-91: tireli kimlik (S-60, ADR-0007) tek belirteç olarak aranır; "S-60" araması S-80'i getirmez."""

    def test_id_tokens(self):
        self.assertEqual(textnorm.id_tokens("S-60 ve ADR-0007, d-68'de"), ["s-60", "adr-0007", "d-68"])
        self.assertEqual(textnorm.id_tokens("2026-11-22 tarihli, x-y, neon-low"), [])
        self.assertIn("s-60", textnorm.terms("S-60 kararı"))
        self.assertIn("60", textnorm.terms("S-60 kararı"), "parçalar yerinde kalır")

    def test_hyphenated_id_finds_its_record_not_a_neighbour(self):
        self.w(draft("S-80 kararı: kart öneki ölçümü yapıldı ve rapor yazıldı, 60 karakter sınırı."),
               draft("S-60 kararı: push edilen şey geçmiştir; sır dışarıda kalır."))
        r = recall.search(self.root, "S-60 kararı neydi", scope="global", now=NOW, log=False)
        self.assertTrue(r.hits)
        self.assertIn("S-60", r.hits[0].text)


class AckGate(VaultCase):
    """S-92: yalnız onay/devam mesajı kayıt enjekte etmez; tek konu sözcüğü aramayı açık tutar."""

    def setUp(self):
        super().setUp()
        self.w(draft("Tamam devam evet onay: kuvars gözlemevi kalibrasyonu tamamlandı."),
               draft("Devam eden iş: evet tamam diye onaylanan durum listesi."))

    def test_ack_only_prompts_inject_nothing(self):
        for p in ("tamam", "Tamam, devam", "evet devam et", "Teşekkürler!", "ok, go on", "Yes, done", "peki olur",
                  "Onaylıyorum, başla", "tmm"):
            self.assertTrue(textnorm.is_ack_only(p), p)
            txt, st = inject.prompt_context(self.root, p, "global", now=NOW, session="s", turn_id="t")
            self.assertEqual(txt, "", p)
            self.assertEqual(st["reason"], "ack_only")

    def test_topic_word_or_id_keeps_retrieval(self):
        for p in ("tamam, kuvars kalibrasyonu", "evet devam: durum listesi", "S-60 tamam", "", "2"):
            self.assertFalse(textnorm.is_ack_only(p), p)
        txt, _ = inject.prompt_context(self.root, "tamam kuvars", "global", now=NOW, session="s", turn_id="t")
        self.assertIn("kuvars", txt)

    def test_strip_ack_query_side_only(self):
        self.assertEqual(textnorm.strip_ack("tamam şimdi kuvars kalibrasyonu yap lütfen"), "kuvars kalibrasyonu")
        self.assertEqual(textnorm.strip_ack("kuvars kalibrasyonu"), "kuvars kalibrasyonu")
        self.assertEqual(textnorm.strip_ack("tamam devam"), "tamam devam", "konu kalmazsa metin değişmez")
        self.assertIn("s-60", textnorm.terms(textnorm.strip_ack("tamam S-60 kararı")))
        self.w(draft("Tamam evet devam lütfen yap: genel onay listesi."))
        txt, _ = inject.prompt_context(self.root, "tamam devam et lütfen, kuvars", "global", now=NOW, session="s2",
                                       turn_id="t")
        self.assertIn("kuvars", txt)
        self.assertNotIn("genel onay listesi", txt)

    def test_manual_recall_is_not_gated(self):
        r = recall.search(self.root, "tamam", scope="global", now=NOW, log=False)
        self.assertTrue(r.hits)


class Accounting(VaultCase):
    def setUp(self):
        super().setUp()
        rnd = random.Random(7)
        vocab = "elma armut kalem defter bulut yağmur deniz orman köprü tren gemi liman".split()
        self.w(*[draft(f"Not {i}: " + " ".join(rnd.choice(vocab) for _ in range(6))) for i in range(60)])

    def test_invariant_every_query(self):
        rnd = random.Random(3)
        vocab = "elma armut kalem defter bulut yağmur deniz orman köprü tren gemi liman zzz".split()
        for _ in range(60):
            q = " ".join(rnd.choice(vocab) for _ in range(rnd.randint(1, 4)))
            for budget in (50, 400, 5000):
                r = recall.search(self.root, q, scope="global", now=NOW, budget=budget, log=False)
                self.assertEqual(r.candidates, r.returned + r.omitted_budget + r.omitted_threshold, q)
                self.assertLessEqual(r.chars, budget)
                self.assertIn("omitted", r.as_dict())

    def test_abstention_reason(self):
        r = recall.search(self.root, "zzqxv plmokn", scope="global", now=NOW, log=False)
        self.assertEqual(r.hits, [])
        self.assertIn(r.reason, ("no_candidates", "below_threshold", "no_terms"))

    def test_tie_break_deterministic(self):
        runs = {tuple(h.id for h in recall.search(self.root, "elma armut", scope="global", now=NOW, log=False).hits) for _ in range(5)}
        self.assertEqual(len(runs), 1)


class Scope(VaultCase):
    def test_no_leak(self):
        projects.add(self.root, "proje-a", [str(self.tmp / "a")], "A", NOW)
        self.w(draft("Gizli A ayarı kırmızı.", scope="proje-a"), draft("Gizli B ayarı kırmızı.", scope="proje-b"),
               draft("Genel ayar kırmızı.", scope="global"))
        ids = {h.scope for h in recall.search(self.root, "ayarı kırmızı", scope="proje-a", now=NOW, log=False).hits}
        self.assertEqual(ids, {"proje-a", "global"})
        self.assertEqual(projects.resolve_scope(self.root, str(self.tmp / "a" / "alt")), "proje-a")
        self.assertEqual(projects.resolve_scope(self.root, "/baska/yer"), "global")

    def test_agent_isolation(self):
        self.w(draft("Ajan bir sonuç buldu: kuyruk dolu.", agent="ajan-1"), draft("Ajan iki sonuç buldu: kuyruk boş.", agent="ajan-2"))
        r = recall.search(self.root, "kuyruk sonuç", scope="global", now=NOW, agent="ajan-1", isolate=True, log=False)
        self.assertEqual({h.text for h in r.hits}, {"Ajan bir sonuç buldu: kuyruk dolu."})


class AsOf(VaultCase):
    def test_time_travel(self):
        self.w(draft("Sunucu portu 8080.", entity="srv", attribute="port"), now="2026-01-01T00:00:00Z")
        self.w(draft("Sunucu portu 9090.", entity="srv", attribute="port"), now="2026-06-01T00:00:00Z")
        old = recall.search(self.root, "sunucu portu", scope="global", now=NOW, as_of="2026-03-01T00:00:00Z", log=False)
        new = recall.search(self.root, "sunucu portu", scope="global", now=NOW, log=False)
        self.assertEqual([h.text for h in old.hits], ["Sunucu portu 8080."])
        self.assertEqual([h.text for h in new.hits], ["Sunucu portu 9090."])


class Injection(VaultCase):
    def test_card_and_total_budget(self):
        drafts = []
        for i in range(80):
            drafts.append(draft(f"Tercih {i}: uzun bir tercih cümlesi " + "x" * 120, kind="preference"))
            drafts.append(draft(f"Karar {i}: uzun bir karar cümlesi " + "y" * 120, kind="decision"))
        self.w(*drafts)
        card = inject.build_card(self.root, "global")
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        self.assertGreater(card.omitted_budget, 0)
        self.assertEqual(card.returned + card.omitted_budget, card.candidates)
        self.assertIn("more records not shown", card.text)
        for _, ln in card.items:
            self.assertIn(ln, card.text, "öğe yarıdan kesilmez")
        txt, _ = inject.prompt_context(self.root, "tercih karar cümlesi", "global", now=NOW, session="s", turn_id="t")
        self.assertLessEqual(len(card.text) + len(txt), C.get("inject_total_chars"))

    def test_card_keeps_oldest_preference_and_short_lessons(self):
        """S-64: yeni tercihler en eski (temel) tercihi karttan düşürmez; ders satırı desen/neden taşımaz;
        sabit notların payı bütçe büyüyünce şişmez."""
        self.w(draft("Hitap: kullanıcıya üstadım de.", kind="preference"), now="2026-01-01T00:00:00Z")
        self.w(*[draft(f"Durumsal tercih {i}: " + "x" * 150, kind="preference") for i in range(60)])
        self.w(draft("Kural: önce kendin çalıştır.", kind="lesson",
                     extra={"pattern": "kopyala-yapıştır", "why_wrong": "gereksiz zahmet"}))
        card = inject.build_card(self.root, "global")
        self.assertIn("üstadım", card.text)
        self.assertIn("önce kendin çalıştır.", card.text)
        self.assertNotIn("neden yanlış", card.text)
        self.assertGreater(card.sections["Kullanıcı ve tercihler"]["omitted"], 0)
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))

    def test_card_keeps_old_user_lesson_over_new_agent_lessons(self):
        """S-76 (G-01 ile): ajanın yeni dersleri en eski kullanıcı düzeltmesini karttan düşürmez. Artık ajan dersleri
        "apply" bölümüne hiç girmez; ayrı "Ajan notları" bölümünde kendi içinde yeniden eskiye kalır."""
        LX = {"pattern": "desen", "why_wrong": "neden"}
        self.w(draft("Kullanıcı kuralı: paket kaldırmadan önce bağımlılık denetle.", kind="lesson",
                     authored_by="user", extra={"_user_verified": True, **LX}), now="2026-01-01T00:00:00Z")
        for i in range(60):
            self.w(draft(f"Ajan dersi {i}: " + "x" * 200, kind="lesson", authored_by="agent", extra=dict(LX)),
                   now=f"2026-02-01T00:{i:02d}:00Z")
        card = inject.build_card(self.root, "global")
        self.assertIn("bağımlılık denetle", card.text)
        self.assertEqual(card.sections["Kurallar ve dersler"], {"returned": 1, "omitted": 0})
        self.assertGreater(card.sections["Ajan notları"]["omitted"], 0)
        apply_part = card.text.split("## Agent notes")[0]
        self.assertNotIn("Ajan dersi", apply_part)
        lessons = [ln for _, ln in card.items if "Ajan dersi" in ln]
        nums = [int(ln.split("Ajan dersi ")[1].split(":")[0]) for ln in lessons]
        self.assertEqual(nums, sorted(nums, reverse=True))

    def test_clip_hard_cuts_when_word_boundary_loses_too_much(self):
        # S-65 incelemesi: `[id]` sonrası tek boşluk (uzun URL / boşluksuz `x`*400) sözcük sınırı
        # sayılırsa satır neredeyse bütün metnini kaybediyordu. Sınır yalnız pencerenin ≥3/4'ünü tutuyorsa.
        limit = C.get("card_line_max_chars")
        url = "https://ornek.example/" + "a" * 400
        ln = inject._clip(f"- [2026-01-01-karar] {url}", limit)  # eski hâl: `[id]` sonrası boşluğa kadar
        self.assertEqual(len(ln), limit, ln)
        self.assertTrue(ln.endswith(inject.CLIP_SUFFIX))
        self.assertGreaterEqual(len(ln) - len("- [2026-01-01-karar] ") - len(inject.CLIP_SUFFIX),
                                (limit - 30) * 3 // 4, ln[:80])
        for text in (url, "x" * 400, "Karar: " + "x" * 400):  # metinde erken boşluk da sert kesilir
            ln = inject._line({"kind": "decision", "id": "2026-01-01-karar", "text": text,
                              "source_status": "fresh", "due": None, "body": "", "path": ""})
            self.assertEqual(len(ln), limit, ln)
            self.assertTrue(ln.endswith(inject.CLIP_SUFFIX))
            self.assertGreaterEqual(len(ln) - len("- [2026-01-01-karar] ") - len(inject.CLIP_SUFFIX),
                                    (limit - 40) * 3 // 4, ln[:80])
        # Sözcük sınırı pencereyi dolduruyorsa kullanılır: satır sözcük ortasında kesilmez.
        ln = inject._line({"kind": "decision", "id": "2026-01-01-karar", "text": " ".join(["ayrıntı"] * 60),
                          "source_status": "fresh", "due": None, "body": "", "path": ""})
        self.assertTrue(ln.endswith(inject.CLIP_SUFFIX))
        self.assertTrue(ln[:-len(inject.CLIP_SUFFIX)].endswith("ayrıntı"), ln)

    def test_stale_marker_survives_clipping(self):
        # S-65 incelemesi: metin önce kesilip `(source: stale)` işareti sonra eklenir; işaret kesmeye
        # kurban gitmez (bayat kaynak kartta taze gibi görünmesin).
        row = {"kind": "episode", "id": "2026-01-01-oturum", "text": " ".join(["olay"] * 80),
               "source_status": "stale", "due": None, "body": "", "path": ""}
        ln = inject._line(row)
        self.assertTrue(ln.endswith("(source: stale)"), ln)
        self.assertIn(inject.CLIP_SUFFIX, ln)
        self.assertLessEqual(len(ln), C.get("card_line_max_chars"))
        fresh = dict(row, source_status="fresh")
        self.assertLessEqual(len(inject._line(fresh)), C.get("card_line_max_chars"))

    def test_clipped_card_text_rewrite_is_echo(self):
        # S-65 incelemesi: `record_injection` tam metni özetliyordu; model KESİLMİŞ satırı geri yazınca
        # yankı tanınmıyor, karttaki metin yeni kayıt olarak yazılabiliyordu (D10 açığı).
        from bellek import index, kisaid
        text = "Karar: " + " ".join(["ayrıntı"] * 60)  # 500 karakter sınırının altında, kartta kesilir
        (d,) = self.w(draft(text, kind="decision"))
        conn = index.connect(self.root)
        try:
            lab = kisaid.labels([d.id], kisaid.universe(conn))[d.id]
        finally:
            conn.close()
        card_text, _ = inject.session_context(self.root, "global", now=NOW, session="s", turn_id="t")
        line = next(ln for ln in card_text.splitlines() if ln.startswith(f"- [{lab}] "))
        self.assertTrue(line.endswith(inject.CLIP_SUFFIX))
        visible = line[len(f"- [{lab}] "):]
        for i, variant in enumerate((visible, visible[:-len(inject.CLIP_SUFFIX)].rstrip())):
            (r,) = self.w(draft(variant, kind="decision", authored_by="hook",
                                source={"type": "tool", "ref": f"t:echo{i}"}))
            self.assertEqual(r.status, "rejected", variant[:60])
            self.assertIn("injection_echo", r.reason)

    def test_session_dedupe_and_compaction(self):
        self.w(draft("Mandalina sezonu kasımda başlar."))
        t1, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="1")
        t2, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="2")
        self.assertIn("Mandalina", t1)
        self.assertEqual(t2, "", "aynı oturumda tekrar enjekte edilmez")
        inject.session_context(self.root, "global", now=NOW, session="s", turn_id="3", compacted=True)
        t3, _ = inject.prompt_context(self.root, "mandalina sezonu", "global", now=NOW, session="s", turn_id="4")
        self.assertIn("Mandalina", t3, "sıkıştırma sonrası yeniden enjekte edilir")


class RulesBeforeHistory(VaultCase):
    """S-95: tercih ve dersler geçmiş bölümlerinden (karar, oturum) önce gelir. Geçmiş bölümü 1. turda yalnız
    en yeni öğesini alır; kural sığmazken kartta eski karar durmaz."""

    def test_rules_fill_before_old_decisions(self):
        for i in range(5):
            self.w(draft(f"Karar {i}: " + " ".join(["ayrıntı"] * 6), kind="decision"), now=f"2026-01-0{i + 1}T00:00:00Z")
        for i in range(3):
            self.w(draft(f"Oturum {i}: " + " ".join(["olay"] * 6), kind="episode"), now=f"2026-02-0{i + 1}T00:00:00Z")
        prefs = []
        for i in range(40):
            (r,) = self.w(draft(f"Tercih {i}: " + " ".join(["sözcük"] * 18), kind="preference"),
                          now=f"2026-03-{i % 28 + 1:02d}T{i // 28:02d}:00:00Z")
            prefs.append(r.id)
        squeezed = 0
        for budget in range(2400, 7000, 200):
            card = inject.build_card(self.root, "global", budget=budget)
            sec = card.sections
            self.assertLessEqual(len(card.text), budget)
            if sec["Kullanıcı ve tercihler"]["omitted"]:
                squeezed += 1
                # Tercih sığmazken geçmiş bölümü en çok en yeni öğesini taşır.
                self.assertLessEqual(sec["Son kararlar"]["returned"], 1, f"tercih düşerken eski karar ({budget})")
                self.assertLessEqual(sec["Son oturumlar"]["returned"], 1, f"tercih düşerken eski oturum ({budget})")
        self.assertGreater(squeezed, 0, "sınama en az bir sıkışık bütçe görmeli")
        # Bol bütçede geçmiş yine tam gelir (yalnız öncelik değişti, tavan değil).
        # Kart sadeleştirme: `card_history_max_days` geçmişi yaşla da süzer; bu sınama yalnız bütçeyi ölçer.
        big = inject.build_card(self.root, "global", budget=20000, now="2026-01-20T00:00:00Z")
        self.assertEqual(big.sections["Kullanıcı ve tercihler"]["omitted"], 0)
        self.assertGreater(big.sections["Son kararlar"]["returned"], 1)
        self.assertTrue(set(prefs) <= {i for i, _ in big.items})


class CardOrderAndCap(VaultCase):
    """S-65: yeniden eskiye bölümlerde sıra korunur (yeni öğe eski kısa öğenin altına düşmez); karar ve
    oturum satırı kartta kesilir, tercih/ders kesilmez; kart + kuyruk Claude Code tavanının altında kalır."""

    def test_recency_sections_keep_order(self):
        self.w(draft("Kullanıcı kısa yanıt sever.", kind="preference"), now="2026-01-01T00:00:00Z")
        dec = []
        for i in range(5):
            text = f"Karar {i}: " + " ".join(["ayrıntı"] * 30) if i % 2 == 0 else f"Karar {i}: kısa."
            (r,) = self.w(draft(text, kind="decision"), now=f"2026-01-0{i + 2}T00:00:00Z")
            dec.append(r.id)
        ep = []
        for i in range(3):
            text = f"Oturum {i}: " + " ".join(["olay"] * 40) if i % 2 == 0 else f"Oturum {i}: kısa."
            (r,) = self.w(draft(text, kind="episode"), now=f"2026-02-0{i + 1}T00:00:00Z")
            ep.append(r.id)
        dec.reverse()  # yeniden eskiye: kart sırası bu olmalı
        ep.reverse()
        for budget in range(1200, 4200, 200):
            card = inject.build_card(self.root, "global", budget=budget)
            got = {i for i, _ in card.items}
            d = [i for i in dec if i in got]
            e = [i for i in ep if i in got]
            # Sığmayan yeni öğe atlanıp daha eski/kısa öğe gösterilmez: dönenler prefix'tir.
            self.assertEqual(d, dec[:len(d)], f"karar sırası bozuldu (bütçe {budget})")
            self.assertEqual(e, ep[:len(e)], f"oturum sırası bozuldu (bütçe {budget})")
            self.assertEqual(card.candidates, card.returned + card.omitted_budget, budget)
            self.assertLessEqual(len(card.text), budget)

    def test_line_cap_only_decisions_and_episodes(self):
        pref = "Tercih: " + " ".join(["sözcük"] * 65)
        lesson = "Ders: " + " ".join(["kural"] * 80)
        decision = "Karar: " + " ".join(["ayrıntı"] * 60)
        episode = "Oturum: " + " ".join(["olay"] * 80)
        (p,) = self.w(draft(pref, kind="preference"))
        (l,) = self.w(draft(lesson, kind="lesson", extra={"pattern": "desen", "why_wrong": "neden"}))
        (d,) = self.w(draft(decision, kind="decision"))
        (e,) = self.w(draft(episode, kind="episode"))
        card = inject.build_card(self.root, "global")
        lines = dict(card.items)
        limit = C.get("card_line_max_chars")
        from bellek import index, kisaid
        conn = index.connect(self.root)
        try:
            labs = kisaid.labels([d.id, e.id], kisaid.universe(conn))
        finally:
            conn.close()
        for rid, full in ((d.id, decision), (e.id, episode)):
            ln = lines[rid]
            self.assertLessEqual(len(ln), limit, ln)
            self.assertTrue(ln.endswith(inject.CLIP_SUFFIX), ln)
            self.assertTrue(ln.startswith(f"- [{labs[rid]}] "), "kimlik korunur (yankı reddi buna dayanır)")
            self.assertNotIn(full, card.text, "tam metin `bellek show <id>`'de kalır")
        # Kural bütün görünür: tercih ve ders kesilmez (kimlik de korunur).
        self.assertIn(pref, lines[p.id])
        self.assertIn(lesson, lines[l.id])
        self.assertGreater(len(lines[p.id]), limit)
        self.assertGreater(len(lines[l.id]), limit)

    def test_card_plus_tail_fits_host_cap(self):
        from bellek import session, vault
        key = session.session_key("oturum")
        # En uzun kuyruk gerçek kurucudan: 64 karakterlik kapsam + iki çalışma kuralı.
        tail = inject.card_tail(self.root, key, "p" * 64, None, "codex")
        self.assertIn(vault.PROJE_GIT, tail)
        self.assertIn(vault.KULLANICI_KOMUT, tail)
        self.assertEqual(len(tail), inject.max_tail_chars(self.root))
        self.assertLessEqual(C.get("card_budget_chars") + 2 + len(tail), C.get("hook_output_max_chars"))
        # Kart GERÇEKTEN tavana yaklaşsın: boş kartta iddia boş olurdu.
        self.w(*[draft(f"Tercih {i}: uzun bir tercih cümlesi " + "x" * 120, kind="preference")
                 for i in range(80)])
        card = inject.build_card(self.root, "global")
        self.assertGreater(len(card.text), C.get("card_budget_chars") - 600, "kart tavana yaklaşmadı")
        self.assertLessEqual(len(card.text) + 2 + len(tail), C.get("hook_output_max_chars"))
        # Kuyruk kuralları düşürebildiği hostta (claude) kart + kuyruk daha da kısa.
        claude_tail = inject.card_tail(self.root, key, "global", str(self.root), "claude")
        self.assertNotIn(vault.PROJE_GIT, claude_tail)
        self.assertNotIn(vault.KULLANICI_KOMUT, claude_tail)
        self.assertLess(len(claude_tail), len(tail))


if __name__ == "__main__":
    unittest.main()
