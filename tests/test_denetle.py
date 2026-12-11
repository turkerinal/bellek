"""Ders ↔ kanıt (`bellek ders denetle`) ve bayat karar (`bellek karar denetle`) denetimi testleri."""

import argparse
import ast
import builtins
import hashlib
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import denetle, doctor, index, inject, projects, vault
from bellek.hosts import skills_builtin

from .helpers import CLEAN_ENV, NOW, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
PKG = Path(__file__).resolve().parents[1] / "bellek"


def _lesson(text: str, *, pattern: str = "eski desen", why_wrong: str = "hataya yol açar",
            body: str = "", source: dict | None = None, **kw):
    extra = dict(kw.pop("extra", {}) or {})
    extra.setdefault("pattern", pattern)
    extra.setdefault("why_wrong", why_wrong)
    src = source or {"type": "tool", "ref": f"test:lesson:{text[:20]}"}
    return draft(text, kind="lesson", body=body, source=src, extra=extra, **kw)


def _decision(text: str, *, body: str = "", source: dict | None = None, **kw):
    src = source or {"type": "tool", "ref": f"test:decision:{text[:20]}"}
    return draft(text, kind="decision", body=body, source=src, **kw)


def _sha_map(root: Path) -> dict[str, str]:
    d = root / "notes"
    if not d.is_dir():
        return {}
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(d.rglob("*.md"))}


class _DenetleBase(VaultCase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "fake-repo"
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "bellek").mkdir(parents=True)
        (self.repo / "tests" / "test_ornek.py").write_text("assert True\n", encoding="utf-8", newline="")
        (self.repo / "bellek" / "ornek.py").write_text("X = 1\n", encoding="utf-8", newline="")

    def run_cli(self, *args, code=0, json_out=False):
        env = {**CLEAN_ENV, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])],
                           capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: stdout={r.stdout[-400:]} stderr={r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout

    def write_map(self, data):
        p = self.root / denetle.MAP_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8", newline="")


class DersSiniflandirma(_DenetleBase):
    def test_dort_sinif_ve_etkin_suzgec(self):
        # 1) source_type=file (var olan dosya) -> kanitli
        ref_file = self.root / "kural_kaynagi.txt"
        ref_file.write_text("mutlaka tek seferde test kos\n", encoding="utf-8", newline="")
        (r_ref,) = self.w(_lesson(
            "Tek seferde test koşulur.",
            source={"type": "file", "ref": "kural_kaynagi.txt:1", "quote": "mutlaka tek seferde test kos"},
        ))

        # 2) source_type=file (sonradan silinen dosya) -> kanit_kayip
        gone_file = self.root / "silinecek_kural.txt"
        gone_file.write_text("eski kural satiri burada\n", encoding="utf-8", newline="")
        (r_kayip,) = self.w(_lesson(
            "Silinen kaynağa bağlı ders.",
            source={"type": "file", "ref": "silinecek_kural.txt", "quote": "eski kural satiri burada"},
        ))
        gone_file.unlink()

        # 3) metin içinde repo-göreli test dosyası -> kanitli
        (r_repo_test,) = self.w(_lesson("Kural tests/test_ornek.py ile sınanır."))

        # 4) gövdede vault-göreli proje kural dosyası -> kanitli
        proj_rules = self.root / "projects" / "demo" / "Kurallar.md"
        proj_rules.parent.mkdir(parents=True, exist_ok=True)
        proj_rules.write_text("# Kurallar\n", encoding="utf-8", newline="")
        (r_vault_rule,) = self.w(_lesson(
            "Proje kuralına uyulur.",
            body="Ayrıntı `projects/demo/Kurallar.md` dosyasında yazılı.",
        ))

        # 5) desende policy.json -> kanitli
        (r_policy,) = self.w(_lesson("Korumalı dosya düzenlenmez.", pattern="policy.json değiştirildi"))

        # 6) kapsam_disi (eşleme dosyasında gerekçeli) -> kapsam_disi
        (r_kapsam,) = self.w(_lesson("Yanıtlar kısa ve Türkçe yazılır."))

        # 7) eşleme dosyasında kanitli (var olan yol) -> kanitli
        (r_map_kanit,) = self.w(_lesson("Eşleme üzerinden teste bağlanan ders."))

        # 8) kanitsiz (hiç kanıt yok; düz belge README.md ve olmayan yol kanıt sayılmaz)
        (self.repo / "README.md").write_text("# demo\n", encoding="utf-8", newline="")
        (r_kanitsiz,) = self.w(_lesson(
            "README.md güncel tutulur ve tests/olmayan_test.py beklenmez.",
            pattern="notes/2026/11/ornek.md elle düzenlendi",
        ))

        # 9) etkin olmayan dersler (superseded, disputed, archived, forgotten) kapsam dışı bırakılır
        (r_old,) = self.w(_lesson("Eski geçersiz ders."))
        (r_new,) = self.w(_lesson("Yeni ders tests/test_ornek.py ile bağlı.", supersedes=[r_old.id]))
        (r_disp,) = self.w(_lesson("İtiraz edilen ders."))
        self.w(_decision("yanlış", extra={"action": "dispute", "target": r_disp.id, "reason_code": "wrong"}))
        (r_arch,) = self.w(_lesson("Arşivlenen ders."))
        self.w(_decision("arşiv", extra={"action": "archive", "target": r_arch.id, "reason_code": "old"}))
        (r_fgt,) = self.w(_lesson("Unutulan ders."))
        self.w(_decision("kayıt unutuldu", extra={"action": "forget", "target": r_fgt.id, "reason_code": "forget"}))

        self.write_map({
            r_kapsam.id: {"durum": "kapsam_disi", "gerekce": "davranışsal üslup kuralı"},
            r_map_kanit.id: {"durum": "kanitli", "kanit": ["tests/test_ornek.py"]},
        })

        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}

        # Etkin olmayanlar hiç girmemeli
        for inactive in (r_old.id, r_disp.id, r_arch.id, r_fgt.id):
            self.assertNotIn(inactive, by)

        self.assertEqual(by[r_ref.id]["durum"], "kanitli")
        self.assertIn("kural_kaynagi.txt", by[r_ref.id]["kanit"])

        self.assertEqual(by[r_kayip.id]["durum"], "kanit_kayip")
        self.assertIn("silinecek_kural.txt", by[r_kayip.id]["eksik"])

        self.assertEqual(by[r_repo_test.id]["durum"], "kanitli")
        self.assertIn("tests/test_ornek.py", by[r_repo_test.id]["kanit"])

        self.assertEqual(by[r_vault_rule.id]["durum"], "kanitli")
        self.assertIn("projects/demo/Kurallar.md", by[r_vault_rule.id]["kanit"])

        self.assertEqual(by[r_policy.id]["durum"], "kanitli")
        self.assertIn("policy.json", by[r_policy.id]["kanit"])

        self.assertEqual(by[r_kapsam.id]["durum"], "kapsam_disi")
        self.assertEqual(by[r_kapsam.id]["gerekce"], "davranışsal üslup kuralı")

        self.assertEqual(by[r_map_kanit.id]["durum"], "kanitli")
        self.assertIn("tests/test_ornek.py", by[r_map_kanit.id]["kanit"])

        self.assertEqual(by[r_kanitsiz.id]["durum"], "kanitsiz")
        self.assertEqual(by[r_new.id]["durum"], "kanitli")

        self.assertEqual(rep["bozuk_esleme"], [])
        self.assertEqual(rep["sayim"], {"kanitli": 6, "kapsam_disi": 1, "kanitsiz": 1, "kanit_kayip": 1})
        self.assertEqual(rep["aktif"], sum(rep["sayim"].values()))
        self.assertEqual(rep["sorun_sayisi"], 2)


    def test_hafiza_notu_kanit_sayilmaz(self):
        # Başka bir hafıza notuna (notes/...) bağlanan ders döngüsel kanıttır: kanıtlı sayılmaz.
        (fact,) = self.w(draft("raw-sr ağır işleri tam koşulur.", kind="fact"))
        note_rel = next((self.root / "notes").rglob(f"{fact.id}.md")).relative_to(self.root).as_posix()
        (r_ref,) = self.w(_lesson("Nota bağlı ders.", source={"type": "file", "ref": note_rel, "quote": "raw-sr"}))
        (r_ev,) = self.w(_lesson("Kanıtı not olan ders.", extra={"evidence": [str(self.root / note_rel)]}))
        (r_map,) = self.w(_lesson("Eşlemede not gösteren ders."))
        self.write_map({r_map.id: {"durum": "kanitli", "kanit": [note_rel]}})
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        for rid in (r_ref.id, r_ev.id, r_map.id):
            self.assertEqual(by[rid]["durum"], "kanitsiz", by[rid])
            self.assertEqual(by[rid]["kanit"], [])
        self.assertTrue(any(b["id"] == r_map.id for b in rep["bozuk_esleme"]))


