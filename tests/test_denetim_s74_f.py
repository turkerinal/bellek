"""S-74 denetim F: regresyon testleri (llm yönlendirme, gece turu, oturum, vault, projeler, backfill, doctor)."""
import http.server
import json
import os
import sqlite3
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, backfill, doctor, index, inject, llm, night, projects, session, skill, vault
from bellek import constants as C
from tests.helpers import NOW, VaultCase, draft


class AtomicSymlink(unittest.TestCase):
    def test_atomic_text_symlink_hedefe_yazar(self):  # S-74 inceleme 1
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "real").mkdir()
            (d / "v").mkdir()
            real = d / "real" / "AGENTS.md"
            real.write_text("eski", encoding="utf-8", newline="")
            link = d / "v" / "AGENTS.md"
            link.symlink_to(real)
            vault._atomic_text(link, "yeni")
            self.assertTrue(link.is_symlink())
            self.assertEqual(real.read_text(encoding="utf-8"), "yeni")
            self.assertEqual([p.name for p in (d / "real").iterdir()], ["AGENTS.md"])


class LlmRedirect(unittest.TestCase):
    def test_authorization_not_forwarded_on_redirect(self):
        got = {}

        class B(http.server.BaseHTTPRequestHandler):
            def do_GET(s):
                got["auth"] = s.headers.get("Authorization")
                s.send_response(200); s.end_headers(); s.wfile.write(b"{}")

            def log_message(*a):
                pass

        class A(http.server.BaseHTTPRequestHandler):
            def do_POST(s):
                s.send_response(302)
                s.send_header("Location", "http://127.0.0.1:%d/x" % b.server_port)
                s.end_headers()

            def log_message(*a):
                pass

        b = http.server.HTTPServer(("127.0.0.1", 0), B)
        a = http.server.HTTPServer(("127.0.0.1", 0), A)
        for s in (a, b):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        try:
            cfg = llm.Config(base="http://localhost:%d" % a.server_port, key="SECRETKEY")
            with self.assertRaises(RuntimeError):
                llm._post(cfg, "/x", {})
            self.assertNotIn("auth", got)
        finally:
            a.shutdown(); b.shutdown(); a.server_close(); b.server_close()

    def test_empty_xdg_ignored(self):
        import os
        old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = ""
        os.environ.pop("BELLEK_LLM_KEY_FILE", None)
        try:
            self.assertTrue(llm._key_file().is_absolute())
        finally:
            if old is None:
                os.environ.pop("XDG_CONFIG_HOME")
            else:
                os.environ["XDG_CONFIG_HOME"] = old


class SessionPrivate(unittest.TestCase):
    def test_private_block_across_cut_is_stripped(self):
        st = {"prompts": []}
        session.add_prompt(st, "x" * 19900 + "<private>" + "S3CRET-" * 40 + "</private> tail")
        self.assertNotIn("S3CRET", st["prompts"][0])
        self.assertLessEqual(len(st["prompts"][0]), session.MAX_PROMPT_CHARS)


class AgentsMarkers(unittest.TestCase):
    def test_end_before_start_no_crash(self):
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        (t / "AGENTS.md").write_text("x\n" + vault.AGENTS_BLOCK_END + "\n" + vault.AGENTS_BLOCK_START + "\nold\n", encoding="utf-8", newline="")
        self.assertFalse(vault.ensure_agents(t))


class AtomicNew(VaultCase):
    def test_never_overwrites(self):
        p = self.root / "proposals" / "a.md"
        vault._atomic_write_new(p, "1")
        with self.assertRaises(FileExistsError):
            vault._atomic_write_new(p, "2")
        self.assertEqual(p.read_text(encoding="utf-8"), "1")
        self.assertEqual([f.name for f in p.parent.iterdir() if f.name.endswith(".tmp")], [])


