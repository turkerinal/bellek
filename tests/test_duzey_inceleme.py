"""S-144 bağımsız incelemesinin bulguları (B1-B8): her biri düzeltmeden önce başarısızdı. Ağ, root ve gerçek PIN yok."""

from __future__ import annotations

import contextlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, duzey, githubyaz, iste, pin, pinkok, pushgate, shellgate, yetki
from bellek.githubyaz import GithubYazError
from bellek.hosts import bridgegate

from .test_iste import D, O, P, Ortam, _git
from .uzak_ortam import pin_kur


class Duzenek(Ortam):
    """Ortam + geçici dizin ayrıcalığı kapalı (testin kendisi /tmp altında) + yalıtılmış ev dizini."""

    def setUp(self):
        super().setUp()
        self.ev = self.d / "ev"
        for m in (mock.patch.dict(os.environ, {"HOME": str(self.ev), "USERPROFILE": str(self.ev)}), 
                  mock.patch.object(shellgate, "_FX_TMP", ("/gecici",)), mock.patch.object(shellgate, "tempfile_dir", lambda: "/gecici")):
            m.start()
            self.addCleanup(m.stop)
        (self.ev / "X" / "a").mkdir(parents=True)
        (self.ev / "X" / "b").mkdir()

    def duzey(self, betik, cwd=None):
        return duzey.degerlendir(betik, str(cwd or self.repo), self.root, bridgegate.check)

    def bekle(self, beklenen, *betikler, cwd=None):
        for b in betikler:
            k = self.duzey(b, cwd)
            self.assertEqual(k.duzey, beklenen, f"{b}\n{k.nedenler} {k.yasak}")


class TestKasaSecimi(Duzenek):
    """B1: `iste`nin kasası başlatıcının kasasıdır; `--vault`, `BELLEK_VAULT` ve çalışma dizini onu değiştiremez."""

    def kos(self, *secenek, ortam=None, cwd=None):
        motor = self.root / ".bellek" / "motor" / "bellek"
        cagri = []
        with mock.patch.object(cli, "__file__", str(motor / "cli.py")), \
                mock.patch.object(iste, "calistir", side_effect=lambda *a, **k: cagri.append(a[2]) or 0), \
                mock.patch.dict(os.environ, ortam or {}), contextlib.redirect_stderr(io.StringIO()) as hata:
            eski = os.getcwd()
            os.chdir(cwd or self.repo)
            try:
                rc = cli.main(["iste", *secenek, "--neden", "x", "--", "true"])
            finally:
                os.chdir(eski)
        return rc, cagri, hata.getvalue()

    def test_baska_kasa_kabul_edilmez(self):
        sahte = self.d / "sahte"
        shutil.copytree(self.root, sahte)
        os.environ.pop("BELLEK_VAULT", None)
        rc, cagri, _ = self.kos(cwd=sahte)
        self.assertEqual((rc, cagri), (0, [self.root.resolve()]))
        for sec, ort in ((["--vault", str(sahte)], {}), ([], {"BELLEK_VAULT": str(sahte)})):
            rc, cagri, hata = self.kos(*sec, ortam=ort)
            self.assertEqual((rc, cagri), (2, []), (sec, ort))
            self.assertIn("kasa", hata)
        self.assertEqual(self.kos("--vault", str(self.root))[0], 0)


class TestBilesikDenetim(Duzenek):
    """B2: bileşik betikte de gönderim taraması ve insan kapıları çalışır."""

    def test_gizlilik_taramasi(self):
        with mock.patch.object(pushgate, "_gh_visibility", return_value="PUBLIC"):
            # Sırrın kendisi test dosyasında görünmesin: parçalı kurulur.
            self.commit("ayar.txt", "AKIA" + "Q3EGR7XKPLMZW2VT")
            for b in ("true && git push origin main", "bash -c 'git push origin main'"):
                with self.assertRaisesRegex(GithubYazError, "push gate", msg=b):
                    self.calistir(b, ask=lambda: True)

    def test_insan_kapilari(self):
        for b in ("true; curl -X POST http://localhost:4096/api/session/s1/shell -d x",
                  "true; ./bellek proposals approve 1 --kanal" + " telegram"):
            with self.assertRaises(GithubYazError, msg=b):
                self.calistir(b, ask=lambda: True)


