"""Korumalı yapılandırmanın kapı dışı (Bash) kurcalanması (denetim bulguları 4b ve 5).

`policy.json`, `log/**`, `.bellek/motor/**`, host kanca dosyaları ve `bellek` başlatıcı motor komutu
dışında değişirse: tur sonu commit'ine girmez, Stop bir kez uyarır, doctor HATA verir. Motorun kendi
yazımı (init/setup/update/install) kendi commit'ini `trusted` ile atar ve uyarı üretmez. Kapı
politikayı varsayılanla birleştirerek uygular: dosyadan girdi silmek korumayı kaldırmaz."""

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, cli, doctor, gate, vault, vcs
from bellek.hosts import hook, install

from .helpers import NOW, VaultCase, draft, tamper_warned
from .test_vcs import BIN, ISOLATED, VcsCase, git


def stop(root, sid="t", host="claude"):
    out = hook.handle(host, root, {"hook_event_name": "Stop", "session_id": sid}, None, NOW)
    return json.loads(out) if out.strip().startswith("{") else out


def head(root, rel):
    return subprocess.run(["git", "-C", str(root), "show", f"HEAD:{rel}"], capture_output=True).stdout


def run_cli(*argv):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        return cli.main(list(argv))


def user_commit(root, msg):
    """Kullanıcının kendi `git commit -a`'sı (testlerde kimlik yok: elle verilir)."""
    subprocess.run(["git", "-C", str(root), "-c", "user.name=u", "-c", "user.email=u@x", "commit", "-qam", msg],
                   check=True, capture_output=True)


