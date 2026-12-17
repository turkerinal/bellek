"""Karar kapısı kalıcı kapatılabilir (`prefs.json`: `"karar_kapisi": false`): AGENTS bloğundaki satır ve
`bellek-karar` skill'i de çıkar, `install --refresh` ile geri gelir.

Öldürücü: `vault.agents_block` satırı çıkarmazsa `AgentsLine` kırmızı; `install_skills` tercihe bakmazsa `Skill`
kırmızı; AGENTS_BLOCK metni değişip `KARAR_SATIRI` ile eşleşmezse `test_line_is_in_block` kırmızı.
"""

import json

from bellek import karar, vault
from bellek.hosts import install, skills_builtin

from .helpers import VaultCase


def set_pref(root, value):
    p = root / "prefs.json"
    d = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    if value is None:
        d.pop("karar_kapisi", None)
    else:
        d["karar_kapisi"] = value
    p.write_text(json.dumps(d), encoding="utf-8", newline="")


class AgentsLine(VaultCase):
    def agents(self):
        return (self.root / "AGENTS.md").read_text(encoding="utf-8")

    def test_line_is_in_block(self):
        self.assertIn(vault.KARAR_SATIRI, vault.AGENTS_BLOCK)
        self.assertIn("bellek-karar", self.agents())

    def test_off_removes_line_and_on_restores_it(self):
        set_pref(self.root, False)
        self.assertTrue(karar.kalici_kapali(self.root))
        self.assertTrue(vault.ensure_agents(self.root))
        txt = self.agents()
        self.assertNotIn("bellek-karar", txt)
        self.assertIn(vault.AGENTS_BLOCK_END, txt, "blok bütün kalır")
        self.assertFalse(vault.ensure_agents(self.root), "ikinci çağrı aynı içeriği yazmaz")
        set_pref(self.root, None)
        self.assertTrue(vault.ensure_agents(self.root))
        self.assertIn(vault.KARAR_SATIRI, self.agents())

    def test_only_false_turns_it_off(self):
        for v in (True, "false", 0, None):
            set_pref(self.root, v)
            self.assertFalse(karar.kalici_kapali(self.root), v)
            self.assertEqual(vault.agents_block(self.root), vault.AGENTS_BLOCK)

    def test_user_text_outside_block_kept(self):
        p = self.root / "AGENTS.md"
        p.write_text("# Benim notum\n\n" + p.read_text(encoding="utf-8") + "\nSon satırım\n", encoding="utf-8",
                     newline="")
        set_pref(self.root, False)
        vault.ensure_agents(self.root)
        txt = self.agents()
        self.assertTrue(txt.startswith("# Benim notum"))
        self.assertTrue(txt.rstrip().endswith("Son satırım"))


class Skill(VaultCase):
    def skill(self, d=".claude/skills"):
        return (self.root / d / "bellek-karar" / "SKILL.md").read_text(encoding="utf-8")

    def test_off_writes_stub_on_writes_full_skill(self):
        install.install_skills(self.root)
        self.assertEqual(self.skill(), skills_builtin.KARAR)
        set_pref(self.root, False)
        install.install_skills(self.root)
        for d in skills_builtin.SKILL_DIRS:
            self.assertEqual(self.skill(d), skills_builtin.KARAR_KAPALI)
        self.assertIn("Do not use", self.skill())
        self.assertNotIn("karar sina --amac", self.skill())
        set_pref(self.root, None)
        install.install_skills(self.root)
        self.assertEqual(self.skill(), skills_builtin.KARAR)

    def test_other_skills_unchanged(self):
        set_pref(self.root, False)
        self.assertEqual({k: v for k, v in skills_builtin.skills_for(self.root).items() if k != "bellek-karar"},
                         {k: v for k, v in skills_builtin.SKILLS.items() if k != "bellek-karar"})