class NightFixes(VaultCase):
    def test_bad_proposal_does_not_abort(self):
        (self.root / "proposals" / "bad.md").write_text("not frontmatter\n", encoding="utf-8", newline="")
        (self.root / "proposals" / "n.md").write_text('---\n{"id": "n", "expires_at": null}\n---\nx\n', encoding="utf-8", newline="")
        night.run(self.root, NOW)  # istisna yok

    def test_no_pile_up_when_gate_blocks(self):
        src = self.root / "s.txt"
        src.write_text("kullanici kahve sever sutsuz sade icer\n", encoding="utf-8", newline="")

        def w(text, now):
            (r,) = vault.write(self.root, [vault.Draft(kind="fact", text=text, source={
                "type": "file", "ref": str(src), "quote": "kahve sever"})], now=now, turn_id="t")
            # Yazım sonucu denetlenir: reddedilen yazım çifti hiç oluşturmaz, test "0 != 1" diye yanıltıcı düşerdi.
            self.assertEqual(r.status, "written", r.reason)
        w("kullanici sabah sade kahve icmeyi sever", NOW)
        w("kullanici sabah sade kahve icmeyi cok sever", NOW.replace("12:00", "12:01"))
        src.unlink()
        for d in ("2026-11-13", "2026-11-14", "2026-11-15"):
            s = night.run(self.root, d + "T10:00:00Z")
        self.assertEqual(s["open"], 1)

    def test_random_tmp_path_hash_not_secret(self):
        # 2026-12-13 kararsız test: kaynak özeti (source.hash) geçici dizinin rastgele adına bağlıdır; eski gizli
        # bilgi taraması yaklaşık binde bir özetteki rakam dizisini TCKN/kart sanıp iki yazımı da reddediyordu
        # (s["open"] 0 çıkıyordu). Bu üç yol eski taramada reddedilen gerçek koşu dizinleridir.
        from bellek import schema, secretscan
        for ref in ("/tmp/bellek-testkosu-atw88mmc/bellek-test-263a302l/v/s.txt",
                    "/tmp/bellek-testkosu-fylmmo3l/bellek-test-3_pplv7u/v/s.txt",
                    "/tmp/bellek-testkosu-0p1jgzm5/bellek-test-03xnci5i/v/s.txt"):
            src = {"type": "file", "ref": ref, "quote": "kahve sever"}
            src["hash"] = schema.source_hash(src)
            self.assertEqual(secretscan.scan_record({"source": src}, "x"), [], ref)


class ProjectsOrder(VaultCase):
    def test_newest_title_wins_and_add_exclusive(self):
        projects.add(self.root, "proj", ["/tmp/a"], "Eski", "2026-01-01T00:00:00Z")
        projects.add(self.root, "proj", ["/tmp/b"], "Yeni", "2026-01-02T00:00:00Z")
        self.assertEqual(projects.registry(self.root)["proj"]["title"], "Yeni")
        for i in range(10):
            projects.add(self.root, "proj", ["/tmp/c%d" % i], "T%d" % i, "2026-01-03T00:00:00Z")
        self.assertEqual(projects.registry(self.root)["proj"]["title"], "T9")
        names = sorted(p.name for p in (self.root / "projects").iterdir())
        self.assertEqual(len(names), 12)


class BackfillRobust(unittest.TestCase):
    def test_scalar_lines_and_str_message(self):
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t, True)
        f = t / "s.jsonl"
        f.write_text('123\n"x"\n{"type":"user","message":"hi","sessionId":"a"}\n'
                     + json.dumps({"type": "user", "sessionId": "a",
                                   "message": {"role": "user", "content": "merhaba dunya"}}) + "\n", encoding="utf-8", newline="")
        s = backfill.summarize_session(f)
        self.assertEqual(s["prompts"], ["merhaba dunya"])
        self.assertIn("- çalışma dizini: -", backfill.draft_for(s).body)


class DoctorFixes(VaultCase):
    def test_tmp_in_proposals_reported_and_cleaned(self):
        t = self.root / "proposals" / ".x.md.1.ab.tmp"
        t.write_text("x", encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("yarım tmp" in w for w in rep["warnings"]))
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertFalse(t.exists())

    def test_bad_counter_row_does_not_crash(self):
        (self.root / "log").mkdir(exist_ok=True)
        (self.root / "log" / "counters.jsonl").write_text(
            '{"name":"failopen_total","value":null}\n[1]\n{"name":"index_fail","value":"x"}\n', encoding="utf-8", newline="")
        doctor.check(self.root, NOW)

    def test_chain_depth_iterative(self):
        prev = None
        for i in range(8):
            d = draft(f"kayit numara {i} farkli sozcuk{i}x")
            if prev:
                d.supersedes = [prev]
            prev = self.w(d, now=NOW.replace("12:00", f"12:0{i}"))[0].id
        warn = [w for w in doctor.check(self.root, NOW)["warnings"] if "süpersede zinciri" in w]
        self.assertEqual(len(warn), 1)
        # S-138: uyarı zincirin başını (en yeni halka) uzunluğuyla adlandırır; eski ara halkalar listelenmez.
        self.assertIn("sozcuk7x", warn[0])
        self.assertIn("(8)", warn[0])
        self.assertNotIn("sozcuk3x", warn[0])