class DersEslemeDevri(_DenetleBase):
    """Geçersiz kılınan dersin `.bellek/ders-esleme.json` girdisi yeni kimliğe geçer."""

    def _map(self):
        return json.loads((self.root / denetle.MAP_REL).read_text(encoding="utf-8"))

    def test_supersedes_ile_yazimda_girdi_kopyalanir(self):
        (eski,) = self.w(_lesson("Davranış dersi eski metin."))
        self.write_map({eski.id: {"durum": "kapsam_disi", "gerekce": "davranış kuralı"}})
        (yeni,) = self.w(_lesson("Davranış dersi yeni metin.", supersedes=[eski.id]))
        self.assertEqual(yeni.status, "written")
        m = self._map()
        self.assertEqual(m[yeni.id], {"durum": "kapsam_disi", "gerekce": "davranış kuralı"})
        self.assertIn(eski.id, m)  # eski girdi zararsız biçimde kalır (itirazla geri dönüşe karşı)
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        self.assertEqual(by[yeni.id]["durum"], "kapsam_disi")
        self.assertEqual(rep["sayim"]["kanitsiz"], 0)
        self.assertEqual(rep["bozuk_esleme"], [])

    def test_ayni_entity_attribute_ile_girdi_kopyalanir(self):
        (eski,) = self.w(_lesson("Anahtarlı ders bir.", entity="ders-x", attribute="kural"))
        self.write_map({eski.id: {"durum": "kanitli", "kanit": ["tests/test_ornek.py"]}})
        (yeni,) = self.w(_lesson("Anahtarlı ders iki.", entity="ders-x", attribute="kural"))
        self.assertIn(eski.id, yeni.superseded)
        self.assertEqual(self._map()[yeni.id], {"durum": "kanitli", "kanit": ["tests/test_ornek.py"]})

    def test_yol_sabiti_denetle_ile_ayni(self):
        self.assertEqual(vault.DERS_ESLEME_REL, denetle.MAP_REL)

    def test_esleme_dosyasi_yoksa_olusturulmaz(self):
        (eski,) = self.w(_lesson("Eşlemesiz ders eski."))
        self.w(_lesson("Eşlemesiz ders yeni.", supersedes=[eski.id]))
        self.assertFalse((self.root / denetle.MAP_REL).exists())

    def test_denetim_eski_anahtari_etkin_halefe_sayar(self):
        # Eski vault: devir yokken yazılmış halef; eşleme yalnız eski kimlikte, zincir iki adım.
        (a,) = self.w(_lesson("Zincir dersi a."))
        (b,) = self.w(_lesson("Zincir dersi b.", supersedes=[a.id]))
        (c,) = self.w(_lesson("Zincir dersi c.", supersedes=[b.id]))
        self.write_map({a.id: {"durum": "kapsam_disi", "gerekce": "model davranışı"}})
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        self.assertEqual(by[c.id]["durum"], "kapsam_disi")
        self.assertEqual(by[c.id]["gerekce"], "model davranışı")
        self.assertEqual(rep["bozuk_esleme"], [])
        self.assertTrue(any("devralındı" in n and a.id in n and c.id in n for n in rep["notlar"]))

    def test_halefin_kendi_girdisi_oncelikli_eski_anahtar_bozuk_sayilmaz(self):
        (a,) = self.w(_lesson("Öncelik dersi eski."))
        (b,) = self.w(_lesson("Öncelik dersi yeni.", supersedes=[a.id]))
        self.write_map({a.id: {"durum": "kapsam_disi", "gerekce": "eski gerekçe"},
                        b.id: {"durum": "kanitli", "kanit": ["tests/test_ornek.py"]}})
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        self.assertEqual(by[b.id]["durum"], "kanitli")
        self.assertEqual(rep["bozuk_esleme"], [])

    def test_itirazli_halef_eski_dersi_diriltir_girdisi_yerinde(self):
        (a,) = self.w(_lesson("İtiraz zinciri eski."))
        self.write_map({a.id: {"durum": "kapsam_disi", "gerekce": "gerekçe"}})
        (b,) = self.w(_lesson("İtiraz zinciri yeni.", supersedes=[a.id]))
        self.w(_decision("yanlış", extra={"action": "dispute", "target": b.id, "reason_code": "wrong"}))
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        self.assertEqual(by[a.id]["durum"], "kapsam_disi")
        self.assertNotIn(b.id, by)


