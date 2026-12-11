"""S-88: kartta kısa kimlik (`[@xxxx]`), çözüm, yankı reddi, kart dökümü, prefs anahtarı."""

import contextlib
import io
import json
import re

from bellek import cli, doctor, index, inject, kisaid, textnorm, views
from bellek import constants as C

from .helpers import NOW, VaultCase, draft

SHORT_LINE = re.compile(r"^- \[(@[a-z2-7]+)\] ", re.M)


def _colliding_texts():
    """İlk 4 özet karakteri aynı iki kayıt metni (deterministik arama; slug NOW tarihiyle)."""
    seen = {}
    for n in range(20000):
        t = f"Kısa kimlik deneme {n} kaydı"
        nid = f"{NOW[:10]}-{textnorm.slugify(t, C.get('slug_max_words'), C.get('slug_max_chars'))}"
        p = kisaid.digest(nid)[:kisaid.MIN_LEN]
        if p in seen:
            return seen[p], (t, nid)
        seen[p] = (t, nid)
    raise AssertionError("çakışma bulunamadı")


class Unit(VaultCase):
    def test_digest_and_short_form(self):
        d = kisaid.digest("2026-01-01-x")
        self.assertEqual(d, kisaid.digest("2026-01-01-x"))
        self.assertEqual(len(d), 32)
        self.assertRegex(d, r"^[a-z2-7]{32}$")
        for s in ("2026-01-01-x", "doc:pinned/Core.md", "@abc", "@ABCD", "abcd", "@abcd1", "", None):
            self.assertFalse(kisaid.is_short(s), s)
        self.assertTrue(kisaid.is_short("@abcd"))

    def test_labels_unique_and_minimal(self):
        ids = [f"2026-01-01-kayit-{i}" for i in range(500)]
        lab = kisaid.labels(ids, ids)
        self.assertEqual(len(set(lab.values())), len(ids))
        for nid, l in lab.items():
            self.assertGreaterEqual(len(l) - 1, kisaid.MIN_LEN)
            # tekil: kümede bu önekle başlayan tek özet bu kimliğinki
            self.assertEqual([i for i in ids if kisaid.digest(i).startswith(l[1:])], [nid])
            # en kısa: bir karakter eksiği (MIN_LEN üstündeyse) belirsizdir
            if len(l) - 1 > kisaid.MIN_LEN:
                self.assertGreater(len([i for i in ids if kisaid.digest(i).startswith(l[1:-1])]), 1)

    def test_full_ids_pass_through(self):
        (a,) = self.w(draft("Tam kimlik geriye uyum.", kind="preference"))
        from bellek import index
        conn = index.connect(self.root)
        try:
            self.assertEqual(kisaid.resolve(conn, a.id), a.id)
            self.assertEqual(kisaid.resolve(conn, "2026-99-99-yok"), "2026-99-99-yok")  # tam kimlik: dokunulmaz
            self.assertEqual(kisaid.resolve(conn, kisaid.labels([a.id], kisaid.universe(conn))[a.id]), a.id)
            with self.assertRaises(KeyError):
                kisaid.resolve(conn, "@" + ("a" if not kisaid.digest(a.id).startswith("a") else "b") * 4)
        finally:
            conn.close()


