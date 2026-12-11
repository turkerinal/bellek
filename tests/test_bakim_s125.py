"""S-125: gece bakımının bayat kaynak ve kart uyarılarını kalıcı olarak önlemesi — sahte model, ağ yok.

Canlı ölçüm (2026-12-06..10): ortak 20 çağrılık bütçeyi kart bakımı tüketiyor, doktor bakımı aç kalıyordu;
"tut" kararları sonsuza dek önbellekte kalıyor ya da her dosya değişiminde yeniden soruluyordu; taşınan/çevrilen
belgelerin alıntıları kaybolmuştu; kart bakımı 63 "sığmayan"ın 56'sını konulu (bilerek gizlenen) kayıtlara
harcıyordu; zincirin ilk halkası her gece aynı zaman aşımıyla 4 dk yiyordu.
"""

import json
import subprocess
import unittest.mock as mock

from bellek import constants as C
from bellek import doktorbakim, index, kartbakim, llm, projects, vault

from .helpers import VaultCase, draft
from .test_doktorbakim import FakeModel

NOW = "2026-12-05T01:00:00Z"
T0 = "2026-11-20T10:00:00Z"


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false",
                    *args], cwd=cwd, check=True, capture_output=True, stdin=subprocess.DEVNULL)


def _state(root, nid):
    conn = index.connect(root)
    try:
        return index.validity(conn).get(nid)
    finally:
        conn.close()


def _stale(root):
    conn = index.connect(root)
    try:
        return [r["id"] for r in doktorbakim.stale_rows(conn)]
    finally:
        conn.close()


class Butce(VaultCase):
    """Doktora ayrılan pay: önceki adımlar payı harcayamaz; serbest bırakılınca doktor kullanır."""

    def test_reserve_blocks_earlier_steps_and_release_frees(self):
        lim = C.get("llm_cli_max_calls")
        b = llm._CallBudget(lim)
        b.reserve(C.get("doktor_cagri_payi"))
        for _ in range(lim - C.get("doktor_cagri_payi")):
            b.consume()
        self.assertTrue(b.exhausted())
        with self.assertRaises(llm.CallLimitReached):
            b.consume()
        b.release()
        self.assertEqual(b.remaining(), C.get("doktor_cagri_payi"))
        for _ in range(C.get("doktor_cagri_payi")):
            b.consume()
        self.assertTrue(b.exhausted())

    def test_reserve_before_limit_known(self):
        """Tavan ilk load_config'te öğrenilir; pay ondan önce ayrılabilmeli."""
        b = llm._CallBudget(None)
        b.reserve(8)
        self.assertFalse(b.exhausted())
        b.limit = 10
        b.used = 2
        self.assertTrue(b.exhausted())

    def test_extend_only_once(self):
        b = llm._CallBudget(20)
        self.assertEqual(b.extend(20), 20)
        self.assertEqual(b.extend(20), 0)
        self.assertEqual(b.limit, 40)
        self.assertEqual(llm._CallBudget(None).extend(5), 0)


class _StaleCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.src = self.tmp / "proje" / "README.md"
        self.src.parent.mkdir()
        self.src.write_text("# Proje\n\nZeplin sunucusu 2222 portunda dinler ve günlükleri döndürür.\n",
                            encoding="utf-8", newline="")
        self.rec = self.w(draft("Zeplin sunucusu 2222 portunda dinler.", source={
            "type": "file", "ref": str(self.src), "quote": "Zeplin sunucusu 2222 portunda dinler"}), now=T0)[0].id
        self.src.write_text("# Proje\n\nAğ\n\nZeplin servisi gelen bağlantıları 2222 numaralı portta kabul eder.\n",
                            encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)


