"""0.4.9: dış kıyas ve kod denetiminde bulunan hataların öldürücü testleri + kapsanmamış yollar.

Her sınıfın başındaki not, düzeltme geri alınırsa hangi testin kırmızıya döndüğünü söyler.
"""

import json
import multiprocessing
import sqlite3
import tarfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, backup, doctor, frontmatter, index, inject, recall, session, textnorm, vault
from bellek import constants as C
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft


def hook_run(root, payload, host="claude"):
    return hook.handle(host, root, payload, None, NOW)


def counters(root, name):
    return [c for c in audit.read_counters(root) if c["name"] == name]


# ---------------------------------------------------------------- H1/H2: Latin dışı yazı

class NonLatinTokens(unittest.TestCase):
    """H1: `_TOKEN_RE=[a-z0-9]+` Kiril/Yunan/CJK'da boş liste veriyordu."""

    def test_scripts_produce_terms(self):
        self.assertEqual(textnorm.terms("Привет мир проект"), ["привет", "мир", "проект"])
        self.assertEqual(textnorm.terms("Ελληνικά δεδομένα"), ["ελληνικα", "δεδομενα"])
        self.assertEqual(textnorm.terms("数据库"), ["数据", "据库"])
        self.assertEqual(textnorm.terms("猫"), ["猫"])  # tek CJK karakteri anlamlıdır, düşmez
        self.assertIn("서버", textnorm.terms("데이터베이스 서버"))  # Hangul hecesi korunur (NFC)

    def test_turkish_and_english_unchanged(self):
        # Türkçe katlama + kökleme sonucu 0.4.8 ile birebir aynı kalmalı (değerler eski koddan alındı).
        self.assertEqual(textnorm.terms("Işığı kitabı sertifikaların İSTANBUL'da"),
                         ["isik", "kitap", "sertifik", "istanbul"])
        self.assertEqual(textnorm.terms("token budget_v2 café"), ["token", "budget", "v2", "cafe"])

    def test_casefold(self):
        self.assertEqual(textnorm.terms("Straße"), textnorm.terms("STRASSE"))

    def test_slug_stays_ascii(self):
        # schema.ID_RE ASCII ister; Latin dışı slug yazmayı reddettirirdi.
        self.assertEqual(textnorm.slugify("Сервер в Берлине", 5, 60), "kayit")
        self.assertEqual(textnorm.slugify("Сервер port 22", 5, 60), "port-22")

    def test_norm_hash_distinct(self):
        # H2: hepsi sha("") idi → farklı iddialar "aynı iddia" sayılıyordu.
        h = textnorm.norm_text_hash
        self.assertNotEqual(h("Привет мир"), h("Пока мир"))
        self.assertNotEqual(h("🎉🎉"), h("🚀"))
        self.assertNotEqual(h("🎉"), h(""))
        self.assertEqual(h("Привет  МИР"), h("привет мир"))