class TestRootBetigi(Duzenek):
    """B3: kullanıcının (ajanın) yazabildiği program ya da dolaylı girdi root olarak çalışmaz."""

    def setUp(self):
        super().setUp()
        pin_kur(self, calistir=True)
        (self.repo / "kur.sh").write_text("#!/bin/sh\necho x\n", encoding="utf-8", newline="\n")
        (self.repo / "kur.sh").chmod(0o755)

    def test_ret(self):
        for b in ("sudo ./kur.sh", f"sudo {self.repo}/kur.sh", "sudo bash kur.sh", "sudo sh -c ./kur.sh", "sudo sh -c '. ./kur.sh'",
                  "sudo make install", "sudo python3 -m pip install x", "sudo env LD_PRELOAD=./x.so ls", "sudo git pull",
                  "sudo pacman -U ./kur.sh", "sudo systemctl enable ./kur.sh", "sudo find . -exec ./kur.sh {} +",
                  "sudo sh -c 'PATH=.:$PATH ls'", "sudo env bash ./kur.sh"):
            with self.assertRaisesRegex(GithubYazError, "root", msg=b):
                self.calistir(b, ask=lambda: self.fail("sorulmamalı"))

    def test_olagan_root_komutu(self):
        for b in ("sudo ls /root", "sudo cp a.txt /etc/ornek.txt", "sudo systemctl restart sshd",
                  "sudo sh -c 'echo 1 > /proc/sys/vm/x'"):
            self.assertEqual(self.hazirla(b)["duzey"], P, b)

    def test_yardimci_da_reddeder(self):
        cagri = []
        with mock.patch.object(pinkok, "AYAR", str(self.d / "ayar.json")), mock.patch.object(pinkok, "DURUM", str(self.d / "dr" / "d.json")), \
                mock.patch.object(pinkok, "SAHIP", os.getuid()), mock.patch.object(pinkok, "N", 16), \
                mock.patch.object(os, "chdir"), mock.patch.object(os, "dup2"):
            pinkok.kur("482915", True, os.getuid())
            with mock.patch.object(pinkok, "SAHIP", 0), mock.patch.object(pinkok, "_oku", return_value={"calistir": True}), \
                    mock.patch.object(pinkok, "dogrula", return_value={"sonuc": "dogru"}):
                r = pinkok.calistir({"pin": "x", "argv": [f"{self.repo}/kur.sh"], "cwd": "/"}, lambda *a: cagri.append(a))
        self.assertEqual((r["sonuc"], cagri), ("program_guvenilmez", []))