class Baski(_StaleCase):
    def test_ratio_matches_and_pressure(self):
        conn = index.connect(self.root)
        try:
            ratio, bad, n = doktorbakim.stale_ratio(conn)
            self.assertEqual((bad, n), (1, 1))
            self.assertTrue(doktorbakim.under_pressure(conn))
        finally:
            conn.close()

    def test_pressure_doubles_cap_and_extends_budget_once(self):
        b = llm._CallBudget(20)
        m = FakeModel()
        cfg = llm.Config(base="http://x", key="k", fetch=m, _budget=b)
        res = doktorbakim.run(self.root, NOW, cfg=cfg)
        self.assertEqual(res["baski"]["ek_cagri"], C.get("bakim_baski_ek_cagri"))
        self.assertEqual(b.limit, 20 + C.get("bakim_baski_ek_cagri"))

    def test_no_pressure_below_threshold(self):
        # 1 bayat / 40 dosya kaynaklı = %2.5 < 0.75 × %6
        for i in range(39):
            f = self.tmp / "proje" / f"n{i}.md"
            f.write_text(f"Kayıt numarası {i} burada duruyor ve sabit.\n", encoding="utf-8", newline="")
            self.w(draft(f"Kayıt numarası {i} burada duruyor.", source={
                "type": "file", "ref": str(f), "quote": f"Kayıt numarası {i} burada duruyor"}), now=T0)
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            self.assertFalse(doktorbakim.under_pressure(conn))
        finally:
            conn.close()
        res = doktorbakim.run(self.root, NOW, cfg=FakeModel().cfg())
        self.assertNotIn("baski", res)


