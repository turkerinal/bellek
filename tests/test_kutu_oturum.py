import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from bellek import kutu_oturum as ko
from bellek import session
from bellek.hosts import hook
from .helpers import NOW, VaultCase


class Kancalar(VaultCase):
    def test_dort_arac_tur_baslangici_ve_bitisi(self):
        for host in ko.ARACLAR:
            with self.subTest(host=host):
                p = dict(session_id=host, prompt="Telegram test", cwd=str(self.root))
                if host == "agy":
                    p = dict(conversationId=host, lastUserInput="Telegram test",
                             workspacePaths=[str(self.root)], invocationNum=0)
                hook.handle(host, self.root, p, "PreInvocation" if host == "agy" else "UserPromptSubmit", NOW)
                r, = [v for v in ko.topla(self.root) if v["arac"] == host]
                self.assertFalse(r["bitti"])
                self.assertEqual(r["konular"], ["telegram", "test"])
                hook.handle(host, self.root, p, "Stop", NOW)
                r, = [v for v in ko.topla(self.root) if v["arac"] == host]
                self.assertTrue(r["bitti"])


class Ozet(unittest.TestCase):
    def test_devir_ve_gizlilik(self):
        st = {"host": "agy"}
        with patch.dict(os.environ, BELLEK_DEVIR_DERINLIK="1"):
            ko.baslat(st, "bir görev")
        self.assertNotIn("kutu_tur", st)
        ko.baslat(st, "[bellek handoff: x → agy] iş")
        self.assertNotIn("kutu_tur", st)
        ko.baslat(st, "Telegram test\nCookie: gizli")
        ko.etkinlik(st, True, "Testler geçti.\nözel dosya satırı")
        tur = st["kutu_tur"]
        self.assertFalse(ko.etkinlik({"kutu_tur": {"son": int(time.time())}}), "sık araç çağrısı dosya yazdırmaz")
        self.assertTrue(ko.etkinlik({"kutu_tur": {"son": int(time.time()) - 31}}))
        self.assertEqual(tur["yanit"], "Testler geçti")
        self.assertNotIn("özel", str(tur))
        self.assertNotIn("gizli", str(tur))
        self.assertFalse(ko.etkinlik(st))

    def test_gec_alinan_kutu(self):
        r = dict(id="123456abcdef", arac="claude", bas=10, son=90, konular=["bot", "özel"])
        v = dict(oturum_t=100, oturumlar=[None, r, r])
        for t, acik, durum in [(120, True, "çalışıyor"), (120, False, "bilinmiyor"), (900, True, "bilinmiyor")]:
            row, = ko.oku(v, t, acik, 660)["oturumlar"]
            self.assertEqual(row["durum"], durum)
            self.assertEqual(row["baslik"], "bot")
        self.assertEqual(ko.oku({}, 120, True, 660), {})
        self.assertEqual(ko.oku(v, 50, True, 660), {})


