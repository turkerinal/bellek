"""S-99: agy (gemini-4-neon-medium) beyin fırtınası denetiminin doğrulanmış bulguları.

Her test düzeltmesiz kodda kırmızıdır; bulgu numaraları docs/DECISIONS.md S-99 ile aynıdır.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from bellek import index, inject, kisaid, projects, session, shellgate, vcs, views
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft, sh

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


def run(root, payload, host="claude"):
    out = hook.handle(host, root, payload, None, NOW)
    return json.loads(out) if out.strip().startswith("{") else out


def lesson(text, **kw):
    extra = {"pattern": "p", "why_wrong": "w", **kw.pop("extra", {})}
    return draft(text, kind="lesson", extra=extra, **kw)


class ProjeKurallariGecerlilik(VaultCase):
    """#1: geliştirme modunun proje kuralları geçersiz kılınmış kaydı etkin diye basmamalı."""

    def test_supersede_edilen_ders_gelmez(self):
        repo = self.tmp / "depo"
        (repo / ".git").mkdir(parents=True)
        projects.add(self.root, "depo", [str(repo)], "Depo", NOW)
        (old,) = self.w(lesson("Eski kural: testler sınırsız koşar.", scope="depo"))
        self.w(lesson("Yeni kural: testler MemoryMax ile koşar.", scope="depo", supersedes=[old.id]))
        index.rebuild(self.root, NOW)
        out = run(self.root, {"hook_event_name": "PostToolUse", "session_id": "g1", "cwd": str(self.root),
                              "tool_name": "Edit", "tool_input": {"file_path": str(repo / "a.py")}})
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertIn("MemoryMax", ctx)
        self.assertNotIn("Eski kural", ctx)


class KabukKapisiDolanma(VaultCase):
    """#2, #3: bitişik kısa bayrak ve ortam değişkeniyle vault git'ine / GitHub'a yazma kapıdan geçmemeli."""

    def setUp(self):
        super().setUp()
        vcs.init(self.root, NOW)

    def t(self, cmd):
        return shellgate.write_targets(cmd, "/tmp", self.root)

    def flagged(self, cmd):
        got = self.t(cmd)
        self.assertTrue(any(x.startswith(str(self.root / ".git")) for x in got), f"{cmd!r} → {got}")

    def test_git_bitisik_C(self):
        self.flagged(f"git -C{sh(self.root)} reset --hard HEAD~1")

    def test_git_satir_ici_GIT_DIR(self):
        self.flagged(f"GIT_DIR={sh(self.root)}/.git git update-ref refs/heads/master HEAD~1")
        self.flagged(f"env GIT_DIR={sh(self.root)}/.git git commit -m x")

    def test_git_export_GIT_DIR(self):
        self.flagged(f"export GIT_DIR={sh(self.root)}/.git; git commit -m x")

    def test_git_work_tree(self):
        self.flagged(f"git --git-dir=/tmp/baska/.git --work-tree={sh(self.root)} checkout -- .")
        self.flagged(f"git --git-dir /tmp/baska/.git --work-tree {sh(self.root)} reset --hard")

    def test_git_okuma_ve_baska_depo_isaretlenmez(self):
        self.assertEqual(self.t(f"git -C{sh(self.root)} status"), [])
        self.assertEqual(self.t("git -C/tmp/baska commit -m x"), [])

    def test_gh_bitisik_X_ve_alan(self):
        self.flagged("gh api -XDELETE repos/o/r")
        self.flagged("gh api repos/o/r/issues -ftitle=merhaba")
        self.flagged("gh api repos/o/r/issues -Fbody=@dosya")
        self.assertEqual(self.t("gh api repos/o/r"), [])
        self.assertEqual(self.t("gh api -XGET repos/o/r"), [])