class Onbellek(_StaleCase):
    def test_retry_due_policy(self):
        e = {"karar": "tut", "ts": NOW, "fstat": "10:1", "yeni": "a"}
        self.assertTrue(doktorbakim.retry_due(None, NOW, "10:1", "a"))
        self.assertFalse(doktorbakim.retry_due(e, NOW, "10:1", "a"))
        self.assertFalse(doktorbakim.retry_due(e, "2026-12-06T01:00:00Z", "11:2", "a"),
                         "dosya değişti ama ara süre dolmadı (her gün değişen CHANGELOG her gece sorulmaz)")
        self.assertTrue(doktorbakim.retry_due(e, "2026-12-08T01:00:00Z", "11:2", "a"))
        self.assertFalse(doktorbakim.retry_due(e, "2026-12-08T01:00:00Z", "10:1", "a"))
        self.assertTrue(doktorbakim.retry_due(e, "2026-12-12T01:00:00Z", "10:1", "a"), "süre dolunca koşulsuz")

    def test_old_cache_format_migrates(self):
        p = self.root / ".index" / "doktor_bakim.json"
        p.write_text(json.dumps({"abc|stale|10:1": {"karar": "tut", "ts": T0},
                                 "abc|missing|yok": {"karar": "tut", "ts": NOW}}), encoding="utf-8", newline="")
        _, cache = doktorbakim._cache(self.root)
        self.assertEqual(cache["abc"]["ts"], NOW)
        self.assertEqual(cache["abc"]["fstat"], "yok")

    def test_kept_is_reasked_after_expiry(self):
        m = FakeModel(ask=[{"karar": "tut", "neden": "emin değil"}])
        doktorbakim.run(self.root, NOW, cfg=m.cfg())
        n = len(m.prompts)
        self.assertEqual(n, 1)
        doktorbakim.run(self.root, "2026-12-06T01:00:00Z", cfg=m.cfg())
        self.assertEqual(len(m.prompts), n, "ertesi gün aynı kayıt yeniden sorulmaz")
        doktorbakim.run(self.root, "2026-12-13T01:00:00Z", cfg=m.cfg())
        self.assertEqual(len(m.prompts), n + 1, "süre dolunca yeniden sorulur")

    def test_unasked_first(self):
        f = self.tmp / "proje" / "B.md"
        f.write_text("Zurna 7 perdelidir.\n", encoding="utf-8", newline="")
        other = self.w(draft("Zurna 7 perdelidir.", source={"type": "file", "ref": str(f), "quote": "Zurna 7 perdelidir"}),
                       now=T0)[0].id
        f.write_text("Başka bir şey.\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            h = conn.execute("SELECT content_hash FROM notes_meta WHERE id=?", (self.rec,)).fetchone()[0]
        finally:
            conn.close()
        (self.root / ".index" / "doktor_bakim.json").write_text(
            json.dumps({h: {"karar": "tut", "ts": "2026-11-01T00:00:00Z"}}), encoding="utf-8", newline="")
        m = FakeModel()
        doktorbakim.run(self.root, NOW, cfg=m.cfg(), max_actions=0)  # tavan 0: hiç sorulmaz (sıra ölçülür)
        self.assertEqual(m.prompts, [])
        with mock.patch.object(doktorbakim, "_chat", side_effect=[{"karar": "tut"}, llm.CallLimitReached("x")]) as ch:
            doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertIn(other, ch.call_args_list[0].args[1], "hiç sorulmamış kayıt önce")


class Tasima(VaultCase):
    """Modelsiz taşıma: alıntı aynı git deposunda başka izlenen dosyada harfi harfine geçiyorsa."""

    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "proje"
        (self.repo / "docs").mkdir(parents=True)
        _git(self.repo, "init", "-q")
        self.readme = self.repo / "README.md"
        self.readme.write_text("# Proje\n\nZeplin sunucusu 2222 portunda dinler.\n", encoding="utf-8", newline="")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "ilk")
        self.q = "Zeplin sunucusu 2222 portunda dinler"
        self.rec = self.w(draft("Zeplin sunucusu 2222 portunda dinler.", source={
            "type": "file", "ref": str(self.readme), "quote": self.q}), now=T0)[0].id
        if self._testMethodName == "test_user_record_untouched":
            self.user = self.w(draft("Zeplin sunucusu 2222 portunda dinler (kullanıcı).", kind="preference", source={
                "type": "file", "ref": str(self.readme), "quote": self.q}), now=T0)[0]
            assert self.user.status == "written", self.user.reason
        # Belge İngilizceye çevrildi; Türkçe metin çeviri kardeşine taşındı.
        self.readme.write_text("# Project\n\nThe Zeppelin server listens on port 2222.\n", encoding="utf-8", newline="")
        (self.repo / "README.tr.md").write_text("# Proje\n\nZeplin sunucusu 2222 portunda dinler.\n",
                                                encoding="utf-8", newline="")
        (self.repo / "docs" / "eski.md").write_text("Not: Zeplin sunucusu 2222 portunda dinler.\n",
                                                    encoding="utf-8", newline="")
        _git(self.repo, "add", "-A")
        _git(self.repo, "commit", "-qm", "çeviri")
        index.catch_up(self.root, NOW)

    def test_moves_to_translation_sibling_without_model(self):
        self.assertEqual(_stale(self.root), [self.rec])
        m = FakeModel()
        res = doktorbakim.run(self.root, NOW, cfg=m.cfg())
        self.assertEqual(m.prompts, [], "taşıma modelsizdir")
        self.assertEqual(res["kaynak"]["moved"], [self.rec])
        self.assertEqual(_stale(self.root), [])
        conn = index.connect(self.root)
        try:
            row = [r for r in conn.execute("SELECT * FROM notes_meta WHERE source_quote=?", (self.q,))
                   if _state(self.root, r["id"]) == "active"][0]
        finally:
            conn.close()
        self.assertEqual(row["source_ref"], str((self.repo / "README.tr.md").resolve()))
        self.assertEqual((row["authored_by"], row["reason_code"], row["source_status"]),
                         ("night", "kaynak_tasindi", "fresh"))
        self.assertEqual(row["text"], "Zeplin sunucusu 2222 portunda dinler.")

    def test_untracked_file_is_not_a_target(self):
        _git(self.repo, "rm", "-q", "--cached", "README.tr.md", "docs/eski.md")
        self.assertIsNone(doktorbakim.relocate(self.root, self._row()))

    def test_user_record_untouched(self):
        self.assertIn(self.user.id, _stale(self.root))
        res = doktorbakim.move_sources(self.root, NOW, {"kaynak": {"moved": [], "errors": []}})
        self.assertEqual(res, 1)
        self.assertEqual(_state(self.root, self.user.id), "active")
        self.assertIn(self.user.id, _stale(self.root), "kullanıcı beyanı yeniden yazılmaz")

    def test_vault_repo_is_never_searched(self):
        f = self.root / "pinned" / "x.md"
        f.parent.mkdir(exist_ok=True)
        f.write_text("Yer tutucu.\n", encoding="utf-8", newline="")
        row = {"source_quote": self.q, "source_ref": str(f)}
        self.assertIsNone(doktorbakim.relocate(self.root, row))

    def test_dry_run_lists_movable(self):
        res = doktorbakim.run(self.root, NOW, dry_run=True)
        self.assertEqual(res["would_fix"]["tasinabilir"], [self.rec])
        self.assertEqual(_state(self.root, self.rec), "active")

    def _row(self):
        conn = index.connect(self.root)
        try:
            return conn.execute("SELECT * FROM notes_meta WHERE id=?", (self.rec,)).fetchone()
        finally:
            conn.close()