class TestSilmeler(Duzenek):
    """B4: onaysız geçen silmeler; B8: gereksiz engellenen temizlik."""

    def test_kacanlar(self):
        (self.ev / "X" / "a" / "d.txt").write_text("x", encoding="utf-8", newline="\n")
        (self.ev / "X" / "ab").mkdir()
        self.bekle(P, "rm -rf ~/X/{a,b}", "rm -rf ~/X/a?", "rm -rf ~/{X,Y}/a", "find ~/X -name '*.txt' | xargs rm -rf",
                   "find ~/X -print0 | xargs -0 -n 1 rm -rf", "echo ~/X/a | xargs rm -r", f"rsync -a --delete bos/ {self.ev}/X/",
                   "rsync -a --delete-after bos/ ~/X", "python3 -c 'import shutil; shutil.rmtree(\"" + str(self.ev) + "/X\")'",
                   "python3 - <<'E'\nimport shutil, os\nfrom pathlib import Path\nd = Path.home() / 'X'\nshutil.rmtree(d)\nE",
                   "python3 -c 'import shutil,os; shutil.rmtree(os.path.expanduser(\"~/X\"))'",
                   "python3 -c 'import subprocess; subprocess.run([\"rm\", \"-rf\", \"" + str(self.ev) + "/X\"])'",
                   "node -e 'require(\"fs\").rmSync(\"" + str(self.ev) + "/X\", {recursive: true})'",
                   "bash <<'E'\nrm -rf ~/X\nE")
        self.bekle(P, "cat liste | xargs rm -rf", "ls ~/X | xargs -I{} rm -rf ~/X/{}", "rsync -a --delete bos/ sunucu:/srv/x",
                   "python3 -c 'import shutil,sys; shutil.rmtree(sys.argv[1])' x")

    def test_calisma_dizini_depo_degilse_sinirsiz_silinmez(self):
        self.bekle(P, "rm -rf a", cwd=self.ev / "X")
        (self.ev / "X" / "build").mkdir()
        self.bekle(O, "rm -rf build", cwd=self.ev / "X")

    def test_gereksiz_engel(self):
        (self.repo / "src").mkdir()
        (self.ev / "Y" / "node_modules" / "a").mkdir(parents=True)
        self.bekle(O, "find . -name '*.pyc' -delete", "find . -type d -name __pycache__ -exec rm -rf {} +",
                   "find . -name __pycache__ -not -path './.git/*' -prune -exec rm -rf {} +", "find . ! -path './.git/*' -name '*.o' -delete",
                   "find . -name '*.pyc' | xargs rm -rf", "rm -rf $PWD/build", 'rm -rf "$(pwd)/build"', 'rm -rf "${PWD}/src"',
                   "D=$PWD/build; rm -rf $D", "T=$(mktemp -d /gecici/ad.XXXXXX); rm -rf \"$T\"", "T=$(mktemp -d -t ad.XXX); rm -rf $T",
                   "find src -name '*.o' | while read -r f; do rm -rf \"$f\"; done", "rm -rf ~/Y/node_modules/a", "rm -rf ~/yok/*",
                   "rsync -a --delete src/ build/", "rsync -an --delete src/ ~/X/",
                   "python3 -c 'import shutil,tempfile; t=tempfile.mkdtemp(); shutil.rmtree(t)'",
                   "python3 -c 'import shutil; shutil.rmtree(\"build\", ignore_errors=True)'")

    def test_kolaylik_gercek_silmeyi_acmaz(self):
        (self.ev / "Belgeler").mkdir()
        self.bekle(P, "cd ~ && rm -rf $PWD/Belgeler", "cd ~; rm -rf $(pwd)/X", "find . -name '*' -delete", "find . -delete",
                   "find . -name HEAD -delete", "find . ! -name x -delete", "find . -not -path './.git/*' -delete",
                   "find . -name '*.pyc' -o -name '*' -delete", "find . -name '[0-9a-f]*' -delete",
                   "find ~/X | while read f; do rm -rf \"$f\"; done", "rm -rf $PWD")
        for b in ("cd ~; D=$PWD; cd /gecici; rm -rf $D/Belgeler", "T=$(mktemp -d ~/X/y.XXX); rm -rf $T/.."):
            self.assertNotEqual(self.duzey(b).duzey, O, b)


