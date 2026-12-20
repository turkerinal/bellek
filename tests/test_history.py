"""Denetim bulgusu 10b: ajan Bash ile doğrudan `git commit` atarsa tespit tabanı kayıyordu.

Motor son gördüğü/attığı commit'i `.index/git-taban.json`'da tutar; HEAD farklıysa aradaki (motor dışı) commit'ler
o tabana göre aynı denetimlerden geçer. Bulunan şüpheli: Stop oturumda bir kez uyarır, doctor HATA verir, yolun
güvenilen tabanı ilerlemez; geçmiş yeniden yazılmaz. Korumalı yola dokunmayan kullanıcı commit'i serbesttir.
Taban HEAD'in atası değilse (rebase/--amend) tek bir "taban" kaydı açılır, motor kilitlenmez."""

import json
import subprocess
import time
from pathlib import Path
from unittest import mock

from bellek import cli, doctor, vcs
from bellek.hosts import install

from .helpers import NOW, draft, tamper_warned
from .test_guard import loosened, run_cli, stop, write_policy
from .test_provenance import plant
from .test_secret_commit import GH, put, tracked
from .test_vcs import VcsCase, git


def agent_commit(root, msg="ajan"):
    """Ajanın Bash'ten attığı `git add -A && git commit` (motorun kancasız, kimlikli)."""
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=a", "-c", "user.email=a@x", "commit", "-qm", msg],
                   check=True, capture_output=True)
    return git(root, "rev-parse", "HEAD")


def blocked(out):
    return tamper_warned(out)


