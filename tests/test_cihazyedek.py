"""Cihaz yedeği (S-132, S-134): cihaz parçaları kasada düz dosya, bağlı projelerin gönderilmemiş işi, bilgi listesi."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazyedek as cy
from bellek import vault

POSIX = os.name != "nt"


def _git(cwd, *a):
    subprocess.run(["git", "-C", str(cwd), *a], check=True, capture_output=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"})


class _Ev(unittest.TestCase):
    """Sahte ev: kasa, cihaz parçaları, iki bağlı ve bir bağsız proje."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-cy-test-"))
        self.home = self.tmp / "ev"
        self.home.mkdir()
        env = {k: v for k, v in os.environ.items()
               if k not in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "BELLEK_CIHAZ")}
        env["HOME"] = env["USERPROFILE"] = str(self.home)
        self.envp = mock.patch.dict(os.environ, env, clear=True)
        self.envp.start()
        self.root = vault.init_vault(self.home / "bellek-vault")
        h, c = self.home, self.home / ".config"
        self.pdir = h / "bellek-projects"
        self.remotes = self.tmp / "uzak"
        for n in ("motor-klonu", "ek-paket", "baska"):
            bare = self.remotes / f"{n}.git"
            bare.mkdir(parents=True)
            _git(bare, "init", "-q", "--bare")
            p = self.pdir / n
            p.mkdir(parents=True)
            _git(p, "init", "-q")
            (p / "README").write_text(n, encoding="utf-8", newline="")
            _git(p, "add", ".")
            _git(p, "commit", "-qm", "ilk")
            _git(p, "remote", "add", "origin", bare.as_uri())
            _git(p, "push", "-q", "origin", "HEAD")
        m = self.pdir / "motor-klonu"
        (m / "yerel.txt").write_text("yerel", encoding="utf-8", newline="")
        _git(m, "add", "yerel.txt")
        _git(m, "commit", "-qm", "gonderilmemis")
        (m / "README").write_text("degisti", encoding="utf-8", newline="")
        (m / "taslak.txt").write_text("taslak", encoding="utf-8", newline="")
        _git(self.pdir / "baska", "remote", "set-url", "origin", "https://ad:GIZLIUZAK99@example.invalid/x/baska.git")
        (self.root / ".bellek" / "motor").mkdir(parents=True, exist_ok=True)
        (self.root / ".bellek" / "motor" / "SOURCE").write_text(str(m), encoding="utf-8", newline="")
        files = {
            c / "bellek" / "cihaz.json": json.dumps({"id": "c-aaaaaaaa", "ad": "deneme"}),
            c / "bellek" / "llm.key": "SAHTE-LLM-DEGERI",
            c / "telegram-yonlendirici" / "ayar.json": '{"token": "SAHTE-TELEGRAM-DEGERI"}',
            h / ".local" / "state" / "telegram-yonlendirici" / "kuyruk.json": "{}",
            h / ".local" / "share" / "telegram-yonlendirici" / "stt" / "model.bin": "x" * 10,
            h / ".local" / "share" / "opencode" / "mcp-auth.json": '{"gmail": "SAHTE-OAUTH"}',
            h / ".claude.json": json.dumps({"numStartups": 3, "mcpServers": {"masaustu": {"command": "a"}}}),
            c / "opencode" / "opencode.json": json.dumps({"mcp": {"gmail": {"type": "remote"}}}),
            h / ".claude" / "skills" / "pdf" / "SKILL.md": "# pdf",
            h / ".claude" / "skills" / "bellek" / "SKILL.md": "# motorun kendi skill'i",
            c / "systemd" / "user" / "telegram-yonlendirici.service":
                f"[Service]\nWorkingDirectory={self.pdir}/ek-paket/paketler/x\n",
            c / "bellek" / "telegram.env": "TOKEN=ghp_" + "A1b2C3d4" * 5 + "\n",
        }
        for p, t in files.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(t, encoding="utf-8", newline="")
        if POSIX:
            os.chmod(c / "bellek" / "llm.key", 0o600)

    def tearDown(self):
        self.envp.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ac(self) -> None:
        (self.root / cy.DIZIN).mkdir(exist_ok=True)

    def agac(self, root=None) -> Path:
        return cy.kok(root or self.root) / cy._cihaz_id(root or self.root)[0] / cy.AGAC