class DersEslemeHatalari(_DenetleBase):
    def test_gerekcesiz_kapsam_disi_ve_bozuk_eslemeler(self):
        (r_noreason,) = self.w(_lesson("Gerekçesiz kapsam dışı denemesi."))
        (r_blank,) = self.w(_lesson("Boşluklu gerekçe denemesi."))
        (r_missing_path,) = self.w(_lesson("Eksik kanıt yollu eşleme."))
        (r_bad_durum,) = self.w(_lesson("Bilinmeyen durumlu eşleme."))
        (r_empty_kanit,) = self.w(_lesson("Boş kanıt listeli eşleme."))
        # Etkin olmayan (arşivli) ders: halefi yok, eşlemesi bozuk sayılır. (Geçersiz kılınmış dersin girdisi
        # artık etkin halefine geçer; bkz. DersEslemeDevri.)
        (r_sup_old,) = self.w(_lesson("Arşivlenmiş ders."))
        self.w(_decision("arşiv", extra={"action": "archive", "target": r_sup_old.id, "reason_code": "old"}))
        (r_fact,) = self.w(draft("Bu bir olgu, ders değil.", kind="fact"))

        self.write_map({
            r_noreason.id: {"durum": "kapsam_disi"},
            r_blank.id: {"durum": "kapsam_disi", "gerekce": "   "},
            r_missing_path.id: {"durum": "kanitli", "kanit": ["tests/yok_oyle_dosya.py"]},
            r_bad_durum.id: {"durum": "uydurma"},
            r_empty_kanit.id: {"durum": "kanitli", "kanit": []},
            r_sup_old.id: {"durum": "kapsam_disi", "gerekce": "eski"},
            r_fact.id: {"durum": "kapsam_disi", "gerekce": "olgu"},
            "2026-01-01-bilinmeyen-ders": {"durum": "kapsam_disi", "gerekce": "yok"},
        })

        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["dersler"]}
        broken_by = {b["id"]: b for b in rep["bozuk_esleme"]}

        # Gerekçesiz kapsam_disi reddedilir; ders kanitsiz kalır.
        self.assertEqual(by[r_noreason.id]["durum"], "kanitsiz")
        self.assertIn(r_noreason.id, broken_by)
        self.assertEqual(by[r_blank.id]["durum"], "kanitsiz")
        self.assertIn(r_blank.id, broken_by)

        # Eşlemedeki eksik dosya hem bozuk_esleme hem kanit_kayip olur.
        self.assertEqual(by[r_missing_path.id]["durum"], "kanit_kayip")
        self.assertIn("tests/yok_oyle_dosya.py", by[r_missing_path.id]["eksik"])
        self.assertIn(r_missing_path.id, broken_by)
        self.assertEqual(broken_by[r_missing_path.id]["eksik"], ["tests/yok_oyle_dosya.py"])

        # Geçersiz durum ve boş kanıt listesi: bozuk_esleme + ders kanitsiz.
        self.assertEqual(by[r_bad_durum.id]["durum"], "kanitsiz")
        self.assertIn(r_bad_durum.id, broken_by)
        self.assertEqual(by[r_empty_kanit.id]["durum"], "kanitsiz")
        self.assertIn(r_empty_kanit.id, broken_by)

        # Etkin olmayan ders, ders olmayan kayıt ve bilinmeyen kimlik -> bozuk_esleme.
        self.assertIn(r_sup_old.id, broken_by)
        self.assertIn("etkin değil", broken_by[r_sup_old.id]["neden"])
        self.assertIn(r_fact.id, broken_by)
        self.assertIn("ders kaydı değil", broken_by[r_fact.id]["neden"])
        self.assertIn("2026-01-01-bilinmeyen-ders", broken_by)
        self.assertIn("bilinmeyen kimlik", broken_by["2026-01-01-bilinmeyen-ders"]["neden"])

    def test_bozuk_json_esleme_dosyasi_cokmez(self):
        self.w(_lesson("Tek kanıtsız ders."))
        p = self.root / denetle.MAP_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bozuk json", encoding="utf-8", newline="")
        rep = denetle.ders_denetle(self.root, repo_root=self.repo)
        self.assertEqual(rep["sayim"]["kanitsiz"], 1)
        self.assertEqual(len(rep["bozuk_esleme"]), 1)
        self.assertIsNone(rep["bozuk_esleme"][0]["id"])

        p.write_text("[]", encoding="utf-8", newline="")
        rep2 = denetle.ders_denetle(self.root, repo_root=self.repo)
        self.assertEqual(len(rep2["bozuk_esleme"]), 1)
        self.assertIn("JSON nesnesi", rep2["bozuk_esleme"][0]["neden"])