class NonLatinVault(VaultCase):
    def test_cyrillic_greek_cjk_recall(self):
        self.w(draft("Сервер базы данных находится в Берлине"),
               draft("Ο διακομιστής είναι στην Αθήνα"),
               draft("数据库迁移计划在周五"),
               draft("Sunucu İstanbul'da duruyor"))
        for q, needle in (("сервер базы данных", "Берлине"), ("διακομιστής Αθήνα", "Αθήνα"),
                          ("数据库迁移", "数据库"), ("sunucu istanbul", "İstanbul")):
            for mode in ("strict", "explicit"):
                res = recall.search(self.root, q, scope="global", now=NOW, mode=mode)
                self.assertTrue(any(needle in h.text for h in res.hits), (q, mode, res.reason))

    def test_distinct_non_latin_claims_all_written(self):
        # H2 öldürücü: içe aktarma yolunda ikinci farklı Kiril iddia noop oluyordu (veri kaybı).
        res = self.w(draft("Сервер в Берлине", authored_by="import"),
                     draft("Пароль хранится в сейфе", authored_by="import", source={"type": "tool", "ref": "t:2"}),
                     draft("Ο διακομιστής είναι στην Αθήνα", authored_by="import", source={"type": "tool", "ref": "t:3"}),
                     draft("🎉🎉", authored_by="import", source={"type": "tool", "ref": "t:4"}),
                     draft("🚀", authored_by="import", source={"type": "tool", "ref": "t:5"}))
        self.assertEqual([r.status for r in res], ["written"] * 5, [r.reason for r in res])
        self.assertTrue(all(schema_id_ok(r.id) for r in res))

    def test_agent_write_after_unrelated_injection(self):
        # H2 öldürücü: herhangi bir Kiril metin enjekte edilince, başka bir Kiril yazım noop/echo oluyordu.
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [("x", "Привет мир")], {"x": "Привет мир"})
        conn.close()
        (r,) = self.w(draft("Совсем другой факт о проекте"))
        self.assertEqual(r.status, "written", r.reason)
        # Gerçek yankı hâlâ reddedilir.
        (e,) = self.w(draft("Привет мир", source={"type": "tool", "ref": "t:echo"}))
        self.assertEqual(e.status, "rejected")
        self.assertIn("injection_echo", e.reason)


def schema_id_ok(nid):
    from bellek import schema
    return bool(nid and schema.ID_RE.match(nid))


# ---------------------------------------------------------------- H3: Codex apply_patch

def patch(*lines):
    return {"command": "*** Begin Patch\n" + "\n".join(lines) + "\n*** End Patch\n"}


class CodexApplyPatch(VaultCase):
    """H3: kapı yalnız file_path/path okuyordu; Codex yamasında hedef metindedir → izin veriliyordu."""

    def pre(self, ti, host="codex"):
        return hook_run(self.root, {"hook_event_name": "PreToolUse", "session_id": "c", "cwd": str(self.root),
                                    "tool_name": "apply_patch", "tool_input": ti}, host)

    def denied(self, out):
        return json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision") == "deny"

    def test_update_notes_denied(self):
        self.assertTrue(self.denied(self.pre(patch("*** Update File: notes/2026/11/a.md", "@@", "-x", "+y"))))

    def test_one_protected_in_multi_file_patch_denies_all(self):
        ti = patch("*** Update File: src/a.py", "+x", "*** Add File: README2.md", "+y",
                   "*** Delete File: policy.json")
        self.assertTrue(self.denied(self.pre(ti)))

    def test_move_into_protected_denied(self):
        ti = patch("*** Update File: scratch.md", "*** Move to: notes/2026/11/z.md", "+x")
        self.assertTrue(self.denied(self.pre(ti)))

    def test_unprotected_patch_allowed(self):
        self.assertEqual(json.loads(self.pre(patch("*** Add File: src/new.py", "+print(1)"))), {})

    def test_post_tool_use_records_patch_targets(self):
        hook_run(self.root, {"hook_event_name": "PostToolUse", "session_id": "c", "cwd": str(self.root),
                             "tool_name": "apply_patch",
                             "tool_input": patch("*** Update File: a.py", "*** Add File: b.py")}, "codex")
        st = session.load(self.root, session.session_key("c"))
        self.assertEqual(st["edits"], ["a.py", "b.py"])

    # Codex 0.167.2'den canlı yakalanan yük (sahte model, 2026-11-13): araç "Bash", yama komutta.
    LIVE_CODEX = {"hook_event_name": "PreToolUse", "model": "gpt-5-codex", "permission_mode": "bypassPermissions",
                  "tool_name": "Bash", "tool_use_id": "call_1",
                  "tool_input": {"command": "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: notes/2026/11/elle.md\n"
                                            "+elle yazildi\n*** End Patch\nEOF\n"}}

    def test_live_codex_bash_patch_denied(self):
        out = hook_run(self.root, {**self.LIVE_CODEX, "session_id": "c", "cwd": str(self.root)}, "codex")
        self.assertTrue(self.denied(out), out)

    def test_plain_bash_not_gated(self):
        out = hook_run(self.root, {"hook_event_name": "PreToolUse", "session_id": "c", "cwd": str(self.root),
                                   "tool_name": "Bash", "tool_input": {"command": "cat notes/2026/11/a.md"}}, "codex")
        self.assertEqual(json.loads(out), {})

    def test_codex_and_claude_pre_matchers_include_bash(self):
        from bellek.hosts import install
        cx = install._hooks_block("codex", self.root, True)
        cl = install._hooks_block("claude", self.root, True)
        self.assertIn("Bash", cx["PreToolUse"][0]["matcher"].split("|"))
        self.assertIn("Bash", cx["PostToolUse"][0]["matcher"].split("|"))
        self.assertIn("Bash", cl["PreToolUse"][0]["matcher"].strip("^$()").split("|"))
        self.assertNotIn("Bash", cl["PostToolUse"][0]["matcher"].split("|"))

    def test_edit_targets_shapes(self):
        self.assertEqual(hook.edit_targets({"file_path": "x"}), ["x"])
        self.assertEqual(hook.edit_targets({"input": ["*** Begin Patch", "*** Update File: q"]}), ["q"])
        self.assertEqual(hook.edit_targets({"command": "ls -la"}), [])
        self.assertEqual(hook.edit_targets("bozuk"), [])