class Excerpt(VaultCase):
    def test_long_block_is_chunked_so_relevant_lines_fit(self):
        """CHANGELOG'da bir sürümün madde listesi tek blok; eskiden pencereye yalnız başlıklar giriyordu."""
        lines = [f"- madde {i}: önemsiz değişiklik kaydı" for i in range(300)]
        lines[250] = "- Zeplin sunucusu artık 3333 portunda dinler"
        text = "# Değişiklikler\n\n## 1.0\n\n" + "\n".join(lines)
        out = doktorbakim._excerpt(text, "Zeplin sunucusu portu", 1500)
        self.assertIn("3333", out)


def les(text, who="agent", scope="global", **kw):
    extra = {"pattern": "p " + text[:20], "why_wrong": "w", **kw.pop("extra", {})}
    if who == "user":
        extra["_user_verified"] = True
    return draft(text, kind="lesson", authored_by=who, scope=scope, extra=extra, **kw)


def fake(dogru=True, karar="tut", calls=None):
    def fetch(path, body):
        content = body["messages"][0]["content"]
        if calls is not None:
            calls.append(content)
        out = {"dogru": dogru} if "İddia doğru mu" in content else {"karar": karar, "hedef": None, "neden": "test"}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}
    return fetch


PROJ = {"bellek": {"title": "bellek", "aliases": []}}
LATER = "2026-11-12T13:00:00Z"
KNOW = "2026-11-13T02:00:00Z"


