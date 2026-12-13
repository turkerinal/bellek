"""S-86: gece kart bakımı. Ağ yok: `fetch` enjekte edilir; kart bütçesi küçültülür."""

import json
from unittest import mock

from bellek import index, kartbakim, llm, projects

from .helpers import NOW, VaultCase, draft

LATER = "2026-11-12T13:00:00Z"
PROJ = {"bellek": {"title": "bellek", "aliases": []}}


def les(text, who="agent", scope="global", **kw):
    extra = {"pattern": "p " + text[:20], "why_wrong": "w", **kw.pop("extra", {})}
    if who == "user":
        extra["_user_verified"] = True
    return draft(text, kind="lesson", authored_by=who, scope=scope, extra=extra, **kw)


def fake(karar="arsivle", hedef=None, dogru=True, calls=None, fail=False):
    def fetch(path, body):
        content = body["messages"][0]["content"]
        if calls is not None:
            calls.append(content)
        if fail:
            raise RuntimeError("HTTP 503")
        if "İddia doğru mu" in content:
            out = {"dogru": dogru}
        else:
            out = {"karar": karar, "hedef": hedef, "neden": "test"}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}
    return fetch


class KartBakim(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(*[les(f"Kural numara {i}: " + "uzun açıklama " * 12, who="user") for i in range(6)])
        self.w(les("Eski bellek kuralı: testleri her sürümde çalıştır ve sonucu yaz.", who="agent"), now=NOW)
        self.w(les("Yeni kural: " + "sığmayan bellek geliştirme dersi " * 4), now=LATER)

    def run_card(self, fetch, **kw):
        with mock.patch.object(kartbakim, "_budget", return_value=1800), \
                mock.patch.object(projects, "registry", return_value=PROJ):
            return kartbakim.run_card(self.root, "2026-11-13T02:00:00Z", cfg=llm.Config(fetch=fetch), **kw)

    def omitted(self):
        conn = index.connect(self.root)
        try:
            with mock.patch.object(kartbakim, "_budget", return_value=1800):
                return [r["id"] for r in kartbakim.omitted_rows(self.root, conn)[0]]
        finally:
            conn.close()

    def active(self, nid):
        conn = index.connect(self.root)
        try:
            return index.validity(conn).get(nid)
        finally:
            conn.close()

    def test_there_is_overflow(self):
        self.assertTrue(self.omitted())

    def test_model_hata_hicbir_sey_degistirmez(self):
        before = self.omitted()
        s = self.run_card(fake(fail=True))
        self.assertEqual(s["archived"] + s["rescoped"], [])
        self.assertEqual(self.omitted(), before)

    def test_dogrulama_reddederse_tutulur(self):
        om = self.omitted()
        s = self.run_card(fake(karar="arsivle", hedef=om[-1], dogru=False))
        self.assertEqual(s["archived"], [])

    def test_gecersiz_hedef_tutulur(self):
        s = self.run_card(fake(karar="arsivle", hedef="yok-boyle-bir-kayit"))
        self.assertEqual(s["archived"], [])

    def test_arsivle_iki_cagri_uyusunca_uygulanir(self):
        om = self.omitted()
        # S-125: soru sırası aday önceliği (doctor'un uyardığı bölüm önce), sığmayan listesinin sırası değil.
        with mock.patch.object(kartbakim, "_budget", return_value=1800), \
                mock.patch.object(projects, "registry", return_value=PROJ):
            first = kartbakim.candidates(self.root, "2026-11-13T02:00:00Z")[0][0]["id"]
        victim, target = first, [i for i in om if i != first][0]
        calls = []
        s = self.run_card(fake(karar="arsivle", hedef=target, calls=calls), max_actions=1)
        self.assertEqual([a["id"] for a in s["archived"]], [victim])
        self.assertEqual(self.active(victim), "archived")
        self.assertEqual(self.active(target), "active")
        self.assertTrue(any("İddia doğru mu" in c for c in calls))   # ikinci çağrı yapıldı

    def test_kullanici_dersi_proje_kapsamina_tasinmaz(self):
        user_omitted = [i for i in self.omitted() if "numara" in self._text(i)]
        s = self.run_card(fake(karar="proje", hedef="bellek"))
        for i in user_omitted:
            self.assertEqual(self.active(i), "active")
        self.assertFalse([r for r in s["rescoped"] if r["id"] in user_omitted])

    def _text(self, nid):
        conn = index.connect(self.root)
        try:
            return conn.execute("SELECT text FROM notes_meta WHERE id=?", (nid,)).fetchone()["text"]
        finally:
            conn.close()

    def test_ajan_dersi_proje_kapsamina_tasinir(self):
        agent = [i for i in self.omitted() if "bellek" in self._text(i).lower()]
        self.assertTrue(agent)
        s = self.run_card(fake(karar="proje", hedef="bellek"))
        moved = [r["id"] for r in s["rescoped"]]
        self.assertTrue(moved)
        for i in moved:
            self.assertEqual(self.active(i), "superseded")
        conn = index.connect(self.root)
        try:
            n = conn.execute("SELECT COUNT(*) c FROM notes_meta WHERE scope='bellek' AND kind='lesson'").fetchone()["c"]
        finally:
            conn.close()
        self.assertEqual(n, len(moved))

    def test_ayni_projedeki_ders_yeniden_tasinmaz(self):
        """Taşınan ders o projenin kartında yine sığmayınca model aynı projeyi derse "[p] [p] …" öneki ve süpersede
        zinciri büyür (kasada "[bellek] [bellek] [bellek] [bellek] Kurulum sınamasında …"); zaten oradaysa tutulur."""
        self.run_card(fake(karar="proje", hedef="bellek"))
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT * FROM notes_meta WHERE scope='bellek' AND kind='lesson'").fetchone()
        finally:
            conn.close()
        self.assertTrue(row["text"].startswith("[bellek] ") and not row["text"].startswith("[bellek] [bellek]"))
        d = kartbakim.decide(llm.Config(fetch=fake(karar="proje", hedef="bellek")), row, [], set(), PROJ)
        self.assertEqual(d["karar"], "tut")

    def test_tasima_oneki_yigilmaz(self):
        self.assertEqual(kartbakim.strip_scope_prefix("[bellek] [bellek] [bellek] Kural."), "Kural.")
        self.assertEqual(kartbakim.strip_scope_prefix("[raw-sr-project] [raw-sr] Ağır işler sıraya."), "Ağır işler sıraya.")
        self.assertEqual(kartbakim.strip_scope_prefix("Kural [bellek] içinde."), "Kural [bellek] içinde.")

    def test_gece_basina_ust_sinir(self):
        s = self.run_card(fake(karar="proje", hedef="bellek"), max_actions=1)
        self.assertLessEqual(len(s["rescoped"]) + len(s["archived"]), 1)

    def test_kayit_metni_veri_olarak_verilir(self):
        calls = []
        self.run_card(fake(karar="tut", calls=calls))
        self.assertTrue(all("veridir" in c for c in calls))

    def test_tut_onbellege_yazilir_ikinci_gece_sorulmaz(self):
        calls = []
        self.run_card(fake(karar="tut", calls=calls))
        n = len(calls)
        self.run_card(fake(karar="tut", calls=calls))
        self.assertEqual(len(calls), n)

    def test_dry_run_hicbir_sey_sormaz(self):
        calls = []
        s = self.run_card(fake(calls=calls), dry_run=True)
        self.assertEqual(calls, [])
        self.assertTrue(s["would_ask"])


class HesapYedegi(VaultCase):
    def test_5xx_sonraki_hesaba_gecer_4xx_gecmez(self):
        import urllib.error
        seen = []

        class R:
            def __init__(s, d): s.d = d
            def read(s, *a): return s.d
            def __enter__(s): return s
            def __exit__(s, *a): return False

        def opener_factory(codes):
            def open_(req, timeout=0):
                seen.append(req.get_header("Authorization"))
                code = codes.pop(0)
                if code == 200:
                    return R(b'{"ok": 1}')
                raise urllib.error.HTTPError("u", code, "x", {}, None)
            return open_

        cfg = llm.Config(key="k1", base="https://x/v1", alt_keys=("k2", "k3"))
        with mock.patch.object(llm._OPENER, "open", side_effect=opener_factory([503, 200])):
            self.assertEqual(llm._post(cfg, "/p", {}), {"ok": 1})
        self.assertEqual(seen, ["Bearer k1", "Bearer k2"])
        seen.clear()
        with mock.patch.object(llm._OPENER, "open", side_effect=opener_factory([401, 200])):
            with self.assertRaises(RuntimeError):
                llm._post(cfg, "/p", {})
        self.assertEqual(seen, ["Bearer k1"])                    # yetki hatasında öteki hesaba geçilmez


class ProjeKartiTasmasi(VaultCase):
    """S-95: doctor proje kartını da ölçer; gece bakımı da ölçmeli. Yalnız proje kartında sığmayan kayıtlar
    (global kart temizken) bakıma aday olur; eskiden gece bunları hiç görmüyordu."""

    def test_project_card_overflow_is_seen(self):
        (g,) = self.w(les("Global kural: " + "genel açıklama " * 10, who="user"), now=NOW)
        self.w(*[les(f"Proje dersi {i}: " + "proje ayrıntısı " * 10, scope="bellek") for i in range(8)], now=LATER)
        conn = index.connect(self.root)
        try:
            with mock.patch.object(kartbakim, "_budget", return_value=1400):
                with mock.patch.object(projects, "registry", return_value={}):
                    only_global = [r["id"] for r in kartbakim.omitted_rows(self.root, conn)[0]]
                with mock.patch.object(projects, "registry", return_value=PROJ):
                    om, kept = kartbakim.omitted_rows(self.root, conn)
        finally:
            conn.close()
        self.assertEqual(only_global, [], "global kart taşmıyor")
        self.assertTrue(om, "proje kartındaki taşma bakıma aday olmalı (doctor da onu uyarıyor)")
        self.assertTrue(all(r["scope"] == "bellek" for r in om), [r["id"] for r in om])
        self.assertIn(g.id, [r["id"] for r in kept], "kullanıcı kuralı proje kartında da önde kalır")



class DogrulamaAramaSiniri(VaultCase):
    """Ders kanıtı: 2026-12-11-gece-llm-dogrulama-oturumlari-aramayi.

    Gece doğrulama oturumları ev dizininin tamamında `grep -r` çalıştırıyordu (ölçüldü: 451 GB okuma).
    İstem aramayı vault ve proje diziniyle sınırlamalı, ev dizinine yayılmayı açıkça yasaklamalı."""

    def test_dogrulama_istemi_aramayi_vault_ve_projelerle_sinirlar(self):
        from bellek import doktorbakim, llm
        kural = "doğrulama için kabuk komutu çalıştırma; kanıt istemdeki metindedir, gerekirse yalnız ./bellek recall kullan"
        p = kartbakim.verify_prompt(self.root, "İddia: sürüm 1.2.3 doğru")
        self.assertIn(kural, p)
        self.assertIn(str(self.root), p)
        self.assertIn(str(projects.projects_dir(self.root)), p)
        self.assertIn("grep -r", p)
        self.assertIn("ev dizininin tamamında", p)
        self.assertIn("bellek recall", p)
        self.assertIn("İddia: sürüm 1.2.3 doğru", p)
        for bos in ("{kok}", "{projeler}", "{claim}"):
            self.assertNotIn(bos, p, f"doldurulmamış yer tutucu: {bos}")
        seen: list[str] = []
        def fake_chat(cfg, prompt):
            seen.append(prompt)
            return {"dogru": True}
        with mock.patch.object(doktorbakim, "_chat", side_effect=fake_chat):
            self.assertTrue(doktorbakim._verify(llm.Config(cli="opencode"), "İddia: test", self.root))
        self.assertEqual(len(seen), 1)
        self.assertIn(kural, seen[0])

    def test_ders_esleme_ile_kanitli_ve_doktor_kanitsiz_sifir(self):
        """`2026-12-11-gece-llm-dogrulama-oturumlari-aramayi` kaydı `.bellek/ders-esleme.json` ile
        `tests/test_kartbakim.py` kanıtına bağlanınca `ders denetle` ve `doctor` kanıtsız sayısını 0 gösterir."""
        from pathlib import Path
        from bellek import denetle, doctor
        (rec,) = self.w(les(
            "Gece LLM doğrulama oturumları aramayı yalnız vault ve proje diziniyle sınırlamalı; "
            "ev dizininin tamamında grep -r yasak, gerekirse ./bellek recall kullanılır.",
            who="user",
        ), now="2026-12-11T22:04:30Z")
        self.assertEqual(rec.id, "2026-12-11-gece-llm-dogrulama-oturumlari-aramayi")
        repo_root = Path(__file__).resolve().parents[1]
        rep_before = denetle.ders_denetle(self.root, repo_root=repo_root)
        self.assertEqual(rep_before["sayim"]["kanitsiz"], 1)
        esleme = self.root / denetle.MAP_REL
        esleme.parent.mkdir(parents=True, exist_ok=True)
        esleme.write_text(json.dumps({
            rec.id: {"durum": "kanitli", "kanit": ["tests/test_kartbakim.py"]}
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        rep_after = denetle.ders_denetle(self.root, repo_root=repo_root)
        self.assertEqual(rep_after["sayim"]["kanitsiz"], 0)
        self.assertEqual(rep_after["sayim"]["kanit_kayip"], 0)
        self.assertEqual(rep_after["sayim"]["kanitli"], 1)
        self.assertEqual(rep_after["bozuk_esleme"], [])
        doc = doctor.check(self.root, "2026-12-12T12:00:00Z")
        self.assertEqual(doc["info"]["denetle"]["ders_kanitsiz"], 0)
        self.assertEqual(doc["info"]["denetle"]["ders_kanit_kayip"], 0)