class History(VcsCase):
    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        vcs.init(self.root, NOW)
        self.base = git(self.root, "rev-parse", "HEAD")
        self.assertEqual(vcs.trusted_base(self.root), self.base)

    def assert_doctor_error(self, needle):
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("motor dışı commit" in e and needle in e for e in rep["errors"]), rep["errors"])

    def test_direct_commit_of_loosened_policy(self):
        write_policy(self.root, loosened())
        bad = agent_commit(self.root)
        self.assertEqual(vcs.guarded(self.root), [], "HEAD'e göre fark yok: eski tespit kördü")
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn('"policy.json"', out["systemMessage"])
        self.assertIn(f"commit {bad[:12]}", out["systemMessage"])
        # S-140: kapının engellediği `git revert`/`git checkout` değil, ajanın çalıştırabildiği motor komutu önerilir.
        self.assertIn("./bellek commit --geri-al policy.json", out["systemMessage"])
        self.assertNotIn(f"revert {bad[:12]}", out["systemMessage"])
        self.assertIn("--onayla", out["systemMessage"])
        self.assertFalse(blocked(stop(self.root)), "oturumda bir kez")
        self.assertTrue(blocked(stop(self.root, sid="baska")), "her oturumda bir kez, onaylanana/geri alınana dek")
        self.assert_doctor_error("policy.json")
        # Motor çalışmaya devam eder; güvenilen taban o yol için ilerlemez.
        put(self.root, "pinned/x.md", "# x\n")
        stop(self.root)
        self.assertIn("pinned/x.md", tracked(self.root))
        self.assertEqual(vcs.trusted_base(self.root), self.base)
        self.assertEqual([e["path"] for e in vcs.history_check(self.root)], ["policy.json"])

    def test_deleted_log_line_committed(self):
        log = next((self.root / "log").glob("????-??-??.jsonl"))
        rel = log.relative_to(self.root).as_posix()
        lines = log.read_text(encoding="utf-8").splitlines(keepends=True)
        log.write_text("".join(lines[1:]), encoding="utf-8", newline="")
        agent_commit(self.root)
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn(json.dumps(rel), out["systemMessage"])
        self.assertIn("append-only", out["systemMessage"])
        self.assert_doctor_error(rel)
        self.assertEqual(vcs.trusted_base(self.root), self.base)

    def test_fake_note_with_fake_log_row_committed(self):
        # Sahte not + sahte köken satırı birlikte commit edilir: HEAD'e göre ikisi de "eski"; tabana göre günlük
        # kuyruğu denetlenir ve özeti notla tutmayan satır yakalanır.
        fake = plant(self.root)
        rel = fake.relative_to(self.root).as_posix()
        log = next((self.root / "log").glob("????-??-??.jsonl"))
        row = {"ts": NOW, "turn_id": "t", "op": "write", "id": fake.stem, "path": rel, "content_hash": "x",
               "file_sha256": "0" * 64, "policy_sha256": "y"}
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        agent_commit(self.root)
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn("does not match", out["systemMessage"])
        paths = {e["path"] for e in vcs.history_check(self.root)}
        self.assertIn(log.relative_to(self.root).as_posix(), paths)
        self.assertIn(rel, paths, "kökü doğrulanmayan not da açık kayıttır")

    def test_fake_note_without_log_committed(self):
        fake = plant(self.root)
        rel = fake.relative_to(self.root).as_posix()
        agent_commit(self.root)
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn(json.dumps(rel), out["systemMessage"])
        self.assert_doctor_error(rel)

    def test_secret_file_committed_stays_open_after_revert(self):
        put(self.root, "deneme/oc-test.txt", f"{GH}\n")
        bad = agent_commit(self.root)
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn("pattern: github_token", out["systemMessage"])
        self.assertIn("stays in history", out["systemMessage"])
        self.assertNotIn(GH, out["systemMessage"])
        git(self.root, "-c", "user.name=a", "-c", "user.email=a@x", "revert", "--no-edit", bad)
        opens = vcs.history_check(self.root)
        self.assertEqual([e["kind"] for e in opens], ["gizli"], "değer geçmişte durdukça açık")
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "deneme/oc-test.txt", "--vault", str(self.root)), 0)
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"))

    def test_user_commit_not_touching_guarded_is_fine(self):
        put(self.root, "projeler/plan.md", "# plan\n")
        agent_commit(self.root, "kullanıcının kendi commit'i")
        self.assertFalse(blocked(stop(self.root)))
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"), "taban ilerledi")

    def test_user_commit_with_legit_log_rows_is_fine(self):
        # Tur ortasında kullanıcı `git commit -a` yapar: kapının/sayaçların meşru satırları da girer.
        self.w(draft("İkinci kayıt zeplin.", source={"type": "tool", "ref": "t:2"}))
        agent_commit(self.root, "elle")
        self.assertFalse(blocked(stop(self.root)))
        self.assertEqual(vcs.history_check(self.root), [])

    def test_revert_resolves(self):
        write_policy(self.root, loosened())
        bad = agent_commit(self.root)
        self.assertTrue(blocked(stop(self.root)))
        git(self.root, "-c", "user.name=a", "-c", "user.email=a@x", "revert", "--no-edit", bad)
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertFalse(any("motor dışı" in e for e in doctor.check(self.root, NOW)["errors"]))

    def test_checkout_restore_committed_by_engine_and_resolves(self):
        write_policy(self.root, loosened())
        agent_commit(self.root)
        self.assertTrue(blocked(stop(self.root)))
        git(self.root, "checkout", self.base, "--", "policy.json")
        self.assertFalse(blocked(stop(self.root)), "tabana geri getirmek şüpheli değil")
        self.assertEqual(git(self.root, "status", "--porcelain", "--", "policy.json"), "")
        self.assertEqual(vcs.history_check(self.root), [])

    def test_onayla_history_entry(self):
        pol = loosened(drop=())
        pol["protected"].append("gizli/**")
        write_policy(self.root, pol)
        agent_commit(self.root, "kullanıcı politikayı bilerek değiştirdi")
        self.assertTrue(blocked(stop(self.root)))
        with mock.patch.object(cli.context, "_interactive_human", return_value=False):
            self.assertEqual(run_cli("commit", "--onayla", "policy.json", "--vault", str(self.root)), 1)
        self.assertEqual(len(vcs.history_check(self.root)), 1)
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "policy.json", "--vault", str(self.root)), 0)
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"))
        self.assertFalse(blocked(stop(self.root, sid="yeni")))

    def engine_commit(self):
        self.w(draft("Ara kayıt zeplin.", source={"type": "tool", "ref": "t:ara"}))
        vcs.commit(self.root, NOW, "bellek: write")
        self.base = git(self.root, "rev-parse", "HEAD")

    def test_rewritten_history_single_notice_no_lock(self):
        self.engine_commit()
        git(self.root, "-c", "user.name=a", "-c", "user.email=a@x", "commit", "-q", "--amend", "-m", "yeniden yazıldı")
        self.assertNotEqual(git(self.root, "rev-parse", "HEAD"), self.base)
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn("is not in HEAD's history", out["systemMessage"])
        self.assertIn("--onayla taban", out["systemMessage"])
        self.assertNotIn("motor dışı bir git commit'i", out["systemMessage"], "içerik ortak ataya göre temiz")
        self.assertFalse(blocked(stop(self.root)), "bir kez")
        rep = doctor.check(self.root, NOW)
        self.assertFalse(any("motor dışı" in e for e in rep["errors"]), rep["errors"])
        self.assertTrue(any("is not in HEAD's history" in w for w in rep["warnings"]), rep["warnings"])
        put(self.root, "pinned/y.md", "# y\n")
        stop(self.root)
        self.assertIn("pinned/y.md", tracked(self.root), "motor kilitlenmez")
        with mock.patch.object(cli.context, "_interactive_human", return_value=True):
            self.assertEqual(run_cli("commit", "--onayla", "taban", "--vault", str(self.root)), 0)
        self.assertEqual(vcs.history_check(self.root), [])

    def test_rewritten_history_with_tamper_still_checked(self):
        # `--amend` ile politikayı motorun commit'ine gömmek: taban atası değil, ortak ataya göre yakalanır.
        self.engine_commit()
        write_policy(self.root, loosened())
        git(self.root, "add", "policy.json")
        git(self.root, "-c", "user.name=a", "-c", "user.email=a@x", "commit", "-q", "--amend", "--no-edit")
        out = stop(self.root)
        self.assertTrue(blocked(out), out)
        self.assertIn('"policy.json"', out["systemMessage"])

    def test_missing_state_silently_head(self):
        (self.root / vcs.STATE_FILE).unlink()
        put(self.root, "scratch/a.md", "a\n")
        agent_commit(self.root)
        self.assertFalse(blocked(stop(self.root)))
        now = git(self.root, "rev-parse", "HEAD")
        self.assertEqual(json.loads((self.root / vcs.STATE_FILE).read_text(encoding="utf-8"))["head"], now)
        (self.root / vcs.STATE_FILE).write_text("{bozuk", encoding="utf-8", newline="")
        self.assertEqual(vcs.history_check(self.root), [])
        self.assertEqual(vcs.trusted_base(self.root), now)

    def test_engine_commit_advances_base(self):
        self.w(draft("Üçüncü kayıt zeplin.", source={"type": "tool", "ref": "t:3"}))
        vcs.commit(self.root, NOW, "bellek: write")
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"))

    def test_ordinary_cost_one_rev_parse(self):
        calls = []
        real = vcs._git

        def counting(root, *args, **kw):
            calls.append(args[0])
            return real(root, *args, **kw)

        with mock.patch.object(vcs, "_git", counting):
            t = time.perf_counter()
            self.assertEqual(vcs.history_check(self.root), [])
            dt = time.perf_counter() - t
        self.assertEqual(calls, ["rev-parse"])
        self.assertLess(dt, 0.5)