class Toplama(_Ev):
    def test_collects_device_parts_and_skips_rebuildables(self):
        t = cy.topla(self.root)
        arcs = set(t["uyeler"])
        for want in ("ev/.config/bellek/cihaz.json", "ev/.config/bellek/llm.key",
                     "ev/.config/telegram-yonlendirici/ayar.json",
                     "ev/.local/state/telegram-yonlendirici/kuyruk.json",
                     "ev/.local/share/opencode/mcp-auth.json", "ev/.claude/skills/pdf/SKILL.md",
                     "ev/.config/systemd/user/telegram-yonlendirici.service", "mcp/claude.json", "mcp/opencode.json"):
            self.assertIn(want, arcs)
        self.assertFalse(any("/stt/" in a for a in arcs), "yeniden kurulan model pakete girmemeli")
        self.assertNotIn("ev/.claude/skills/bellek/SKILL.md", arcs)
        mcp = json.loads(t["uyeler"]["mcp/claude.json"][0])
        self.assertEqual(mcp, {"mcpServers": {"masaustu": {"command": "a"}}}, "yalnız MCP bölümü alınır")

    def test_vault_tied_projects_and_info_list(self):
        t = cy.topla(self.root)
        self.assertEqual(t["icerik"]["bagli_projeler"], ["ek-paket", "motor-klonu"])
        arcs = set(t["uyeler"])
        self.assertIn("proje/motor-klonu/is.bundle", arcs)
        self.assertIn("proje/motor-klonu/degisiklik.diff", arcs)
        self.assertIn("proje/motor-klonu/izlenmeyen/taslak.txt", arcs)
        self.assertFalse(any(a.startswith("proje/baska/") for a in arcs), "bağsız proje içeriği pakete girmez")
        baska = next(p for p in t["projeler"] if p["ad"] == "baska")
        self.assertFalse(baska["bagli"])
        self.assertEqual(baska["uzak"], "https://example.invalid/x/baska.git", "uzak adresinden belirteç ayıklanır")

    def test_logs_and_mcp_entries_do_not_tie_a_project(self):
        # 0.83.0: Telegram günlüğü ve Claude'un proje başı MCP kayıtları her projenin yolunu anıyordu
        kuyruk = self.home / ".local" / "state" / "telegram-yonlendirici" / "kuyruk.json"
        kuyruk.write_text(json.dumps({"mesaj": f"cd {self.pdir}/baska ve bak"}), encoding="utf-8", newline="")
        (self.home / ".claude.json").write_text(json.dumps({"mcpServers": {"a": {"command": "a"}}, "projects": {
            str(self.pdir / "baska"): {"mcpServers": {"b": {"command": "b"}}}}}), encoding="utf-8", newline="")
        self.assertEqual(cy.topla(self.root)["icerik"]["bagli_projeler"], ["ek-paket", "motor-klonu"])

    def test_oversized_tied_project_stays_in_the_list_only(self):
        with mock.patch.object(cy, "PROJE_SINIR", 10):
            t = cy.topla(self.root)
        self.assertFalse(any(a.startswith("proje/motor-klonu/") for a in t["uyeler"]))
        self.assertTrue(any("bağlı proje çok büyük" in x["neden"] for x in t["icerik"]["atlanan"]))
        m = next(p for p in t["projeler"] if p["ad"] == "motor-klonu")
        self.assertTrue(m["bagli"])
        self.assertIn("çok büyük", m["not"])

    def test_user_list_adds_a_tied_project(self):
        (self.root / cy.DIZIN).mkdir(exist_ok=True)
        (self.root / cy.BAGLI_LISTE).write_text("baska  # elle\nolmayan\n", encoding="utf-8", newline="")
        self.assertIn("baska", cy.topla(self.root)["icerik"]["bagli_projeler"])

    def test_guest_untitled_and_switched_off_skip(self):
        with mock.patch.dict(os.environ, {"BELLEK_CIHAZ": "duet-web"}):
            self.assertIn("misafir", cy.otomatik(self.root, "2026-12-12T10:00:00Z")["atlandi"])
        with mock.patch.dict(os.environ, {"BELLEK_CIHAZ_YEDEK": "0"}):
            self.assertIn("kapalı", cy.otomatik(self.root, "2026-12-12T10:00:00Z")["atlandi"])
        (self.home / ".config" / "bellek" / "cihaz.json").unlink()
        cy.durum_dosyasi().unlink(missing_ok=True)
        self.assertIn("tanıtılmamış", cy.otomatik(self.root, "2026-12-12T11:00:00Z")["atlandi"])
        self.assertFalse((self.root / cy.DIZIN).exists(), "kasaya cihaz klasörü açılmaz")

    def test_registry_marks_guest_device(self):
        from bellek import cihaz
        cid = cihaz.kimlik()["id"]
        (self.root / "cihazlar").mkdir(exist_ok=True)
        (self.root / "cihazlar" / f"{cid}.json").write_text(
            json.dumps({"id": cid, "ad": "duet-web", "misafir": True, "rol": "misafir"}),
            encoding="utf-8", newline="")
        self.ac()
        self.assertIn("misafir", cy.al(self.root)["atlandi"])
        with self.assertRaises(cy.MisafirCihaz):
            cy.misafir_engeli(self.root, "geri yükleme")
        (self.root / "cihazlar" / f"{cid}.json").write_text(
            json.dumps({"id": cid, "ad": "laptop", "misafir": False}), encoding="utf-8", newline="")
        cy.misafir_engeli(self.root, "geri yükleme")


