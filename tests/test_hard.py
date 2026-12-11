"""Zorlu testler: bulanık girdi (fuzz), geniş Unicode özellikleri, yol hileleri, karışık eşzamanlılık,
uç büyüklükler. Hepsi tohumludur (tekrarlanabilir); başarısızlık mesajı tohumu ve girdiyi taşır."""

import json
import multiprocessing
import os
import random
import subprocess
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import doctor, frontmatter, gate, index, recall, textnorm, vault, vcs
from bellek.hosts import devir, hook

from .helpers import NOW, VaultCase, draft

# Yazı sistemleri: Türkçe, Kiril, Yunan, CJK, Hangul, matematiksel kalın, tam genişlik.
SCRIPTS = {
    "tr": "abcçdefgğhıijklmnoöprsştuüvyz",
    "cyr": "абвгдежзийклмнопрстуфхцчшщыэюя",
    "el": "αβγδεζηθικλμνξοπρστυφχψω",
    "cjk": "数据库迁移计划服务器配置日志备份",
    "ko": "데이터베이스서버설정로그백업",
}


def styled(word: str, style: str) -> str:
    if style == "upper":
        return word.replace("i", "İ").replace("ı", "I").upper()
    if style == "bold" and word.isascii():  # matematiksel kalın: 𝐚 = U+1D41A
        return "".join(chr(0x1D41A + ord(c) - 97) if "a" <= c <= "z" else c for c in word)
    if style == "wide" and word.isascii():
        return "".join(chr(0xFF41 + ord(c) - 97) if "a" <= c <= "z" else c for c in word)
    return word


class UnicodeProperties(unittest.TestCase):
    def test_fold_idempotent_wide_unicode(self):
        rnd = random.Random(21)
        ranges = [(0x20, 0x2FFF), (0x3000, 0xD7AF), (0xFF00, 0xFFEF), (0x1D400, 0x1D7FF)]
        for _ in range(40000):
            s = "".join(chr(rnd.randint(*rnd.choice(ranges))) for _ in range(rnd.randint(1, 8)))
            f = textnorm.fold_tr(s)
            self.assertEqual(textnorm.fold_tr(f), f, [hex(ord(c)) for c in s])

    def test_styling_never_changes_terms(self):
        # Büyük harf, matematiksel kalın, tam genişlik aynı kelimedir (indeks ve sorgu aynı kökü üretmeli).
        rnd = random.Random(22)
        for _ in range(2000):
            w = "".join(rnd.choice("abcdefghijklmnoprstuvyz") for _ in range(rnd.randint(3, 10)))
            base = textnorm.terms(w)
            for st in ("upper", "bold", "wide"):
                self.assertEqual(textnorm.terms(styled(w, st)), base, (w, st))

    def test_turkish_upper_invariant(self):
        # Eski test "i" içeren kelimelerde kontrolü atlıyordu (totoloji); Türkçe büyük harfle (i→İ, ı→I) gerçek kontrol.
        rnd = random.Random(23)
        for _ in range(3000):
            w = "".join(rnd.choice(SCRIPTS["tr"]) for _ in range(rnd.randint(2, 14)))
            self.assertEqual(textnorm.terms(styled(w, "upper")), textnorm.terms(w), w)

    def test_tokens_never_empty_strings_and_slug_valid(self):
        from bellek import schema
        rnd = random.Random(24)
        for _ in range(2000):
            s = "".join(chr(rnd.randint(0x20, 0x2FFF)) for _ in range(rnd.randint(0, 30)))
            self.assertTrue(all(t for t in textnorm.raw_tokens(s)))
            self.assertIsNotNone(schema.ID_RE.match("2026-11-13-" + textnorm.slugify(s, 5, 60)), repr(s))