# ---------------------------------------------------------------- H4: bozuk oturum dosyası

class CorruptSession(VaultCase):
    """H4: bozuk JSON her kanca olayında istisna → oturum boyunca hiç bağlam gelmiyordu."""

    def test_garbage_session_file_recovers(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        # Her bozuk biçim ayrı oturumda: aynı oturumda zaten enjekte edilen kayıt bilerek tekrar gelmez.
        for i, garbage in enumerate(("{yarim", "[1, 2]", json.dumps({"key": "baska"}))):
            sid = f"bad{i}"
            p = self.root / ".index" / "sessions" / f"{session.session_key(sid)}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(garbage, encoding="utf-8", newline="")
            out = json.loads(hook_run(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid,
                                                  "prompt": "sunucu portu kaç"}))
            self.assertIn("2222", out.get("hookSpecificOutput", {}).get("additionalContext", ""), garbage)
            self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["key"], session.session_key(sid))
        self.assertEqual(len([c for c in counters(self.root, "self_healed") if c["labels"].get("kind") == "session"]), 3)


# ---------------------------------------------------------------- H5: yedek kapsamı

class BackupScope(VaultCase):
    """H5: yedek geliştirme deposunu (.git), eski motoru, pyc ve serve-token'ı da alıyordu."""

    def test_excludes_dev_repo_secret_and_caches(self):
        self.w(draft("Kullanıcı kısa yanıt sever.", kind="preference"), draft("Vault tabanı seçildi.", kind="decision"))
        junk = [".bellek/kaynak/.git/objects/ab", ".bellek/kaynak/bellek/x.py", ".bellek/motor.prev/bin/bellek",
                ".bellek/motor.bad/x", ".bellek/surucu/web/x.py", ".bellek/serve-token", ".bellek/motor/bellek/__pycache__/x.pyc",
                "docs/.git/HEAD"]
        keep = [".bellek/motor/bin/bellek", "pinned/Core.md"]
        for rel in junk + keep:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.root / rel).write_text("x\n", encoding="utf-8", newline="")
        arc = self.tmp / "y.tar.gz"
        backup.create(self.root, arc, NOW)
        with tarfile.open(arc, "r:gz") as t:
            names = set(t.getnames())
        for rel in junk:
            self.assertNotIn(rel, names)
        for rel in keep:
            self.assertIn(rel, names)
        self.assertTrue(any(n.startswith("notes/") for n in names))
        res = backup.canary(arc, self.tmp / "geri", NOW)
        self.assertEqual(res["exit_code"], 0, res)