class GidisDonus(_Ev):
    def test_plain_tree_written_once_and_kept_in_step(self):
        r = cy.al(self.root)
        self.assertTrue(r["degisti"])
        d = self.agac()
        llm = d / "ev/.config/bellek/llm.key"
        self.assertEqual(llm.read_bytes(), b"SAHTE-LLM-DEGERI", "parça kasada düz durur")
        if POSIX:
            self.assertEqual(llm.stat().st_mode & 0o777, 0o600)
        kip = json.loads((d.parent / cy.KIPLER).read_text(encoding="utf-8"))
        if POSIX:
            self.assertEqual(kip["ev/.config/bellek/llm.key"], 0o600)
        once = llm.stat().st_mtime_ns
        self.assertEqual(cy.al(self.root)["yazilan"], [], "değişmeyen içerik yeniden yazılmaz")
        self.assertEqual(llm.stat().st_mtime_ns, once)
        (self.home / ".config" / "bellek" / "llm.key").unlink()
        r = cy.al(self.root)
        self.assertIn(f"{cy.DIZIN}/{d.parent.name}/{cy.AGAC}/ev/.config/bellek/llm.key", r["yazilan"])
        self.assertFalse(llm.exists(), "kaynaktan silinen parça kasadan da silinir")
        self.assertTrue((d.parent / cy.ICERIK).is_file() and (d.parent / cy.PROJELER).is_file())
        baska = json.loads((d.parent / cy.PROJELER).read_text(encoding="utf-8"))
        self.assertNotIn("GIZLIUZAK99", json.dumps(baska), "uzak adresinden belirteç ayıklanır")

    def test_backup_restore_roundtrip_into_empty_home(self):
        cy.al(self.root)
        # yeni cihaz: yalnız kasanın klonu (git kipleri tutmaz: dosyalar 0644 gelir)
        ev2 = self.tmp / "ev2"
        shutil.copytree(self.root, ev2 / "bellek-vault")
        if POSIX:
            for f in (ev2 / "bellek-vault" / cy.DIZIN).rglob("*"):
                if f.is_file():
                    os.chmod(f, 0o644)
        with mock.patch.dict(os.environ, {"HOME": str(ev2), "USERPROFILE": str(ev2)}):
            root2 = ev2 / "bellek-vault"
            res = cy.geri(root2, cid="c-aaaaaaaa" if "c-aaaaaaaa" in cy.cihazlar(root2) else None)
            self.assertEqual(res["atlanan"], [])
            if POSIX:
                self.assertFalse([f for f in (root2 / cy.DIZIN).rglob("*")
                                  if f.is_file() and f.stat().st_mode & 0o077], "kasadaki kopya 0600'e çekilir")
            for rel in (".config/bellek/cihaz.json", ".config/bellek/llm.key", ".config/bellek/telegram.env",
                        ".config/telegram-yonlendirici/ayar.json", ".claude/skills/pdf/SKILL.md"):
                self.assertEqual((ev2 / rel).read_bytes(), (self.home / rel).read_bytes(), rel)
            if POSIX:
                self.assertEqual((ev2 / ".config/bellek/llm.key").stat().st_mode & 0o777, 0o600)
            self.assertEqual(json.loads((ev2 / ".claude.json").read_text(encoding="utf-8"))["mcpServers"], {"masaustu": {"command": "a"}})
            m2 = ev2 / "bellek-projects" / "motor-klonu"
            self.assertEqual((m2 / "yerel.txt").read_text(encoding="utf-8"), "yerel", "gönderilmemiş commit geri gelir")
            self.assertEqual((m2 / "README").read_text(encoding="utf-8"), "degisti", "commit edilmemiş değişiklik geri gelir")
            self.assertEqual((m2 / "taslak.txt").read_text(encoding="utf-8"), "taslak")
            self.assertFalse((ev2 / "bellek-projects" / "baska").exists(), "bağsız proje klonlanmaz")

    def test_setup_restores_only_on_a_fresh_clone(self):
        cy.al(self.root)
        cid = cy.cihazlar(self.root)[0]
        ev2 = self.tmp / "ev2"
        shutil.copytree(self.root, ev2 / "bellek-vault")
        with mock.patch.dict(os.environ, {"HOME": str(ev2), "USERPROFILE": str(ev2)}):
            root2 = ev2 / "bellek-vault"
            res = cy.kurulumda_geri(root2, tanitildi=False)
            self.assertEqual(res["cihaz"], cid)
            self.assertEqual((ev2 / ".config/bellek/llm.key").read_bytes(), b"SAHTE-LLM-DEGERI")
            (ev2 / ".config/bellek/llm.key").unlink()
            self.assertTrue(cy.kurulumda_geri(root2, tanitildi=True).get("sessiz"),
                            "kurulu cihazda silinen parça kendiliğinden geri gelmez")
            self.assertFalse((ev2 / ".config/bellek/llm.key").exists())
            self.assertEqual(cy.kurulumda_geri(root2, tanitildi=True, secim=cid)["cihaz"], cid)
            self.assertTrue((ev2 / ".config/bellek/llm.key").exists())
            (root2 / cy.DIZIN / "c-bbbbbbbb" / cy.AGAC).mkdir(parents=True)
            self.assertIn("birden çok", cy.kurulumda_geri(root2, tanitildi=False)["atlandi"])
            with mock.patch.dict(os.environ, {"BELLEK_CIHAZ": "duet-web"}):
                self.assertIn("misafir", cy.kurulumda_geri(root2, tanitildi=False, secim=cid)["atlandi"])

    def test_restore_keeps_a_different_existing_file_unless_ustune(self):
        cy.al(self.root)
        f = self.home / ".config" / "telegram-yonlendirici" / "ayar.json"
        f.write_text("yerel", encoding="utf-8", newline="")
        res = cy.geri(self.root)
        self.assertIn("~/.config/telegram-yonlendirici/ayar.json", res["atlanan"])
        self.assertEqual(f.read_text(encoding="utf-8"), "yerel")
        cy.geri(self.root, ustune=True)
        self.assertIn("SAHTE-TELEGRAM-DEGERI", f.read_text(encoding="utf-8"))
        self.assertTrue(list(f.parent.glob("ayar.json.bak.cihaz-yedek-*")), "eskisi yedeklenir")
        idf = self.home / ".config" / "bellek" / "cihaz.json"
        idf.write_text(json.dumps({"id": "c-bbbbbbbb"}), encoding="utf-8", newline="")
        res = cy.geri(self.root, cid=cy.cihazlar(self.root)[0], ustune=True)
        self.assertIn("c-bbbbbbbb", idf.read_text(encoding="utf-8"), "ikinci cihaz kendi kimliğini korur")
        self.assertTrue(any("kimliği var, korundu" in x for x in res["diger"]))
        cy.al(self.root)
        self.assertFalse(list(self.agac().rglob("*.bak.cihaz-yedek-*")), "geri yüklemenin yedeği kasaya girmez")

    def test_sync_collects_without_any_command(self):
        self.assertTrue(cy.otomatik(self.root, "2026-12-12T10:00:00Z")["yazilan"], "ilk senkron kendiliğinden toplar")
        (self.home / ".config" / "telegram-yonlendirici" / "ayar.json").write_text("{}", encoding="utf-8", newline="")
        self.assertIn("atlandi", cy.otomatik(self.root, "2026-12-12T10:10:00Z"), "30 dakika dolmadan denemez")
        r = cy.otomatik(self.root, "2026-12-12T10:45:00Z")
        self.assertTrue(r["yazilan"])
        self.assertEqual((self.agac() / "ev/.config/telegram-yonlendirici/ayar.json").read_bytes(), b"{}")


