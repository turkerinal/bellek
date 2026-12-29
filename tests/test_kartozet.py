"""S-154: kartta yakın kuralların doğrulanmış özeti ve sığmayan kuralın ilk mesajla gelmesi. Ağ yok."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, doctor, index, inject, kartbakim, kartozet, llm, vault, views
from bellek import constants as C
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

A = "Yayınlar testler yeşil olmadan GitHub'a gönderilmez; kullanıcı bunu her sürüm için ayrı ayrı istedi."
B = "Yayınlardan önce gizlilik taraması çalışır; tarama temiz değilse sürüm GitHub'a kesinlikle gönderilmez."
OZET = "Sürüm GitHub'a yalnız testler yeşil ve gizlilik taraması temizse gönderilir."


def kural(text, who="user", **kw):
    extra = {"pattern": "p", "why_wrong": "w", **kw.pop("extra", {})}
    if who == "user":
        extra["_user_verified"] = True
    return draft(text, kind="lesson", authored_by=who, extra=extra, **kw)


def model(gruplar, kayip=(), eklenen=(), dogru=True, calls=None):
    def fetch(path, body):
        q = body["messages"][0]["content"]
        if calls is not None:
            calls.append(q)
        if '"gruplar"' in q:
            out = {"gruplar": gruplar}
        elif '"metin"' in q:
            out = {"metin": OZET}
        elif '"kayip"' in q:
            out = {"kayip": list(kayip), "eklenen": list(eklenen)}
        else:
            out = {"dogru": dogru}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}
    return fetch


class Taban(VaultCase):
    def uret(self, fetch):
        conn = index.connect(self.root)
        try:
            with mock.patch.object(kartozet, "EN_AZ_TOPLAM", 50):
                return kartozet.uret(self.root, NOW, llm.Config(fetch=fetch), conn)
        finally:
            conn.close()

    def kart(self, **kw):
        return inject.build_card(self.root, "global", now=NOW, record_omitted=False, **kw)

    def cli(self, *a):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*a, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()


class Ozet(Taban):
    def setUp(self):
        super().setUp()
        self.a, self.b = (r.id for r in self.w(kural(A), kural(B)))
        self.grup = [[1, 2]]

    def test_birlesir_asil_kayit_degismez(self):
        once = {p: p.read_bytes() for p in (self.root / "notes").rglob("*.md")}
        self.assertEqual(len(self.uret(model(self.grup))["birlesen"]), 1)
        c = self.kart()
        self.assertIn(f"{kartozet.ISARET} {OZET}", c.text)
        self.assertNotIn(A, c.text)
        self.assertEqual(c.sections["Kurallar ve dersler"], {"returned": 2, "omitted": 0})
        self.assertLessEqual({self.a, self.b}, {i for i, _ in c.items})
        self.assertEqual(c.candidates, len(c.items) + c.omitted_budget)
        self.assertEqual({p: p.read_bytes() for p in (self.root / "notes").rglob("*.md")}, once)

    def test_kayip_eklenen_ya_da_ikinci_denetim_reddi_asili_korur(self):
        for kw in ({"kayip": ["kesinlikle"]}, {"eklenen": ["yeni koşul"]}, {"dogru": False}):
            with self.subTest(kw):
                (self.root / kartozet.REL).unlink(missing_ok=True)
                r = self.uret(model(self.grup, **kw))
                self.assertEqual((r["birlesen"], len(r["red"])), ([], 1))
                self.assertIn(A, self.kart().text)

    def test_bozuk_denetim_yaniti_kabul_sayilmaz(self):
        def fetch(path, body):
            q = body["messages"][0]["content"]
            out = {"gruplar": self.grup} if '"gruplar"' in q else {"dogru": True, "metin": OZET}
            return {"choices": [{"message": {"content": json.dumps(out)}}]}
        self.assertEqual(self.uret(fetch)["birlesen"], [])

    def test_uye_degisince_asil_satirlar_doner(self):
        self.uret(model(self.grup))
        self.w(kural("Yayınlar testler yeşil olmadan GitLab'a da gönderilmez.", supersedes=[self.a]))
        t = self.kart().text
        self.assertNotIn(OZET, t)
        self.assertIn(B, t)
        self.assertIn("GitLab", t)

    def test_ajan_kaydi_birlesmez_ve_numara_hatasi_yok_sayilir(self):
        self.w(kural("Ajanın kendi notu GitHub yayını hakkında uzun uzun bir şeyler söylüyor.", who="agent"))
        for no in ([1, 3], [0, 1], [1, 1], [True, 2], ["1", 2], "12"):
            with self.subTest(no):
                (self.root / kartozet.REL).unlink(missing_ok=True)
                self.assertEqual(self.uret(model([no]))["birlesen"], [])

    def test_takilan_grup_hata_sayilir_ve_sonra_yeniden_denenir(self):
        def fetch(path, body):
            if '"gruplar"' not in body["messages"][0]["content"]:
                raise RuntimeError("zaman aşımı")
            return model(self.grup)(path, body)
        r = self.uret(fetch)
        self.assertEqual((r["birlesen"], len(r["hata"])), ([], 1))
        self.assertEqual(len(self.uret(model(self.grup))["birlesen"]), 1)

    def test_sureye_sigmayan_grup_hata_sayilmaz_ve_iki_denemede_birakilir(self):
        yazma = []

        def fetch(path, body):
            if '"gruplar"' not in body["messages"][0]["content"]:
                yazma.append(1)
                raise llm.LLMUnavailable("opencode zaman aşımı (300 sn)")
            return model(self.grup)(path, body)
        for beklenen in (1, 1, 0):
            r = self.uret(fetch)
            self.assertEqual((r["hata"], len(r["takilan"])), ([], beklenen))
        self.assertEqual(len(yazma), 2)

    def test_ayni_kume_yeniden_sorulmaz(self):
        self.uret(model([]))
        calls = []
        self.uret(model(self.grup, calls=calls))
        self.assertEqual(calls, [])

    def test_kapatma_ve_silme(self):
        self.uret(model(self.grup))
        (self.root / "prefs.json").write_text('{"kart_ozet": false}', encoding="utf-8", newline="")
        self.assertIn(A, self.kart().text)
        (self.root / "prefs.json").unlink()
        rc, out, _ = self.cli("card", "--ozet")
        self.assertEqual(rc, 0)
        self.assertIn(OZET, out)
        self.assertIn(A, out)
        self.assertEqual(self.cli("card", "--ozet-sil", self.b)[0], 0)
        self.assertIn(A, self.kart().text)
        d = kartozet.yukle(self.root)
        d["sorulan"] = {}
        kartozet._kaydet(self.root, d)
        self.assertEqual(self.uret(model(self.grup))["birlesen"], [], "silinen özet geri gelmez")

    def test_bozuk_dosya_karti_dusurmez(self):
        for s in ("{", "[]", '{"gruplar": [1, {"uyeler": [], "metin": "x"}], "yasak": 3, "sorulan": []}'):
            (self.root / kartozet.REL).write_text(s, encoding="utf-8", newline="")
            self.assertIn(A, self.kart().text)

    def test_ozet_satiri_yanki_olarak_taninir(self):
        self.assertIn(OZET, inject._visible_variants(self.a, f"- [@aaaa+@bbbb] {kartozet.ISARET} {OZET}"))

    def test_gece_kart_bakimi_dolu_kartta_calistirir(self):
        with mock.patch.object(kartbakim, "_budget", return_value=700), mock.patch.object(kartozet, "EN_AZ_TOPLAM", 50):
            s = kartbakim.run_card(self.root, NOW, cfg=llm.Config(fetch=model(self.grup)))
        self.assertEqual(len(s["ozet"]), 1)
        self.assertGreater(s["ozet_kazanc"], 0)


class Denetim(unittest.TestCase):
    def test_ozel_parcalar_korunur(self):
        asil = ["KWallet açılır; `gh auth login` ve --insecure-storage önerilmez, /tmp yerine proje klasörü, en çok 4 deneme. " + "Gerekçe uzundur. " * 5]
        tam = "KWallet açılır; `gh auth login` --insecure-storage yok; /tmp değil proje; en çok 4."
        self.assertEqual(kartozet.metin_sorunu(asil, tam), "")
        for p in ("KWallet", "gh auth login", "--insecure-storage", "/tmp", "4"):
            self.assertIn("korunmayan", kartozet.metin_sorunu(asil, tam.replace(p, "")), p)

    def test_bicim(self):
        uzun = ["a" * 120, "b" * 120]
        for kotu in (None, "", "x\ny", "# başlık", "c" * 239, "(agent-written) kısa"):
            self.assertTrue(kartozet.metin_sorunu(uzun, kotu), kotu)


class KartDisi(Taban):
    def setUp(self):
        super().setUp()
        self.ids = [r.id for r in self.w(*[kural(f"Kural numara {i}: " + " ".join(f"sözcük{i}x{j}" for j in range(16))) for i in range(12)])]
        (self.root / "prefs.json").write_text('{"card_chars": 1800}', encoding="utf-8", newline="")

    def olay(self, ev, **kw):
        out = hook.handle("claude", self.root, {"hook_event_name": ev, "session_id": "s1", "cwd": str(self.root), **kw},
                          ev, NOW)
        return json.dumps(json.loads(out), ensure_ascii=False) if out.strip() else ""

    def test_sigmayan_kural_ilk_mesajla_bir_kez_gelir(self):
        kart = self.olay("SessionStart", source="startup")
        eksik = [i for i in range(12) if f"Kural numara {i}:" not in kart]
        self.assertTrue(eksik)
        ilk = self.olay("UserPromptSubmit", prompt="tamam")  # salt onay mesajında da gelir
        self.assertIn("did not fit on the session card", ilk)
        for i in eksik:
            self.assertIn(f"Kural numara {i}:", ilk)
        self.assertNotIn("did not fit", self.olay("UserPromptSubmit", prompt="hava nasıl"))

    def test_pay_asilirsa_kalani_sonraki_mesajda(self):
        metin, kalan = inject.kart_disi(self.root, self.ids, now=NOW, session="x", turn_id="t")
        self.assertTrue(metin)
        with mock.patch.object(C, "get", side_effect=lambda k, g=C.get: 500 if k == "card_overflow_chars" else g(k)):
            m1, k1 = inject.kart_disi(self.root, self.ids, now=NOW, session="y", turn_id="t")
            m2, k2 = inject.kart_disi(self.root, k1, now=NOW, session="y", turn_id="t2")
        self.assertLessEqual(len(m1), 500)
        self.assertTrue(k1 and len(k2) < len(k1))
        self.assertFalse(set(m1.splitlines()[1:]) & set(m2.splitlines()[1:]))

    def test_iki_pay_kanca_tavanina_sigar(self):
        self.assertLess(C.get("card_overflow_chars") + C.get("recall_budget_chars") + 1500, C.get("hook_output_max_chars"))

    def test_doctor_ilk_mesaja_sigan_tasmayi_uyarmaz(self):
        rep = doctor.check(self.root, NOW)
        self.assertGreater(rep["info"]["card"]["ilk_mesajla"], 0)
        self.assertFalse([w for w in rep["warnings"] if "kart taşıyor" in w])



class OzetModeli(Taban):
    """S-156: özetin ayrı modeli; agy yalnız burada, açık seçimle."""

    def setUp(self):
        super().setUp()
        self.d = Path(tempfile.mkdtemp(prefix="bellek-ozet-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        m = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.d), "BELLEK_OZET_MODEL": ""})
        m.start()
        self.addCleanup(m.stop)
        m = mock.patch.object(llm.shutil, "which", lambda x, **k: x if x.startswith("/") else f"/opt/{x}")
        m.start()
        self.addCleanup(m.stop)

    def proc(self, yanit, rc=0, durum="SUCCESS"):
        out = json.dumps({"status": durum, "response": yanit, "error": "" if durum == "SUCCESS" else "kota doldu"})
        return mock.patch.object(llm, "_run_cli_proc", return_value=mock.Mock(returncode=rc, stdout=out))

    def sec(self, deger):
        with contextlib.redirect_stdout(io.StringIO()) as o, contextlib.redirect_stderr(io.StringIO()) as e:
            rc = cli.main(["gece", "--vault", str(self.root), "ozet-model", deger])
        return rc, o.getvalue(), e.getvalue()

    def test_secim_denenir_yazilir_ve_geri_alinir(self):
        with self.proc('{"tamam": true}') as p:
            rc, out, err = self.sec("agy:gemini-4-hydrogen-high")
        self.assertEqual(rc, 0, err)
        self.assertIn("riske", err)
        cmd = p.call_args[0][0]
        self.assertIn("/opt/agy", cmd[cmd.index("--") + 1:])
        for x in ("--sandbox", "plan", "gemini-4-hydrogen-high"):
            self.assertIn(x, cmd)
        self.assertEqual(llm.ozet_modeli()["yol"], "/opt/agy")
        self.assertEqual(self.sec("-")[0], 0)
        self.assertIsNone(llm.ozet_modeli())

    def test_deneme_dusmezse_yazilmaz(self):
        with self.proc("", durum="ERROR"):
            rc, _, err = self.sec("agy:x")
        self.assertEqual(rc, 1)
        self.assertIn("kota doldu", err)
        self.assertIsNone(llm.ozet_modeli())
        self.assertEqual(self.sec("gemini:x")[0], 1)

    def test_agy_gece_kararlarinda_yine_reddedilir(self):
        with self.assertRaises(llm.LLMUnavailable):
            llm.parse_chain("agy:x")
        with self.assertRaises(llm.LLMUnavailable):
            llm.chat_json(llm.Config(cli="agy"), "x")

    def test_ozet_secili_modelle_uretilir_ve_model_degisince_takilan_sifirlanir(self):
        (self.d / "bellek").mkdir()
        (self.d / "bellek" / "ozet-model.json").write_text(
            '{"cli": "agy", "model": "m", "yol": "/opt/agy"}', encoding="utf-8", newline="")
        self.w(kural(A), kural(B))
        conn = index.connect(self.root)
        self.addCleanup(conn.close)
        d = kartozet.yukle(self.root)
        (self.root / kartozet.REL).write_text(json.dumps({**d, "model": "cli:eski", "takilan": {"a": 2}}),
                                              encoding="utf-8", newline="")
        ana = llm.Config(cli="opencode")
        with mock.patch.object(kartozet, "EN_AZ_TOPLAM", 50), self.proc('{"gruplar": []}') as p:
            r = kartozet.uret(self.root, NOW, ana, conn)
        self.assertEqual((r["hata"], r["sorulan"]), ([], 1))
        self.assertIn("/opt/agy", p.call_args[0][0])
        self.assertEqual(ana._budget.used, p.call_count)
        d = kartozet.yukle(self.root)
        self.assertEqual((d["model"], d["takilan"]), ("cli:agy/m", {}))

    def test_ozet_modelinin_arizasi_gece_kararlarini_durdurmaz(self):
        """Çağrı sınırı ortaktır, art arda hata freni ayrıdır (S-206)."""
        (self.d / "bellek").mkdir()
        (self.d / "bellek" / "ozet-model.json").write_text(
            '{"cli": "agy", "model": "m", "yol": "/opt/agy"}', encoding="utf-8", newline="")
        n = C.get("llm_ard_hata_max")
        for i in range(n + 2):  # ikişerli bölümlerin her biri ayrı bir özet sorusudur
            self.w(kural(f"{A} {i}"), kural(f"{B} {i}"))
        conn = index.connect(self.root)
        self.addCleanup(conn.close)
        ana = llm.Config(cli="opencode")
        ana.budget().sonuc(False)
        with mock.patch.multiple(kartozet, EN_AZ_TOPLAM=50, MAX_SORU=2), self.proc("", durum="ERROR") as p:
            r = kartozet.uret(self.root, NOW, ana, conn)
        self.assertEqual((p.call_count, len(r["hata"]), r.get("sinir")), (n, n, True))
        self.assertEqual((ana.budget().used, ana.budget().ard_hata), (n, 1))
        self.assertFalse(ana.budget_exhausted())


if __name__ == "__main__":
    unittest.main()