# ---------------------------------------------------------------- H6: doctor eşikleri sabitlerden

class DoctorThresholds(VaultCase):
    """H6 (D12): doctor'da 0.06 ve 5 gömülüydü; sabit değişince uyarı değişmiyordu."""

    def _patched(self, **vals):
        new = {k: dict(v) for k, v in C.CONSTANTS.items()}
        for k, v in vals.items():
            new[k]["value"] = v
        return mock.patch.dict(C.CONSTANTS, new)

    def test_stale_ratio_warn_from_constants(self):
        src = self.root / "kaynak.md"
        src.write_text("port 2222 olarak ayarlı\n", encoding="utf-8", newline="")
        self.w(draft("Port 2222.", source={"type": "file", "ref": "kaynak.md", "quote": "port 2222"}),
               draft("Port açık.", source={"type": "file", "ref": "kaynak.md", "quote": "olarak ayarlı"}))
        src.write_text("port 2222 değişti\n", encoding="utf-8", newline="")  # ikinci alıntı bayat: oran 0,5
        warn = lambda r: [w for w in r["warnings"] if "bayat kaynak" in w]  # noqa: E731
        with self._patched(stale_ratio_warn=0.9):
            self.assertEqual(warn(doctor.check(self.root, NOW)), [])
        with self._patched(stale_ratio_warn=0.1):
            self.assertEqual(len(warn(doctor.check(self.root, NOW))), 1)

    def test_chain_depth_from_constants(self):
        (a,) = self.w(draft("Sürüm 1."))
        self.w(draft("Sürüm 2.", supersedes=[a.id], source={"type": "tool", "ref": "t:2"}))
        # S-165: derin zincir uyarı değil bilgidir (gece turu birleştirir).
        warn = lambda r: r["info"]["supersede_chains"]["deep"]  # noqa: E731
        self.assertEqual(warn(doctor.check(self.root, NOW)), 0)
        with self._patched(chain_depth_warn=2):
            self.assertEqual(warn(doctor.check(self.root, NOW)), 1)

    def test_keyed_timeline_is_not_a_deep_chain(self):
        # Aynı entity+attribute'un 6 sürümü bir zaman çizgisidir: uyarı yok. Elle --supersedes zinciri uyarır.
        for i in range(6):
            self.w(draft(f"Sürüm 0.{i}.", entity="motor", attribute="surum", source={"type": "tool", "ref": f"t:{i}"}))
        warn = lambda r: r["info"]["supersede_chains"]["deep"]  # noqa: E731
        self.assertEqual(warn(doctor.check(self.root, NOW)), 0)
        prev = None
        for i in range(6):
            (r,) = self.w(draft(f"Elle zincir halkası {i}.", supersedes=[prev] if prev else [],
                                source={"type": "tool", "ref": f"m:{i}"}))
            prev = r.id
        self.assertEqual(warn(doctor.check(self.root, NOW)), 1)

    def test_card_plus_tail_cap(self):
        """S-65: etkin kart bütçesi + en uzun kuyruk kanca tavanını aşarsa doctor uyarır (sessiz kırpma yok)."""
        def warn(rep):
            return [w for w in rep["warnings"] if "kanca tavanı" in w]

        rep = doctor.check(self.root, NOW)
        self.assertEqual(warn(rep), [])
        self.assertLessEqual(rep["info"]["card"]["chars"] + 2 + rep["info"]["card"]["tail_chars"],
                             C.get("hook_output_max_chars"))
        # prefs.json ile kart bütçesi tavanı aşacak kadar büyütülürse uyarı çıkar.
        (self.root / "prefs.json").write_text(json.dumps({"mode": "normal", "card_chars": 9000}), encoding="utf-8", newline="")
        self.assertEqual(len(warn(doctor.check(self.root, NOW))), 1)
        # Tavan sabitten gelir: düşürülünce varsayılan bütçe bile uyarır (gömülü sayı yok).
        (self.root / "prefs.json").unlink()
        with self._patched(hook_output_max_chars=2000):
            self.assertEqual(len(warn(doctor.check(self.root, NOW))), 1)
        # Kuyruk gerçek kurucudan hesaplanır, elle yazılmaz.
        self.assertEqual(inject.max_tail_chars(self.root), doctor.check(self.root, NOW)["info"]["card"]["tail_chars"])

    def test_no_magic_numbers_left(self):
        src = (Path(doctor.__file__)).read_text(encoding="utf-8")
        self.assertNotIn("0.06", src)
        self.assertNotIn(">= 5", src)