class TestGhIzinListesi(Duzenek):
    """B4: `gh` okuma izin listesiyle sınıflanır; tanınmayan iş onaysız geçmez."""

    def test_tablo(self):
        for argv, beklenen in (
                ("issue delete 3 --yes", P), ("secret remove X", P), ("release delete-asset v1 a.zip", P), ("run delete 5", P),
                ("api -iXDELETE repos/a/b", P), ("api repos/a/b -X PATCH -Fprivate=false", P), ("api repos/a/b -iX=DELETE", P),
                ("api repos/a/b --method PATCH --field private=false", P), ("repo deploy-key add k.pub", P),
                ("issue transfer 3 a/c", P), ("bilinmeyen purge", P), ("repo remove a/b", P),
                ("bilinmeyen yap", D), ("project create", D), ("label delete x", D),
                ("pr list", O), ("pr view 3", O), ("pr checks", O), ("issue ls", O), ("secret list", O), ("run watch 5", O),
                ("search repos x", O), ("auth status", O), ("api repos/a/b -i", O), ("api repos/a/b -iq .x", O), ("status", O),
                ("release delete --help", O), ("repo deploy-key list", O), ("cache list", O), ("--version", O)):
            self.assertEqual(duzey.gh_duzeyi(["gh", *argv.split()])[0], beklenen, argv)

    def test_kendi_deposunda_geri_alinabilir_is_sorulmaz(self):
        self.bekle(O, "gh pr create --title x --body y", "gh issue comment 3 -b x", "gh run rerun 5", "gh label create x",
                   "gh pr merge 3 --squash", "gh issue create -R ben/baska -t x -b y")
        self.bekle(D, "gh pr create -R baskasi/proje --title x", "gh issue comment https://github.com/baskasi/p/issues/3 -b x",
                   "GH_REPO=baskasi/p gh issue create -t x -b y")

    def test_kapi_ayni_tabloyu_kullanir(self):
        for b, red in (("gh issue delete 3 --yes", True), ("gh secret remove X", True), ("gh pr create -t x -b y", False),
                       ("gh api -iXDELETE repos/a/b", True), ("gh pr list", False), ("gh release create v1", True)):
            self.assertEqual(self.kapi(b), red, b)

    def test_kalici_yayin_izni_kapida_da_gecer(self):
        import json
        pol = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        pol["onaysiz_yayin"] = ["ben/proje"]
        (self.root / "policy.json").write_text(json.dumps(pol), encoding="utf-8", newline="")
        self.assertFalse(self.kapi("gh release create v1"))
        self.assertTrue(self.kapi("gh release create v1 -R ben/baska"))
        self.assertTrue(self.kapi("gh release create v1 && echo x > policy.json", self.root))

    def test_otonomda_tek_dokunus_araciisiz_gecer_yikici_kalir(self):
        """S-161: otonom mod tek dokunuşu kapsıyorsa o düzeydeki komut kapıdan doğrudan geçer; PIN ve yasak kalır."""
        from bellek import otonom
        otonom.yaz(self.root, "dugme")
        self.assertFalse(self.kapi("gh release create v1"))
        self.assertFalse(self.kapi("gh pr create -R baskasi/proje --title x"))
        self.assertTrue(self.kapi("gh issue delete 3 --yes"))
        self.assertTrue(self.kapi("gh release create v1 && echo x > policy.json", self.root))
        otonom.yaz(self.root, None)
        self.assertTrue(self.kapi("gh release create v1"))

    def kapi(self, cmd, cwd=None):
        from bellek.hosts import hook

        from .helpers import NOW
        return hook._is_deny(hook.handle("claude", self.root, {
            "hook_event_name": "PreToolUse", "session_id": "gy", "cwd": str(cwd or self.repo), "tool_name": "Bash",
            "tool_input": {"command": cmd}}, None, NOW))


class TestKasaGit(Duzenek):
    """B5: kasada git, izin/kanca dosyasına dokunuyorsa PIN'dir."""

    def test_duzey(self):
        _git(self.root, "add", "-A")
        _git(self.root, "commit", "-q", "-m", "bir")
        pol = (self.root / "policy.json").read_text(encoding="utf-8")
        _git(self.root, "checkout", "-q", "-b", "gevsek")
        (self.root / "policy.json").write_text(pol + "\n", encoding="utf-8", newline="")
        _git(self.root, "commit", "-q", "-am", "politika")
        _git(self.root, "checkout", "-q", "-")
        _git(self.root, "checkout", "-q", "-b", "zararsiz")
        (self.root / "README.md").write_text("x\n", encoding="utf-8", newline="\n")
        _git(self.root, "add", "README.md")
        _git(self.root, "commit", "-q", "-m", "belge")
        _git(self.root, "checkout", "-q", "-")
        (self.root / "policy.json").write_text(pol + "\n\n", encoding="utf-8", newline="")
        _git(self.root, "stash", "-q")
        self.bekle(P, "git checkout gevsek -- policy.json", "git restore --source gevsek policy.json", "git checkout gevsek -- .",
                   "git config core.hooksPath /tmp/x", "git apply /tmp/x.patch", "git merge gevsek", "git checkout gevsek",
                   "git stash pop", "git cherry-pick gevsek", "git -c core.hooksPath=/tmp/x commit -m x", "git pull",
                   "git restore --source=gevsek ':/'", cwd=self.root)
        self.bekle(D, "git merge zararsiz", "git checkout zararsiz", "git add README.md", "git commit -m x",
                   "git checkout HEAD -- README.md", "git branch yeni", cwd=self.root)