class MultiScriptRecall(VaultCase):
    """Uçtan uca özellik: her yazı sisteminde, her biçemde yazılmış kayıt ayırt edici kelimesiyle bulunur."""

    def test_distinctive_word_always_found(self):
        rnd = random.Random(31)
        notes = []
        for i in range(60):
            script = rnd.choice(list(SCRIPTS))
            alpha = SCRIPTS[script]
            if script in ("cjk", "ko"):
                word = "".join(rnd.sample(alpha, 4))
            else:
                word = "".join(rnd.choice(alpha) for _ in range(rnd.randint(6, 10)))
            style = rnd.choice(("plain", "upper", "bold", "wide")) if script == "tr" else "plain"
            filler = " ".join(rnd.choice(("kayıt", "not", "bilgi", "durum")) for _ in range(3))
            (r,) = self.w(draft(f"{styled(word, style)} {filler} {i}", source={"type": "tool", "ref": f"ms:{i}"}))
            self.assertEqual(r.status, "written", r.reason)
            notes.append((r.id, word, script, style))
        misses = []
        for nid, word, script, style in notes:
            res = recall.search(self.root, word, scope="global", now=NOW, mode="explicit", log=False, limit=10, budget=20000)
            if nid not in [h.id for h in res.hits]:
                misses.append((script, style, word, res.reason))
        self.assertEqual(misses, [])


def _rand_value(rnd, depth=0):
    kinds = ["str", "int", "none", "bool", "list", "dict", "float", "surrogate", "huge"]
    k = rnd.choice(kinds if depth < 2 else kinds[:4])
    if k == "str":
        return rnd.choice(["", "notes/x.md", "Edit", "Bash", "sunucu portu", "/tmp/a.py", "*** Begin Patch\n*** Update File: notes/a.md"])
    if k == "int":
        return rnd.choice([0, -1, 2 ** 63, 7])
    if k == "none":
        return None
    if k == "bool":
        return rnd.choice([True, False])
    if k == "float":
        return rnd.choice([0.5, float("inf")])
    if k == "surrogate":
        return "\ud800 yarım \udfff"
    if k == "huge":
        return "x" * 100_000
    if k == "list":
        return [_rand_value(rnd, depth + 1) for _ in range(rnd.randint(0, 3))]
    return {rnd.choice(["file_path", "command", "path", "x"]): _rand_value(rnd, depth + 1) for _ in range(rnd.randint(0, 3))}


class HookFuzz(VaultCase):
    """Host yükü güvenilmezdir: hiçbir biçim kancayı düşürmemeli, çıktı her zaman host biçiminde olmalı."""

    FIELDS = ("prompt", "session_id", "cwd", "tool_name", "tool_input", "source", "stop_hook_active",
              "invocationNum", "workspacePaths", "fullyIdle", "conversationId", "no_memory")
    EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Stop", "SessionEnd",
              "PreCompact", "PreInvocation", "Bilinmeyen", "")

    def test_random_payloads_never_crash(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        rnd = random.Random(41)
        for i in range(400):
            host = rnd.choice(hook.HOSTS)
            payload = {f: _rand_value(rnd) for f in rnd.sample(self.FIELDS, rnd.randint(0, len(self.FIELDS)))}
            payload["hook_event_name"] = rnd.choice(self.EVENTS)
            try:
                out = hook.handle(host, self.root, payload, None, NOW)
            except Exception as e:  # noqa: BLE001 — testin konusu: istisna olmamalı
                self.fail(f"#{i} {host} {payload.get('hook_event_name')}: {type(e).__name__}: {e} · {str(payload)[:300]}")
            if host != "kiro" and out:
                json.loads(out)

    def test_main_reads_binary_garbage_stdin(self):
        import io
        from contextlib import redirect_stdout
        for raw in (b"\xff\xfe\x00garbage", b"[1,2,3]", b'"metin"', b"{" * 10000, b""):
            buf = io.StringIO()
            stdin = io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8", errors="replace")
            with mock.patch("sys.stdin", stdin), redirect_stdout(buf), mock.patch("sys.stderr", io.StringIO()):
                self.assertEqual(hook.main(["--host", "claude", "--vault", str(self.root), "--event", "UserPromptSubmit"]), 0)
            json.loads(buf.getvalue() or "{}")

    def test_megabyte_prompt_within_hook_budget(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        rnd = random.Random(42)
        prompt = " ".join(f"k{rnd.randint(0, 10 ** 9)}" for _ in range(90_000)) + " sunucu portu"
        t0 = time.monotonic()
        out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "mb",
                                                           "prompt": prompt}, None, NOW))
        elapsed = time.monotonic() - t0
        self.assertIn("2222", out.get("hookSpecificOutput", {}).get("additionalContext", ""))
        self.assertLess(elapsed, 5.0, "kanca zaman aşımı 5 sn: dev prompt bağlamı kaybettirmemeli")