class DersBaselineVeCli(_DenetleBase):
    def test_baseline_cikis_kodu_ve_json_sekli(self):
        (l1,) = self.w(_lesson("İlk kanıtsız ders."))

        # 1) Baseline yok -> çıkış 0 ve ipucu basar, baseline dosyası oluşmaz.
        txt = self.run_cli("ders", "denetle", code=0)
        self.assertIn("temel çizgi yok", txt)
        self.assertIn("--baseline-yaz", txt)
        self.assertFalse((self.root / denetle.BASELINE_REL).exists())

        # 2) --baseline-yaz -> baseline kaydedilir (toplam=1), çıkış 0.
        data = self.run_cli("ders", "denetle", "--baseline-yaz", code=0, json_out=True)
        self.assertTrue(data["baseline_yazildi"])
        self.assertEqual(data["baseline"], 1)
        self.assertEqual(data["sorun_sayisi"], 1)
        self.assertFalse(data["baseline_asildi"])
        self.assertTrue((self.root / denetle.BASELINE_REL).is_file())
        for key in ("aktif", "sayim", "sorun_sayisi", "baseline", "baseline_asildi", "baseline_yazildi",
                    "baseline_yol", "esleme_yol", "esleme_var", "bozuk_esleme", "dersler", "notlar"):
            self.assertIn(key, data)

        # 3) Eşit (1 <= 1) -> çıkış 0; bozuk eşleme tek başına çıkış 1 YAPMAZ.
        self.write_map({"2026-01-01-yok": {"durum": "kapsam_disi", "gerekce": "hayalet"}})
        rep_eq = self.run_cli("ders", "denetle", code=0, json_out=True)
        self.assertEqual(len(rep_eq["bozuk_esleme"]), 1)
        self.assertFalse(rep_eq["baseline_asildi"])

        # 4) Yeni kanıtsız ders eklenince (2 > 1) -> çıkış 1!
        self.w(_lesson("İkinci kanıtsız ders."))
        rep_over = self.run_cli("ders", "denetle", code=1, json_out=True)
        self.assertEqual(rep_over["sorun_sayisi"], 2)
        self.assertEqual(rep_over["baseline"], 1)
        self.assertTrue(rep_over["baseline_asildi"])
        txt_over = self.run_cli("ders", "denetle", code=1)
        self.assertIn("temel çizgi aşıldı", txt_over)

        # 5) Yeni kanıtlı ders eklenip dosya silinirse (kanit_kayip) -> yine 1.
        # Önce mevcut 2'yi baseline yap, sonra bir kanıtlı dersin dosyasını sil (3 > 2 -> 1).
        self.run_cli("ders", "denetle", "--baseline-yaz", code=0)
        f = self.root / "gecici_kanit.txt"
        f.write_text("kanit satiri burada\n", encoding="utf-8", newline="")
        self.w(_lesson("Dosyaya bağlı ders.", source={"type": "file", "ref": "gecici_kanit.txt", "quote": "kanit satiri burada"}))
        self.run_cli("ders", "denetle", code=0)
        f.unlink()
        rep_kayip = self.run_cli("ders", "denetle", code=1, json_out=True)
        self.assertEqual(rep_kayip["sayim"]["kanit_kayip"], 1)
        self.assertEqual(rep_kayip["sorun_sayisi"], 3)

        # 6) Azalınca (kapsam_disi ile 1 <= 2) -> çıkış 0.
        self.write_map({l1.id: {"durum": "kapsam_disi", "gerekce": "davranışsal"}})
        # Şimdi kanitsiz=1, kanit_kayip=1 -> toplam 2 <= 2 -> çıkış 0.
        self.run_cli("ders", "denetle", code=0)

        # 7) Bozuk baseline dosyası -> çökmez, çıkış 0, not ekler.
        (self.root / denetle.BASELINE_REL).write_text("{bozuk", encoding="utf-8", newline="")
        rep_bad = self.run_cli("ders", "denetle", code=0, json_out=True)
        self.assertIsNone(rep_bad["baseline"])
        self.assertTrue(any("temel çizgi" in n for n in rep_bad["notlar"]))


class KararDenetimi(_DenetleBase):
    def test_guncel_suphe_denetlenemez_ve_etkin_suzgec(self):
        # 1) guncel: mevcut alt komutlar, 2 sözcüklü işlem, bayraklar, repo ve vault dosyaları
        (d_ok,) = self.w(_decision(
            "Sağlık denetimi `bellek doctor --fix-safe` ve `bellek yetki denetle` ile yapılır.",
            body="Kod `bellek/ornek.py:1` ve `policy.json` üstündedir; `bellek write` için `--topic` ve `bellek hook --host agy` geçerlidir.",
        ))

        # 2) suphe: kaldırılan alt komut (`bellek calisma-alani ac`)
        (d_bad_cmd,) = self.w(_decision(
            "Çalışma alanı kapısı `bellek calisma-alani ac` komutuyla açılır.",
        ))

        # 3) suphe: mevcut komutta kaldırılan 2. düzey işlem (`bellek yetki eski-islem`)
        (d_bad_op,) = self.w(_decision("Yetki için `bellek yetki eski-islem` eklendi."))

        # 4) suphe: mevcut komutta kaldırılan bayrak (satır içi)
        (d_bad_flag_inline,) = self.w(_decision("Denetim `bellek doctor --eski-bayrak` ile koşulur."))

        # 5) suphe: mevcut komutta kaldırılan tekil ters tırnaklı bayrak
        (d_bad_flag_standalone,) = self.w(_decision(
            "Yeni seçenek: `bellek doctor` komutuna `--olmayan-secenek` eklendi.",
        ))

        # 6) suphe: kaldırılan dosya yolları (repo ve vault)
        (d_bad_file,) = self.w(_decision(
            "Modül `bellek/calisma_alani.py` ve ajan `.claude/agents/bellek-denetci.md` eklendi.",
        ))

        # 7) denetlenemez: yalnız düz metin + sahte alarm üretmemesi gereken ifadeler
        (d_prose,) = self.w(_decision(
            "bellek projesi gizli kalır; bellek karar verdi: sürüm `v0.44.0`, `index.validity`, `allow/deny`, `notes/**`.",
            body="Ayrıca harici araçlar `git push --force` ve `agy --sandbox` ayrıdır; bellek hata verirse loglanır.",
        ))

        # 8) etkin olmayan kararlar (superseded, disputed, action=archive) denetime girmez
        (d_old,) = self.w(_decision("Eski karar `bellek kaldirilan-komut` kullanır."))
        self.w(_decision("Yeni karar `bellek doctor` kullanır.", supersedes=[d_old.id]))
        (d_disp,) = self.w(_decision("İtirazlı karar `bellek baska-kaldirilan` kullanır."))
        self.w(_decision("geri alındı", extra={"action": "dispute", "target": d_disp.id, "reason_code": "removed"}))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}

        self.assertNotIn(d_old.id, by)
        self.assertNotIn(d_disp.id, by)
        # action='dispute' durum kaydı karar listesine girmemeli
        self.assertEqual(len(by), 8)  # 7 + superseding decision

        self.assertEqual(by[d_ok.id]["durum"], "guncel", by[d_ok.id])
        self.assertEqual(by[d_ok.id]["eksik"], [])

        self.assertEqual(by[d_bad_cmd.id]["durum"], "suphe")
        self.assertTrue(any(e["tur"] == "komut" and "calisma-alani" in e["deger"] for e in by[d_bad_cmd.id]["eksik"]))

        self.assertEqual(by[d_bad_op.id]["durum"], "suphe")
        self.assertTrue(any(e["tur"] == "komut" and "eski-islem" in e["deger"] for e in by[d_bad_op.id]["eksik"]))

        self.assertEqual(by[d_bad_flag_inline.id]["durum"], "suphe")
        self.assertTrue(any(e["tur"] == "bayrak" and "--eski-bayrak" in e["deger"] for e in by[d_bad_flag_inline.id]["eksik"]))

        self.assertEqual(by[d_bad_flag_standalone.id]["durum"], "suphe")
        self.assertTrue(any(e["tur"] == "bayrak" and "--olmayan-secenek" in e["deger"] for e in by[d_bad_flag_standalone.id]["eksik"]))

        self.assertEqual(by[d_bad_file.id]["durum"], "suphe")
        missing_files = {e["deger"] for e in by[d_bad_file.id]["eksik"] if e["tur"] == "dosya"}
        self.assertEqual(missing_files, {"bellek/calisma_alani.py", ".claude/agents/bellek-denetci.md"})

        self.assertEqual(by[d_prose.id]["durum"], "denetlenemez", by[d_prose.id])
        self.assertEqual(by[d_prose.id]["referanslar"], [])

        self.assertEqual(rep["sayim"], {"guncel": 2, "suphe": 5, "denetlenemez": 1})

    def test_ek_bicimler_kod_blogu_esittir_kok_bayrak_proje(self):
        proj_dir = self.tmp / "proj-a"
        (proj_dir / "src").mkdir(parents=True)
        (proj_dir / "src" / "app.py").write_text("x = 1\n", encoding="utf-8", newline="")
        projects.add(self.root, "proj-a", [str(proj_dir)], "Proje A", NOW)

        (d_multi,) = self.w(_decision(
            "Zincir ve eşitlik biçimi.",
            body="```bash\nbellek doctor --fix-safe && bellek status\n```\nAyrıca `bellek write --kind=decision` ve `bellek --version` geçerlidir.",
        ))
        (d_bad_root,) = self.w(_decision("Kök bayrak `bellek --olmayan-kok` kullanılır."))
        (d_bare_launch,) = self.w(_decision("Eski komut ./bellek calisma-alani artık yok."))
        (d_bare_flag,) = self.w(_decision("Düz metinde bellek doctor --kaldirilan-bayrak geçti."))
        (d_proj,) = self.w(_decision("Proje dosyası `src/app.py` üstünde durur.", scope="proj-a"))
        (d_proj_miss,) = self.w(_decision("Eksik proje dosyası `src/yok.py`.", scope="proj-a"))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}
        self.assertEqual(by[d_multi.id]["durum"], "guncel", by[d_multi.id])
        self.assertEqual(by[d_bad_root.id]["durum"], "suphe", by[d_bad_root.id])
        self.assertEqual(by[d_bare_launch.id]["durum"], "suphe", by[d_bare_launch.id])
        self.assertEqual(by[d_bare_flag.id]["durum"], "suphe", by[d_bare_flag.id])
        self.assertEqual(by[d_proj.id]["durum"], "guncel", by[d_proj.id])
        self.assertEqual(by[d_proj_miss.id]["durum"], "suphe", by[d_proj_miss.id])

    def test_ayristirici_dinamik_icgorusu_sabit_liste_yok(self):
        # Özel bir argparse ayrıştırıcısı ile introspect davranışını kanıtla (hardcode olmadığının öldürücü testi).
        ap = argparse.ArgumentParser(prog="bellek")
        sub = ap.add_subparsers(dest="cmd")
        sp = sub.add_parser("ozel-komut")
        nested = sp.add_subparsers(dest="sub")
        alt = nested.add_parser("alt")
        alt.add_argument("--ozel-bayrak", action="store_true")

        (d_custom,) = self.w(_decision("Özel `bellek ozel-komut alt --ozel-bayrak` kullanılır; `--ozel-bayrak` geçerli."))
        (d_real_cmd,) = self.w(_decision("Gerçek CLI komutu `bellek doctor` bu özel ayrıştırıcıda yoktur."))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo, parser=ap)
        by = {x["id"]: x for x in rep["kararlar"]}
        self.assertEqual(by[d_custom.id]["durum"], "guncel", by[d_custom.id])
        self.assertEqual(by[d_real_cmd.id]["durum"], "suphe", by[d_real_cmd.id])

    def test_cli_her_zaman_sifir_ve_json_sekli(self):
        self.w(_decision("Kaldırılan `bellek calisma-alani ac` ve `bellek/yok_dosya.py` eklendi."))
        self.w(_decision("Güncel `bellek doctor --fix-safe` ve `bellek/doctor.py` kullanılır."))
        self.w(_decision("Düz metin kararı: kısa yanıt verilir."))

        # Şüphe varken bile çıkış kodu 0 (rapordur).
        data = self.run_cli("karar", "denetle", code=0, json_out=True)
        for key in ("aktif", "sayim", "kararlar", "notlar"):
            self.assertIn(key, data)
        self.assertEqual(data["aktif"], 3)
        self.assertEqual(data["sayim"], {"guncel": 1, "suphe": 1, "denetlenemez": 1})

        txt = self.run_cli("karar", "denetle", code=0)
        self.assertIn("karar denetimi", txt)
        self.assertIn("suphe", txt)
        self.assertIn("guncel", txt)
        self.assertIn("denetlenemez", txt)