class Collision(VaultCase):
    def setUp(self):
        super().setUp()
        (self.t1, self.id1), (self.t2, self.id2) = _colliding_texts()
        (a,) = self.w(draft(self.t1, kind="preference"))
        (b,) = self.w(draft(self.t2, kind="preference", extra={"visibility": "private"}))
        self.assertEqual((a.id, b.id), (self.id1, self.id2))
        self.p4 = "@" + kisaid.digest(self.id1)[:kisaid.MIN_LEN]

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*args, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def test_ambiguous_prefix_rejected_with_candidates(self):
        before = len(self.notes())
        for cmd in (["show", self.p4], ["dispute", self.p4, "--reason", "x"], ["archive", self.p4, "--reason", "x"]):
            rc, out, err = self.cli(*cmd)
            self.assertEqual(rc, 1, cmd)
            self.assertIn("belirsiz kısa kimlik", err)
            self.assertIn(self.id1, err)  # açık aday tam kimlikle listelenir
        self.assertEqual(len(self.notes()), before, "belirsiz kimlikle hiçbir kayıt yazılmaz")

    def test_private_candidate_id_not_listed(self):
        rc, _, err = self.cli("show", self.p4)
        self.assertEqual(rc, 1)
        self.assertNotIn(self.id2, err)
        self.assertIn("(private)", err)

    def test_labels_lengthen_and_resolve(self):
        card = inject.build_card(self.root, "global", short_ids=True)
        labs = SHORT_LINE.findall(card.text)
        self.assertNotIn(self.p4, labs)
        l1 = next(l for l in labs if kisaid.digest(self.id1).startswith(l[1:]))
        self.assertGreater(len(l1) - 1, kisaid.MIN_LEN)
        rc, out, _ = self.cli("show", l1, "--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["meta"]["id"], self.id1)


class CardAndCli(VaultCase):
    def setUp(self):
        super().setUp()
        (self.pref,) = self.w(draft("Kullanıcı kısa yanıt sever.", kind="preference"))
        (self.les,) = self.w(draft("Kural: önce ölç, sonra değiştir.", kind="lesson",
                                  extra={"pattern": "ölçmeden değiştirmek", "why_wrong": "kazanç bilinmez"}))
        (self.dec,) = self.w(draft("Karar: " + " ".join(["ayrıntı"] * 60), kind="decision"))

    def cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main([*args, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def label(self, nid):
        from bellek import index
        conn = index.connect(self.root)
        try:
            return kisaid.labels([nid], kisaid.universe(conn))[nid]
        finally:
            conn.close()

    def test_default_on_short_ids(self):
        self.assertTrue(views.load_prefs(self.root)["short_ids"])
        self.assertTrue(inject.short_ids_enabled(self.root))
        card = inject.build_card(self.root, "global")
        self.assertIn(f"- [{self.label(self.pref.id)}] Kullanıcı kısa yanıt sever.", card.text)
        self.assertNotIn(self.pref.id, card.text)
        self.assertEqual({i for i, _ in card.items}, {self.pref.id, self.les.id, self.dec.id}, "items tam kimlik taşır")
        self.assertIn("`./bellek show <id>`", card.text)  # üstbilgi aynı; show kısa kimliği çözer

    def test_explicit_false_turns_off_everywhere(self):
        (self.root / "prefs.json").write_text(json.dumps({"short_ids": False}), encoding="utf-8", newline="")
        self.assertFalse(views.load_prefs(self.root)["short_ids"])
        self.assertFalse(inject.short_ids_enabled(self.root))
        card = inject.build_card(self.root, "global")
        self.assertIn(f"- [{self.pref.id}] ", card.text)
        self.assertFalse(SHORT_LINE.search(card.text))

    def test_prefs_switch_persists_and_survives_mode(self):
        self.assertTrue(views.load_prefs(self.root)["short_ids"])
        rc, out, _ = self.cli("prefs", "--short-ids", "off", "--json")
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out)["short_ids"])
        self.cli("prefs", "ekonomik")
        self.assertFalse(views.load_prefs(self.root)["short_ids"], "mod değişimi short_ids=false ayarını silmez")
        self.assertEqual(views.load_prefs(self.root)["mode"], "ekonomik")
        rc, out, _ = self.cli("prefs", "--short-ids", "on", "--json")
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["short_ids"])
        self.cli("prefs", "normal")
        self.assertTrue(views.load_prefs(self.root)["short_ids"])
        self.assertEqual(views.load_prefs(self.root)["mode"], "normal")
        (self.root / "prefs.json").write_text(json.dumps({"short_ids": "evet"}), encoding="utf-8", newline="")
        with self.assertRaises(ValueError):
            views.load_prefs(self.root)
        self.assertTrue(inject.short_ids_enabled(self.root), "bozuk prefs kartı düşürmez, varsayılan açık sayılır")

    def test_prompt_context_uses_short_labels_consistently(self):
        from bellek import index
        (fact,) = self.w(draft("Kuvars gözlemevi portu 4444 olarak seçildi.", kind="fact"))
        (top,) = self.w(draft("Kuvars aracında varsayılan model hafif olsun.", kind="preference", extra={"topic": "kuvars"}))
        (self.root / "KuvarsNotu.md").write_text("# Kuvars\n\nKuvars gözlemevi serbest belgesi.\n", encoding="utf-8", newline="")
        index.rebuild(self.root, NOW)
        lf, lt = self.label(fact.id), self.label(top.id)

        txt, _ = inject.prompt_context(self.root, "kuvars gözlemevi portu", "global", now=NOW, session="s1", turn_id="t1")
        self.assertIn(f"- [{lt}] (preference, topic kuvars)", txt)
        self.assertNotIn(top.id, txt)
        self.assertIn(f"- [{lf}] (fact,", txt)
        self.assertNotIn(fact.id, txt)
        # Serbest belge kimliği (`doc:...`) tam kalır.
        if "Kuvars gözlemevi serbest belgesi" in txt:
            self.assertIn("- [doc:KuvarsNotu.md]", txt)
        # Kart/recall bağlamında basılan etiket `bellek show` ile çözülür.
        rc, out, _ = self.cli("show", lf, "--json")
        self.assertEqual((rc, json.loads(out)["meta"]["id"]), (0, fact.id))

        # `--short-ids off` tur bağlamında da tam kimliğe döner.
        views.save_prefs(self.root, short_ids=False)
        txt_off, _ = inject.prompt_context(self.root, "kuvars gözlemevi portu", "global", now=NOW, session="s2", turn_id="t1")
        self.assertIn(f"- [{top.id}] (preference, topic kuvars)", txt_off)
        self.assertIn(f"- [{fact.id}] (fact,", txt_off)

    def test_project_rules_uses_short_labels_consistently(self):
        from bellek import gelistirme, index, projects
        repo = self.tmp / "projrepo"
        (repo / ".git").mkdir(parents=True)
        projects.add(self.root, "projrepo", [str(repo)], "Repo", NOW)
        (r,) = self.w(draft("Projede tüm testler tek seferde koşulur.", kind="lesson", scope="projrepo",
                            extra={"pattern": "eksik", "why_wrong": "hata kaçar"}))
        index.rebuild(self.root, NOW)
        lr = self.label(r.id)
        out_on = gelistirme.project_rules(self.root, repo, "global")
        self.assertIn(f"- [{lr}] Projede tüm testler", out_on)
        self.assertNotIn(r.id, out_on)
        views.save_prefs(self.root, short_ids=False)
        out_off = gelistirme.project_rules(self.root, repo, "global")
        self.assertIn(f"- [{r.id}] Projede tüm testler", out_off)

    def test_pinned_doc_keeps_full_id(self):
        from bellek import index
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "Core.md").write_text("# Çekirdek\n\nSabit not gövdesi.\n", encoding="utf-8", newline="")
        index.rebuild(self.root, NOW)
        card = inject.build_card(self.root, "global", short_ids=True)
        self.assertIn("- [doc:pinned/", card.text)

    def test_commands_resolve_short_ids(self):
        lp, ld = self.label(self.pref.id), self.label(self.dec.id)
        rc, out, _ = self.cli("show", lp, "--json")
        self.assertEqual((rc, json.loads(out)["meta"]["id"]), (0, self.pref.id))
        rc, out, _ = self.cli("show", self.pref.id, "--json")  # tam kimlik çalışmaya devam eder
        self.assertEqual((rc, json.loads(out)["meta"]["id"]), (0, self.pref.id))
        self.assertEqual(self.cli("dispute", ld, "--reason", "deneme")[0], 0)
        self.assertEqual(self.cli("show", self.dec.id, "--json")[0], 0)
        rc, out, _ = self.cli("show", self.dec.id, "--json")
        self.assertEqual(json.loads(out)["derived"]["state"], "disputed")
        self.assertEqual(self.cli("archive", lp, "--reason", "deneme")[0], 0)
        rc, out, _ = self.cli("show", self.pref.id, "--json")
        self.assertEqual(json.loads(out)["derived"]["state"], "archived")
        self.assertEqual(self.cli("restore", lp, "--reason", "deneme")[0], 0)
        rc, out, _ = self.cli("show", self.pref.id, "--json")
        self.assertEqual(json.loads(out)["derived"]["state"], "active")

    def test_task_and_supersedes_resolve(self):
        rc, out, _ = self.cli("task", "add", "Kısa kimlikli iş", "--json")
        tid = json.loads(out)[0]["id"]
        self.assertEqual(self.cli("task", "done", self.label(tid))[0], 0)
        rc, out, _ = self.cli("show", tid, "--json")
        self.assertNotEqual(json.loads(out)["derived"]["state"], "active")
        # Kural 2: kullanıcı kaydı onaysız supersede edilemez; kısa kimlik çözümü ajan kaydı üzerinde sınanır.
        (agent_pref,) = self.w(draft("Ajan notu: kısa yanıt.", kind="preference", authored_by="agent"))
        index.rebuild(self.root, NOW)
        rc, out, _ = self.cli("write", "--kind", "preference", "--text", "Kullanıcı çok kısa yanıt sever.",
                              "--source-type", "tool", "--ref", "t:x", "--supersedes", self.label(agent_pref.id), "--json")
        self.assertEqual(rc, 0)
        rc, out, _ = self.cli("show", agent_pref.id, "--json")
        self.assertEqual(json.loads(out)["derived"]["state"], "superseded")

    def test_unknown_short_id_writes_nothing(self):
        before = len(self.notes())
        bad = "@" + "".join("b" if c == "a" else "a" for c in kisaid.digest(self.pref.id)[:6])
        for cmd in (["show", bad], ["dispute", bad, "--reason", "x"], ["unut", bad, "--neden", "x"]):
            rc, _, err = self.cli(*cmd)
            self.assertEqual(rc, 1, cmd)
            self.assertIn("bilinmeyen kısa kimlik", err)
        self.assertEqual(len(self.notes()), before)

    def test_clipped_short_line_rewrite_is_echo(self):
        # Yankı reddi (D10, S-65) satır biçimi değişince de çalışır: kesilmiş satırın görünen metni reddedilir.
        views.save_prefs(self.root, short_ids=True)
        card_text, _ = inject.session_context(self.root, "global", now=NOW, session="s", turn_id="t")
        pre = f"- [{self.label(self.dec.id)}] "
        line = next(ln for ln in card_text.splitlines() if ln.startswith(pre))
        self.assertTrue(line.endswith(inject.CLIP_SUFFIX))
        visible = line[len(pre):]
        for i, variant in enumerate((visible, visible[:-len(inject.CLIP_SUFFIX)].rstrip(), "Kullanıcı kısa yanıt sever.")):
            (r,) = self.w(draft(variant, kind="decision", authored_by="hook", source={"type": "tool", "ref": f"t:echo{i}"}))
            self.assertEqual(r.status, "rejected", variant[:60])
            self.assertIn("injection_echo", r.reason)

    def test_visible_variants_label_must_match(self):
        ln = f"- [{self.label(self.dec.id)}] metin{inject.CLIP_SUFFIX}"
        self.assertTrue(inject._visible_variants(self.dec.id, ln))
        self.assertEqual(inject._visible_variants(self.pref.id, ln), [], "başka kaydın etiketi varyant üretmez")
        full = f"- [{self.dec.id}] metin{inject.CLIP_SUFFIX}"
        self.assertTrue(inject._visible_variants(self.dec.id, full), "tam kimlikli eski biçim de tanınır")

    def test_breakdown_sums_and_hides_text(self):
        for short in (False, True):
            card = inject.build_card(self.root, "global", short_ids=short)
            b = inject.breakdown(card)
            self.assertEqual(b["header"] + b["headings"] + b["prefix"] + b["item_text"] + b["more_lines"] + b["separators"],
                             b["total"])
            self.assertEqual(b["total"], len(card.text))
            self.assertEqual(b["items"], card.returned)
        rc, out, _ = self.cli("card", "--breakdown", "--short-ids", "off")
        self.assertEqual(rc, 0)
        self.assertNotIn("kısa yanıt sever", out)
        self.assertIn("kısa kimlik: kapalı", out)
        self.assertTrue(views.load_prefs(self.root)["short_ids"], "--short-ids önizlemesi prefs'e yazmaz")

    def test_breakdown_tail_vault_root_uses_max_over_hosts(self):
        from bellek.hosts import hook as _hook
        rc, out, _ = self.cli("card", "--breakdown", "--json")
        self.assertEqual(rc, 0)
        data = json.loads(out)
        expected = max(len(inject.card_tail(self.root, "x" * 12, "global", str(self.root), h)) for h in _hook.HOSTS)
        self.assertEqual(data["tail_vault_root_chars"], expected)
        self.assertEqual(data["tail_max_chars"], inject.max_tail_chars(self.root))
        self.assertGreater(data["tail_vault_root_chars"],
                           len(inject.card_tail(self.root, "x" * 12, "global", str(self.root), "claude")))

    def test_budget_and_hook_ceiling_hold(self):
        for i in range(40):
            self.w(draft(f"Tercih {i}: " + " ".join(["uzun"] * 30), kind="preference"), now=f"2026-01-01T00:{i:02d}:00Z")
        budget = C.get("card_budget_chars")
        off = inject.build_card(self.root, "global", short_ids=False)
        on = inject.build_card(self.root, "global")
        self.assertLessEqual(len(off.text), budget)
        self.assertLessEqual(len(on.text), budget)
        self.assertGreater(on.returned, off.returned, "kazanç sığan kayıt sayısında görünür")
        tail = inject.max_tail_chars(self.root)
        self.assertLessEqual(budget + 2 + tail, C.get("hook_output_max_chars"))
        views.save_prefs(self.root, short_ids=True)
        rep = doctor.check(self.root, NOW)
        self.assertFalse([e for e in rep["errors"] if "D14" in e or "değişmiş" in e], rep["errors"])
        self.assertFalse([w for w in rep["warnings"] if "kanca tavanı" in w], rep["warnings"])