class FrontmatterFuzz(VaultCase):
    def test_garbage_never_raises_unexpected(self):
        rnd = random.Random(51)
        pieces = ["---", "\n", "{", "}", '"a"', ":", "1", "[", "]", "﻿", "ğ", " ", "null", "---\n"]
        for _ in range(3000):
            s = "".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 20)))
            try:
                frontmatter.parse(s)
            except frontmatter.FrontmatterError:
                pass

    def test_garbage_note_files_isolated(self):
        self.w(draft("Sağlam kayıt burada durur."))
        rnd = random.Random(52)
        d = self.root / "notes" / "2026" / "11"
        blobs = [os.urandom(64), b"---\n" + os.urandom(32), b"---\n{}\n---\n", b"---\n[]\n---\n",
                 "---\n{\"id\": 5}\n---\n".encode(), b"\x00" * 10, "---\n{\"kind\": \"fact\"}\n---\n".encode()]
        for i, b in enumerate(blobs):
            (d / f"2026-11-12-cop-{i}.md").write_bytes(b)
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        try:
            n_err = conn.execute("SELECT COUNT(*) FROM index_errors").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n_err, len(blobs))
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertEqual(len(recall.search(self.root, "sağlam kayıt", scope="global", now=NOW).hits), 1)
        del rnd


class GatePathTricks(VaultCase):
    def deny(self, t, cwd=None):
        if cwd is not None and not os.path.isabs(t):
            t = str(Path(cwd) / t)
        return not gate.decide(self.root, "policy", {"target": t}).permit

    def test_normalization_tricks_denied(self):
        for t in ("notes/../notes/x.md", "./notes/x.md", "notes//x.md", "notes/./2026/x.md", "projects/../notes/x.md",
                  "skills/../policy.json", f"{self.root}/x/../notes/a.md", "notes", "notes/"):
            self.assertTrue(self.deny(t), t)

    def test_relative_from_subdir_and_outside(self):
        sub = self.root / "pinned"
        sub.mkdir()
        self.assertTrue(self.deny("../notes/x.md", cwd=sub))
        self.assertFalse(self.deny("../../baska/notes/x.md", cwd=sub), "vault dışı korunmaz")
        self.assertFalse(self.deny("pinned/Core.md"), "pinned serbest belgedir")
        self.assertFalse(self.deny("notesx/a.md"), "önek eşleşmesi değil dizin eşleşmesi")

    def test_symlink_into_protected_denied(self):
        (self.root / "kisayol").symlink_to(self.root / "notes", target_is_directory=True)
        self.assertTrue(self.deny("kisayol/2026/x.md"))
        outside = self.tmp / "dis"
        outside.mkdir()
        (self.root / "dislink").symlink_to(outside, target_is_directory=True)
        self.assertFalse(self.deny("dislink/x.md"))

    def test_codex_patch_with_traversal(self):
        out = json.loads(hook.handle("codex", self.root, {
            "hook_event_name": "PreToolUse", "session_id": "p", "cwd": str(self.root / "pinned"), "tool_name": "Bash",
            "tool_input": {"command": "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: ../notes/../notes/a.md\n*** End Patch\nEOF"}},
            None, NOW))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