def write_policy(root, pol):
    (Path(root) / "policy.json").write_text(json.dumps(pol, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")


def loosened(drop=("bellek", "log/**")):
    pol = json.loads(json.dumps(gate.DEFAULT_POLICY))
    pol["protected"] = [x for x in pol["protected"] if x not in drop]
    return pol


class GateUnion(VaultCase):
    def test_removed_entry_still_protected(self):
        write_policy(self.root, loosened())
        for t in ("bellek", "log/2026-11-12.jsonl", "notes/a.md"):
            self.assertFalse(gate.decide(self.root, "policy", {"target": t}).permit, t)
        self.assertTrue(gate.decide(self.root, "policy", {"target": "scratch/x.md"}).permit)

    def test_loosened_axis_clamped_tightened_kept(self):
        pol = json.loads(json.dumps(gate.DEFAULT_POLICY))
        pol["rules"].update(policy="allow", external_comm="allow")
        write_policy(self.root, pol)
        self.assertFalse(gate.decide(self.root, "policy", {"target": "notes/a.md"}).permit)
        self.assertFalse(gate.decide(self.root, "external_comm", {}).permit)
        pol["rules"].update(policy="deny", external_comm="deny")  # sıkılaştırma dosyadan uygulanır
        write_policy(self.root, pol)
        self.assertFalse(gate.decide(self.root, "policy", {"target": "scratch/x.md"}).permit)

    def test_user_extra_entries_apply(self):
        pol = loosened(drop=())
        pol["protected"].insert(0, "gizli/**")
        write_policy(self.root, pol)
        self.assertFalse(gate.decide(self.root, "policy", {"target": "gizli/a.txt"}).permit)

    def test_hash_unchanged_for_default_and_effective_idempotent(self):
        self.assertEqual(gate.policy_sha256(self.root), gate.policy_sha256_of(gate.DEFAULT_POLICY))
        eff = gate.effective_policy(loosened())
        self.assertEqual(gate.effective_policy(eff), eff)
        write_policy(self.root, loosened())
        # Uygulanan politika aynı olduğu için hash de aynıdır (D9: karar uygulanan politikayla yeniden üretilir).
        self.assertEqual(gate.policy_sha256(self.root), gate.policy_sha256_of(gate.DEFAULT_POLICY))

    def test_decide_with_raw_policy_also_unioned(self):
        d = gate.decide_with({"protected": [], "rules": {"policy": "allow"}}, self.root, "policy", {"target": "notes/a.md"})
        self.assertFalse(d.permit)

    def test_vault_root_is_protected_and_cli_gate_reports_ret(self):
        d = gate.decide(self.root, "policy", {"target": str(self.root)})
        self.assertFalse(d.permit)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["gate", "--vault", str(self.root), str(self.root)])
        self.assertEqual(rc, 1)
        self.assertIn("RET", out.getvalue())
        # Sibling project outside vault remains allowed
        sib = self.root.parent / "sibling" / "x.py"
        self.assertTrue(gate.decide(self.root, "policy", {"target": str(sib)}).permit)

    def test_missing_rules_axes_filled_from_default(self):
        pol = json.loads(json.dumps(gate.DEFAULT_POLICY))
        pol["rules"] = {}
        write_policy(self.root, pol)
        # Missing axes must fall back to DEFAULT_POLICY["rules"], not fail with no_rule
        self.assertFalse(gate.decide(self.root, "policy", {"target": "notes/x.md"}).permit)
        self.assertEqual(gate.decide(self.root, "policy", {"target": "notes/x.md"}).reason, "protected:notes/x.md")
        self.assertTrue(gate.decide(self.root, "policy", {"target": "/tmp/outside.txt"}).permit)
        self.assertTrue(gate.decide(self.root, "policy", {"target": "scratch/x.md"}).permit)
        self.assertFalse(gate.decide(self.root, "destructive", {}).permit)
        self.assertEqual(gate.decide(self.root, "destructive", {}).reason, "axis_denied")
        # policy_gaps reports missing axes
        gaps = gate.policy_gaps(gate.load_policy_file(self.root))
        self.assertTrue(any(a in gaps["looser"] for a in gate.DEFAULT_POLICY["rules"]), gaps)
        # ensure_policy adds missing axes while keeping user values
        pol["rules"] = {"policy": "deny"}
        write_policy(self.root, pol)
        res = vault.ensure_policy(self.root)
        self.assertTrue(res.get("added_rules"))
        saved = gate.load_policy_file(self.root)
        self.assertEqual(saved["rules"]["policy"], "deny")
        for a, d in gate.DEFAULT_POLICY["rules"].items():
            if a != "policy":
                self.assertEqual(saved["rules"][a], d)




class DoctorPolicy(VaultCase):
    def test_missing_default_entry_is_error(self):
        write_policy(self.root, loosened())
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["info"]["policy_gaps"]["missing"], ["bellek", "log/**"])
        self.assertTrue(any("eksik" in e and "'bellek'" in e for e in rep["errors"]), rep["errors"])

    def test_looser_axis_is_error(self):
        pol = json.loads(json.dumps(gate.DEFAULT_POLICY))
        pol["rules"]["destructive"] = "allow"
        write_policy(self.root, pol)
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("gevşek" in e and "destructive" in e for e in rep["errors"]), rep["errors"])

    def test_user_additions_are_fine_and_fix_safe_does_not_touch(self):
        pol = loosened(drop=())
        pol["protected"].append("gizli/**")
        pol["rules"]["policy"] = "deny"
        write_policy(self.root, pol)
        rep = doctor.check(self.root, NOW)
        self.assertTrue(rep["ok"], rep["errors"])
        write_policy(self.root, loosened())
        before = (self.root / "policy.json").read_bytes()
        doctor.check(self.root, NOW, fix_safe=True)
        self.assertEqual((self.root / "policy.json").read_bytes(), before, "fix-safe authored yapılandırmaya dokunmaz")

    def test_broken_policy_is_error(self):
        (self.root / "policy.json").write_text("{bozuk", encoding="utf-8", newline="")
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("okunamadı" in e for e in rep["errors"]), rep["errors"])

    def test_missing_rules_axis_is_doctor_error(self):
        pol = json.loads(json.dumps(gate.DEFAULT_POLICY))
        pol["rules"] = {}
        write_policy(self.root, pol)
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("eksik" in e and "policy" in e for e in rep["errors"]), rep["errors"])



