"""Ders kanıtı: 2026-12-09-skill-kaydi-yazinca-hemen-bellek.

Ders: skill kaydı yazılınca `bellek skill` ile ok/rejected denetlenir; açıklama ≤100 karakter, gövde ≤200 satır;
reddedilen kayıt öncekini süpersede ederse skill kaybolur. Bu testler motor tarafındaki üç olguyu kilitler:
sınırlar, sınır aşımında red ve reddedilen halef kaydın önceki geçerli skill'i türetilmiş dizinlerden düşürmesi
(dersin ajanı uyardığı tehlike). Sınırlar değişirse ders de güncellenmelidir.
"""

import unittest

from bellek import constants as C, skill

from .helpers import NOW, VaultCase, draft

GOOD = {"name": "yedek-dogrula", "description": "Gece yedeğini doğrular.",
        "when_to_use": "Yedek sonrası kontrol gerektiğinde.", "allowed_tools": ["bash", "read"],
        "tests": [{"given": "yedek var", "expect": "doğrulama yeşil"}]}
BODY = "## Adımlar\n1. restic check çalıştır\n"


class SkillSinirlari(VaultCase):
    def test_sinir_degerleri_dersle_ayni(self):
        self.assertEqual(C.get("skill_desc_max"), 100)
        self.assertEqual(C.get("skill_body_max_lines"), 200)

    def test_aciklama_100_gecer_101_reddedilir(self):
        self.assertEqual(skill.validate(dict(GOOD, description="a" * 100), BODY, set()), [])
        errs = skill.validate(dict(GOOD, description="a" * 101), BODY, set())
        self.assertTrue(any("description ≤100" in e for e in errs), errs)

    def test_govde_200_satir_gecer_201_reddedilir(self):
        def govde(n):
            return "## Adımlar\n" + "\n".join(f"{i}. adım" for i in range(1, n))
        self.assertEqual(len(govde(200).splitlines()), 200)
        self.assertEqual(skill.validate(GOOD, govde(200), set()), [])
        errs = skill.validate(GOOD, govde(201), set())
        self.assertTrue(any("gövde ≤200" in e for e in errs), errs)

    def test_reddedilen_halef_onceki_skilli_dusurur(self):
        (a,) = self.w(draft("Yedek doğrulama prosedürü.", kind="procedure", body=BODY, extra={"skill": GOOD}))
        res = skill.sync(self.root, NOW)
        self.assertEqual(res["ok"], ["yedek-dogrula"])
        sm = self.root / "skills" / "yedek-dogrula" / "SKILL.md"
        self.assertTrue(sm.is_file())
        self.w(draft("Yedek doğrulama prosedürü v2.", kind="procedure", body=BODY, supersedes=[a.id],
                     extra={"skill": dict(GOOD, description="x" * 101)}, source={"type": "tool", "ref": "t:2"}))
        res = skill.sync(self.root, NOW)
        self.assertEqual(res["ok"], [])
        self.assertTrue(res["rejected"], "sınırı aşan halef reddedilmeli")
        self.assertIn("yedek-dogrula", res["removed"], "önceki geçerli skill de düşer: dersin uyardığı kayıp")
        self.assertFalse(sm.exists())


if __name__ == "__main__":
    unittest.main()