def _mixed_worker(root, role, i, q):
    os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""})
    root = Path(root)
    try:
        if role == "writer":
            ids = []
            for j in range(6):
                (r,) = vault.write_retry(root, [draft(f"Karışık yük {i}-{j} kaydı", source={"type": "tool", "ref": f"mx:{i}:{j}"})],
                                         now=NOW, turn_id=f"mx{i}{j}", attempts=60)
                ids.append(r.id)
                vcs.commit(root, NOW, f"w{i}-{j}")
            q.put(("ok", ids))
        else:
            for j in range(8):
                ev = ("UserPromptSubmit", "PostToolUse", "Stop")[j % 3]
                hook.handle("claude", root, {"hook_event_name": ev, "session_id": f"h{i}", "prompt": "karışık yük kaydı",
                                             "tool_name": "Edit", "tool_input": {"file_path": f"/tmp/h{i}-{j}.py"}}, None, NOW)
            q.put(("ok", []))
    except Exception as e:  # noqa: BLE001 — test süreci: hata ana sürece iletilir
        q.put(("err", f"{role}{i}: {type(e).__name__}: {e}"))


@unittest.skipUnless(vcs.available(), "git yok")
class MixedConcurrency(VaultCase):
    """Yazarlar + kancalar + git commit'leri aynı anda: kayıp kayıt, yarım dosya, kirli tarih olmamalı."""

    def test_writers_hooks_and_commits_together(self):
        with mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}):
            vcs.init(self.root, NOW)
            ctx = multiprocessing.get_context("spawn")
            q = ctx.Queue()
            roles = [("writer", i) for i in range(4)] + [("hook", i) for i in range(3)]
            ps = [ctx.Process(target=_mixed_worker, args=(str(self.root), r, i, q)) for r, i in roles]
            for p in ps:
                p.start()
            for p in ps:
                p.join(120)
            res = [q.get(timeout=10) for _ in ps]
            errs = [m for s, m in res if s != "ok"]
            self.assertEqual(errs, [])
            ids = [x for s, m in res if s == "ok" for x in m]
            self.assertEqual(len(ids), 24)
            self.assertEqual(len(set(ids)), 24, "id çakışması")
            vcs.commit(self.root, NOW, "son")
            self.assertEqual(vcs.pending(self.root), [])
            tracked = set(subprocess.run(["git", "-C", str(self.root), "ls-files"], capture_output=True, text=True).stdout.split())
            notes = {p.relative_to(self.root).as_posix() for p in self.notes()}
            self.assertTrue(notes <= tracked, notes - tracked)
            # Sondaki toplu commit kayıp commit'leri gizler: her ara commit'in başarılı olduğu sayaçtan doğrulanır.
            from bellek import audit
            fails = [c for c in audit.read_counters(self.root) if c["name"] in ("git_fail", "lock_conflict", "failopen_total")]
            self.assertEqual([c for c in fails if c["name"] != "lock_conflict"], [], fails[:3])
            rep = doctor.check(self.root, NOW)
            self.assertTrue(rep["ok"], rep["errors"])
            self.assertEqual(rep["info"]["tampered"], [])
            self.assertEqual(rep["info"]["orphans"], [])


class KeyedRestoreConflict(VaultCase):
    """A arşiv/itiraz → B (aynı anahtar) → A restore: eskiden iki aktif çelişen kayıt kalıyordu."""

    def test_restore_does_not_resurrect_older_value(self):
        for act in ("archive", "dispute"):
            with self.subTest(act=act):
                ent = f"sunucu-{act}"
                (a,) = self.w(draft("Port 1.", entity=ent, attribute="port", source={"type": "tool", "ref": f"a{act}"}),
                              now="2026-11-12T10:00:00Z")
                self.w(draft(f"{act} A", kind="decision", source={"type": "tool", "ref": f"x{act}"},
                             extra={"action": act, "target": a.id, "reason_code": "t"}), now="2026-11-12T10:01:00Z")
                (b,) = self.w(draft("Port 2.", entity=ent, attribute="port", source={"type": "tool", "ref": f"b{act}"}),
                              now="2026-11-12T10:02:00Z")
                self.assertEqual(b.superseded, [a.id])
                self.w(draft("restore A", kind="decision", source={"type": "tool", "ref": f"y{act}"},
                             extra={"action": "restore", "target": a.id, "reason_code": "t"}), now="2026-11-12T10:03:00Z")
                conn = index.connect(self.root)
                st = index.validity(conn)
                conn.close()
                self.assertEqual((st[a.id], st[b.id]), ("superseded", "active"))
        self.assertEqual(doctor.check(self.root, NOW)["info"]["conflicts"], [])

    def test_disputing_newer_still_revives_older(self):
        # S-04 korunur: yeni değer yanlış bulunursa eski değer geri gelir.
        (a,) = self.w(draft("Port 1.", entity="s", attribute="port"), now="2026-11-12T10:00:00Z")
        (b,) = self.w(draft("Port 2.", entity="s", attribute="port", source={"type": "tool", "ref": "b"}),
                      now="2026-11-12T10:01:00Z")
        self.w(draft("dispute B", kind="decision", source={"type": "tool", "ref": "d"},
                     extra={"action": "dispute", "target": b.id, "reason_code": "t"}), now="2026-11-12T10:02:00Z")
        conn = index.connect(self.root)
        st = index.validity(conn)
        conn.close()
        self.assertEqual((st[a.id], st[b.id]), ("active", "disputed"))