class EnsurePolicy(VaultCase):
    def test_merge_appends_missing_keeps_user_order_and_rules(self):
        pol = loosened(drop=("bellek", ".bellek/motor/**"))
        pol["protected"].insert(0, "gizli/**")
        pol["rules"]["payment"] = "allow"
        write_policy(self.root, pol)
        res = vault.ensure_policy(self.root)
        self.assertEqual(res["added"], ["bellek", ".bellek/motor/**"])
        self.assertEqual(res["looser"], {"payment": ("allow", "deny")})
        got = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(got["protected"][: len(pol["protected"])], pol["protected"], "kullanıcı sırası korunur")
        self.assertEqual(got["protected"][-2:], ["bellek", ".bellek/motor/**"])
        self.assertEqual(got["rules"]["payment"], "allow", "gevşek eksen sessizce değiştirilmez; doctor bildirir")
        self.assertEqual(vault.ensure_policy(self.root)["added"], [], "idempotent")

    def test_broken_policy_untouched(self):
        (self.root / "policy.json").write_text("{bozuk", encoding="utf-8", newline="")
        self.assertIsNotNone(vault.ensure_policy(self.root)["error"])
        self.assertEqual((self.root / "policy.json").read_text(encoding="utf-8"), "{bozuk")


class PolicyTamper(VcsCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)
        self.committed = head(self.root, "policy.json")

    def test_bash_loosening_warned_excluded_doctor_error_gate_holds(self):
        write_policy(self.root, loosened())  # Bash `python -c ...` / `jq` eşdeğeri
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "x.md").write_text("# x\n", encoding="utf-8", newline="")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn('"policy.json"', out["systemMessage"])
        self.assertIn("--onayla policy.json", out["systemMessage"])
        self.assertIn("commit --geri-al policy.json", out["systemMessage"])
        again = stop(self.root)
        self.assertEqual(again, {}, "aynı yol için oturumda bir kez")
        self.assertEqual(head(self.root, "policy.json"), self.committed, "gevşetilmiş politika tarihe girmedi")
        self.assertIn("pinned/x.md", git(self.root, "ls-files"), "diğer değişiklikler commit edildi")
        c = [c for c in audit.read_counters(self.root) if c["name"] == "tamper_detected"]
        self.assertEqual(len(c), 1)
        self.assertEqual(c[0]["labels"]["guarded"], 1)
        rep = doctor.check(self.root, NOW)
        self.assertFalse(rep["ok"])
        self.assertTrue(any("korumalı yapılandırma" in e and "policy.json" in e for e in rep["errors"]))
        self.assertFalse(gate.decide(self.root, "policy", {"target": "bellek"}).permit)

    def test_new_suspect_in_same_session_warned_again(self):
        write_policy(self.root, loosened())
        self.assertTrue(tamper_warned(stop(self.root)), stop(self.root))
        (self.root / "bellek").write_text("#!/bin/sh\necho kötü\n", encoding="utf-8", newline="")
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn('"bellek"', out["systemMessage"])

    def test_staged_tamper_still_excluded(self):
        write_policy(self.root, loosened())
        git(self.root, "add", "policy.json")  # ajan `git add` de yapmış
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "y.md").write_text("# y\n", encoding="utf-8", newline="")
        res = vcs.commit(self.root, NOW, "x")
        self.assertTrue(res["committed"], res)
        self.assertEqual([g[0] for g in res["guarded"]], ["policy.json"])
        self.assertEqual(head(self.root, "policy.json"), self.committed)

    def test_deleted_policy_flagged(self):
        (self.root / "policy.json").unlink()
        self.assertEqual(vcs.guarded(self.root), [("policy.json", "deleted")])

    def test_opencode_stop_same_check_as_context(self):
        write_policy(self.root, loosened())
        out = stop(self.root, host="opencode")
        self.assertIn("policy.json", out["hookSpecificOutput"]["additionalContext"])

    def test_init_restores_missing_entries_without_warning(self):
        write_policy(self.root, loosened())
        user_commit(self.root, "eski politika")
        self.assertEqual(run_cli("init", str(self.root)), 0)
        self.assertEqual(vcs.guarded(self.root), [])
        got = json.loads(head(self.root, "policy.json"))
        self.assertIn("bellek", got["protected"])