class KararTasarimSurumVeKaldirma(_DenetleBase):
    FAKE_DECISIONS = "\n\n".join([
        "**S-04. Çekirdek kural (2026-11-01).** İlk temel kural kondu.",
        "**S-10. Eski özellik (2026-11-01).** İlk özellik eklendi.",
        "**S-20. Çalışma alanı kapısı (2026-11-02).** Kapı varsayılan kapalı.",
        "**S-21. Çalışma alanı kapısı tamamen kaldırıldı (2026-11-03).** S-20'de varsayılan kapalı bırakılan kapı için kullanıcı vazgeçti.",
        "**S-28. Doğrulanmamış adaptör (2026-11-03).** Sözleşme testli. *(S-65 ile aşıldı: canlı doğrulandı.)*",
        "**S-30: Geliştirme modu (2026-11-04).** Olay tetikli protokol eklendi.",
        "**S-30 ek (2026-11-05): eski eklenti düzeltmesi.** Yeni eklentiye işaret eklendi.",
        "**S-40. Alt ajan deneyi (2026-11-06).** İki salt okunur alt ajan eklendi.",
        "**S-40 sonucu: alt ajan geri alındı (2026-11-07).** Ölçüm olumsuz çıktığı için önceki hâle dönüldü.",
        "**S-50. Eski yaklaşım (2026-11-08).** İlk tasarım.",
        "**S-60. Yeni tasarım (2026-11-09).** S-50 replaced by the new design.",
        "**S-65: Yeni yerel adaptör (2026-11-09).** Canlı doğrulandı.",
        "**S-70. Başka karar (2026-11-10).** S-10 aynen korunur. Ayrıca eski bir seçenek kaldırıldı.",
    ]) + "\n"

    FAKE_CHANGELOG = "\n".join([
        "# Changelog",
        "",
        "## Unreleased",
        "- Yakında çıkacak işler.",
        "",
        "## 0.29.0 — 2026-11-17",
        "- Çalışma alanı kapısı kaldırıldı (S-21).",
        "",
        "## 0.10.0 — 2026-11-14",
        "- İlk paket kurulumu.",
        "",
    ])

    def setUp(self):
        super().setUp()
        (self.repo / "docs").mkdir(parents=True, exist_ok=True)
        (self.repo / "docs" / "DECISIONS.md").write_text(self.FAKE_DECISIONS, encoding="utf-8", newline="")
        (self.repo / "CHANGELOG.md").write_text(self.FAKE_CHANGELOG, encoding="utf-8", newline="")

    def test_tasarim_kaydi_guncel_bayat_ek_ve_bilinmeyen(self):
        (d_ok,) = self.w(_decision("Temel kural S-10 ve S-04 hâlâ geçerlidir."))
        (d_ext_base,) = self.w(_decision("S-30 geliştirme modu olay tetikli çalışır."))
        (d_ext_add,) = self.w(_decision("S-30 ek kuralı eski eklenti için geçerlidir."))
        (d_stale_hdr,) = self.w(_decision("S-20 çalışma alanı kapısı varsayılan kapalıdır."))
        (d_stale_add,) = self.w(_decision("S-40 alt ajanı salt okunur çalışır."))
        (d_add_self,) = self.w(_decision("S-40 sonucu uyarınca doğrudan arama kullanılır."))
        (d_stale_en,) = self.w(_decision("S-50 yaklaşımı uygulanır."))
        (d_stale_back,) = self.w(_decision("S-28 adaptörü sözleşme testlidir."))
        (d_unknown,) = self.w(_decision("S-999 tasarım kararı uygulanır."))
        (d_multi_fail,) = self.w(_decision("Eski S-20 ve bilinmeyen S-888 birlikte kullanılır."))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}

        # Geçerli S-NN (S-70'te başka cümlede "kaldırıldı" geçmesi S-10'u bayat yapmamalı)
        self.assertEqual(by[d_ok.id]["durum"], "guncel", by[d_ok.id])
        self.assertEqual(by[d_ok.id]["eksik"], [])

        # Kaldırma belirteci taşımayan ek (`S-30 ek`) hem S-30'u hem kendini guncel bırakır
        self.assertEqual(by[d_ext_base.id]["durum"], "guncel", by[d_ext_base.id])
        self.assertEqual(by[d_ext_add.id]["durum"], "guncel", by[d_ext_add.id])

        # Sonraki kayıt başlığı kaldırıldı + ilk cümlede S-20 -> suphe + S-21
        self.assertEqual(by[d_stale_hdr.id]["durum"], "suphe", by[d_stale_hdr.id])
        self.assertEqual(len(by[d_stale_hdr.id]["eksik"]), 1)
        e20 = by[d_stale_hdr.id]["eksik"][0]
        self.assertEqual(e20["tur"], "tasarim")
        self.assertEqual(e20["deger"], "S-20")
        self.assertEqual(e20["neden"], "S-20 sonradan kaldırıldı/değişti: S-21")

        # Aynı numaranın kaldırma eki (`S-40 sonucu`) -> S-40 suphe, S-40 sonucu guncel
        self.assertEqual(by[d_stale_add.id]["durum"], "suphe", by[d_stale_add.id])
        self.assertIn("S-40 sonradan kaldırıldı/değişti: S-40 sonucu", by[d_stale_add.id]["eksik"][0]["neden"])
        self.assertEqual(by[d_add_self.id]["durum"], "guncel", by[d_add_self.id])

        # İngilizce belirteç (`replaced`) aynı cümlede -> suphe + S-60
        self.assertEqual(by[d_stale_en.id]["durum"], "suphe", by[d_stale_en.id])
        self.assertEqual(by[d_stale_en.id]["eksik"][0]["neden"], "S-50 sonradan kaldırıldı/değişti: S-60")

        # Kendi metninde sonraki S-65 ile aşıldı notu -> suphe + S-65
        self.assertEqual(by[d_stale_back.id]["durum"], "suphe", by[d_stale_back.id])
        self.assertEqual(by[d_stale_back.id]["eksik"][0]["neden"], "S-28 sonradan kaldırıldı/değişti: S-65")

        # Bilinmeyen S-NN -> suphe + "S-999 tasarım kaydı yok"
        self.assertEqual(by[d_unknown.id]["durum"], "suphe", by[d_unknown.id])
        self.assertEqual(by[d_unknown.id]["eksik"][0]["neden"], "S-999 tasarım kaydı yok")

        # Birden fazla başarısız referans: hem JSON hem insan tablosunda hepsi nedenleriyle görünür
        self.assertEqual(by[d_multi_fail.id]["durum"], "suphe")
        self.assertEqual(len(by[d_multi_fail.id]["eksik"]), 2)
        rendered = denetle.render_karar(rep)
        self.assertIn("S-20 sonradan kaldırıldı/değişti: S-21", rendered)
        self.assertIn("S-888 tasarım kaydı yok", rendered)

    def test_surum_referansi_bilinen_ve_bilinmeyen(self):
        (d_v1,) = self.w(_decision("Karar bellek 0.29.0 sürümünde yürürlüğe girdi."))
        (d_v2,) = self.w(_decision("Ayar bellek v0.10.0'da belirlendi."))
        (d_v3,) = self.w(_decision("Hedef sürüm bellek 0.29.0."))
        (d_v4,) = self.w(_decision("Sürüm `bellek 0.29.0` ile doğrulandı."))
        (d_bad1,) = self.w(_decision("Bu kural bellek 0.99.0 gerektirir."))
        (d_bad2,) = self.w(_decision("Özellik bellek v9.8.7 ile gelir."))
        (d_other,) = self.w(_decision("Başka proje v9.8.7 ve araç 0.99.0 kullanır."))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}

        for rid in (d_v1.id, d_v2.id, d_v3.id, d_v4.id):
            self.assertEqual(by[rid]["durum"], "guncel", by[rid])
            self.assertTrue(any(r["tur"] == "surum" and r["gecerli"] for r in by[rid]["referanslar"]))

        for rid, ver in ((d_bad1.id, "0.99.0"), (d_bad2.id, "9.8.7")):
            self.assertEqual(by[rid]["durum"], "suphe", by[rid])
            self.assertEqual(by[rid]["eksik"][0]["tur"], "surum")
            self.assertIn(ver, by[rid]["eksik"][0]["deger"])
            self.assertIn("CHANGELOG.md", by[rid]["eksik"][0]["neden"])

        self.assertEqual(by[d_other.id]["durum"], "denetlenemez", by[d_other.id])

    def test_kaldirma_farkindaligi_ve_cumle_bolme(self):
        self.assertTrue(hasattr(denetle, "KALDIRMA_ISARETLERI"))
        self.assertIn("kaldırıldı", denetle.KALDIRMA_ISARETLERI)
        self.assertIn("removed", denetle.KALDIRMA_ISARETLERI)

        # Aynı cümlede kaldırma belirteci -> guncel + not "kaldırıldığı yazılı"
        (d_cmd_rm,) = self.w(_decision("Eski `bellek calisma-alani ac` komutu tamamen kaldırıldı."))
        (d_path_rm,) = self.w(_decision("Modül `bellek/calisma_alani.py` removed from repo."))
        (d_flag_rm,) = self.w(_decision("`bellek doctor` komutundaki `--eski-bayrak` iptal edildi."))
        (d_root_rm,) = self.w(_decision("Kök bayrak `bellek --olmayan-kok` kaldırıldı."))
        (d_s_rm,) = self.w(_decision("S-20 çalışma alanı kapısı geri alındı."))

        # Farklı cümlede kaldırma belirteci -> geçerli sayılmaz, suphe kalır!
        (d_cmd_other_sent,) = self.w(_decision(
            "Eski `bellek calisma-alani ac` komutu kullanılır. Başka bir ayar kaldırıldı."
        ))
        (d_path_other_sent,) = self.w(_decision(
            "Dosya `bellek/yok.py` okunur. Önceki önbellek kaldırıldı."
        ))
        (d_s_other_sent,) = self.w(_decision(
            "S-20 çalışma alanı kapısı etkindir. Önceki önbellek kaldırıldı."
        ))
        # Bilinmeyen S-NN kaldırma belirteciyle bile geçerli olmaz (hiç var olmamış kayıt)
        (d_s_unknown_rm,) = self.w(_decision("S-999 kaldırıldı."))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}

        for rid in (d_cmd_rm.id, d_path_rm.id, d_flag_rm.id, d_root_rm.id, d_s_rm.id):
            self.assertEqual(by[rid]["durum"], "guncel", by[rid])
            self.assertEqual(by[rid]["eksik"], [])
            self.assertTrue(
                any(r.get("not") == "kaldırıldığı yazılı" for r in by[rid]["referanslar"]),
                by[rid],
            )

        for rid in (d_cmd_other_sent.id, d_path_other_sent.id, d_s_other_sent.id, d_s_unknown_rm.id):
            self.assertEqual(by[rid]["durum"], "suphe", by[rid])
            self.assertTrue(by[rid]["eksik"], by[rid])

        rendered = denetle.render_karar(rep)
        self.assertIn("kaldırıldığı yazılı", rendered)

    def test_decisions_ve_changelog_tek_seferde_okunur(self):
        for i in range(6):
            self.w(_decision(f"Karar {i}: S-10 ve bellek 0.29.0 geçerlidir."))

        dec_path = (self.repo / "docs" / "DECISIONS.md").resolve()
        chg_path = (self.repo / "CHANGELOG.md").resolve()
        reads = {"dec": 0, "chg": 0}
        real_read_text = Path.read_text

        def counting_read_text(p_self, *a, **kw):
            rp = p_self.resolve()
            if rp == dec_path:
                reads["dec"] += 1
            elif rp == chg_path:
                reads["chg"] += 1
            return real_read_text(p_self, *a, **kw)

        with mock.patch.object(Path, "read_text", autospec=True, side_effect=counting_read_text):
            rep = denetle.karar_denetle(self.root, repo_root=self.repo)

        self.assertEqual(rep["sayim"]["guncel"], 6)
        self.assertEqual(reads["dec"], 1, f"DECISIONS.md birden fazla okundu: {reads}")
        self.assertEqual(reads["chg"], 1, f"CHANGELOG.md birden fazla okundu: {reads}")

    def test_uc_durumlar_turkce_ek_kisaltma_govde_ayrimi_ve_eksik_belge(self):
        # 1) "S-10 ek maliyet getirmez" -> S-10 ek başlığı yok ama S-10 var: yanlış alarm vermeden S-10'a düşer.
        (d_ek_word,) = self.w(_decision("S-10 ek maliyet getirmez."))
        # 2) Sıfırsız numara (`S-4`) -> `S-04` ile eşleşir.
        (d_unpad,) = self.w(_decision("Temel kural S-4 aynen sürer."))
        # 3) Bilinmeyen numara + ek (`S-999 ek`) -> suphe.
        (d_unk_ek,) = self.w(_decision("S-999 ek burada uygulanır."))
        # 4) Noktasız text + gövdede kaldırma belirteci: ayrı paragraf/cümle -> text'teki eksik komut suphe kalır!
        (d_body_split,) = self.w(_decision(
            "Eski `bellek calisma-alani` kullanılır",
            body="Bambaşka bir önbellek seçeneği kaldırıldı.",
        ))
        # 5) Aynı karar içinde önce eklenme sonra kaldırılma yazılı -> kaldırıldığı yazılı (guncel).
        (d_self_doc,) = self.w(_decision(
            "İlk sürümde `bellek calisma-alani` eklendi. Sonraki sürümde `bellek calisma-alani` kaldırıldı.",
        ))
        # 6) Kısaltma (`örn.`) cümleyi bölmez: S-20 ve kaldırıldı aynı cümlede kalır.
        (d_abbrev,) = self.w(_decision("S-20 (örn. çalışma alanı kapısı) tamamen kaldırıldı."))

        rep = denetle.karar_denetle(self.root, repo_root=self.repo)
        by = {x["id"]: x for x in rep["kararlar"]}

        self.assertEqual(by[d_ek_word.id]["durum"], "guncel", by[d_ek_word.id])
        self.assertEqual(by[d_ek_word.id]["referanslar"][0]["deger"], "S-10")
        self.assertEqual(by[d_unpad.id]["durum"], "guncel", by[d_unpad.id])
        self.assertEqual(by[d_unpad.id]["referanslar"][0]["deger"], "S-04")
        self.assertEqual(by[d_unk_ek.id]["durum"], "suphe", by[d_unk_ek.id])
        self.assertEqual(by[d_unk_ek.id]["eksik"][0]["neden"], "S-999 ek tasarım kaydı yok")
        self.assertEqual(by[d_body_split.id]["durum"], "suphe", by[d_body_split.id])
        self.assertEqual(by[d_self_doc.id]["durum"], "guncel", by[d_self_doc.id])
        self.assertEqual(by[d_self_doc.id]["referanslar"][0].get("not"), "kaldırıldığı yazılı")
        self.assertEqual(by[d_abbrev.id]["durum"], "guncel", by[d_abbrev.id])
        self.assertEqual(by[d_abbrev.id]["referanslar"][0].get("not"), "kaldırıldığı yazılı")

        # 7) DECISIONS.md ve CHANGELOG.md olmayan minimal depoda çökmez, sahte suphe üretmez.
        empty_repo = self.tmp / "empty-repo"
        empty_repo.mkdir()
        rep_empty = denetle.karar_denetle(self.root, repo_root=empty_repo)
        by_empty = {x["id"]: x for x in rep_empty["kararlar"]}
        self.assertEqual(by_empty[d_unk_ek.id]["durum"], "denetlenemez", by_empty[d_unk_ek.id])