class SirTaramasi(_Ev):
    """S-134: cihaz-yedek/ kasada bilerek düz; kasanın geri kalanı ve başka depolar eskisi gibi taranır."""

    def test_commit_and_push_scan_skip_only_the_device_folder_in_a_vault(self):
        from bellek import cli, gizlilik, vcs
        self.assertTrue((self.root / ".bellek-vault").is_file())
        env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        with mock.patch.dict(os.environ, env):
            vcs.init(self.root, "2026-12-12T10:00:00Z")
            self._cli_al(cli)
        r = subprocess.run(["git", "-C", str(self.root), "status", "--porcelain", "--", cy.DIZIN],
                           capture_output=True, text=True, check=True)
        self.assertTrue(subprocess.run(["git", "-C", str(self.root), "ls-files", cy.DIZIN],
                                       capture_output=True, text=True, check=True).stdout.strip())
        self.assertEqual(r.stdout.strip(), "", "cihaz klasörü commit'e girdi")
        rep = gizlilik.push_check(self.root)
        self.assertEqual(rep["secrets"], [], rep["secrets"])
        self.assertTrue(rep["ok"], rep)
        self.assertGreater(rep["sir_serbest"]["nesne"], 0)
        # aynı belirteç kasanın başka yerinde: yakalanır
        sizan = self.root / "notlar-disi.txt"
        sizan.write_text("TOKEN=ghp_" + "A1b2C3d4" * 5 + "\n", encoding="utf-8", newline="")
        self.assertTrue(vcs.secret_suspects(self.root), "kasanın geri kalanı taranmaya devam eder")

    def _cli_al(self, cli):
        with mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            cli._cihaz_yedek_oto(self.root)  # `bellek sync` öncesi adım
        self.assertEqual(err.getvalue(), "")

    def test_outside_a_vault_the_folder_is_scanned(self):
        from bellek import gizlilik, vcs
        d = self.tmp / "baska-depo"
        (d / cy.DIZIN).mkdir(parents=True)
        _git(d, "init", "-q")
        (d / cy.DIZIN / "x.env").write_text("TOKEN=ghp_" + "A1b2C3d4" * 5 + "\n", encoding="utf-8", newline="")
        self.assertTrue(vcs.secret_suspects(d))
        _git(d, "add", "-A")
        _git(d, "commit", "-qm", "x")
        self.assertTrue(gizlilik.push_check(d)["secrets"])