class LegacyUpdate(VcsCase):
    """Taban kaydını bilmeyen eski motorun (0.7.0 öncesi) `update`'i: tazelemeyi YENİ motorla alt süreçte
    çalıştırır (`install --refresh`), motor değişikliğini sonra KENDİ commit'iyle işler ve tabanı ilerletmez.
    Kayıt tazelemede doğarsa o meşru commit "motor dışı" sayılıyor, doctor HATA veriyordu."""

    VERSION = ".bellek/motor/VERSION"

    def setUp(self):
        super().setUp()
        self.w(draft("Sunucu portu 2222 zeplin."))
        install.setup(self.root)
        vcs.init(self.root, NOW)
        self.state = self.root / vcs.STATE_FILE

    def refresh(self):
        self.assertEqual(run_cli("install", "--refresh", "--vault", str(self.root)), 0)

    def embed(self, text="9.9.9\n"):
        """Güncellemenin gömme adımı: motor dosyaları çalışma ağacında değişmiş, henüz commit yok."""
        (self.root / self.VERSION).write_text(text, encoding="utf-8", newline="")

    def test_old_engine_update_flow_is_clean(self):
        self.state.unlink()  # eski sürüm vault'u: kayıt hiç olmadı
        self.embed()
        put(self.root, "pinned/x.md", "# x\n")  # tazeleme commit'i boş kalmasın
        self.refresh()
        self.assertFalse(self.state.exists(), "kayıt yokken tazeleme kayıt oluşturmaz")
        self.assertIn("bellek: host dosyaları tazelendi", self.log())
        self.assertNotIn(self.VERSION, tracked_changed(self.root), "motor tazeleme commit'ine girmez")
        new = agent_commit(self.root, "bellek: motor 0.6.12 → 9.9.9")  # eski motorun tabansız commit'i
        rep = doctor.check(self.root, NOW)
        self.assertFalse([e for e in rep["errors"] if "motor dışı commit" in e], rep["errors"])
        self.assertEqual(rep["info"]["history"], [])
        self.assertEqual(vcs.trusted_base(self.root), new, "kayıt ilk olağan denetimde HEAD'de doğar")
        self.assertFalse(blocked(stop(self.root)))

    def test_first_check_may_be_stop(self):
        self.state.unlink()
        self.embed()
        self.refresh()
        new = agent_commit(self.root, "bellek: motor")
        self.assertFalse(blocked(stop(self.root)))
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"))
        self.assertTrue(vcs._is_ancestor(self.root, new, vcs.trusted_base(self.root)))

    def test_refresh_advances_existing_state(self):
        put(self.root, "pinned/x.md", "# x\n")
        self.refresh()
        head = git(self.root, "rev-parse", "HEAD")
        self.assertNotEqual(head, self.base_of_setup())
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["head"], head)
        self.assertEqual(vcs.history_check(self.root), [])

    def base_of_setup(self):
        return git(self.root, "rev-list", "--max-parents=0", "HEAD")

    def test_tamper_still_caught_with_existing_state(self):
        # Kayıt VARKEN aynı akış (tazeleme + motor dışı motor commit'i) aklanmaz.
        self.embed()
        self.refresh()
        bad = agent_commit(self.root, "bellek: motor 0.6.12 → 9.9.9")
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("motor dışı commit" in e and self.VERSION in e and bad[:12] in e for e in rep["errors"]),
                        rep["errors"])
        self.assertTrue(blocked(stop(self.root)))

    def test_refresh_does_not_reset_open_entries(self):
        write_policy(self.root, loosened())
        agent_commit(self.root)
        self.assertEqual([e["path"] for e in vcs.history_check(self.root)], ["policy.json"])
        put(self.root, "pinned/x.md", "# x\n")
        self.refresh()
        self.assertEqual([e["path"] for e in vcs.history_check(self.root)], ["policy.json"])

    def test_tamper_after_first_check_caught(self):
        self.state.unlink()
        self.embed()
        self.refresh()
        agent_commit(self.root, "bellek: motor")
        self.assertEqual(vcs.history_check(self.root), [])  # kayıt burada doğdu
        self.embed("0.0.0-sahte\n")
        bad = agent_commit(self.root)
        self.assertEqual([(e["path"], e["commit"]) for e in vcs.history_check(self.root)], [(self.VERSION, bad)])

    def test_unseeded_refresh_keeps_working_tree_guard(self):
        # Kayıt yokken de HEAD'e göre denetim sürer: kurcalanmış politika tazeleme commit'ine girmez.
        self.state.unlink()
        write_policy(self.root, loosened())
        put(self.root, "pinned/x.md", "# x\n")
        self.refresh()
        self.assertFalse(self.state.exists())
        self.assertIn("policy.json", dict(vcs.guarded(self.root)))

    def test_other_engine_commits_still_seed(self):
        self.state.unlink()
        self.w(draft("Üçüncü kayıt zeplin.", source={"type": "tool", "ref": "t:3"}))
        vcs.commit(self.root, NOW, "bellek: write")
        self.assertEqual(vcs.trusted_base(self.root), git(self.root, "rev-parse", "HEAD"))


def tracked_changed(root):
    """Son commit'in dokunduğu yollar."""
    return git(root, "show", "--name-only", "--format=", "HEAD").splitlines()