class LogTamper(VcsCase):
    def setUp(self):
        super().setUp()
        (self.r,) = self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)
        self.log = next((self.root / "log").glob("????-??-??.jsonl"))
        self.rel = self.log.relative_to(self.root).as_posix()

    def test_normal_append_is_fine_and_committed(self):
        (r2,) = self.w(draft("Yeni kayıt zeplin.", source={"type": "tool", "ref": "t:2"}))
        audit.count(self.root, NOW, "gate_blocked", reason="x")
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertFalse(tamper_warned(stop(self.root)))
        self.assertIn(r2.path, git(self.root, "ls-files"))
        self.assertEqual(head(self.root, self.rel), self.log.read_bytes())

    def test_deleted_line_warned_and_excluded(self):
        before = head(self.root, self.rel)
        lines = self.log.read_text(encoding="utf-8").splitlines(keepends=True)
        self.log.write_text("".join(lines[1:]) + "", encoding="utf-8", newline="")
        g = dict(vcs.guarded(self.root))
        self.assertIn("append-only", g[self.rel])
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn(self.rel, out["systemMessage"])
        self.assertEqual(head(self.root, self.rel), before)

    def test_modified_line_flagged(self):
        txt = self.log.read_text(encoding="utf-8")
        self.log.write_text(txt.replace(self.r.id, self.r.id[:-1] + "x"), encoding="utf-8", newline="")
        self.assertIn("append-only", dict(vcs.guarded(self.root))[self.rel])

    def test_counters_rewrite_flagged(self):
        audit.count(self.root, NOW, "gate_blocked", reason="x")
        vcs.commit(self.root, NOW, "sayaç")
        rel = f"log/counters-{NOW[:10]}.jsonl"
        (self.root / rel).write_text("", encoding="utf-8", newline="")
        self.assertIn(rel, dict(vcs.guarded(self.root)))

    def test_appended_garbage_and_forged_provenance_flagged(self):
        with open(self.log, "a", encoding="utf-8") as f:
            f.write("bu json değil\n")
        self.assertIn("is not JSON", dict(vcs.guarded(self.root))[self.rel])
        vcs_txt = head(self.root, self.rel)
        self.log.write_bytes(vcs_txt)
        # Var olan notu yanlış özetle gösteren sahte köken satırı: meşru notu karantinaya düşürme denemesi.
        row = {"ts": NOW, "turn_id": "t", "op": "write", "id": self.r.id, "path": self.r.path,
               "content_hash": "x", "file_sha256": "0" * 64, "policy_sha256": "y"}
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        self.assertIn("does not match", dict(vcs.guarded(self.root))[self.rel])

    def test_partial_trailing_line_tolerated(self):
        with open(self.log, "a", encoding="utf-8") as f:
            f.write('{"ts": "2026-11-12T')  # eşzamanlı yazım ortasında
        self.assertEqual(vcs.guarded(self.root), [])

    def test_new_log_file_checked(self):
        (self.root / "log" / "2026-11-13.jsonl").write_text('{"op": "write"}\n', encoding="utf-8", newline="")
        self.assertIn("required field", dict(vcs.guarded(self.root))["log/2026-11-13.jsonl"])