# ---------------------------------------------------------------- R: recall kararı gözlenebilir

class RecallLogReason(VaultCase):
    def test_every_decision_logged_with_reason(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        for q in ("ve ile", "zzqx plmo", "sunucu portu"):
            recall.search(self.root, q, scope="global", now=NOW)
        conn = index.connect(self.root)
        rows = conn.execute("SELECT query, query_hash, returned, reason FROM recall_log ORDER BY rowid").fetchall()
        conn.close()
        # N0: ham sorgu varsayılan olarak saklanmaz; karar özetle eşleşir.
        self.assertEqual([(r["query"], r["query_hash"], r["reason"]) for r in rows],
                         [("", index.query_hash("ve ile"), "no_terms"), ("", index.query_hash("zzqx plmo"), "no_candidates"),
                          ("", index.query_hash("sunucu portu"), "ok")])
        self.assertEqual([r["returned"] for r in rows], [0, 0, 1])


# ---------------------------------------------------------------- indeks sürüm yükseltmesi

class IndexUpgrade(VaultCase):
    """Sürüm uyuşmazlığında indeks atılıyordu; enjeksiyon geçmişi de gidiyor, yankı koruması kapanıyordu."""

    def test_version_bump_keeps_injections_and_echo_guard(self):
        self.w(draft("Gizli olmayan ama enjekte edilmiş bir cümle burada."))
        conn = index.connect(self.root)
        inject.record_injection(conn, NOW, "s", "t", [("x", "Enjekte edilen yankı metni burada")],
                                {"x": "Enjekte edilen yankı metni burada"})
        conn.execute("UPDATE meta SET value='3' WHERE key='version'")
        conn.commit()
        conn.close()
        with mock.patch("sys.stderr"):
            conn = index.connect(self.root)
        self.assertEqual(conn.execute("SELECT value FROM meta WHERE key='version'").fetchone()[0], index.INDEX_VERSION)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM injections").fetchone()[0], 1)
        conn.close()
        (r,) = self.w(draft("Enjekte edilen yankı metni burada", source={"type": "tool", "ref": "t:9"}))
        self.assertEqual(r.status, "rejected")
        # Yükseltme sonrası notlar yeniden kurulur ve bulunur.
        res = recall.search(self.root, "enjekte edilmiş cümle", scope="global", now=NOW)
        self.assertEqual(len(res.hits), 1)

    def other_version(self, version="4"):
        """Başka sürümün motorunun KURDUĞU indeks (0.7.0'a kadar işaret `built_at` idi)."""
        conn = index.connect(self.root)
        conn.execute("UPDATE meta SET value=? WHERE key='version'", (version,))
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('built_at', ?)", (NOW,))
        conn.commit()
        conn.close()

    def key(self, text, ref):
        return draft(text, entity="bellek", attribute="sürüm", scope="global", source={"type": "tool", "ref": ref})

    def test_keyed_write_over_other_version_index_supersedes(self):
        # `bellek update` sürüm kaydını yazarken indeks başka sürümdeydi: `ensure` onu kurulmuş sayıyor,
        # `connect` atıp BOŞ indeks dönüyor, anahtar sahibi bulunamıyor, iki aktif kayıt (çelişki) kalıyordu.
        (a,) = self.w(self.key("bellek'in güncel sürümü 1.0.0 zeplin.", "t:1"))
        self.other_version()
        with mock.patch("sys.stderr"):
            (b,) = self.w(self.key("bellek'in güncel sürümü 1.1.0 zeplin.", "t:2"))
        self.assertEqual(b.status, "written")
        meta, _, _ = vault.read_note(self.root, b.id)
        self.assertEqual(meta.get("supersedes"), [a.id])
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["conflicts"], [])

    def test_connect_after_version_change_returns_built_index(self):
        self.w(draft("Sunucu portu 2222 zeplin."), draft("Yedek diski mavi kasada.", source={"type": "tool", "ref": "t:2"}))
        self.other_version("3")
        self.assertFalse(index.is_built(self.root), "başka sürümün indeksi kurulmuş sayılmaz")
        with mock.patch("sys.stderr"):
            conn = index.connect(self.root)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind='fact'").fetchone()[0], 2)
            keys = {r["key"]: r["value"] for r in conn.execute("SELECT key, value FROM meta")}
        finally:
            conn.close()
        self.assertEqual(keys["version"], index.INDEX_VERSION)
        self.assertIn(index.BUILT_KEY, keys)
        self.assertTrue(index.is_built(self.root))

    def test_older_engines_see_this_index_as_unbuilt(self):
        # 0.7.0 öncesi `is_built` yalnız `built_at` satırına bakar (sürüme bakmaz). O satır yazılmadığı için
        # eski motor (güncellemeyi yürüten ya da geri alınan) bu indeksi baştan kurar, boş indekse yazmaz.
        self.w(draft("Sunucu portu 2222 zeplin."))
        index.rebuild(self.root, NOW)
        conn = index.connect(self.root)
        try:
            self.assertIsNone(conn.execute("SELECT 1 FROM meta WHERE key='built_at'").fetchone())
            self.assertIsNotNone(conn.execute("SELECT 1 FROM meta WHERE key=?", (index.BUILT_KEY,)).fetchone())
        finally:
            conn.close()
        self.assertNotEqual(index.BUILT_KEY, "built_at")