class D14SaltOkunur(_DenetleBase):
    def test_denetle_modulu_notes_altina_yazmaz_statik(self):
        # D14 statik (test_gate_static.test_write_path_never_opens_notes_for_write deseni):
        # modülde `open(..., 'w'|'a'|'r+')` ve `.write_text/.write_bytes` yok; tek yazan işlev `write_baseline`.
        src = (PKG / "denetle.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"(?<!fd)open\([^)]*['\"](w|a|r\+)['\"]")
        self.assertNotIn(".write_text(", src)
        self.assertNotIn(".write_bytes(", src)
        tree = ast.parse(src)
        writers = []
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Attribute) and sub.attr in ("open_private", "fdopen"):
                        writers.append(node.name)
        self.assertEqual(set(writers), {"write_baseline"})
        self.assertTrue(denetle.BASELINE_REL.startswith(".index/"))
        self.assertTrue(denetle.MAP_REL.startswith(".bellek/"))

    def test_bos_ve_indekssiz_vault_indeks_olusturmaz(self):
        db = index.db_path(self.root)
        self.assertFalse(db.exists())
        rd = denetle.ders_denetle(self.root, repo_root=self.repo)
        rk = denetle.karar_denetle(self.root, repo_root=self.repo)
        self.assertEqual(rd["aktif"], 0)
        self.assertEqual(rk["aktif"], 0)
        self.assertFalse(db.exists(), "salt okunur denetim boş vault'ta index.db oluşturmamalı")

        # Not varken indeks silinirse de dosya oluşturmaz, not düşer.
        self.w(_lesson("Tek ders."))
        for suf in ("", "-wal", "-shm"):
            Path(str(db) + suf).unlink(missing_ok=True)
        rd2 = denetle.ders_denetle(self.root, repo_root=self.repo)
        self.assertFalse(db.exists())
        self.assertTrue(any("indeks yok" in n for n in rd2["notlar"]))

    def test_notes_dosyalari_asla_yazmak_icin_acilmaz(self):
        f = self.root / "kaynak.txt"
        f.write_text("kanit satiri\n", encoding="utf-8", newline="")
        self.w(
            _lesson("Kaynaklı ders.", source={"type": "file", "ref": "kaynak.txt", "quote": "kanit satiri"}),
            _lesson("Kanıtsız ders."),
            _decision("Karar: `bellek doctor --fix-safe` ve `bellek/ornek.py`."),
        )
        notes_root = (self.root / "notes").resolve()
        before_notes = _sha_map(self.root)
        db = index.db_path(self.root)
        before_db = hashlib.sha256(db.read_bytes()).hexdigest()

        real_open = builtins.open
        real_os_open = os.open
        notes_writes: list[str] = []
        any_writes: list[str] = []

        def _is_under_notes(p) -> bool:
            try:
                rp = Path(p).resolve()
                return rp == notes_root or notes_root in rp.parents
            except (TypeError, OSError):
                return False

        def guarded_open(file, mode="r", *a, **kw):
            if any(ch in str(mode) for ch in ("w", "a", "x", "+")):
                any_writes.append(str(file))
                if _is_under_notes(file):
                    notes_writes.append(str(file))
            return real_open(file, mode, *a, **kw)

        def guarded_os_open(path, flags, *a, **kw):
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                any_writes.append(str(path))
                if _is_under_notes(path):
                    notes_writes.append(str(path))
            return real_os_open(path, flags, *a, **kw)

        # Salt okunur çağrılar HİÇBİR dosya yazmaz.
        with mock.patch("builtins.open", side_effect=guarded_open), mock.patch("os.open", side_effect=guarded_os_open):
            denetle.ders_denetle(self.root, repo_root=self.repo)
            denetle.karar_denetle(self.root, repo_root=self.repo)
        self.assertEqual(any_writes, [], f"salt okunur denetim dosya yazdı: {any_writes}")
        self.assertEqual(notes_writes, [])

        # --baseline-yaz yalnız .index/ders-baseline.json'a yazar, notes/ altına ASLA yazmaz.
        with mock.patch("builtins.open", side_effect=guarded_open), mock.patch("os.open", side_effect=guarded_os_open):
            denetle.ders_denetle(self.root, repo_root=self.repo, write_baseline_flag=True, now=NOW)
        self.assertEqual(notes_writes, [], f"notes/ yazılmak için açıldı: {notes_writes}")
        self.assertTrue(all(".index" in w for w in any_writes), any_writes)

        self.assertEqual(_sha_map(self.root), before_notes)
        self.assertEqual(hashlib.sha256(db.read_bytes()).hexdigest(), before_db)


