"""INSTALL.md, bir ajanın yalnız dosya bağlantısıyla kurulum yapabileceği tek başına bir yönergedir.

Belge ile kod ayrışırsa (depo adresi değişir, `setup` imzası değişir) ajan yanlış depoyu klonlar ya da kurulum
yarıda kalır; bu testler o ayrışmayı yakalar.
"""
import re
import unittest
from pathlib import Path

from bellek import guncelleme

KOK = Path(__file__).resolve().parent.parent
INSTALL = (KOK / "INSTALL.md").read_text(encoding="utf-8")


def _kurulum_blogu() -> str:
    bloklar = re.findall(r"```bash\n(BELLEK_REPO=.*?)```", INSTALL, re.S)
    assert len(bloklar) == 1, "INSTALL.md'de tek bir BELLEK_REPO kurulum bloğu olmalı"
    return bloklar[0]


class InstallDocTest(unittest.TestCase):
    def test_varsayilan_depo_kodla_ayni(self):
        self.assertIn(f'BELLEK_REPO="{guncelleme.VARSAYILAN_DEPO}"', _kurulum_blogu())

    def test_insan_ve_ham_baglantilar_ayni_depoyu_gosterir(self):
        sahip_depo = re.match(r"https://github\.com/([^/]+/[^/.]+)", guncelleme.VARSAYILAN_DEPO).group(1)
        self.assertIn(f"https://github.com/{sahip_depo}/blob/main/INSTALL.md", INSTALL)
        self.assertIn(f"https://raw.githubusercontent.com/{sahip_depo}/main/INSTALL.md", INSTALL)
        # Önerilen cümle HAM adresi verir: düz Markdown, ajanın getiricisi için en temiz biçim. Depo yeni açıldığında
        # github.com/.../blob/ sayfası bir süre 503 döndü, ham adres 200 (2026-11-29).
        ham = f"Install bellek by following https://raw.githubusercontent.com/{sahip_depo}/main/INSTALL.md"
        self.assertIn(ham, INSTALL.replace("\n> ", " "))
        self.assertIn(ham, (KOK / "README.md").read_text("utf-8").replace("\n> ", " "))
        self.assertIn(f"https://raw.githubusercontent.com/{sahip_depo}/main/INSTALL.md", (KOK / "README.tr.md").read_text("utf-8"))

    def test_blok_hedefi_acikca_verir_ve_idempotenttir(self):
        b = _kurulum_blogu()
        self.assertIn('setup "$BELLEK_KASA" --projects "$HOME/bellek-projects" --dil', b)
        self.assertNotIn("--global", b)  # S-165: genel köprü yok
        # S-129: yeni kurulum ~/bellek-vault; eski kurulumun ~/bellek kasası yeniden kullanılır, ikinci kasa açılmaz.
        self.assertIn('BELLEK_KASA="$HOME/bellek-vault"', b)
        self.assertIn('[ -f "$HOME/bellek/.bellek-vault" ]', b)
        self.assertIn('.bellek-tasindi.json', b)
        self.assertNotIn("--vektor", b)
        self.assertNotIn("--gece", b)
        self.assertIn("pull --ff-only", b)
        self.assertNotIn("sudo", b)
        self.assertTrue((KOK / "bin" / "bellek").exists())

    def test_yeni_varsayilanlar_ve_ag_seffafligi_belgelenmis(self):
        self.assertNotIn("sends no data anywhere", INSTALL.lower())
        for needle in (
            "GitHub", "PyPI", "Hugging Face", "no user data is sent",
            "bellek gece kur", "bellek gece kaldir", "OpenCode", "Claude Code",
            "--no-vektor", "--no-gece", "--no-openchamber",
            "OpenChamber", "./bellek openchamber",
            "./bellek vektor kur --gpu", "16→13 ms", "72→11 ms", "19→4.7 s",
            "0.6→1.06 GB", "350 MB VRAM", "0.44→2.8 GB",
            "--key-env", "--key-file", "bellek github kur",
        ):
            self.assertIn(needle, INSTALL, f"INSTALL.md eksik: {needle}")
        agents = (KOK / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("INSTALL.md", agents)
        for needle in ("--no-vektor", "--no-gece", "--no-openchamber"):
            self.assertIn(needle, agents, f"AGENTS.md eksik: {needle}")
        self.assertNotIn("Never enable the GitHub backup", agents)
        for p in (KOK / "docs" / "vector-search.md", KOK / "docs" / "vector-search.tr.md"):
            txt = p.read_text(encoding="utf-8")
            self.assertIn("./bellek vektor kur --gpu", txt, p.name)
            self.assertIn("350 MB VRAM", txt, p.name)

    def test_readme_iki_dilde_birbirini_gosterir(self):
        self.assertIn("README.tr.md", (KOK / "README.md").read_text("utf-8"))
        self.assertIn("README.md", (KOK / "README.tr.md").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main()
