"""Paralel yazma (`bellek devret --mode yaz --worktree`) sözleşme testleri.

Her hedef kendi kardeş worktree'sinde ve aynı HEAD'den açılan ayrı dalda çalışır;
yalnız kendi `--pay` parçasını ve ortak görevi alır.
"""

import json
import os
import unittest
from pathlib import Path
from unittest import mock

from bellek import projects, vcs
from bellek.hosts import devir, devir_is, devir_worktree

from .helpers import fake_cli
from .test_devir import DevirCase, FAKE


def _git(repo: Path, *args: str) -> str:
    r = vcs._git(repo, *args)
    r.check_returncode()
    return r.stdout.strip()


def _worktree_paths(repo: Path) -> set[Path]:
    out = _git(repo, "worktree", "list", "--porcelain")
    return {
        Path(line.split(" ", 1)[1]).resolve()
        for line in out.splitlines()
        if line.startswith("worktree ")
    }


def _branches(repo: Path) -> set[str]:
    out = _git(repo, "branch", "--format=%(refname:short)")
    return {b for b in out.splitlines() if b}


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class WorktreeDevirCase(DevirCase):
    def setUp(self):
        super().setUp()
        self.durum = self.tmp / "devret-durum"
        os.environ["BELLEK_DEVRET_DURUM"] = str(self.durum)
        self.proje = projects.projects_dir(self.root) / "ornek-proje"
        self.proje.mkdir(parents=True, exist_ok=True)
        _git(self.proje, "init")
        (self.proje / "README.md").write_text("baslangic\n", encoding="utf-8", newline="\n")
        _git(self.proje, "add", "README.md")
        vcs._git(self.proje, "commit", "-m", "ilk", ident=True).check_returncode()
        self.base_sha = _git(self.proje, "rev-parse", "HEAD")

    def _base_args(self, *extra: str) -> list[str]:
        return [
            "devret",
            "--mode", "yaz",
            "--to", "claude,agy",
            "--worktree",
            "--cwd", str(self.proje),
            "--pay", "claude=birinci",
            "--pay", "agy=ikinci",
            "--json",
            "--no-record",
            *extra,
            "ortak",
        ]

    def _assert_red(self, args: list[str], env=None):
        once_dallar = _branches(self.proje)
        once_wt = _worktree_paths(self.proje)
        r = self.cli(*args, code=2, env=env)
        self.assertNotIn("unrecognized arguments", r.stderr, "red argparse bilinmeyen bayrak hatasından değil sözleşme denetiminden gelmeli")
        self.assertEqual(self.calls(), [], "reddedilen çağrıda hiçbir ajan çalıştırılmaz")
        self.assertEqual(_branches(self.proje), once_dallar, "reddedilen çağrıda yeni dal açılmaz")
        self.assertEqual(_worktree_paths(self.proje), once_wt, "reddedilen çağrıda yeni worktree açılmaz")


