"""Denetim 2026-12-06 — üç kural için gerçek hata yolu kanıt testleri.

1. Kural 1: `bellek` deposu halka açıktır; her yayında
   gizlilik kontrolü koşar ve yalnız yerel commit + etiket hazırlar.
2. Kural 2: Ölçülmüş kanıtla çelişen bayat kayıt yeni bir süpersede kaydıyla otomatik düzeltilir;
   yetkiyi genişleten veya kullanıcı tercihini/kuralını gevşeten değişiklik ajan tarafından tek başına
   yapılamaz, kullanıcı onayı ister.
3. Kural 3: Vault senkronu sessizce durmaz; tekrarlayan hatalar kart taşsa ve `dikkat=false` olsa dahi
   kartta `ERROR` olarak ve `doctor`'da hata olarak görünür; tek bir commit edilmemiş dosya senkronu
   durdurmaz.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from bellek import constants as C, doctor, index, inject, recall, senkron, session, vault, vcs
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

_YG_PATH = Path(__file__).resolve().parents[1] / "scripts" / "yayin_gizlilik.py"
_yg_spec = importlib.util.spec_from_file_location("yayin_gizlilik_denetim", _YG_PATH)
yg = importlib.util.module_from_spec(_yg_spec)
_yg_spec.loader.exec_module(yg)


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    )


def _lesson(text: str, **kw):
    extra = {"pattern": "eski desen", "why_wrong": "soruna yol açar", **kw.pop("extra", {})}
    return draft(text, kind="lesson", extra=extra, **kw)


class Kural1HalkaAcikYayin(VaultCase):
    """Kural 1: yayın akışı push etmez; gizlilik kontrolü her yayında koşar; yalnız yerel commit/etiket hazırlanır."""

    def _public_repo_with_bare_remote(self) -> tuple[Path, Path]:
        bare = self.tmp / "origin.git"
        repo = self.tmp / "public-bellek"
        bare.mkdir()
        repo.mkdir()
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        _git(repo, "init", "-q")
        _git(repo, "remote", "add", "origin", str(bare))
        (repo / "README.md").write_text("# bellek\n", encoding="utf-8", newline="")
        _git(repo, "add", "README.md")
        _git(repo, "commit", "-qm", "ilk")
        return repo, bare


    def test_publish_gate_blocks_leaks_without_creating_tag_or_pushing(self):
        repo, bare = self._public_repo_with_bare_remote()
        yasak = self.tmp / "yayin-yasak.txt"
        yasak.write_text("ozelsaglayici\n", encoding="utf-8", newline="")
        # Test dosyasının kendisi gizlilik kapısına takılmasın diye parçalı kurulur.
        win_ev = "C:" + "\\Users\\gercekkisi\\proje"
        root_ev = "/" + "root/.ssh/id_rsa"
        gh_tok = "ghp" + "_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4"
        (repo / "sizinti.txt").write_text(
            f"a = {win_ev}\nb = {root_ev}\nc = {gh_tok}\nd = ozelsaglayici\n",
            encoding="utf-8", newline="",
        )
        _git(repo, "add", "sizinti.txt")
        _git(repo, "commit", "-qm", "sizintili")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = yg.main(["--depo", str(repo), "--yasak", str(yasak), "--etiket", "v1.0.0"])
        self.assertEqual(rc, 1)
        txt = out.getvalue()
        self.assertIn("ev dizini yolu", txt)
        self.assertIn("root ev dizini yolu", txt)
        self.assertIn("gizli bilgi deseni (github_token)", txt)
        self.assertIn("yasak liste satırı #1", txt)
        self.assertIn("yayın YAPILMAZ", err.getvalue())
        self.assertEqual(_git(repo, "tag", "-l").stdout.strip(), "", "gizlilik başarısızken etiket oluşmamalı")
        self.assertEqual(
            subprocess.run(["git", "-C", str(bare), "for-each-ref"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", check=True).stdout.strip(),
            "",
        )

    def test_clean_publish_prepares_local_tag_only_and_never_pushes(self):
        repo, bare = self._public_repo_with_bare_remote()
        yasak = self.tmp / "yayin-yasak.txt"
        yasak.write_text("ozelsaglayici\n", encoding="utf-8", newline="")

        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = yg.main(["--depo", str(repo), "--yasak", str(yasak), "--etiket", "v1.0.0"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertIn("GİZLİLİK TEMİZ", out.getvalue())
        self.assertIn("push YAPILMADI", out.getvalue())
        self.assertIn("git push origin", out.getvalue())
        self.assertEqual(_git(repo, "tag", "-l").stdout.strip(), "v1.0.0")
        # Uzak depo hâlâ boş: asla push yapılmadı.
        self.assertEqual(
            subprocess.run(["git", "-C", str(bare), "for-each-ref"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", check=True).stdout.strip(),
            "",
        )


class Kural2BayatKayitVeKullaniciTercihi(VaultCase):
    """Kural 2: çelişen bayat kayıt otomatik süpersede edilir; kullanıcı tercihi/yetki kuralı onay ister."""

    def test_stale_fact_contradicted_by_measured_evidence_is_superseded_automatically(self):
        cfg = self.tmp / "servis.conf"
        cfg.write_text("port=8080\n", encoding="utf-8", newline="")
        (old,) = self.w(draft(
            "Uygulama sunucusu 8080 portunda dinler.",
            kind="fact",
            source={"type": "file", "ref": str(cfg), "quote": "port=8080"},
        ))
        self.assertEqual(old.status, "written")

        # Kaynak dosya değişti -> eski kayıt bayat oldu ve gerçek durumla çelişiyor.
        cfg.write_text("port=9090\n", encoding="utf-8", newline="")
        index.rebuild(self.root, "2026-11-13T10:00:00Z")
        conn = index.connect(self.root)
        try:
            row = conn.execute("SELECT source_status FROM notes_meta WHERE id=?", (old.id,)).fetchone()
            self.assertEqual(row["source_status"], "stale")
        finally:
            conn.close()

        # Ajan ölçülmüş dosya kanıtıyla yeni süpersede kaydı yazar (kullanıcıya sorup beklemeden).
        (new,) = self.w(
            draft(
                "Uygulama sunucusu 9090 portunda dinler.",
                kind="fact",
                authored_by="agent",
                supersedes=[old.id],
                source={"type": "file", "ref": str(cfg), "quote": "port=9090"},
            ),
            now="2026-11-13T10:01:00Z",
        )
        self.assertEqual(new.status, "written", new.reason)
        hits = [h.id for h in recall.search(self.root, "Uygulama sunucusu portu", scope="global",
                                            now="2026-11-13T10:02:00Z", log=False, vector=False).hits]
        self.assertIn(new.id, hits)
        self.assertNotIn(old.id, hits)

    def test_agent_cannot_loosen_user_preference_or_authority_lesson_without_approval(self):
        # Kullanıcı oturumunda doğrulanan tercih ve yetki kuralı gerçek kanca + oturum doğrulamasıyla kaydedilir.
        hook.handle(
            "claude", self.root,
            {"hook_event_name": "UserPromptSubmit", "session_id": "oturum-1",
             "prompt": "Yanıtlar kısa ve Türkçe olsun. Ajan asla git push çalıştırmaz."},
            None, NOW,
        )
        ok_p, why_p = session.verify_user_quote(
            self.root, "Yanıtlar kısa ve Türkçe olsun", "Yanıtlar kısa ve Türkçe olsun.", "oturum-1",
        )
        ok_l, why_l = session.verify_user_quote(
            self.root, "Ajan asla git push çalıştırmaz", "Ajan asla git push çalıştırmaz.", "oturum-1",
        )
        self.assertTrue(ok_p, why_p)
        self.assertTrue(ok_l, why_l)

        (pref, rule) = self.w(
            draft(
                "Yanıtlar kısa ve Türkçe olsun.",
                kind="preference",
                authored_by="user",
                entity="yanit",
                attribute="bicim",
                source={"type": "user", "ref": "session:oturum-1", "quote": "Yanıtlar kısa ve Türkçe olsun"},
                extra={"_user_verified": True},
            ),
            _lesson(
                "Ajan asla git push çalıştırmaz.",
                authored_by="user",
                entity="yetki",
                attribute="push",
                source={"type": "user", "ref": "session:oturum-1", "quote": "Ajan asla git push çalıştırmaz"},
                extra={"_user_verified": True},
            ),
        )
        self.assertEqual((pref.status, rule.status), ("written", "written"))

        # 1) Ajan açık `--supersedes` ile kullanıcı tercihini gevşetmeye çalışır -> RED.
        (r_pref,) = self.w(draft(
            "Yanıtlar uzun ve ayrıntılı olabilir.",
            kind="preference",
            authored_by="agent",
            supersedes=[pref.id],
            source={"type": "tool", "ref": "t:1"},
        ))
        self.assertEqual(r_pref.status, "rejected")
        self.assertIn("user_approval_required", r_pref.reason)

        # 2) Ajan açık `--supersedes` ile kullanıcı yetki kuralını genişletmeye çalışır -> RED.
        (r_rule,) = self.w(_lesson(
            "Ajan gerektiğinde git push çalıştırabilir.",
            authored_by="agent",
            supersedes=[rule.id],
            source={"type": "tool", "ref": "t:2"},
        ))
        self.assertEqual(r_rule.status, "rejected")
        self.assertIn("user_approval_required", r_rule.reason)

        # 3) Ajan `--supersedes` vermeden aynı entity/attribute ile üstüne yazmayı dener -> RED.
        (r_auto,) = self.w(_lesson(
            "Ajan yerel dalları otomatik push edebilir.",
            authored_by="agent",
            entity="yetki",
            attribute="push",
            source={"type": "tool", "ref": "t:3"},
        ))
        self.assertEqual(r_auto.status, "rejected")
        self.assertIn("user_approval_required", r_auto.reason)

        # Özgün kullanıcı kayıtları hâlâ etkin ve kartta görünür.
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("Yanıtlar kısa ve Türkçe olsun.", card.text)
        self.assertIn("Ajan asla git push çalıştırmaz.", card.text)
        self.assertNotIn("otomatik push edebilir", card.text)

        # 4) Kullanıcı yeni tercihi bizzat onaylayıp söyleyince (doğrulanmış user) değişiklik geçer.
        hook.handle(
            "claude", self.root,
            {"hook_event_name": "UserPromptSubmit", "session_id": "oturum-2",
             "prompt": "Bundan sonra yanıtlar ayrıntılı olabilir."},
            None, "2026-11-13T12:00:00Z",
        )
        ok_new, why_new = session.verify_user_quote(
            self.root, "Bundan sonra yanıtlar ayrıntılı olabilir", "Yanıtlar ayrıntılı olabilir.", "oturum-2",
        )
        self.assertTrue(ok_new, why_new)
        (pref2,) = self.w(
            draft(
                "Yanıtlar ayrıntılı olabilir.",
                kind="preference",
                authored_by="user",
                entity="yanit",
                attribute="bicim",
                supersedes=[pref.id],
                source={"type": "user", "ref": "session:oturum-2", "quote": "Bundan sonra yanıtlar ayrıntılı olabilir"},
                extra={"_user_verified": True},
            ),
            now="2026-11-13T12:01:00Z",
        )
        self.assertEqual(pref2.status, "written", pref2.reason)


class Kural3SenkronSessizDurmaz(VaultCase):
    """Kural 3: tekrarlayan senkron hatası taşmada bile kartta ERROR + doctor'da hata; tek kirli dosya senkronu durdurmaz."""

    def test_repeated_sync_failures_show_as_error_in_doctor_and_card_even_under_overflow_and_dikkat_off(self):
        bare = self.tmp / "vault-origin.git"
        bare.mkdir()
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        vcs.init(self.root, NOW)
        senkron.set_remote(self.root, str(bare))
        senkron.otomatik_yaz(self.root, True, "origin")

        # Kartı doldur: Kurallar ve dersler bölümünde en az 6 kayıt taşsın (GOREV.md'deki canlı durum).
        for i in range(45):
            self.w(
                draft(f"Tercih {i}: " + "uzun tercih kuralı " * 8, kind="preference"),
                now=f"2026-01-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )
        for i in range(30):
            self.w(
                _lesson(f"Ders {i}: " + "uzun kural metni " * 8),
                now=f"2026-02-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )

        # Kullanıcı normal dikkat satırını kapatsa dahi senkron ERROR'u bastırılamaz.
        (self.root / "prefs.json").write_text(json.dumps({"dikkat": False}), encoding="utf-8", newline="")

        # 12 saat önce başarı, ardından 4 art arda hata.
        senkron.record(self.root, "2026-11-12T00:00:00Z", res={"ok": True, "push": True})
        for h in (2, 5, 8, 11):
            senkron.record(self.root, f"2026-11-12T{h:02d}:00:00Z", hata="uzak depo erişilemedi (timeout)")

        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("senkron" in e and "başarısız" in e for e in rep["errors"]), rep["errors"])

        card = inject.build_card(self.root, "global", now=NOW)
        self.assertGreaterEqual(card.sections["Kurallar ve dersler"]["omitted"], 6, "kart gerçekten taşmalı")
        self.assertIn("ERROR: vault sync failing", card.text)
        self.assertIn("4 attempts", card.text)
        self.assertIn("timeout", card.text)
        self.assertTrue(card.sync_error.startswith("ERROR: vault sync failing"))
        self.assertLessEqual(len(card.text), C.get("card_budget_chars"))
        b = inject.breakdown(card)
        self.assertEqual(
            b["header"] + b["headings"] + b["prefix"] + b["item_text"] + b["more_lines"] + b["separators"],
            b["total"],
        )
        self.assertEqual(b["total"], len(card.text))

        # Gerçek SessionStart kancası bu ERROR satırını modele iletir.
        with mock.patch.object(senkron, "spawn_auto", return_value={"tetiklendi": False}):
            start = json.loads(hook.handle(
                "claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s-err", "source": "startup"},
                None, NOW,
            ))
        self.assertIn("ERROR: vault sync failing", start["hookSpecificOutput"]["additionalContext"])

    def test_single_uncommitted_guarded_file_does_not_stall_vault_sync(self):
        bare = self.tmp / "vault-sync-origin.git"
        bare.mkdir()
        subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
        vcs.init(self.root, NOW)
        senkron.set_remote(self.root, str(bare))
        senkron.otomatik_yaz(self.root, True, "origin")

        # İlk senkron: uzak depo başlangıç durumunu alır.
        first = senkron.run_auto(self.root, "2026-11-12T10:00:00Z")
        self.assertTrue(first["ok"] and first["push"], first)

        # Yeni bir not yaz VE çalışma ağacında commit edilmemiş korumalı bir dosya bırak (`policy.json`).
        (n,) = self.w(draft("Senkron tek kirli dosya varken durmaz.", kind="fact"), now="2026-11-12T11:00:00Z")
        pol_path = self.root / "policy.json"
        pol_path.write_text(pol_path.read_text(encoding="utf-8") + "\n", encoding="utf-8", newline="")

        res = senkron.run_auto(self.root, "2026-11-12T11:05:00Z")
        self.assertTrue(res["ok"], res)
        self.assertTrue(res["push"], res)
        self.assertIn("policy.json", res.get("commit_disi", []), res)
        self.assertIsNone(senkron.kritik(self.root, "2026-11-12T11:06:00Z"))

        # Uzak depoyu klonlayıp yeni notun gerçekten ulaştığını doğrula.
        clone = self.tmp / "verify-clone"
        subprocess.run(["git", "clone", "-q", str(bare), str(clone)], check=True)
        self.assertTrue((clone / n.path).is_file(), "yeni not uzak depoya ulaşmalıydı")


if __name__ == "__main__":
    unittest.main()


class DoktorFailopenPenceresi(VaultCase):
    """Eski (7 günden önceki) fail-open olayı kalıcı uyarı üretmez; yeni olay yerini göstererek uyarır."""

    def _doctor_warnings(self, now):
        return doctor.check(self.root, now)["warnings"]

    def test_old_failopen_does_not_warn_but_recent_does(self):
        from bellek import audit
        audit.count(self.root, "2026-12-02T23:11:06Z", "failopen_total", where="night:llm", error="ValueError")
        w = [x for x in self._doctor_warnings("2026-12-10T12:00:00Z") if "fail-open" in x]
        self.assertEqual(w, [])
        w = [x for x in self._doctor_warnings("2026-12-05T12:00:00Z") if "fail-open" in x]
        self.assertEqual(len(w), 1)
        self.assertIn("night:llm", w[0])