class KartPay(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(*[les(f"Kural numara {i}: " + "uzun açıklama " * 12, who="user") for i in range(6)])

    def _with(self, budget, fn):
        with mock.patch.object(kartbakim, "_budget", return_value=budget), \
                mock.patch.object(projects, "registry", return_value=PROJ):
            conn = index.connect(self.root)
            try:
                return fn(conn)
            finally:
                conn.close()

    def test_near_rows_flagged_before_overflow(self):
        """Bütçe %10 küçülse sığmayacak kayıt, taşma olmadan bakım adayı olur."""
        hit = None
        for b in range(1000, 6000, 50):
            om = self._with(b, lambda c: kartbakim.omitted_rows(self.root, c, KNOW)[0])
            near = self._with(b, lambda c: kartbakim.near_rows(self.root, c, KNOW))
            if not om and near:
                hit = (b, near)
                break
        self.assertIsNotNone(hit, "bir bütçede taşma yokken pay adayı bulunmalı")
        b, near = hit
        with mock.patch.object(kartbakim, "_budget", return_value=b), \
                mock.patch.object(projects, "registry", return_value=PROJ):
            cands = kartbakim.candidates(self.root, KNOW)[0]
        self.assertTrue({r["id"] for r in near} <= {r["id"] for r in cands})

    def test_topical_rows_are_not_overflow(self):
        """Konulu kayıt kartta bilerek gizlenir (S-98): bakım adayı değildir."""
        t = self.w(les("agy modeli her zaman gemini-pro seçilir: " + "uzun açıklama " * 10, who="user",
                       extra={"topic": "agy"}), now=LATER)[0].id
        om = self._with(1800, lambda c: [r["id"] for r in kartbakim.omitted_rows(self.root, c, KNOW)[0]])
        self.assertNotIn(t, om)


class KonuAtama(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(*[les(f"Kural numara {i}: " + "uzun açıklama " * 12, who="user") for i in range(6)])
        self.w(les("agy için model seçimi önemlidir.", who="user", extra={"topic": "agy"}))
        self.agent = self.w(les("agy çalıştırırken kota bitince modeli değiştir ve tekrar dene."), now=LATER)[0].id
        self.user = self.w(les("agy çıktısı her zaman özetlenmeli ve kaynak gösterilmeli: " + "x " * 30,
                               who="user"), now=LATER)[0].id

    def run_card(self, fetch):
        # 1200: ajan kaydı da kullanıcı kaydı da karta sığmıyor (ikisi de aday; yalnız ajan kaydına konu atanır).
        with mock.patch.object(kartbakim, "_budget", return_value=1200), \
                mock.patch.object(projects, "registry", return_value=PROJ):
            return kartbakim.run_card(self.root, KNOW, cfg=llm.Config(fetch=fetch), max_actions=20)

    def test_agent_record_gets_topic_after_verification(self):
        s = self.run_card(fake(dogru=True))
        self.assertIn({"id": self.agent, "konu": "agy"}, s["topics"])
        self.assertEqual(_state(self.root, self.agent), "superseded")
        conn = index.connect(self.root)
        try:
            row = [r for r in conn.execute("SELECT * FROM notes_meta WHERE topic='agy' AND authored_by='night'")
                   if _state(self.root, r["id"]) == "active"][0]
        finally:
            conn.close()
        self.assertEqual(row["reason_code"], "konu_atandi:agy")
        self.assertTrue(row["text"].startswith("agy çalıştırırken"))

    def test_user_record_never_rewritten(self):
        s = self.run_card(fake(dogru=True))
        self.assertNotIn(self.user, [t["id"] for t in s["topics"]])
        self.assertEqual(_state(self.root, self.user), "active")

    def test_verification_refusal_keeps_record(self):
        s = self.run_card(fake(dogru=False))
        self.assertEqual(s["topics"], [])
        self.assertEqual(_state(self.root, self.agent), "active")

    def test_apply_topic_refuses_user(self):
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT * FROM notes_meta WHERE id=?", (self.user,)).fetchone()
        finally:
            conn.close()
        ok, why = kartbakim._apply_topic(self.root, KNOW, row, "agy")
        self.assertFalse(ok)
        self.assertEqual(_state(self.root, self.user), "active")


class Zincir(VaultCase):
    REP = {"halka": "claude/sonnet", "dusen": ["opencode/turker/m: opencode zaman aşımı (240 sn)"]}

    def test_demoted_after_consecutive_failures_then_expires(self):
        llm.record_chain_health(self.root, "2026-12-08T03:30:00Z", self.REP)
        self.assertEqual(llm.demoted_links(self.root, "2026-12-08T15:30:00Z"), [], "tek düşüş yetmez")
        llm.record_chain_health(self.root, "2026-12-09T03:30:00Z", self.REP)
        self.assertEqual(llm.demoted_links(self.root, "2026-12-09T15:30:00Z"), ["opencode/turker/m"])
        self.assertEqual(llm.demoted_links(self.root, "2026-12-12T15:30:00Z"), [], "süre dolunca yerine döner")

    def test_success_resets(self):
        for ts in ("2026-12-08T03:30:00Z", "2026-12-09T03:30:00Z"):
            llm.record_chain_health(self.root, ts, self.REP)
        llm.record_chain_health(self.root, "2026-12-09T15:30:00Z", {"halka": "opencode/turker/m", "dusen": []})
        self.assertEqual(llm.demoted_links(self.root, "2026-12-09T16:00:00Z"), [])

    def test_demote_links_order(self):
        chain = [("opencode", "turker/m"), ("opencode", "b/m"), ("claude", "sonnet")]
        self.assertEqual(llm.demote_links(chain, ["opencode/turker/m"]),
                         [("opencode", "b/m"), ("claude", "sonnet"), ("opencode", "turker/m")])
        self.assertEqual(llm.demote_links(chain, [llm._link_label(*c) for c in chain]), chain)

    def test_load_config_applies_demotion_without_changing_setting(self):
        env = {"BELLEK_LLM_ZINCIR": "opencode:turker/m, claude:sonnet"}
        # Zincir PATH'te olmayan CLI'yi atlar; sınama makinede hangi CLI'nin kurulu olduğuna bağlı kalmasın
        # (yalnız claude kurulu makinede opencode halkası düşüp test kırılıyordu).
        which = mock.patch("bellek.llm.shutil.which", side_effect=lambda name: f"/usr/bin/{name}")
        which.start()
        self.addCleanup(which.stop)
        with mock.patch.dict("os.environ", env, clear=False), \
                llm.cli_call_budget(demote=["opencode/turker/m"]):
            cfg = llm.load_config()
            self.assertEqual(cfg.chain[0], ("claude", "sonnet"))
            self.assertEqual(cfg.chain_report()["gecici_sona"], ["opencode/turker/m"])
        with mock.patch.dict("os.environ", env, clear=False):
            self.assertEqual(llm.load_config().chain[0], ("opencode", "turker/m"))