class DevirParseFuzz(unittest.TestCase):
    def test_garbage_output_never_raises(self):
        rnd = random.Random(61)
        bits = ['{"type":"text"', '"part":{"text":"a"}}', "\n", "{", "}", "[]", "null", '{"sessionID":5}',
                '{"type":"error","error":"x"}', '{"type":"error","error":{"message":1}}', "ğ", '{"result":null}']
        for _ in range(2000):
            out = "".join(rnd.choice(bits) for _ in range(rnd.randint(0, 12)))
            for to in devir.TARGETS:
                text, sid, extra = devir.parse(to, out)
                self.assertIsInstance(text, str)


if __name__ == "__main__":
    unittest.main()


def _ensure_worker(root, q):
    try:
        q.put(("ok", index.ensure(Path(root), NOW) is not None))
    except Exception as e:  # noqa: BLE001 — test süreci: hata ana sürece iletilir
        q.put(("err", f"{type(e).__name__}: {e}"))


def _hook_cold_worker(root, i, q):
    try:
        hook.handle("claude", Path(root), {"hook_event_name": "UserPromptSubmit", "session_id": f"c{i}",
                                           "prompt": "soğuk indeks kaydı"}, None, NOW)
        q.put(("ok", False))
    except Exception as e:  # noqa: BLE001
        q.put(("err", f"{type(e).__name__}: {e}"))


class ColdIndexRace(VaultCase):
    """İndeks yokken aynı anda gelen süreçler: TEK kurulum, `database is locked` yok, yarım indeks yok.
    Önceden kanca kilitsiz `rebuild` yapıyor, yarışan süreç açık veritabanını siliyordu (0.6.5'te
    MixedConcurrency ~%2 oranında `hook: OperationalError: database is locked` veriyordu)."""

    def _race(self, target, n, with_index_arg):
        for i in range(6):
            vault.write(self.root, [draft(f"Soğuk indeks kaydı {i}", source={"type": "tool", "ref": f"ci:{i}"})],
                        now=NOW, turn_id=f"ci{i}")
        index._drop_db(index.db_path(self.root))
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        ps = [ctx.Process(target=target, args=(str(self.root), i, q) if with_index_arg else (str(self.root), q))
              for i in range(n)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(60)
        res = [q.get(timeout=10) for _ in ps]
        self.assertEqual([m for s, m in res if s != "ok"], [])
        conn = index.connect(self.root)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind='fact'").fetchone()[0], 6)
            self.assertIsNotNone(conn.execute("SELECT 1 FROM meta WHERE key=?", (index.BUILT_KEY,)).fetchone())
        finally:
            conn.close()
        return res

    def test_parallel_ensure_builds_once(self):
        res = self._race(_ensure_worker, 8, False)
        self.assertEqual(sum(1 for _, built in res if built), 1, "indeks birden çok kez kuruldu")

    def test_parallel_cold_hooks_no_lock_error(self):
        self._race(_hook_cold_worker, 6, True)

    def test_rebuild_lock_reentrant(self):
        # Sürüm uyuşmazlığı yolu rebuild içinden tekrar kilit ister; aynı süreçte kendini beklememeli.
        with index.rebuild_lock(self.root):
            r = index.rebuild(self.root, NOW)
        self.assertEqual(r["errors"], 0)
