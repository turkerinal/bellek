"""skillscan: OpenCode küresel skill listesinin bağlam denetimi (0.12.0) — yalnız okur, yalnız açık istekle yasaklar."""
import json
import os
from unittest import mock

from bellek import skillscan
from tests.helpers import VaultCase

FREMDE = "Read this skill before using mcp__Claude_Browser__navigate in the browser pane."
BAGLAYICI = "Read this before the first Google Drive connector call whenever the task creates a file."
TEMIZ = "Use this skill when working with PDF files."


class Skillscan(VaultCase):
    """Sahte ev/ağaç üzerinde keşif, bulgu ve yasaklama; gerçek ~/.claude'a hiç dokunulmaz."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.cfg = self.tmp / "cfg"

    def skill_yaz(self, kaynak: str, ad: str, aciklama=TEMIZ, fazla: str = "", duz: bool = False, alt: str = ""):
        dizi = {"claude": self.home / ".claude" / "skills", "agents": self.home / ".agents" / "skills",
                "opencode": self.cfg / "opencode" / "skills"}[kaynak]
        dizi.mkdir(parents=True, exist_ok=True)
        if duz:
            yol = dizi / f"{ad}.md"
        else:
            yol = dizi / (alt + "/" if alt else "") / ad
            yol.mkdir(parents=True, exist_ok=True)
            yol = yol / "SKILL.md"
        tanim = f"description: {aciklama}\n" if aciklama is not None else ""
        yol.write_text(f"---\nname: {ad}\n{tanim}{fazla}---\n\ngövde\n", encoding="utf-8", newline="")
        return yol

    def oc_yaz(self, veri):
        (self.cfg / "opencode").mkdir(parents=True, exist_ok=True)
        (self.cfg / "opencode" / "opencode.json").write_text(veri if isinstance(veri, str) else json.dumps(veri), encoding="utf-8", newline="")

    def kesfet(self):
        return skillscan.kesif(self.cfg, self.home)

    def kimlikler(self, kayitlar=None):
        return {k["kimlik"] for k in (kayitlar if kayitlar is not None else self.kesfet())}

    # --- keşif ---

    def test_duz_ve_nested_skill_md_keşif_edilir_gizli_ve_derin_atlanır(self):
        self.skill_yaz("claude", "outer")
        self.skill_yaz("claude", "flat", duz=True)
        self.skill_yaz("claude", "synced-one", alt="synced/uuid")
        self.skill_yaz("claude", "gizli", alt=".hidden/x")
        self.skill_yaz("claude", "modul", alt="node_modules/x")
        self.skill_yaz("claude", "yedi", alt="a/b/c/d/e/f/g")
        self.skill_yaz("claude", "alti", alt="a/b/c/d/e")  # a..e üstte, skill dizini altıncı katman → görünür
        self.assertEqual(self.kimlikler(), {"outer", "flat", "synced-one", "alti"})

    def test_kaynaklar_ve_kimlik_cakismasi_son_kaynagin(self):
        self.skill_yaz("claude", "ikiz", aciklama="eski tanım")
        self.skill_yaz("agents", "ikiz", aciklama="yeni tanım")
        kayit = next(k for k in self.kesfet() if k["kimlik"] == "ikiz")
        self.assertEqual((kayit["kaynak"], kayit["tanim"]), ("agents", "yeni tanım"))

    def test_config_skills_girdisinden_mutlak_yol_okunur_goreli_atlanir(self):
        dizin = self.tmp / "harici"
        self.skill_yaz("opencode", "secili")  # bilinçli kullanıcı kaynağı ayrı kalsın diye hariciye taşı
        (dizin).mkdir()
        (self.cfg / "opencode" / "skills" / "secili").rename(dizin / "secili")
        self.oc_yaz({"skills": [str(dizin), "./goreli", "https://ornek/x/"]})
        self.assertIn("secili", self.kimlikler())

    def test_tanim_yoksa_veya_otomatik_cagirma_kapaliysa_reklam_yok(self):
        self.skill_yaz("claude", "tanimsiz", aciklama=None)
        self.skill_yaz("claude", "autoinvoke-kapali", aciklama=FREMDE,
                       fazla="metadata:\n  opencode/autoinvoke: false\n")
        self.skill_yaz("claude", "dismodel", aciklama=FREMDE, fazla="disable-model-invocation: true\n")
        self.skill_yaz("claude", "blok-deger", aciklama=None, fazla="description: >\n  Katlanmış tanım mcp__X aracı.\n")
        d = skillscan.durum(self.cfg, self.home)
        self.assertEqual(d["skill_sayisi"], 4)  # hepsi diskte; tanimsız ve kapalı olanlar reklamda değil
        self.assertEqual(d["reklam_yapan"], 1)
        self.assertEqual(d["tanim_karakter"], len("Katlanmış tanım mcp__X aracı."))

    # --- bulgu ---

    def test_bulgu_yalniz_uyumluluk_yolundaki_yabanci_aracli_skilldir(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE, alt="synced/uuid")
        self.skill_yaz("claude", "duz-yabanci", aciklama=BAGLAYICI, duz=True)
        self.skill_yaz("claude", "pdf", aciklama=TEMIZ, alt="synced/uuid")       # araç izi yok → önerilmez
        self.skill_yaz("claude", "bellek-kendi", aciklama=FREMDE)                # kendi skill'imiz → dokunulmaz
        self.skill_yaz("opencode", "bilincli", aciklama=FREMDE)                  # kullanıcı kaynağı → dokunulmaz
        b = skillscan.bulgular(self.cfg, self.home)
        self.assertEqual(sorted(x["kimlik"] for x in b), ["duz-yabanci", "tarayici"])
        self.assertTrue(all(x["uygulanir"] for x in b))
        self.assertEqual(next(x for x in b if x["kimlik"] == "tarayici")["karakter"], len(FREMDE))

    def test_zaten_yasakli_oldugu_bulgu_degil(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        self.oc_yaz({"policies": [{"action": "skill.use", "resource": "tarayici", "effect": "deny"}]})
        self.assertEqual(skillscan.bulgular(self.cfg, self.home), [])
        self.oc_yaz({"permissions": [{"action": "skill", "resource": "tarayici", "effect": "deny"}]})
        self.assertEqual(skillscan.bulgular(self.cfg, self.home), [])
        d = skillscan.durum(self.cfg, self.home)  # yasaklı artık OpenCode listesinde de değil: maliyeti sıfır
        self.assertEqual((d["skill_sayisi"], d["reklam_yapan"], d["tanim_karakter"]), (0, 0, 0))

    # --- uygulama ---

    def test_uygula_policies_ekler_baska_anahtari_korur_yedekler_idempotenttir(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        self.oc_yaz({"model": "x/y", "policies": [{"action": "skill.use", "resource": "import-memory", "effect": "deny"}]})
        res = skillscan.uygula(self.cfg, self.home)
        self.assertEqual(res["degisen"], ["tarayici"])
        oc = json.loads((self.cfg / "opencode" / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(oc["model"], "x/y")
        self.assertIn({"action": "skill.use", "resource": "tarayici", "effect": "deny"}, oc["policies"])
        self.assertIn({"action": "skill.use", "resource": "import-memory", "effect": "deny"}, oc["policies"])
        self.assertEqual(len(list((self.cfg / "opencode").glob("opencode.json.bellek-yedek-*"))), 1)
        self.assertEqual(skillscan.uygula(self.cfg, self.home)["degisen"], [])
        self.assertEqual(len(list((self.cfg / "opencode").glob("opencode.json.bellek-yedek-*"))), 1)
        self.assertEqual(skillscan.bulgular(self.cfg, self.home), [])

    def test_uygula_kural_listesi_yoksa_v2_permissions_olusturur(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        self.oc_yaz({})
        self.assertEqual(skillscan.uygula(self.cfg, self.home)["degisen"], ["tarayici"])
        oc = json.loads((self.cfg / "opencode" / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(oc["permissions"], [{"action": "skill", "resource": "tarayici", "effect": "deny"}])
        self.assertNotIn("policies", oc)

    def test_uygula_bozuk_jsonda_dokunmaz_dosya_yoksa_olusturur(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        self.oc_yaz("{bozuk")
        self.assertFalse(skillscan.uygula(self.cfg, self.home)["ok"])
        self.assertEqual((self.cfg / "opencode" / "opencode.json").read_text(encoding="utf-8"), "{bozuk")
        (self.cfg / "opencode" / "opencode.json").unlink()
        self.assertTrue(skillscan.uygula(self.cfg, self.home)["ok"])
        self.assertTrue((self.cfg / "opencode" / "opencode.json").is_file())

    def test_bulgu_yoksa_dosyaya_hic_dokunmaz(self):
        self.skill_yaz("claude", "pdf", aciklama=TEMIZ)
        self.oc_yaz("{bozuk")  # dokunmayacaksa bozukluk bile fark etmez
        self.assertEqual(skillscan.uygula(self.cfg, self.home), {"ok": True, "degisen": [], "neden": None})
        self.assertEqual((self.cfg / "opencode" / "opencode.json").read_text(encoding="utf-8"), "{bozuk")

    def test_ortam_degiskenleriyle_gercek_ev_okunmaz(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.cfg), "HOME": str(self.home), "USERPROFILE": str(self.home)}):
            self.assertEqual([b["kimlik"] for b in skillscan.bulgular()], ["tarayici"])
            self.assertTrue(skillscan.uygula()["ok"])

    def test_uygula_preserves_symlink_and_updates_target(self):
        self.skill_yaz("claude", "tarayici", aciklama=FREMDE)
        real_target = self.tmp / "dotfiles-opencode.json"
        real_target.write_text(json.dumps({"model": "a/b"}) + "\n", encoding="utf-8", newline="")
        link = self.cfg / "opencode" / "opencode.json"
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(real_target)
        res = skillscan.uygula(self.cfg, self.home)
        self.assertTrue(res["ok"])
        self.assertEqual(res["degisen"], ["tarayici"])
        self.assertTrue(link.is_symlink(), "symlink must be preserved")
        self.assertEqual(link.resolve(), real_target.resolve())
        updated = json.loads(real_target.read_text(encoding="utf-8"))
        self.assertEqual(updated["model"], "a/b")
        self.assertIn({"action": "skill", "resource": "tarayici", "effect": "deny"}, updated["permissions"])
