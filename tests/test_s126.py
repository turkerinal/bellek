"""S-126: gece/gündüz LLM bütçesi 5 kat, süre sınırı + turlar arası kilit, tercih/kural kartta tarihçeden önce,
zincir halkasında `#varyant` (opencode `--model provider/model#variant`).

Canlı ölçüm (2026-12-11): `bellek` proje kartında tercih+kural toplamı bütçeye sığarken 1. turdaki tarihçe payları
(açık işler, karar, oturum) yüzünden 2 kural düşüyordu (Kurallar ve dersler 8/2).
"""

import json
import os
import time
import unittest.mock as mock
from pathlib import Path

from bellek import constants as C
from bellek import gece, inject, kartbakim, llm, night
from bellek.locking import WriteLock

from .helpers import VaultCase, draft
from .test_gece import GeceCliTest

PRIO = ("Kullanıcı ve tercihler", "Kurallar ve dersler")


class Butce(VaultCase):
    """Proje sahibinin kararları: "gece ve gündüz llm bütçelerini 5 kat arttır"; "istek sınırı 10000 olsun default"."""

    def test_budgets_are_owner_settings(self):
        want = {"llm_cli_max_calls": 10000, "llm_max_pairs": 100, "doktor_cagri_payi": 40,
                "card_tidy_max": 25, "doktor_bakim_max": 50}
        self.assertEqual({k: C.get(k) for k in want}, want)

    def test_timeout_is_owner_setting(self):
        """"Beklemeyi 120 saniye yap"."""
        self.assertEqual(C.get("llm_cli_timeout_seconds"), 120)


class Sure(VaultCase):
    """100 çağrı × 120 sn tavan saatler sürer: tur süre sınırından sonra yeni çağrı yapmaz; iki tur çakışmaz."""

    def test_deadline_stops_new_calls(self):
        b = llm._CallBudget(100, deadline=time.time() - 1)
        self.assertTrue(b.exhausted())
        with self.assertRaises(llm.CallLimitReached) as cm:
            b.consume()
        self.assertIn("süre", str(cm.exception))
        b2 = llm._CallBudget(100, deadline=time.time() + 3600)
        self.assertFalse(b2.exhausted())
        b2.consume()

    def test_limit_fits_between_two_turns(self):
        """03:30 ve 15:30 turları arası 12 saat: kod içi sınır + systemd güvenlik ağı (+1 saat) buna sığmalı."""
        self.assertLess(C.get("gece_azami_sure_saat") + 1, 12)

    def test_service_has_timeout_start_sec(self):
        for bt in (False, True):
            svc = gece.service_text(Path("/tmp/v"), Path("/tmp/e.env"), bakim_turu=bt)
            self.assertIn(f"TimeoutStartSec={C.get('gece_azami_sure_saat') + 1}h", svc)


