"""Gece doktor bakımı (S-120): bayat kaynak ve pinned Durum düzeltmeleri — sahte model, ağ yok."""

import json
import unittest.mock as mock

from bellek import doktorbakim, doctor, index, llm

from .helpers import VaultCase, draft

NOW = "2026-12-05T01:00:00Z"
T0 = "2026-11-20T10:00:00Z"


class FakeModel:
    """İsteme göre yanıt: `ask` (karar/durum) ve `verify` (doğrulama) sırayla verilir; çağrılar kaydedilir."""

    def __init__(self, ask=(), verify=()):
        self.ask, self.verify, self.prompts = list(ask), list(verify), []

    def __call__(self, path, body):
        prompt = body["messages"][0]["content"]
        self.prompts.append(prompt)
        q = self.verify if prompt.startswith("İddia doğru mu?") else self.ask
        reply = q.pop(0) if q else {"karar": "tut"}
        return {"choices": [{"message": {"content": json.dumps(reply, ensure_ascii=False)}}]}

    def cfg(self):
        return llm.Config(base="http://x", key="k", fetch=self)


class Sources(VaultCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "proje" / "README.md"
        self.src.parent.mkdir()
        self.src.write_text("# Proje\n\nZeplin sunucusu 2222 portunda dinler ve günlükleri döndürür.\n",
                            encoding="utf-8", newline="")
        self.rec = self.w(draft("Zeplin sunucusu 2222 portunda dinler.", source={
            "type": "file", "ref": str(self.src), "quote": "Zeplin sunucusu 2222 portunda dinler"}), now=T0)[0].id
        # Dosya yeniden yazıldı: eski alıntı artık geçmiyor ama bilgi duruyor.
        self.src.write_text("# Proje\n\nAğ\n\nZeplin servisi gelen bağlantıları 2222 numaralı portta kabul eder.\n",
                            encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)

    def state(self, nid):
        conn = index.connect(self.root)
        try:
            return index.validity(conn).get(nid)
        finally:
            conn.close()

    def stale(self):
        conn = index.connect(self.root)
        try:
            return [r["id"] for r in doktorbakim.stale_rows(conn)]
        finally:
            conn.close()

    def test_reanchor_with_verbatim_quote_supersedes_and_clears_stale(self):
        self.assertEqual(self.stale(), [self.rec])
        q = "Zeplin servisi gelen bağlantıları 2222 numaralı portta kabul eder"
        m = FakeModel(ask=[{"karar": "alinti", "alinti": q}], verify=[{"dogru": True}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(len(res["kaynak"]["reanchored"]), 1, res)
        self.assertEqual(self.stale(), [])
        self.assertNotEqual(self.state(self.rec), "active")
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT * FROM notes_meta WHERE source_quote=?", (q,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["text"], "Zeplin sunucusu 2222 portunda dinler.")
        self.assertEqual((row["authored_by"], row["source_status"]), ("night", "fresh"))
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["source_status"].get("stale", 0), 0)

    def test_reanchored_history_keeps_its_date_and_is_not_shown_as_recent(self):
        """Canlı bulgu: yeniden çapalanan 0.7.5 oturum kaydı ve 0.40.0 kararı kartta 'Recent sessions/decisions'
        başına çıktı (created/valid_from bugüne kaymıştı)."""
        from bellek import inject
        f = self.tmp / "proje" / "NOTES.md"
        f.write_text("Eski sürüm 0.7 denetimi yapıldı ve kapandı.\n", encoding="utf-8", newline="")
        old = self.w(draft("Eski sürüm 0.7 denetimi yapıldı.", kind="episode", source={
            "type": "file", "ref": str(f), "quote": "Eski sürüm 0.7 denetimi yapıldı"}), now=T0)[0].id
        newer = self.w(draft("Yeni sürüm 0.9 yayına alındı.", kind="episode"), now="2026-12-01T10:00:00Z")[0].id
        f.write_text("Başlık\n\nEski sürüm 0.7 için yapılan denetim kapandı.\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        q = "Eski sürüm 0.7 için yapılan denetim kapandı"
        m = FakeModel(ask=[{"karar": "alinti", "alinti": q}], verify=[{"dogru": True}])  # id sırasıyla ilk bu kayıt
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertNotEqual(self.state(old), "active")
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT id, valid_from FROM notes_meta WHERE source_quote=?", (q,)).fetchone()
        finally:
            conn.close()
        self.assertIsNotNone(row)
        self.assertEqual(row["valid_from"], T0)
        card = inject.build_card(self.root, "global", now=NOW)
        ids = [i for i, _ in card.items]
        self.assertLess(ids.index(newer), ids.index(row["id"]), "yeni oturum kayıt geçmişten önce gelir")

    def test_records_reanchored_by_older_release_get_their_date_back_without_model(self):
        """0.59.0-0.59.3 yeniden çapalarken valid_from'u bugüne kaydırdı; bakım bunu modelsiz onarır."""
        from bellek import vault as V
        q = "Zeplin servisi gelen bağlantıları 2222 numaralı portta kabul eder"
        bad = V.write(self.root, [V.Draft(kind="fact", text="Zeplin sunucusu 2222 portunda dinler.", authored_by="night",
                                          source={"type": "file", "ref": str(self.src), "quote": q},
                                          supersedes=[self.rec], extra={"reason_code": "kaynak_yenilendi"})],
                      now="2026-12-05T00:30:00Z", turn_id="eski-surum")[0].id
        index.catch_up(self.root, NOW)
        m = FakeModel()
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(m.prompts, [])
        self.assertEqual(len(res["tarih_onarimi"]), 1, res)
        self.assertNotEqual(self.state(bad), "active")
        conn = index.connect(self.root)
        try:
            rows = [r for r in conn.execute("SELECT id, valid_from FROM notes_meta WHERE source_quote=?", (q,))
                    if self.state(r["id"]) == "active"]
        finally:
            conn.close()
        self.assertEqual([r["valid_from"] for r in rows], [T0])
        self.assertEqual(doktorbakim.run(self.root, NOW, cfg=m.cfg())["tarih_onarimi"], [], "tekrar etmez")

    def test_invented_quote_is_rejected_and_not_asked_again(self):
        m = FakeModel(ask=[{"karar": "alinti", "alinti": "Zeplin 2222 portunu kullanır ve hiç kapanmaz"}],
                      verify=[{"dogru": True}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(res["kaynak"]["reanchored"], [])
        self.assertEqual(self.stale(), [self.rec])
        self.assertEqual(len(m.prompts), 1, "dosyada olmayan alıntı doğrulamaya bile gitmez")
        m2 = FakeModel()
        doktorbakim.run(self.root, NOW, cfg=m2.cfg())
        self.assertEqual(m2.prompts, [], "aynı kayıt/aynı dosya için karar önbellekte: yeniden sorulmaz")

    def test_verification_refusal_keeps_record(self):
        q = "Zeplin servisi gelen bağlantıları 2222 numaralı portta kabul eder"
        m = FakeModel(ask=[{"karar": "alinti", "alinti": q}], verify=[{"dogru": False}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(res["kaynak"]["reanchored"], [])
        self.assertEqual(self.state(self.rec), "active")

    def test_archive_when_newer_record_covers_it(self):
        newer = self.w(draft("Zeplin sunucusu 2222 portunda dinler; 2026-12'den beri günlükleri de döndürür."),
                       now="2026-12-01T10:00:00Z")[0].id
        m = FakeModel(ask=[{"karar": "arsivle", "hedef": newer}], verify=[{"dogru": True}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(res["kaynak"]["archived"], [self.rec], res)
        self.assertNotEqual(self.state(self.rec), "active")
        self.assertEqual(self.state(newer), "active")

    def test_archive_target_must_be_listed_newer_record(self):
        m = FakeModel(ask=[{"karar": "arsivle", "hedef": "2020-01-01-yok"}], verify=[{"dogru": True}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(res["kaynak"]["archived"], [])
        self.assertEqual(self.state(self.rec), "active")

    def test_user_statement_is_never_touched(self):
        self.src.write_text("Mavi renk.\n", encoding="utf-8", newline="")
        uid = self.w(draft("Sevdiğim renk mavi.", kind="preference", authored_by="user", source={
            "type": "file", "ref": str(self.src), "quote": "Mavi renk."}, extra={"_user_verified": True}), now=T0)[0].id
        self.src.write_text("Yeşil.\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        m = FakeModel()
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertFalse(any(uid in p for p in m.prompts))

    def test_no_llm_skips_quietly(self):
        def boom():
            raise llm.LLMUnavailable("yok")
        with mock.patch.object(llm, "load_config", boom):
            res = doktorbakim.run(self.root, NOW)
        self.assertEqual(res["skipped"], "yok")


class Pinned(VaultCase):
    def setUp(self):
        super().setUp()
        self.pin = self.root / "pinned" / "Threads.md"
        self.pin.parent.mkdir(exist_ok=True)
        self.before = ("# Threads\n\n## Active Threads\n\n### zeplin projesi\n"
                       "Durum (2026-11-01): kurulum yapıldı. Açık: port testi.\n\n## Closed Threads\n- eski iş\n")
        self.pin.write_text(self.before, encoding="utf-8", newline="")
        self.w(draft("zeplin projesi: port testi geçti, 2222 açık.", kind="episode"), now="2026-12-01T10:00:00Z")
        index.catch_up(self.root, NOW)

    def test_stale_durum_is_rewritten_with_today_and_rest_untouched(self):
        new = "Durum (2026-12-05): kurulum yapıldı, port testi geçti (2222 açık)."
        m = FakeModel(ask=[{"durum": new}], verify=[{"dogru": True}])
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(res["pinned"]["updated"], ["pinned/Threads.md#zeplin projesi"], res)
        after = self.pin.read_text(encoding="utf-8")
        self.assertEqual(after, self.before.replace("Durum (2026-11-01): kurulum yapıldı. Açık: port testi.", new))
        self.assertIn("port testi geçti", m.prompts[0], "son kayıtlar modele verilir")

    def test_version_numbers_or_wrong_date_are_refused(self):
        for bad in ("Durum (2026-12-05): 0.58.0 yayında.", "Durum (2026-11-30): eski tarih.",
                    "Durum (2026-12-05): 1581 test geçti."):
            m = FakeModel(ask=[{"durum": bad}], verify=[{"dogru": True}])
            res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
            self.assertEqual(res["pinned"]["updated"], [], bad)
            self.assertEqual(self.pin.read_text(encoding="utf-8"), self.before)

    def test_verification_refusal_keeps_file(self):
        m = FakeModel(ask=[{"durum": "Durum (2026-12-05): uydurma bilgi."}], verify=[{"dogru": False}])
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(self.pin.read_text(encoding="utf-8"), self.before)

    def test_fresh_durum_is_not_asked(self):
        self.pin.write_text(self.before.replace("2026-11-01", "2026-12-05"), encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        m = FakeModel()
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(m.prompts, [])

    def test_records_matched_by_thread_name_newest_first(self):
        """Canlı bulgu: '### bellek — kendi hafıza sistemimiz' başlığına 2 sözcük şartı yüzünden hiçbir kayıt
        eşleşmiyordu (kayıtlarda yalnız 'bellek' geçer) ve en eskiler öne alınıyordu."""
        for d in range(1, 16):
            self.w(draft(f"bellek sürüm notu {d}: küçük düzeltme yapıldı.", kind="episode"),
                   now=f"2026-11-{d + 10:02d}T10:00:00Z")
        conn = index.connect(self.root)
        try:
            recs = doktorbakim._recent(conn, "bellek — kendi hafıza sistemimiz", "", "2026-11-01")
        finally:
            conn.close()
        self.assertEqual(len(recs), 12)
        self.assertIn("notu 15", recs[-1]["text"], "en yeniler seçilir, sonra kronolojik sıralanır")
        self.assertNotIn("notu 1:", " ".join(r["text"] for r in recs))

    def test_no_new_records_and_short_status_needs_no_model(self):
        """Canlı bulgu: yeni kaydı olmayan kısa Durum'u model yeniden yazıyor, doğrulayıcı reddediyordu; uyarı her
        gece kalıyordu. Eski metin tavana sığıyorsa kod tarihi yeniler, içeriği aynen korur, notu ekler."""
        self.pin.write_text(self.before.replace("zeplin projesi", "ruzgar gulu"), encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        m = FakeModel()
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(m.prompts, [])
        self.assertEqual(res["pinned"]["updated"], ["pinned/Threads.md#ruzgar gulu"])
        self.assertIn("Durum (2026-12-05): kurulum yapıldı. Açık: port testi. (2026-11-01 sonrası yeni kayıt yok)",
                      self.pin.read_text(encoding="utf-8"))
        # Ertesi gün bayatlık eşiği yine aşılırsa ilk tarih korunur.
        doktorbakim.run(self.root, "2026-12-25T01:00:00Z", cfg=FakeModel().cfg())
        self.assertIn("Durum (2026-12-25): kurulum yapıldı. Açık: port testi. (2026-11-01 sonrası yeni kayıt yok)",
                      self.pin.read_text(encoding="utf-8"))

    def test_no_new_records_note_is_added_by_code_not_model(self):
        long_old = "kurulum yapıldı. " + "ayrıntı " * 900 + "Açık: port testi."
        self.before = self.before.replace("kurulum yapıldı. Açık: port testi.", long_old)
        self.pin.write_text(self.before.replace("zeplin projesi", "ruzgar gulu"), encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        m = FakeModel(ask=[{"durum": "Durum (2026-12-05): kurulum yapıldı. Açık: port testi."}], verify=[{"dogru": True}])
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertIn("Durum (2026-12-05): kurulum yapıldı. Açık: port testi. (2026-11-01 sonrası yeni kayıt yok)",
                      self.pin.read_text(encoding="utf-8"))
        self.assertNotIn("yeni kayıt yok' de", m.prompts[0])

