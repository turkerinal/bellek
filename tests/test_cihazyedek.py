"""Cihaz yedeği (S-132): kasada şifreli cihaz paketi, bağlı projelerin gönderilmemiş işi, bilgi listesi."""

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
from bellek import sifre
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
            cy.kimlik_onbellek(): "ONBELLEKTEKI-ANAHTAR",
        }
        for p, t in files.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(t, encoding="utf-8", newline="")
        if POSIX:
            os.chmod(c / "bellek" / "llm.key", 0o600)

    def tearDown(self):
        self.envp.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def kimlik(self) -> tuple[bytes, str]:
        gizli, acik = sifre.anahtar_cifti()
        kimlik, alici = sifre.gizli_metni(gizli), sifre.alici_metni(acik)
        (self.root / cy.DIZIN).mkdir(exist_ok=True)
        (self.root / cy.ALICI).write_text(f"# acik\n{alici}\n", encoding="utf-8", newline="")
        return kimlik, alici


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
        self.assertNotIn("ev/.config/bellek/" + cy.KIMLIK_ONBELLEK, arcs, "gizli anahtar kendi paketine girmemeli")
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

    def test_user_list_adds_a_tied_project(self):
        (self.root / cy.DIZIN).mkdir(exist_ok=True)
        (self.root / cy.BAGLI_LISTE).write_text("baska  # elle\nolmayan\n", encoding="utf-8", newline="")
        self.assertIn("baska", cy.topla(self.root)["icerik"]["bagli_projeler"])

    def test_digest_tracks_content_and_recipient(self):
        u = cy.topla(self.root)["uyeler"]
        a = cy.ozet(u, "age1" + "q" * 58)
        self.assertEqual(a, cy.ozet(cy.topla(self.root)["uyeler"], "age1" + "q" * 58))
        self.assertNotEqual(a, cy.ozet(u, "age1" + "p" * 58))
        (self.home / ".config" / "telegram-yonlendirici" / "ayar.json").write_text("{}", encoding="utf-8", newline="")
        self.assertNotEqual(a, cy.ozet(cy.topla(self.root)["uyeler"], "age1" + "q" * 58))

    def test_guest_and_unset_vault_skip(self):
        self.assertIn("atlandi", cy.al(self.root))  # açık anahtar yok
        with mock.patch.dict(os.environ, {"BELLEK_CIHAZ": "duet-web"}):
            self.assertIn("misafir", cy.al(self.root)["atlandi"])

    def test_registry_marks_guest_device(self):
        from bellek import cihaz
        cid = cihaz.kimlik()["id"]
        (self.root / "cihazlar").mkdir(exist_ok=True)
        (self.root / "cihazlar" / f"{cid}.json").write_text(
            json.dumps({"id": cid, "ad": "duet-web", "misafir": True, "rol": "misafir"}),
            encoding="utf-8", newline="")
        (self.root / cy.DIZIN).mkdir(exist_ok=True)
        (self.root / cy.ALICI).write_text("age1" + "q" * 58 + "\n", encoding="utf-8", newline="")
        self.assertIn("misafir", cy.al(self.root)["atlandi"])
        with self.assertRaises(cy.MisafirCihaz):
            cy.misafir_engeli(self.root, "geri yükleme")
        (self.root / "cihazlar" / f"{cid}.json").write_text(
            json.dumps({"id": cid, "ad": "laptop", "misafir": False}), encoding="utf-8", newline="")
        cy.misafir_engeli(self.root, "geri yükleme")