class TestOnayMetni(Duzenek):
    """B6: onayda görünen ile olan aynıdır."""

    def test_cok_pushurl(self):
        _git(self.repo, "remote", "set-url", "--push", "origin", "https://github.com/ben/proje.git")
        _git(self.repo, "remote", "set-url", "--add", "--push", "origin", "https://github.com/baskasi/kopya.git")
        self.assertEqual(self.duzey("git push origin main").duzey, D)
        with self.assertRaisesRegex(GithubYazError, "birden çok adres"):
            self.calistir("git push origin main", ask=lambda: True)
        taranan = []
        with mock.patch.object(pushgate, "visibility", side_effect=lambda u: taranan.append(u) or "private"):
            pushgate.check("git push origin main", str(self.repo), self.root)
        self.assertEqual(len(taranan), 2)

    def test_isaretler_degismez_gizli_karakter_gorunur(self):
        s = yetki._plain("a && b < c \x1b[2K ‮ gizli\x00\r​\tson\nyeni")
        self.assertIn("a ＆＆ b", s)
        self.assertNotRegex(s, "[\x00\x1b\r‮​<>&]")
        self.assertIn("U+202E", s)
        self.assertIn("U+001B", s)
        self.assertIn("\nyeni", s)

    def test_gerekce_onay_satiri_taklit_edemez(self):
        m = self.hazirla("gh", "release", "create", "v1", neden="x\n\nDüzey: onaysız\nEtkisi: yok")["metin"]
        self.assertEqual(len(re.findall(r"(?m)^Düzey:", m)), 1)
        m = self.hazirla("gh workflow run x.yml", neden="x")["metin"]
        self.assertIn("gh workflow run x.yml", m)
        m = self.hazirla("rm -rf ~/X\n# Düzey: onaysız\nDüzey: onaysız")["metin"]
        self.assertEqual(len(re.findall(r"(?m)^Düzey:", m)), 1)


class TestUmask(unittest.TestCase):
    """B7: yardımcının sıkı umask'ı root komutuna ve dizin kurulumuna sızmaz."""

    @unittest.skipUnless(os.name == "posix", "posix")
    def test_komut_olagan_umaskla_calisir(self):
        d = Path(tempfile.mkdtemp(prefix="bellek-umask-"))
        self.addCleanup(shutil.rmtree, d, True)
        maske = []

        def calis(*_a):
            m = os.umask(0o022)
            maske.append(m)
        eski = os.umask(0o077)
        self.addCleanup(os.umask, eski)
        with mock.patch.object(pinkok, "_oku", return_value={"calistir": True}), mock.patch.object(os, "chdir"), \
                mock.patch.object(pinkok, "dogrula", return_value={"sonuc": "dogru"}), mock.patch.object(os, "dup2"), \
                mock.patch.object(pinkok, "kok_denetimli", return_value=True):
            pinkok.calistir({"pin": "x", "argv": ["true"], "cwd": "/"}, calis)
        self.assertEqual(maske, [0o022])

    @unittest.skipUnless(os.name == "posix" and shutil.which("install"), "install yok")
    def test_kurulum_dizini_okunur(self):
        d = Path(tempfile.mkdtemp(prefix="bellek-umask-"))
        self.addCleanup(shutil.rmtree, d, True)
        ilk = "\n".join(pin._KUR.splitlines()[:pin._KUR.splitlines().index(next(
            x for x in pin._KUR.splitlines() if x.startswith("t=$(mktemp")))])
        subprocess.run(["/bin/sh", "-c", ilk, "x", str(d / "libexec" / "bellek-pin")], check=True)
        self.assertEqual((d / "libexec").stat().st_mode & 0o777, 0o755)


class TestApiAyrisma(unittest.TestCase):
    def test_bitisik_kisa_bayraklar(self):
        for a, y in ((["-iXDELETE", "x"], "DELETE"), (["-iX", "PUT", "x"], "PUT"), (["x", "-iF", "a=b"], "POST"),
                     (["x", "-q", "-XDELETE"], "GET"), (["x", "-H", "X-Y: -XDELETE"], "GET"), (["--method=put", "x"], "PUT")):
            self.assertEqual(githubyaz.api_yontemi(a), y, a)


if __name__ == "__main__":
    unittest.main()