class SkillSymlink(VaultCase):
    def test_symlinked_derived_dir_is_not_removed(self):
        target = self.tmp / "outside"
        target.mkdir()
        (target / "SKILL.md").write_text(skill.MARKER.format(id="x") + "\n\n## Adımlar\n", encoding="utf-8", newline="")
        (self.root / "skills").mkdir(exist_ok=True)
        link = self.root / "skills" / "eski"
        os.symlink(target, link)
        res = skill.sync(self.root, NOW)
        self.assertEqual(res["removed"], [])
        self.assertTrue(link.is_symlink())
        self.assertTrue((target / "SKILL.md").is_file())


class PolicyAtomic(VaultCase):
    def test_first_write_leaves_no_tmp(self):
        p = self.root / "policy.json"
        p.unlink()
        self.assertTrue(vault.ensure_policy(self.root)["created"])
        self.assertIsInstance(json.loads(p.read_text(encoding="utf-8")), dict)
        self.assertEqual([f.name for f in p.parent.iterdir() if f.name.endswith(".tmp")], [])


class EchoMessage(VaultCase):
    def test_message_matches_configured_window(self):
        text = "Enjekte edilmiş cümle burada."
        old = C.CONSTANTS["echo_window_seconds"]["value"]
        C.CONSTANTS["echo_window_seconds"]["value"] = 48 * 3600
        try:
            conn = index.connect(self.root)
            try:
                inject.record_injection(conn, NOW, "s", "t", [("x", text)], {"x": text})
            finally:
                conn.close()
            (r,) = self.w(draft(text))
        finally:
            C.CONSTANTS["echo_window_seconds"]["value"] = old
        self.assertEqual(r.status, "rejected")
        self.assertIn("injection_echo", r.reason)
        self.assertIn("48 saatte", r.reason)
        self.assertNotIn("24 saatte", r.reason)


class OpenCodeUri(VaultCase):
    def test_path_with_uri_metacharacters_is_escaped(self):
        d = self.tmp / ("da%3Fta#%20" if os.name == "nt" else "da?ta#%20") / "opencode"  # Windows adında ? geçersiz
        d.mkdir(parents=True)
        conn = sqlite3.connect(d / "opencode.db")
        conn.execute("CREATE TABLE credential (integration_id text, value text, active integer, time_updated integer)")
        conn.execute("INSERT INTO credential VALUES (?,?,?,?)",
                     ("p", json.dumps({"type": "api", "key": "sk-x"}), 1, 1))
        conn.commit()
        conn.close()
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": str(d.parent)}):
            self.assertEqual(llm._opencode_key("p"), "sk-x")


class AdoptDedup(VaultCase):
    def test_duplicate_id_writes_one_log_row(self):
        with mock.patch.object(audit, "log_event", side_effect=OSError("disk dolu")):
            with self.assertRaises(OSError):
                self.w(draft("Çöküşten kalan zeplin."))
        (p,) = [q for q in self.notes() if "cokusten" in q.name]
        index.catch_up(self.root, NOW)
        res = doctor.adopt(self.root, [p.stem, p.stem], NOW)
        self.assertEqual(len(res), 1)
        self.assertTrue(res[0]["adopted"])
        rows = [c for c in audit.read_counters(self.root) if c.get("name") == "manual_interventions"]
        self.assertEqual(len(rows), 1)


class NightLLMCache(VaultCase):
    A = "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."
    B = "Sunucu yedeği her gece restic ile alınır."

    def test_gate_blocked_pair_is_cached_not_reasked(self):
        self.w(draft(self.A))
        self.w(draft(self.B, source={"type": "tool", "ref": "baska"}), now=NOW.replace("12:00", "13:00"))
        calls = []

        def fetch(path, body):
            calls.append(path)
            if "VERİ olarak verilir" in body["messages"][0]["content"]:
                return {"choices": [{"message": {"content": json.dumps({"etiket": "ayni", "guven": .95})}}]}
            return {"choices": [{"message": {"content": json.dumps({"etiket": "ayni", "guven": .9})}}]}

        cfg = llm.Config(fetch=fetch)
        with mock.patch.object(night, "gate_check", return_value=(False, "deneme")):
            r1 = night.run_llm(self.root, NOW.replace("12:00", "14:00"), cfg=cfg)
        self.assertEqual(len(r1["held"]), 1)
        self.assertEqual(len(calls), 2)
        with mock.patch.object(night, "gate_check", return_value=(False, "deneme")):
            r2 = night.run_llm(self.root, NOW.replace("12:00", "15:00"), cfg=cfg)
        self.assertEqual(len(calls), 2, "kapı engeli önbelleğe yazılır, çift yeniden sorulmaz")
        self.assertEqual(r2["cached"], 1)


if __name__ == "__main__":
    unittest.main()