class GidisDonus(_Ev):
    def test_backup_restore_roundtrip_into_empty_home(self):
        kimlik, alici = self.kimlik()
        r = cy.al(self.root)
        self.assertTrue(r["degisti"])
        self.assertEqual(cy.al(self.root)["yazilan"], [], "değişmeyen içerik yeniden şifrelenmez")
        for p in (self.root / cy.DIZIN).rglob("*"):
            if p.is_file():
                b = p.read_bytes()
                for s in (b"SAHTE-LLM-DEGERI", b"SAHTE-TELEGRAM-DEGERI", b"SAHTE-OAUTH", b"GIZLIUZAK99"):
                    self.assertNotIn(s, b, f"{p.name} düz sır taşıyor")
        # yeni cihaz: yalnız kasa
        ev2 = self.tmp / "ev2"
        shutil.copytree(self.root, ev2 / "bellek-vault")
        with mock.patch.dict(os.environ, {"HOME": str(ev2), "USERPROFILE": str(ev2)}):
            root2 = ev2 / "bellek-vault"
            res = cy.geri(root2, kimlik)
            self.assertEqual(res["atlanan"], [])
            for rel in (".config/bellek/cihaz.json", ".config/bellek/llm.key",
                        ".config/telegram-yonlendirici/ayar.json", ".claude/skills/pdf/SKILL.md"):
                self.assertEqual((ev2 / rel).read_bytes(), (self.home / rel).read_bytes(), rel)
            if POSIX:
                self.assertEqual((ev2 / ".config/bellek/llm.key").stat().st_mode & 0o777, 0o600)
            self.assertFalse((ev2 / ".config/bellek" / cy.KIMLIK_ONBELLEK).exists())
            self.assertEqual(json.loads((ev2 / ".claude.json").read_text(encoding="utf-8"))["mcpServers"], {"masaustu": {"command": "a"}})
            m2 = ev2 / "bellek-projects" / "motor-klonu"
            self.assertEqual((m2 / "yerel.txt").read_text(encoding="utf-8"), "yerel", "gönderilmemiş commit geri gelir")
            self.assertEqual((m2 / "README").read_text(encoding="utf-8"), "degisti", "commit edilmemiş değişiklik geri gelir")
            self.assertEqual((m2 / "taslak.txt").read_text(encoding="utf-8"), "taslak")
            self.assertFalse((ev2 / "bellek-projects" / "baska").exists(), "bağsız proje klonlanmaz")

    def test_restore_keeps_a_different_existing_file_unless_ustune(self):
        kimlik, _ = self.kimlik()
        cy.al(self.root)
        f = self.home / ".config" / "telegram-yonlendirici" / "ayar.json"
        f.write_text("yerel", encoding="utf-8", newline="")
        res = cy.geri(self.root, kimlik)
        self.assertIn("~/.config/telegram-yonlendirici/ayar.json", res["atlanan"])
        self.assertEqual(f.read_text(encoding="utf-8"), "yerel")
        cy.geri(self.root, kimlik, ustune=True)
        self.assertIn("SAHTE-TELEGRAM-DEGERI", f.read_text(encoding="utf-8"))
        self.assertTrue(list(f.parent.glob("ayar.json.bak.cihaz-yedek-*")), "eskisi yedeklenir")

    def test_wrong_key_does_not_open(self):
        self.kimlik()
        cy.al(self.root)
        baska = sifre.gizli_metni(sifre.anahtar_cifti()[0])
        with self.assertRaises(cy.YedekHata):
            cy.geri(self.root, baska, kuru=True)

    def test_passphrase_key_opens_only_with_the_right_passphrase(self):
        res = cy.anahtar_olustur(self.root, "dogru-parola-uzun")
        self.assertEqual(cy.alici_oku(self.root), res["alici"])
        self.assertNotIn(b"dogru-parola-uzun", (self.root / cy.ANAHTAR).read_bytes())
        cy.al(self.root)
        cy.kimlik_onbellek().unlink(missing_ok=True)  # bu cihazda saklı anahtar yok: parola sorulur
        kimlik, kaynak = cy.kimlik_bul(self.root, parola=lambda: "dogru-parola-uzun")
        self.assertEqual(kaynak, "kasadaki parolalı anahtar")
        self.assertTrue(cy.paket_ac(self.root, cy._cihaz_id(self.root)[0], kimlik))
        with self.assertRaisesRegex(cy.YedekHata, "parola yanlış"):
            cy.kimlik_bul(self.root, parola=lambda: "yanlis-parola-uzun")
        with self.assertRaises(cy.YedekHata):
            cy.anahtar_olustur(self.root, "baska-parola-uzun")

    def test_windows_line_endings_still_open(self):
        cy.anahtar_olustur(self.root, "dogru-parola-uzun")
        cy.al(self.root)
        for rel in (cy.ALICI, cy.ANAHTAR):
            f = self.root / rel
            f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
        self.assertTrue(cy.alici_oku(self.root))
        cy.kimlik_onbellek().unlink(missing_ok=True)
        kimlik, _ = cy.kimlik_bul(self.root, parola=lambda: "dogru-parola-uzun")
        self.assertTrue(cy.paket_ac(self.root, cy._cihaz_id(self.root)[0], kimlik.replace(b"\n", b"\r\n")))