# ---------------------------------------------------------------- kapsanmamış yollar

class FrontmatterEdges(unittest.TestCase):
    def test_parse_errors(self):
        for bad in ("başlık yok\n", "---\n{\"a\": 1}\n", "---\n{bozuk\n---\n", "---\n[1]\n---\n"):
            with self.assertRaises(frontmatter.FrontmatterError, msg=bad):
                frontmatter.parse(bad)

    def test_bom_empty_and_roundtrip(self):
        self.assertEqual(frontmatter.parse("﻿---\n---\ngövde"), ({}, "gövde"))
        meta = {"text": "Привет 数据", "n": 1}
        self.assertEqual(frontmatter.parse(frontmatter.dump(meta, "gövde\n")), (meta, "gövde\n"))


class BrokenNoteOnDisk(VaultCase):
    def test_broken_note_isolated_and_reported(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        bad = self.root / "notes" / "2026" / "11" / "2026-11-12-bozuk.md"
        bad.write_text("---\n{\"kind\": \"fact\"\n---\n", encoding="utf-8", newline="")
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        errs = [r["path"] for r in conn.execute("SELECT path FROM index_errors")]
        conn.close()
        self.assertEqual(errs, ["notes/2026/11/2026-11-12-bozuk.md"])
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("bozuk" in e for e in rep["errors"]))
        # Diğer kayıtlar etkilenmez.
        self.assertEqual(len(recall.search(self.root, "sunucu portu", scope="global", now=NOW).hits), 1)
        # Bozuk dosya kaldırılınca hata kaydı da düşer.
        bad.unlink()
        index.catch_up(self.root, NOW)
        self.assertTrue(doctor.check(self.root, NOW)["ok"])