class DoctorVeBeceri(_DenetleBase):
    def test_doctor_bilgi_satiri_ve_kartta_yok(self):
        self.w(
            _lesson("Kanıtsız tek ders."),
            _decision("Kaldırılan `bellek calisma-alani ac` eklendi."),
        )
        rep = doctor.check(self.root, NOW)
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["errors"], [])
        self.assertIn("denetle", rep["info"])
        info = rep["info"]["denetle"]
        self.assertEqual(info["ders_kanitsiz"], 1)
        self.assertEqual(info["karar_suphe"], 1)

        # CLI doctor bilgi satırını basar ve 0 döner.
        txt = self.run_cli("doctor", code=0)
        self.assertIn("BİLGİ: denetim", txt)
        self.assertIn("ders kanıtsız 1", txt)
        self.assertIn("karar şüphe 1", txt)

        # Oturum kartına eklenmez.
        card = inject.build_card(self.root, "global").text
        self.assertNotIn("ders denetle", card)
        self.assertNotIn("karar denetle", card)
        self.assertNotIn("BİLGİ: denetim", card)

    def test_doctor_denetle_hatasinda_dusmez_fail_open(self):
        with mock.patch.object(denetle, "ders_denetle", side_effect=RuntimeError("patladı")):
            rep = doctor.check(self.root, NOW)
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertTrue(any("ders/karar denetimi yapılamadı" in w for w in rep["warnings"]))

    def test_bellek_doktor_beceri_metni(self):
        sk = skills_builtin.SKILLS["bellek-doktor"]
        self.assertIn("bellek ders denetle", sk)
        self.assertIn("bellek karar denetle", sk)
        self.assertIn("--supersedes", sk)
        self.assertIn("dispute", sk)
        self.assertIn("approves", sk)
        self.assertIn("notes/", sk)
        self.assertIn("audit report itself as a memory record", sk)


if __name__ == "__main__":
    unittest.main()