class Cli(unittest.TestCase):
    def test_key_creation_refuses_without_a_human_terminal(self):
        from bellek import cli
        tmp = Path(tempfile.mkdtemp(prefix="bellek-cy-cli-"))
        try:
            root = vault.init_vault(tmp / "v")
            with mock.patch.object(cli, "_interactive_human", return_value=False), \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(cli.main(["cihaz-yedek", "anahtar", "--vault", str(root)]), 2)
            self.assertIn("kendi terminalinde", err.getvalue())
            self.assertFalse((root / cy.ANAHTAR).exists())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_key_creation_in_a_human_terminal_then_dene(self):
        from bellek import cli
        tmp = Path(tempfile.mkdtemp(prefix="bellek-cy-cli-"))
        env = {k: v for k, v in os.environ.items()
               if k not in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "BELLEK_CIHAZ")}
        env.update(HOME=str(tmp), USERPROFILE=str(tmp))
        try:
            with mock.patch.dict(os.environ, env, clear=True):
                root = vault.init_vault(tmp / "v")
                girdiler = iter(["kisa", "dogru-parola-uzun", "dogru-parola-uzun"])
                with mock.patch.object(cli, "_interactive_human", return_value=True), \
                        mock.patch("getpass.getpass", side_effect=lambda *_a, **_k: next(girdiler)), \
                        mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(cli.main(["cihaz-yedek", "anahtar", "--vault", str(root)]), 0)
                self.assertIn("En az", out.getvalue())
                self.assertTrue((root / cy.ANAHTAR).is_file())
                with mock.patch("getpass.getpass", return_value="dogru-parola-uzun"), \
                        mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                    self.assertEqual(cli.main(["cihaz-yedek", "dene", "--vault", str(root)]), 0)
                self.assertIn("parola ve anahtar doğru", out.getvalue())
                with mock.patch("getpass.getpass", return_value="yanlis-parola-uzun"), \
                        mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                    self.assertEqual(cli.main(["cihaz-yedek", "dene", "--vault", str(root)]), 1)
                self.assertIn("parola yanlış", err.getvalue())
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_generated_passphrase_must_be_typed_back(self):
        from bellek import cli
        girdiler = iter(["", "yanlis", "", "aaaaa-bbbbb-ccccc-ddddd-eeeee"])
        with mock.patch.object(cli, "_cy_parola_uret", return_value="aaaaa-bbbbb-ccccc-ddddd-eeeee"), \
                mock.patch("getpass.getpass", side_effect=lambda *_a, **_k: next(girdiler)), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(cli._cy_parola_yeni(), "aaaaa-bbbbb-ccccc-ddddd-eeeee")
        self.assertIn("Eşleşmedi", out.getvalue())
        self.assertEqual(len(cli._cy_parola_uret()), 29)

    def test_strip_credentials(self):
        self.assertEqual(cy.temiz_uzak("https://u:t@github.com/a/b.git"), "https://github.com/a/b.git")
        self.assertEqual(cy.temiz_uzak("git@github.com:a/b.git"), "git@github.com:a/b.git")


if __name__ == "__main__":
    unittest.main()