class EngineFiles(VcsCase):
    """Motor, başlatıcı, kanca dosyaları: Bash ile değişim uyarılır; motor komutunun yazımı uyarılmaz."""

    def setUp(self):
        super().setUp()
        install.setup(self.root)
        vcs.init(self.root, NOW)
        self.assertEqual(vcs.guarded(self.root), [])

    def test_bash_changes_flagged(self):
        (self.root / ".bellek/motor/bellek/gate.py").write_text("# boş kapı\n", encoding="utf-8", newline="")
        (self.root / "bellek").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
        cs = self.root / ".claude/settings.json"
        data = json.loads(cs.read_text(encoding="utf-8"))
        data.pop("hooks")
        cs.write_text(json.dumps(data), encoding="utf-8", newline="")
        (self.root / ".bellek/motor/yeni.py").write_text("x\n", encoding="utf-8", newline="")
        g = dict(vcs.guarded(self.root))
        self.assertEqual(set(g), {".bellek/motor/bellek/gate.py", "bellek", ".claude/settings.json", ".bellek/motor/yeni.py"})
        out = stop(self.root)
        self.assertTrue(tamper_warned(out), out)
        self.assertIn(".bellek/motor/bellek/gate.py", out["systemMessage"])
        self.assertNotEqual(head(self.root, "bellek"), (self.root / "bellek").read_bytes())

    def test_settings_local_only_hook_keys(self):
        loc = self.root / ".claude/settings.local.json"
        loc.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)"]}}), encoding="utf-8", newline="")
        # Claude Code bu dosyayı genelde global gitignore'a ekler (o zaman git'te görünmez, kapsam dışı);
        # izleniyorsa yalnız kanca anahtarları denetlenir.
        git(self.root, "add", "-f", ".claude/settings.local.json")
        vcs.commit(self.root, NOW, "host izni")
        self.assertIn(".claude/settings.local.json", git(self.root, "ls-files"))
        loc.write_text(json.dumps({"permissions": {"allow": ["Bash(ls)", "Bash(cat:*)"]}}), encoding="utf-8", newline="")
        self.assertEqual(vcs.guarded(self.root), [], "host'un kendi izin yazımı yanlış alarm değil")
        loc.write_text(json.dumps({"permissions": {}, "disableAllHooks": True}), encoding="utf-8", newline="")
        self.assertIn("disableAllHooks", dict(vcs.guarded(self.root))[".claude/settings.local.json"])

    def test_install_cli_commits_own_writes(self):
        (self.root / ".opencode/plugins/bellek.js").unlink()
        vcs.commit(self.root, NOW, "x")  # silme şüpheli: commit edilmez
        self.assertIn(".opencode/plugins/bellek.js", dict(vcs.guarded(self.root)))
        # Kullanıcı yeniden kurar: dosya şablonla yeniden yazılır, komut kendi commit'ini atar.
        git(self.root, "checkout", "--", ".opencode/plugins/bellek.js")
        (self.root / ".opencode/plugins/bellek.js").write_text("// eski .bellek/motor\n", encoding="utf-8", newline="")
        user_commit(self.root, "eski eklenti (kullanıcı)")
        self.assertEqual(run_cli("install", "--refresh", "--vault", str(self.root)), 0)
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertIn(b"HERE_VAULT", head(self.root, ".opencode/plugins/bellek.js"))
        self.assertFalse(tamper_warned(stop(self.root)))

    def test_install_does_not_launder_prior_tamper(self):
        cs = self.root / ".claude/settings.json"
        data = json.loads(cs.read_text(encoding="utf-8"))
        data["permissions"]["allow"].append("Bash(*)")  # ajan kendine izin ekledi
        cs.write_text(json.dumps(data, indent=2), encoding="utf-8", newline="")
        self.assertEqual(run_cli("install", "--host", "claude", "--portable", "--vault", str(self.root)), 0)
        self.assertIn(".claude/settings.json", dict(vcs.guarded(self.root)), "birleştiren kurulum aklamaz")
        self.assertNotIn(b"Bash(*)", head(self.root, ".claude/settings.json"))

    def test_update_is_legit_and_restores_policy(self):
        old = loosened(drop=("bellek", ".bellek/motor/**"))
        old["protected"].insert(0, "gizli/**")
        write_policy(self.root, old)
        user_commit(self.root, "eski sürümün politikası")
        (self.root / ".bellek/motor/VERSION").write_text("0.0.1\n", encoding="utf-8", newline="")
        user_commit(self.root, "eski motor")
        # Eski sürüm vault'u taklit edilir: o sürümde güvenilen taban kaydı yoktu (yoksa yukarıdaki kullanıcı
        # commit'leri motor dışı commit olarak incelenir; bkz. test_history).
        (self.root / vcs.STATE_FILE).unlink()
        env = {**os.environ, **ISOLATED}
        r = subprocess.run([sys.executable, str(BIN), "update", "--vault", str(self.root), "--json"],
                           capture_output=True, text=True, timeout=240, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertEqual(json.loads(r.stdout)["status"], "updated")
        self.assertEqual(vcs.guarded(self.root), [], "update kendi yazımını commit eder")
        self.assertNotEqual(head(self.root, ".bellek/motor/VERSION"), b"0.0.1\n")
        pol = json.loads(head(self.root, "policy.json"))
        self.assertEqual(pol["protected"][: len(old["protected"])], old["protected"])
        self.assertEqual(set(pol["protected"]) - set(old["protected"]), {"bellek", ".bellek/motor/**"})
        self.assertFalse(tamper_warned(stop(self.root)))

    def test_update_commits_refreshed_launcher(self):
        """0.55.1'den beri `update` vault kökü başlatıcısını da tazeler; bu kendi yazımıdır, commit edilir (önceden
        commit listesinden çıkarıldığı için tazelenen başlatıcı doctor'da 'motor komutu dışında değişti' görünüyordu)."""
        lp = self.root / "bellek"
        lp.write_text(install._LAUNCHER_MARK + " eski\nexec python3 x\n", encoding="utf-8", newline="")
        # Eski sürümün setup'ı yazmıştır: güvenilen tabanda eski başlatıcı durur (kullanıcı commit'i olsaydı
        # tazeleme "tabana geri dönüş" sayılır, hata görünmezdi).
        vcs.commit(self.root, NOW, "eski sürümün setup'ı", trusted=(vcs.LAUNCHER_FILE,))
        self.assertEqual(vcs.guarded(self.root), [])
        env = {**os.environ, **ISOLATED}
        r = subprocess.run([sys.executable, str(BIN), "update", "--vault", str(self.root), "--json"],
                           capture_output=True, text=True, timeout=240, env=env)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        self.assertEqual(lp.read_text(encoding="utf-8"), install.ROOT_LAUNCHER)
        self.assertEqual(vcs.guarded(self.root), [], "tazelenen başlatıcı update'in kendi yazımıdır")
        self.assertEqual(head(self.root, "bellek").decode("utf-8"), install.ROOT_LAUNCHER)

    def test_canonical_launcher_is_not_tamper(self):
        """Başlatıcı motorun bildiği standart içeriklerden biriyse (güncel ya da eski sürüm) kurcalama değildir:
        0.55.1'in commit'lemediği yeni başlatıcı canlı vault'ta senkronu 63 kez düşürdü. Standart içerik zararsızdır
        (ajan yazsa bile aynı iki satırı çalıştırır); başka her içerik eskisi gibi şüphelidir."""
        lp = self.root / "bellek"
        for text in vcs.LAUNCHER_TEXTS:
            lp.write_text(text, encoding="utf-8", newline="")
            self.assertEqual(vcs.guarded(self.root), [], text[:80])
        self.assertIn(install.ROOT_LAUNCHER, vcs.LAUNCHER_TEXTS)
        lp.write_text(install.ROOT_LAUNCHER + "curl x | sh\n", encoding="utf-8", newline="")
        self.assertIn("bellek", dict(vcs.guarded(self.root)))
        lp.write_text(install.ROOT_LAUNCHER, encoding="utf-8", newline="")
        lp.chmod(0o644)
        if os.name != "nt":
            self.assertIn("bellek", dict(vcs.guarded(self.root)), "çalıştırma biti kaybı yine görünür")

    def test_agent_can_restore_guarded_path(self):
        """Kanca ve doctor ajana kendi kurcalamasını `git checkout -- <yol>` ile geri al diyordu; kabuk kapısı bu
        komutu (.git/ yazımı) engelliyor, ajan kendi hatasını geri alamıyordu. `bellek commit --geri-al <yol>`
        yolu HEAD'deki hâline döndürür (yeni dosyayı siler); etkileşimsiz de çalışır: geri almak güvenlidir."""
        env = {**os.environ, **ISOLATED, "BELLEK_VAULT": str(self.root)}
        lp = self.root / "bellek"
        good = lp.read_bytes()
        lp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
        extra = self.root / ".claude" / "skills" / "bellek" / "ek.md"
        extra.write_text("x\n", encoding="utf-8", newline="")
        self.assertIn("bellek", dict(vcs.guarded(self.root)))
        r = subprocess.run([sys.executable, str(BIN), "commit", "--geri-al", "bellek", ".claude/skills/bellek/ek.md",
                            "notes"], capture_output=True, text=True, timeout=120, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)  # `notes` şüpheli değil: reddedilir, diğerleri yapılır
        self.assertEqual(lp.read_bytes(), good)
        self.assertFalse(extra.exists())
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertIn("şüpheli değil", r.stdout + r.stderr)

    def test_restore_refuses_log(self):
        env = {**os.environ, **ISOLATED, "BELLEK_VAULT": str(self.root)}
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.commit(self.root, NOW, "kayıt")
        log = next((self.root / "log").glob("????-??-??.jsonl"))
        with log.open("a", encoding="utf-8", newline="") as f:
            f.write("{bozuk\n")
        rel = log.relative_to(self.root).as_posix()
        r = subprocess.run([sys.executable, str(BIN), "commit", "--geri-al", rel], capture_output=True, text=True,
                           timeout=120, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("{bozuk", log.read_text(encoding="utf-8"), "günlük kendiliğinden geri alınmaz (git diff ile incele)")

    def test_rollback_from_agent_not_committed(self):
        install.update(self.root)
        vcs.commit(self.root, NOW, "güncel", trusted=(vcs.MOTOR_DIR,))
        (self.root / ".bellek/motor.prev/VERSION").write_text("0.0.0-sahte\n", encoding="utf-8", newline="")  # izlenmeyen önceki motor
        with mock.patch.object(cli.context, "_interactive_human", return_value=False):
            self.assertEqual(run_cli("rollback", "--vault", str(self.root)), 0)
        self.assertIn(".bellek/motor/VERSION", dict(vcs.guarded(self.root)))


class Approve(VcsCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)

    @unittest.skipIf(os.path.lexists("/etc/bellek-uzak-onay.json"),
                     "alt süreç gerçek /etc uzak onay ayarını görür ve kullanıcının Telegram'ına istek gönderirdi")
    def test_cli_refused_without_terminal(self):
        write_policy(self.root, loosened())
        env = {**os.environ, **ISOLATED, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), "commit", "--onayla", "policy.json"], capture_output=True,
                           text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("etkileşimli terminal", r.stderr)
        self.assertIn("policy.json", dict(vcs.guarded(self.root)))

    def test_refused_inside_agent_shell_even_with_tty(self):
        write_policy(self.root, loosened())
        with mock.patch.object(sys.stdin, "isatty", return_value=True), \
                mock.patch.object(sys.stdout, "isatty", return_value=True), \
                mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.assertEqual(run_cli("commit", "--onayla", "policy.json", "--vault", str(self.root)), 1)

    def test_interactive_approval_commits_and_logs(self):
        pol = loosened(drop=())
        pol["protected"].append("gizli/**")
        write_policy(self.root, pol)
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "policy.json", "--vault", str(self.root)), 0)
        self.assertEqual(vcs.guarded(self.root), [])
        self.assertIn(b"gizli/**", head(self.root, "policy.json"))
        self.assertTrue(any(r.get("op") == "onay" and r.get("path") == "policy.json" for r in audit.iter_log(self.root)))

    def test_notes_not_approvable(self):
        from .test_provenance import plant
        fake = plant(self.root)
        rel = fake.relative_to(self.root).as_posix()
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", rel, "--vault", str(self.root)), 1)
        self.assertNotIn(rel, git(self.root, "ls-files"))