class Cli(unittest.TestCase):
    def test_there_is_no_separate_command(self):
        from bellek import cli
        for eski in ("cihaz-yedek", "cihaz-yedek al"):
            with mock.patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
                cli.main(eski.split())
        self.assertFalse(hasattr(cli, "cmd_cihaz_yedek"))

    def test_strip_credentials(self):
        self.assertEqual(cy.temiz_uzak("https://u:t@github.com/a/b.git"), "https://github.com/a/b.git")
        self.assertEqual(cy.temiz_uzak("git@github.com:a/b.git"), "git@github.com:a/b.git")


if __name__ == "__main__":
    unittest.main()


class PaketSecenekEnjeksiyonu(unittest.TestCase):
    """Kasadaki paket başka cihazdan gelir: uzak adresi ya da dal `-` ile başlarsa git'e seçenek olarak geçmez."""

    def test_tire_ile_baslayan_uzak_ya_da_dal_klonlanmaz(self):
        from bellek import cihazyedek
        td = Path(tempfile.mkdtemp(prefix="bellek-cy-enj-"))
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        for bilgi in ({"uzak": f"--upload-pack=touch {td / 'X'}; git-upload-pack"},
                      {"uzak": "https://ornek.invalid/a.git", "dal": "--orphan=x"}):
            with self.subTest(bilgi), mock.patch.object(cihazyedek.subprocess, "run") as run:
                sat = cihazyedek._proje_geri("p", {}, bilgi, td / "projeler", False)
                self.assertFalse(run.called, "git klonu çağrılmamalı")
                self.assertIn("geçersiz", " ".join(sat))
        self.assertFalse((td / "X").exists())

    @unittest.skipUnless(POSIX, "sembolik bağlantı")
    def test_izlenmeyen_dosya_baglanti_ile_proje_disina_yazilmaz(self):
        from bellek import cihazyedek
        td = Path(tempfile.mkdtemp(prefix="bellek-cy-bag-"))
        self.addCleanup(shutil.rmtree, td, ignore_errors=True)
        hedef, dis = td / "projeler" / "p", td / "dis"
        hedef.mkdir(parents=True)
        dis.mkdir()
        (hedef / ".git").mkdir()
        os.symlink(dis, hedef / "bag")
        sat = cihazyedek._proje_geri("p", {"izlenmeyen/bag/anahtar": b"x"}, {}, td / "projeler", False)
        self.assertFalse((dis / "anahtar").exists(), sat)
        self.assertIn("dışını", " ".join(sat))