class AgyDurum(VaultCase):
    """#5, #6: agy tur yinelemesi ve Stop notu."""

    def base(self, ev, **kw):
        return {"conversationId": "c-1", "cwd": str(self.root), "workspacePaths": [str(self.root)],
                "hookEventName": ev, **kw}

    def test_kartsiz_ilk_tur_iki_kez_islenmez(self):
        p = self.base("PreInvocation", invocationNum=0, initialNumSteps=1, lastUserInput="ilk mesaj burada")
        hook.handle("agy", self.root, p, None, NOW)
        hook.handle("agy", self.root, p, None, NOW)  # aynı çağrıyı ikinci kanca kaydı görür
        st = session.load(self.root, session.session_key("c-1"))
        self.assertEqual(st.get("prompts"), ["ilk mesaj burada"])

    def test_stop_notu_kuyruktakini_ezmez(self):
        key = session.session_key("c-2")
        st = session.load(self.root, key)
        st["agy_note"] = "bellek development mode: protokol"
        session.save(self.root, st)
        st = session.load(self.root, key)
        hook._stop_out("agy", None, "bellek info: pinned değişti", root=self.root, st=st)
        note = session.load(self.root, key).get("agy_note", "")
        self.assertIn("development mode", note)
        self.assertIn("pinned değişti", note)


class KonuSigmayan(VaultCase):
    """#7: bütçeye sığmayan konulu kural sessizce düşmemeli, "+N" kuyruğunda sayılmalı (D6)."""

    def test_sigmayan_konu_kurali_sayilir(self):
        for i in range(12):
            self.w(draft(f"agy kuralı {i}: " + "uzun açıklama metni " * 6, kind="preference", extra={"topic": "agy"}))
        txt, st = inject.prompt_context(self.root, "agy ile çalış", "global", now=NOW, session="k", turn_id="t",
                                        budget=900)
        self.assertGreater(st["topics_omitted"], 0)
        self.assertRegex(txt, r"\(\+\d+ more related records not shown")


class KonuCli(VaultCase):
    """#8: `konu ata` kısa kimliği çözer; `konu oner` klasör yolunu konu diye önermez."""

    def cli(self, *args, code=0):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60, env=env,
                           stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return r.stdout

    def test_konu_ata_kisa_kimlik(self):
        (a,) = self.w(draft("agy varsayılan modeli neon-low", kind="preference"))
        conn = index.connect(self.root)
        try:
            lab = kisaid.labels([a.id], kisaid.universe(conn))[a.id]
        finally:
            conn.close()
        self.cli("konu", "ata", lab, "--konu", "agy")
        conn = index.connect(self.root)
        try:
            topics = [r[0] for r in conn.execute("SELECT topic FROM notes_meta WHERE topic IS NOT NULL")]
        finally:
            conn.close()
        self.assertEqual(topics, ["agy"])

    def test_oner_yol_onermez(self):
        repo = self.tmp / "isproje"
        repo.mkdir()
        projects.add(self.root, "isproje", [str(repo)], "İş", NOW)
        self.w(draft(f"Derlemeler {repo.resolve()} klasöründe yapılır", kind="preference"))
        index.rebuild(self.root, NOW)
        out = json.loads(self.cli("konu", "oner", "--json"))
        self.assertTrue(out)
        self.assertTrue(all("/" not in s["topic"] for s in out), out)


class TurkceAlinti(VaultCase):
    """#9: kullanıcının "İngilizce"/"Işık" sözü, ajan küçük harfle alıntılasa da doğrulanmalı."""

    def test_buyuk_i_alinti(self):
        key = session.session_key("q-1")
        st = session.load(self.root, key)
        session.add_prompt(st, "İngilizce yanıt verme. Işık temasını kapat.")
        session.save(self.root, st)
        self.assertTrue(session.quote_in_prompts(self.root, "ingilizce yanıt verme", "q-1"))
        self.assertTrue(session.quote_in_prompts(self.root, "ışık temasını kapat", "q-1"))
        self.assertFalse(session.quote_in_prompts(self.root, "almanca yanıt verme", "q-1"))


class Tercihler(VaultCase):
    """#12: mod değiştirmek `gelistirme: false` ayarını sessizce silmemeli."""

    def test_mod_degisimi_gelistirme_korunur(self):
        (self.root / "prefs.json").write_text(json.dumps({"gelistirme": False, "card_chars": 5000}), encoding="utf-8", newline="")
        views.save_prefs(self.root, "ekonomik")
        data = json.loads((self.root / "prefs.json").read_text(encoding="utf-8"))
        self.assertIs(data.get("gelistirme"), False)
        self.assertEqual(data["mode"], "ekonomik")
        self.assertNotIn("card_chars", data)  # bütçe ayarı belgelendiği gibi sıfırlanır