class WorktreeSozlesme(WorktreeDevirCase):
    def test_dal_degistiren_ajan_basarisiz_sayilir(self):
        fake_cli(self.bin, "agy", "", "import subprocess\n"
                 "subprocess.run(['git', 'checkout', '-q', '--detach'], check=True)\n" + FAKE)
        d = json.loads(self.cli(*self._base_args(), code=1).stdout)
        iyi, hatali = d["suru"]
        self.assertTrue(iyi["ok"])
        self.assertFalse(hatali["ok"])
        self.assertEqual(devir_is.oku(hatali["is"])["durum"], devir_is.HATA)
        self.assertIn("doğrulanamadı", hatali["result"])

    def test_kayit_dali_ve_is_kimligini_tasir(self):
        a = self._base_args()
        a.remove("--no-record")
        d = json.loads(self.cli(*a).stdout)
        for res in d["suru"]:
            self.assertTrue(res["record"])
            dosya, = (self.root / "notes").rglob(res["record"] + ".md")
            not_metni = dosya.read_text(encoding="utf-8")
            self.assertIn(res["branch"], not_metni)
            self.assertIn("--mode yaz --devam " + res["is"], not_metni)

    def test_iki_yazar_ayni_dosyayi_degistirir_ana_agac_korunur(self):
        for ad in ("claude", "agy"):
            fake_cli(self.bin, ad, "", "from pathlib import Path\n"
                     f"Path('README.md').write_text('{ad}', encoding='utf-8')\n" + FAKE)
        d = json.loads(self.cli(*self._base_args()).stdout)
        for sonuc in d["suru"]:
            dosya = Path(sonuc["worktree"]) / "README.md"
            self.assertEqual(dosya.read_text(encoding="utf-8"), sonuc["to"])
            self.assertTrue(sonuc["dirty"])
            self.assertEqual(sonuc["head"], self.base_sha)
        self.assertEqual(_git(self.proje, "status", "--porcelain"), "")

    def test_yarim_iste_ayni_pay_ve_dal(self):
        ilk = json.loads(self.cli(*self._base_args()).stdout)["suru"][0]
        self.assertIn("--devam " + ilk["is"], ilk["continue"])
        devir_is.guncelle(ilk["is"], durum=devir_is.ZAMAN_ASIMI)
        self.log.unlink()
        self.cli("devret", "--mode", "yaz", "--devam", ilk["is"], "--no-record", "bitir")
        (c,) = self.calls()
        self.assertEqual(Path(c["cwd"]).resolve(), Path(ilk["worktree"]))
        self.assertIn("birinci", " ".join(c["argv"]))
        self.assertNotIn("ikinci", " ".join(c["argv"]))

    def test_kurulum_yarida_kalirsa_yeni_dal_geri_alinir(self):
        _git(self.proje, "branch", "devret-ortak-agy")
        dallar = _branches(self.proje)
        with mock.patch.object(devir_worktree.secrets, "token_hex", return_value="ortak"):
            with self.assertRaises(devir.DevirError):
                devir_worktree._hazirla(self.root, self.proje, ["claude", "agy"])
        self.assertEqual(_branches(self.proje), dallar)
        self.assertEqual(_worktree_paths(self.proje), {self.proje.resolve()})
        self.assertEqual(self.calls(), [])

    def test_baska_dalda_surdurmez(self):
        ilk = json.loads(self.cli(*self._base_args()).stdout)["suru"][0]
        self.log.unlink()
        args = ["devret", "--mode", "yaz", "--devam", ilk["is"], "--no-record"]
        self._assert_red([*args, "--cwd", str(self.proje), "devam"])
        _git(Path(ilk["worktree"]), "checkout", "-b", "baska")
        self._assert_red([*args, "devam"])

    def test_paralel_yaz_ayri_worktree_dal_ve_pay(self):
        r = self.cli(*self._base_args())
        d = json.loads(r.stdout)
        self.assertTrue(d["ok"], d)
        suru = d["suru"]
        self.assertEqual([i["to"] for i in suru], ["claude", "agy"])

        proje_res = self.proje.resolve()
        wt_yollar = []
        dallar = []
        kayitli_wt = _worktree_paths(self.proje)
        mevcut_dallar = _branches(self.proje)

        for oge in suru:
            for alan in ("to", "worktree", "branch", "base", "is"):
                self.assertIn(alan, oge, f"suru öğesinde '{alan}' eksik: {oge}")
                self.assertTrue(oge[alan], f"suru öğesinde '{alan}' boş: {oge}")

            wt = Path(oge["worktree"])
            self.assertTrue(wt.is_absolute(), f"worktree mutlak yol olmalı: {wt}")
            self.assertTrue(wt.is_dir(), f"worktree dizini mevcut olmalı: {wt}")
            wt_res = wt.resolve()
            self.assertNotEqual(wt_res, proje_res, "hedef ana depo kökünde çalışmamalı")
            self.assertNotIn(proje_res, wt_res.parents, "worktree ana deponun içinde değil kardeş olmalı")
            self.assertIn(wt_res, kayitli_wt, "worktree git worktree listesinde görünmeli")

            self.assertEqual(oge["base"], self.base_sha)
            self.assertIn(oge["branch"], mevcut_dallar)
            self.assertEqual(_git(wt_res, "rev-parse", "--abbrev-ref", "HEAD"), oge["branch"])
            self.assertEqual(_git(wt_res, "rev-parse", "HEAD"), self.base_sha)

            wt_yollar.append(wt_res)
            dallar.append(oge["branch"])

        self.assertEqual(len(set(wt_yollar)), 2, "her hedefin ayrı worktree yolu olmalı")
        self.assertEqual(len(set(dallar)), 2, "her hedefin ayrı dalı olmalı")

        calls = self.calls()
        self.assertEqual({c["name"] for c in calls}, {"claude", "agy"})
        by_name = {c["name"]: c for c in calls}
        by_to = {i["to"]: i for i in suru}

        for hedef, kendi_payi, diger_pay in (("claude", "birinci", "ikinci"), ("agy", "ikinci", "birinci")):
            c = by_name[hedef]
            self.assertEqual(Path(c["cwd"]).resolve(), Path(by_to[hedef]["worktree"]).resolve())
            metin = " ".join(c["argv"])
            self.assertIn("ortak", metin)
            self.assertIn(kendi_payi, metin)
            self.assertNotIn(diger_pay, metin)

    def test_tek_hedef_hatasinda_cikis_1_ve_digeri_korunur(self):
        r = self.cli(*self._base_args(), code=1, env={"FAKE_FAIL_ONLY": "agy"})
        d = json.loads(r.stdout)
        self.assertFalse(d["ok"], d)
        by_to = {i["to"]: i for i in d["suru"]}
        self.assertEqual(set(by_to), {"claude", "agy"})
        self.assertTrue(by_to["claude"]["ok"], by_to["claude"])
        self.assertFalse(by_to["agy"]["ok"], by_to["agy"])
        self.assertIn("CLAUDE-SONUC", by_to["claude"]["result"])
        self.assertTrue(Path(by_to["claude"]["worktree"]).is_dir())
        self.assertEqual(by_to["claude"]["base"], self.base_sha)
        self.assertTrue(by_to["claude"]["is"])