class KasaDisi(VaultCase):
    """Kancasız klasörlerdeki oturumlar araçların kendi depolarından okunur; depolar gerçek biçimde kurulur."""

    def setUp(self):
        super().setUp()
        self.t = int(time.time())
        self.ev = Path(self.root).parent / "ev-kasadisi"
        self.is_ = self.ev / "isler" / "proje"
        for d in (self.is_, self.ev / ".codex", self.ev / ".claude/sessions", self.ev / ".claude/projects/p",
                  self.ev / ".local/share/opencode", self.ev / ".gemini/antigravity-cli/conversations"):
            d.mkdir(parents=True)
        self.addCleanup(shutil.rmtree, self.ev, True)
        silinen = {k: "" for k in ("XDG_DATA_HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME")}
        p = patch.dict(os.environ, {**silinen, "HOME": str(self.ev), "USERPROFILE": str(self.ev)})
        p.start()
        self.addCleanup(p.stop)
        with self.db(".local/share/opencode/opencode.db") as c:
            c.execute("create table session_v2 (id, directory, parent_id, time_archived, time_created, time_updated, time_busy, time_idle)")
            c.execute("create table session_message (session_id, type, seq, data)")
        with self.db(".codex/state_5.sqlite") as c:
            c.execute("create table threads (id, cwd, source, created_at, updated_at, rollout_path, first_user_message, archived)")
        with self.db(".gemini/antigravity-cli/conversation_summaries.db") as c:
            c.execute("create table conversation_summaries (conversation_id, workspace_uris, status, not_fully_idle, "
                      "last_modified_time, last_user_input_time, preview, parent_conversation_id, nesting_depth)")

    @contextmanager
    def db(self, yol):
        with closing(sqlite3.connect(self.ev / yol)) as c, c:
            yield c

    def iso(self, sn):
        return datetime.fromtimestamp(sn, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.123Z")

    def opencode(self, sid, cwd=None, ilk="Telegram test", ust=None, bitti=False, son=None):
        son = son or self.t - 5
        with self.db(".local/share/opencode/opencode.db") as c:
            c.execute("insert into session_v2 values (?,?,?,null,?,?,?,?)", (
                sid, str(cwd or self.is_), ust, (son - 60) * 1000, son * 1000, (son - 50) * 1000, son * 1000 if bitti else None))
            c.execute("insert into session_message values (?,'user',1,?)", (sid, json.dumps({"text": ilk})))

    def claude(self, sid, cwd=None, ilk="Telegram test", giris="cli", durum="busy", yan=False):
        o = {"type": "user", "cwd": str(cwd or self.is_), "entrypoint": giris, "isSidechain": yan, "promptSource": "typed",
             "timestamp": self.iso(self.t - 50), "message": {"content": [{"type": "text", "text": ilk}]}}
        (self.ev / f".claude/projects/p/{sid}.jsonl").write_text(
            '{"type":"queue-operation"}\n' + json.dumps(o) + "\n{yarım", encoding="utf-8", newline="\n")
        if durum:
            (self.ev / f".claude/sessions/{sid}.json").write_text(json.dumps({"sessionId": sid, "status": durum}),
                                                                  encoding="utf-8", newline="\n")

    def codex(self, sid, cwd=None, ilk="Telegram test", kaynak="cli", olay="task_started"):
        p = self.ev / f".codex/{sid}.jsonl"
        p.write_text("".join(json.dumps({"type": "event_msg", "timestamp": self.iso(self.t - 50), "payload": {"type": o}}) + "\n"
                             for o in ("task_started", "token_count", olay, "token_count")), encoding="utf-8", newline="\n")
        with self.db(".codex/state_5.sqlite") as c:
            c.execute("insert into threads values (?,?,?,?,?,?,?,0)",
                      (sid, str(cwd or self.is_), kaynak, self.t - 60, self.t - 5, str(p), ilk))

    def agy(self, sid, cwd=None, ilk="Telegram test", ust="", durum="RUNNING", bos=False, adim=b""):
        sifir = "0001-01-01 00:00:00+00:00"
        z = [sifir, sifir] if bos else [self.iso(self.t - n).replace("T", " ").replace("Z", "456+00:00") for n in (5, 50)]
        with self.db(".gemini/antigravity-cli/conversation_summaries.db") as c:
            c.execute("insert into conversation_summaries values (?,?,?,0,?,?,?,?,?)", (
                sid, json.dumps([Path(cwd or self.is_).as_uri()]), f"CASCADE_RUN_STATUS_{durum}", *z, "" if bos else ilk,
                ust, int(bool(ust))))
        if bos:
            with self.db(f".gemini/antigravity-cli/conversations/{sid}.db") as c:
                c.execute("create table steps (idx, step_payload)")
                c.execute("insert into steps values (0, ?)", (adim,))

    def test_dort_arac_calisiyor_ve_bitti(self):
        self.opencode("a1"), self.claude("a2"), self.codex("a3"), self.agy("a4")
        self.opencode("b1", bitti=True), self.claude("b2", durum="idle"), self.claude("b5", durum=None)
        self.codex("b3", olay="task_complete"), self.agy("b4", durum="IDLE")
        rows = ko.topla(self.root)
        self.assertEqual(sorted(r["arac"] for r in rows if not r["bitti"]), sorted(ko.ARACLAR))
        self.assertEqual(sorted(r["arac"] for r in rows if r["bitti"]), sorted([*ko.ARACLAR, "claude"]))
        for r in rows:
            self.assertEqual((r["konular"], r["klasor"]), (["telegram", "test"], "proje"), r)
            self.assertTrue(r["bas"] < r["son"] <= self.t + 1, r)

    def test_agy_ilk_tur_ozeti_bosken(self):
        self.agy("a1", bos=True)
        self.agy("a2", bos=True, adim="\x0a\x12[bellek handoff: terminal → agy] iş".encode())
        r, = ko.topla(self.root)
        self.assertEqual((r["id"], r["bitti"]), (session.session_key("a1"), False))

    def test_tasinan_bilgi_dar(self):
        gizli = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
        self.opencode("a1", ilk="Telegram ozelcumle " + gizli)
        self.claude("a2", cwd=self.ev / "musteri" / gizli)
        self.codex("a3", cwd=self.ev)
        self.agy("a4", cwd=self.ev / "iş yeri")
        rows = ko.topla(self.root)
        metin = json.dumps(rows, ensure_ascii=False)
        for yok in (gizli, "ozelcumle", "musteri", "isler", str(self.ev), self.ev.name):
            self.assertNotIn(yok, metin)
        self.assertEqual({r["arac"]: r["klasor"] for r in rows}, {"opencode": "proje", "claude": "[GIZLI]", "codex": "~", "agy": "iş yeri"})
        self.assertEqual({*rows[0]}, {"id", "arac", "bas", "son", "bitti", "konular", "klasor", "yanit"})
        alinan = [{**rows[0], "id": f"{i:012x}", "klasor": k} for i, k in enumerate(("/home/x/y", "c:\\x", gizli, 7, "iş\n1"))]
        okunan = ko.oku({"oturum_t": self.t + 1, "oturumlar": alinan}, self.t + 2, True, 660)["oturumlar"]
        self.assertEqual([r["klasor"] for r in okunan], ["", "", "[GIZLI]", "", "iş1"])
        self.assertTrue(okunan[4]["baslik"].endswith(" · 📁 iş1"))

    def test_gurultu_ve_yineleme_elenir(self):
        for i, d in enumerate((self.root, Path(self.root) / "alt", self.ev / "tmp/x", self.ev / ".cache/bellek/gece-cwd",
                               self.ev / "p/tests", tempfile.gettempdir())):
            self.opencode(f"d{i}", cwd=d), self.claude(f"e{i}", cwd=d), self.codex(f"f{i}", cwd=d), self.agy(f"g{i}", cwd=d)
        for n, ilk in enumerate(("[bellek handoff: terminal → x] Telegram", "[bellek scheduled job] Telegram", "[bellek review: x] Telegram", "bot [kaydetme]")):
            self.opencode(f"h{n}", ilk=ilk), self.claude(f"i{n}", ilk=ilk), self.codex(f"j{n}", ilk=ilk), self.agy(f"k{n}", ilk=ilk)
        self.opencode("m1", ust="a1"), self.claude("m2", yan=True), self.codex("m3", kaynak='{"subagent":"review"}')
        self.agy("m4", ust="a4"), self.claude("m5", giris="opencode")
        self.opencode("eski", son=self.t - 90000)
        self.assertEqual(ko.topla(self.root), [])
        # Kancanın yazdığı oturum depoda da varsa bir kez, kancanın kaydıyla görünür.
        self.opencode("ortak")
        hook.handle("opencode", self.root, dict(session_id="ortak", prompt="yedek", cwd=str(self.root)), "UserPromptSubmit", NOW)
        r, = ko.topla(self.root)
        self.assertEqual(r["konular"], ["yedek"])

    def test_cok_oturum_ve_bozuk_depo(self):
        for i in range(200):
            self.opencode(f"s{i}", bitti=True)
        self.claude("acik")
        (self.ev / ".codex/state_5.sqlite").write_bytes(b"bozuk")
        (self.ev / ".gemini/antigravity-cli/conversation_summaries.db").unlink()
        rows = ko.topla(self.root)
        self.assertEqual(len(rows), 30)
        self.assertEqual(rows[0]["arac"], "claude")
        self.assertFalse((self.ev / ".gemini/antigravity-cli/conversation_summaries.db").exists())