class Kilit(GeceCliTest):
    """Gece ve bakım turu aynı anda koşmaz: kilit doluysa ikinci tur atlanır, görünür kalır."""

    def test_second_turn_skips_when_lock_held(self):
        called = []
        with WriteLock(self.root / ".locks" / "gece-llm.lock"), \
                mock.patch("bellek.commands.nightly._night_llm", side_effect=lambda *a: called.append(1) or 0):
            rc, out, err = self.run_cli("night", "--llm", "--bakim", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertEqual(called, [], "kilit doluyken tur çalışmamalı")
        self.assertIn("atlandı", err)
        st = json.loads((self.root / ".index" / "bakim-durum.json").read_text(encoding="utf-8"))
        self.assertIn("öteki LLM turu", st["son_atlama"]["neden"])
        from .test_gece import _make_fake_systemctl
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        rc, _, err = self.run_cli("gece", "kur", "--base", "https://llm.example.test/v1", "--model", "m",
                                  "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
                                  extra_env={"TEST_LLM_KEY": "sk-ornek-bakim-123456789"})
        self.assertEqual(rc, 0, err)
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertIn("son bakım turu atlandı", out)

    def test_lock_free_runs_and_releases(self):
        called = []
        with mock.patch("bellek.commands.nightly._night_llm", side_effect=lambda *a: called.append(1) or 0):
            for _ in range(2):
                rc, _, err = self.run_cli("night", "--llm", "--vault", str(self.root))
                self.assertEqual(rc, 0, err)
        self.assertEqual(called, [1, 1], "kilit tur bitince bırakılmalı")

    def test_min_interval_does_not_block_llm_turns(self):
        """night_min_interval_seconds yalnız SessionStart'taki modelsiz gece turunu (maybe_run) sınırlar."""
        night.run(self.root, "2026-12-11T12:00:00Z")
        called = []
        with mock.patch.object(night, "maybe_run", side_effect=AssertionError("--llm maybe_run'a gitmez")), \
                mock.patch("bellek.commands.nightly._night_llm", side_effect=lambda *a: called.append(1) or 0):
            rc, _, err = self.run_cli("night", "--llm", "--bakim", "--vault", str(self.root))
        self.assertEqual((rc, called), (0, [1]), err)


class KartOncelik(VaultCase):
    """Taşma olduğunda önce tarihçe/bilgi bölümleri küçülür (sıfıra kadar, "+N" satırıyla); tercih ve kurallar
    ancak kendi toplamları bütçeyi aşınca kırpılır."""

    def setUp(self):
        super().setUp()
        for i in range(12):
            self.w(draft(f"İş {i}: " + " ".join(["adım"] * 10), kind="task", extra={"state": "open", "due": "2026-05-12"}),
                   now=f"2026-01-{i + 1:02d}T00:00:00Z")  # vadesi yakın: kart süzgecinden geçer
        for i in range(5):
            self.w(draft(f"Karar {i}: " + " ".join(["ayrıntı"] * 12), kind="decision"),
                   now=f"2026-02-0{i + 1}T00:00:00Z")
        for i in range(3):
            self.w(draft(f"Oturum {i}: " + " ".join(["olay"] * 12), kind="episode"), now=f"2026-03-0{i + 1}T00:00:00Z")
        self.rules = []
        for i in range(14):
            (r,) = self.w(draft(f"Tercih {i}: " + " ".join(["sözcük"] * 14), kind="preference"),
                          now=f"2026-04-{i + 1:02d}T00:00:00Z")
            self.rules.append(r.id)
        for i in range(10):
            (r,) = self.w(draft(f"Kural {i}: " + " ".join(["koşul"] * 14), kind="lesson",
                                extra={"pattern": "desen", "why_wrong": "neden"}),
                          now=f"2026-05-{i + 1:02d}T00:00:00Z")
            self.rules.append(r.id)

    def test_history_shrinks_before_rules(self):
        fits_with_history_cut = 0
        for budget in range(2000, 9000, 150):
            card = inject.build_card(self.root, "global", budget=budget, now="2026-05-11T00:00:00Z")
            sec = card.sections
            self.assertLessEqual(len(card.text), budget)
            rules_cut = sum(sec[k]["omitted"] for k in PRIO)
            others = {k: v["returned"] for k, v in sec.items() if k not in PRIO and k != "Sabit notlar"}
            if rules_cut:
                self.assertEqual(set(others.values()) - {0}, set(),
                                 f"kural düşerken tarihçe bölümü dolu ({budget}): {others}")
            else:
                hidden = sum(v["omitted"] for k, v in sec.items() if k not in PRIO)
                if hidden:
                    fits_with_history_cut += 1
                    self.assertTrue("more records not shown" in card.text or "Other open tasks not shown" in card.text)
        self.assertGreater(fits_with_history_cut, 0, "tarihçe kırpılarak kuralların sığdığı bütçe görülmeli")

    def test_all_rules_fit_when_their_total_fits(self):
        card0 = inject.build_card(self.root, "global", budget=40000)
        need = sum(len(t) + 1 for i, t in card0.items if i in set(self.rules))
        budget = need + 1500  # başlıklar + kart çerçevesi + "+N" satırları
        card = inject.build_card(self.root, "global", budget=budget)
        self.assertEqual(sum(card.sections[k]["omitted"] for k in PRIO), 0, card.sections)
        self.assertTrue(set(self.rules) <= {i for i, _ in card.items})

    def test_reply_language_line_kept(self):
        from bellek import views
        views.save_prefs(self.root, reply_language="Türkçe")
        card = inject.build_card(self.root, "global", budget=2600)
        big = inject.build_card(self.root, "global", budget=40000)
        self.assertTrue(card.text.startswith("Reply language: Türkçe"), card.text[:80])
        self.assertEqual(card.text.split("\n")[0], big.text.split("\n")[0], "kart başı satırı kırpılmaz")


class Oneri(VaultCase):
    """Tercih+kural tek başına bütçeyi aşınca: kart bakımı alt konuya bölmeyi ÖNERİR, kullanıcı kaydını değiştirmez."""

    def test_split_suggestion_only_for_user_records(self):
        rows = [{"id": "a", "authored_by": "user", "topic": "bellek", "scope": "global"},
                {"id": "b", "authored_by": "user", "topic": "bellek", "scope": "global"},
                {"id": "c", "authored_by": "agent", "topic": None, "scope": "global"}]
        out = kartbakim.split_suggestion(rows)
        self.assertEqual(len(out), 1)
        self.assertIn("'bellek' konusunda 2 kullanıcı kaydı", out[0])
        self.assertIn("bellek konu ata a --konu bellek-<alt>", out[0])

    def test_doctor_says_rules_alone_exceed(self):
        from bellek import doctor
        for i in range(60):
            self.w(draft(f"Kural {i}: " + " ".join(["koşul"] * 30), kind="lesson",
                         extra={"pattern": "desen", "why_wrong": "neden"}), now=f"2026-05-{i % 28 + 1:02d}T00:00:00Z")
        rep = doctor.check(self.root, "2026-06-01T00:00:00Z")
        w = [x for x in rep["warnings"] if "kart taşıyor" in x]
        self.assertTrue(w, rep["warnings"])
        self.assertIn("tek başına", w[0])
        self.assertIn("alt konu", w[0])
        self.assertEqual(rep["info"]["card"]["tasan_kartlar"], ["global"])


class Varyant(VaultCase):
    """`opencode:hesap/model#max`: ayrıştırıcı, komut satırı ve env dosyası `#varyant`ı aynen taşır."""

    RAW = ("opencode:turker/deepseek-v4.1-flash#high, opencode:opencode-go/subq-savant-1.4-free#max, "
           "claude:sonnet")
    CATALOG = {"turker/deepseek-v4.1-flash": ["low", "medium", "high"],
               "opencode-go/subq-savant-1.4-free": ["low", "high", "max"]}

    def test_parse_keeps_variant(self):
        self.assertEqual(llm.parse_chain(self.RAW), [("opencode", "turker/deepseek-v4.1-flash#high"),
                                                    ("opencode", "opencode-go/subq-savant-1.4-free#max"),
                                                    ("claude", "sonnet")])

    def test_command_passes_variant_verbatim(self):
        with mock.patch("shutil.which", return_value="/usr/bin/opencode"):
            cmd = llm._cli_command_raw("opencode", "p", "opencode-go/subq-savant-1.4-free#max")
        i = cmd.index("--model")
        self.assertEqual(cmd[i + 1], "opencode-go/subq-savant-1.4-free#max")

    def test_env_file_roundtrip(self):
        raw = ",".join(f"{c}:{m}" for c, m in llm.parse_chain(self.RAW))
        p = self.tmp / "g.env"
        p.write_text(f"BELLEK_LLM_ZINCIR={gece._env_val(raw)}\n", encoding="utf-8", newline="")
        self.assertEqual(gece.load_env_file(p)["BELLEK_LLM_ZINCIR"], raw)
        with mock.patch.dict(os.environ, {"BELLEK_LLM_ZINCIR": raw}, clear=False), \
                mock.patch("shutil.which", return_value="/usr/bin/x"):
            cfg = llm.load_config()
        self.assertIn(("opencode", "opencode-go/subq-savant-1.4-free#max"), list(cfg.chain))

    def _install(self, raw, catalog=None, probe=None):
        cat = self.CATALOG if catalog is None else catalog
        with mock.patch.object(llm, "probe_cli", side_effect=probe), \
                mock.patch.object(llm, "opencode_variants", side_effect=lambda m, **k: cat.get(m) if cat else None), \
                mock.patch("shutil.which", return_value="/usr/bin/x"), \
                mock.patch.object(gece, "_install_scheduler", return_value="yok"), \
                mock.patch.object(gece, "config_path", return_value=self.tmp / "gece.json"), \
                mock.patch.object(gece, "env_path", return_value=self.tmp / "gece.env"):
            return gece._install_chain(self.root, raw, "03:30", "2026-12-11T00:00:00Z")

    def test_install_chain_keeps_variant_labels(self):
        res = self._install(self.RAW)
        self.assertEqual(res["zincir"], ["opencode/turker/deepseek-v4.1-flash#high",
                                         "opencode/opencode-go/subq-savant-1.4-free#max", "claude/sonnet"])
        self.assertEqual(res["zincir_calisan"], res["zincir"])

    def test_invalid_variant_fails_install(self):
        """"Hepsinin efor ismi ayrı olabilir": deepseek'te max yok — kurulum hata verir, sessizce yok saymaz."""
        with self.assertRaises(gece.GeceError) as cm:
            self._install("opencode:turker/deepseek-v4.1-flash#max, claude:sonnet")
        self.assertIn("low, medium, high", str(cm.exception))
        self.assertFalse((self.tmp / "gece.json").exists())

    def test_missing_variant_gets_highest(self):
        res = self._install("opencode:turker/deepseek-v4.1-flash, opencode:opencode-go/subq-savant-1.4-free")
        self.assertEqual(res["zincir"], ["opencode/turker/deepseek-v4.1-flash#high",
                                         "opencode/opencode-go/subq-savant-1.4-free#max"])
        self.assertTrue(any("en yüksek efor" in w for w in res["warnings"]), res["warnings"])

    def test_catalog_unreadable_probe_rejects_invalid_variant(self):
        def probe(c, m):
            raise llm.LLMUnavailable("opencode hata: Variant unavailable for turker/x: max")
        with self.assertRaises(gece.GeceError):
            self._install("opencode:turker/x#max, claude:sonnet", catalog={}, probe=probe)

    def test_highest_variant_order(self):
        self.assertEqual(llm.highest_variant(["low", "medium", "high"]), "high")
        self.assertEqual(llm.highest_variant(["low", "high", "max"]), "max")
        self.assertEqual(llm.highest_variant(["a", "b"]), "b")
        self.assertEqual(llm.highest_variant([]), "")

    def test_opencode_variants_reads_catalog(self):
        out = json.dumps({"data": [
            {"providerID": "turker", "modelID": "deepseek-v4.1-flash",
             "variants": [{"id": "low"}, {"id": "medium"}, {"id": "high"}]},
            {"providerID": "opencode-go", "modelID": "subq-savant-1.4-free",
             "variants": [{"id": "low"}, {"id": "high"}, {"id": "max"}]}]})
        done = mock.Mock(returncode=0, stdout=out)
        with mock.patch("shutil.which", return_value="/usr/bin/opencode"), \
                mock.patch("subprocess.run", return_value=done) as run:
            self.assertEqual(llm.opencode_variants("opencode-go/subq-savant-1.4-free#max"), ["low", "high", "max"])
            self.assertIsNone(llm.opencode_variants("yok/model"))
        self.assertEqual(run.call_args[0][0][1:], ["api", "GET", "/api/model"])
        with mock.patch("shutil.which", return_value="/usr/bin/opencode"), \
                mock.patch("subprocess.run", return_value=mock.Mock(returncode=1, stdout="")):
            self.assertIsNone(llm.opencode_variants("turker/deepseek-v4.1-flash"))