class WorktreeRedler(WorktreeDevirCase):
    def test_tek_hedef_hakem_ve_devam_red(self):
        a = self._base_args()
        a[a.index("claude,agy")] = "claude"
        del a[a.index("agy=ikinci") - 1:a.index("agy=ikinci") + 1]
        self._assert_red(a)
        self._assert_red(self._base_args("--hakem", "codex"))
        self._assert_red(self._base_args("--devam", "eski"))

    def test_uyumsuz_pay_ve_hedefler(self):
        for pay in ("claude=", "codex=x"):
            a = self._base_args()
            a[a.index("claude=birinci")] = pay
            self._assert_red(a)
        a = self._base_args()
        a.remove("--worktree")
        self._assert_red(a)
        for env in ({"CLAUDECODE": "1"}, {"BELLEK_DEVIR_DERINLIK": "1"}, {"CODEX_THREAD_ID": "1"}):
            self._assert_red(self._base_args(), env=env)

    def test_proje_koku_gerekli(self):
        alt = self.proje / "alt"
        alt.mkdir()
        dis = self.tmp / "dis"
        dis.mkdir()
        _git(dis, "init")
        vcs._git(dis, "commit", "--allow-empty", "-m", "ilk", ident=True).check_returncode()
        for yer in (alt, dis, self.root):
            args = self._base_args()
            args[args.index(str(self.proje))] = str(yer)
            self._assert_red(args)

    def test_mode_oku_red(self):
        self._assert_red([
            "devret", "--mode", "oku", "--to", "claude,agy", "--worktree",
            "--cwd", str(self.proje),
            "--pay", "claude=birinci", "--pay", "agy=ikinci",
            "--json", "--no-record", "ortak",
        ])

    def test_eksik_pay_red(self):
        self._assert_red([
            "devret", "--mode", "yaz", "--to", "claude,agy", "--worktree",
            "--cwd", str(self.proje),
            "--json", "--no-record", "ortak",
        ])
        self._assert_red([
            "devret", "--mode", "yaz", "--to", "claude,agy", "--worktree",
            "--cwd", str(self.proje),
            "--pay", "claude=birinci",
            "--json", "--no-record", "ortak",
        ])

    def test_cift_pay_red(self):
        self._assert_red([
            "devret", "--mode", "yaz", "--to", "claude,agy", "--worktree",
            "--cwd", str(self.proje),
            "--pay", "claude=birinci", "--pay", "claude=diger", "--pay", "agy=ikinci",
            "--json", "--no-record", "ortak",
        ])

    def test_to_hepsi_red(self):
        self._assert_red([
            "devret", "--mode", "yaz", "--to", "hepsi", "--worktree",
            "--cwd", str(self.proje),
            "--pay", "claude=birinci", "--pay", "agy=ikinci",
            "--json", "--no-record", "ortak",
        ])

    def test_tur_2_red(self):
        self._assert_red(self._base_args("--tur", "2"))

    def test_kirli_agac_red(self):
        # Takip edilen dosyada commitlenmemiş değişiklik
        (self.proje / "README.md").write_text("degisti\n", encoding="utf-8", newline="\n")
        self._assert_red(self._base_args())

        # Temizle, bu kez takip edilmeyen dosya ekle
        _git(self.proje, "checkout", "--", "README.md")
        (self.proje / "yeni.txt").write_text("izlenmeyen\n", encoding="utf-8", newline="\n")
        self._assert_red(self._base_args())


if __name__ == "__main__":
    unittest.main()