class MissingIndex(VaultCase):
    def test_write_after_index_deleted_still_dedupes(self):
        (a,) = self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        index.db_path(self.root).unlink()
        (b,) = self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        self.assertEqual((b.status, b.id), ("noop", a.id))
        self.assertEqual(len(self.notes()), 1)

    def test_catch_up_on_empty_index_finds_notes(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        index.db_path(self.root).unlink()
        index.catch_up(self.root, NOW)
        self.assertEqual(len(recall.search(self.root, "sunucu portu", scope="global", now=NOW).hits), 1)

    def test_hook_without_index_rebuilds(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        index.db_path(self.root).unlink()
        out = json.loads(hook_run(self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "m",
                                              "prompt": "sunucu portu"}))
        self.assertIn("2222", out["hookSpecificOutput"]["additionalContext"])


def _proc_write(root, i, q):
    try:
        res = vault.write_retry(Path(root), [draft(f"Paralel Kiril kayıt Сервер номер {i} hazır")],
                                now=NOW, turn_id=f"p{i}", attempts=40)
        q.put(res[0].status)
    except Exception as e:  # noqa: BLE001 — test süreci: hata ana sürece iletilir
        q.put(f"err:{type(e).__name__}")


class ConcurrentNonLatin(VaultCase):
    def test_parallel_non_latin_writes_unique_ids(self):
        # Latin dışı slug hep "kayit": paralel yazımlar aynı adı yarışarak almamalı (_alloc_id kilit altında).
        ctx = multiprocessing.get_context("spawn")
        q = ctx.Queue()
        ps = [ctx.Process(target=_proc_write, args=(str(self.root), i, q)) for i in range(6)]
        for p in ps:
            p.start()
        for p in ps:
            p.join(60)
        got = sorted(q.get(timeout=5) for _ in ps)
        self.assertEqual(got, ["written"] * 6)
        notes = self.notes()
        self.assertEqual(len(notes), 6)
        self.assertEqual(len({p.stem for p in notes}), 6)
        index.catch_up(self.root, NOW)
        self.assertTrue(doctor.check(self.root, NOW)["ok"])


class ValidityEdges(VaultCase):
    def test_as_of_hides_later_supersede(self):
        a = self.w(draft("Sürüm 1.", entity="motor", attribute="surum"), now="2026-11-01T00:00:00Z")[0].id
        b = self.w(draft("Sürüm 2.", entity="motor", attribute="surum", source={"type": "tool", "ref": "t:2"}),
                   now="2026-11-05T00:00:00Z")[0].id
        conn = index.connect(self.root)
        try:
            self.assertEqual(index.validity(conn)[a], "superseded")
            past = index.validity(conn, "2026-11-02T00:00:00Z")
            self.assertEqual(past[a], "active")
            self.assertNotIn(b, past)
        finally:
            conn.close()

    def test_supersedes_unknown_target_rejected(self):
        (r,) = self.w(draft("X.", supersedes=["2026-01-01-yok"]))
        self.assertEqual(r.status, "rejected")
        self.assertIn("supersedes", r.reason)


class SqliteCorruptIndex(VaultCase):
    def test_corrupt_index_file_rebuild_recovers(self):
        self.w(draft("Sunucu portu 2222 olarak ayarlandı."))
        p = index.db_path(self.root)
        for suffix in ("-wal", "-shm"):
            q = Path(str(p) + suffix)
            if q.exists():
                q.unlink()
        p.write_bytes(b"bu bir sqlite dosyasi degil" * 100)
        with self.assertRaises(sqlite3.DatabaseError):
            index.connect(self.root).close()
        with mock.patch("sys.stderr"):
            index.rebuild(self.root, NOW)
        self.assertEqual(len(recall.search(self.root, "sunucu portu", scope="global", now=NOW).hits), 1)


if __name__ == "__main__":
    unittest.main()
