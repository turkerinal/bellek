"""Cihaz dalları senkronu (S-128, P2): üç vault kopyası + yerel çıplak (bare) uzak depo.

`cihazlar.mod` = "dalli" iken uydu yalnız kendi `cihaz/<id>` dalına gönderir, ana dalı yalnız yönetici
birleştirir. Kimlik/rol çekirdeği (P1, `bellek.cihaz`) bu testlerde küçük bir taklitle sağlanır: cihaz kimliği
"şu an hangi cihazdayız" bağlamından, mod ve yönetici `policy.json`daki `cihazlar` anahtarından okunur. Cihaz
adları uydurmadır (cihaz-ornek-a gibi); ağ yoktur.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from bellek import senkron, vault, vcs

from .helpers import NOW, draft

ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}
IDENT = ("-c", "user.name=test", "-c", "user.email=test@localhost")
A, B, C = "cihaz-ornek-a", "cihaz-ornek-b", "cihaz-ornek-c"


def git(root, *args):
    return subprocess.run(["git", *IDENT, "-C", str(root), *args], capture_output=True, text=True)


class _Taklit:
    """P1 arayüzünün taklidi: kimlik(), mod(root), rol(root), yonetici_mi(root)."""

    def __init__(self):
        self.cihaz = None

    @staticmethod
    def _ayar(root):
        try:
            pol = json.loads((Path(root) / "policy.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        v = pol.get("cihazlar")
        return v if isinstance(v, dict) else {}

    def kimlik(self):
        misafir = self.cihaz == "duet-web"
        return {"id": self.cihaz or "cihaz-0000000000", "ad": self.cihaz, "misafir": misafir,
                "tanitildi": bool(self.cihaz), "eski": None, "olusturma": None}

    def kayit_tazele(self, root, now):
        k = self.kimlik()
        if not k["tanitildi"]:
            return {"yazildi": False, "yol": None}
        p = Path(root) / "cihazlar" / f"{k['id']}.json"
        body = json.dumps({"id": k["id"], "guncelleme": now[:10]}, sort_keys=True) + "\n"
        if p.is_file() and p.read_text(encoding="utf-8") == body:
            return {"yazildi": False, "yol": f"cihazlar/{k['id']}.json"}
        p.parent.mkdir(exist_ok=True)
        p.write_text(body, encoding="utf-8", newline="")
        return {"yazildi": True, "yol": f"cihazlar/{k['id']}.json"}

    def mod(self, root):
        return "dalli" if self._ayar(root).get("mod") == "dalli" else "tek-dal"

    def yonetici_mi(self, root):
        return bool(self.cihaz) and self._ayar(root).get("yonetici") == self.cihaz

    def rol(self, root):
        return "yonetici" if self.yonetici_mi(root) else "uydu"


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class DalliCase(unittest.TestCase):
    """A yönetici; B ve C uydu. Uzak: yerel bare depo."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-dalli-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        env = mock.patch.dict(os.environ, ISOLATED)
        env.start()
        self.addCleanup(env.stop)
        self.taklit = _Taklit()
        mod = types.ModuleType("bellek.cihaz")
        for name in ("kimlik", "mod", "rol", "yonetici_mi", "kayit_tazele"):
            setattr(mod, name, getattr(self.taklit, name))
        p = mock.patch.dict(sys.modules, {"bellek.cihaz": mod})
        p.start()
        self.addCleanup(p.stop)
        import bellek
        had = hasattr(bellek, "cihaz")
        old = getattr(bellek, "cihaz", None)
        bellek.cihaz = mod
        self.addCleanup(lambda: setattr(bellek, "cihaz", old) if had else delattr(bellek, "cihaz"))
        dev = mock.patch.object(vcs, "_DEVICE", None)
        dev.start()
        self.addCleanup(dev.stop)

        self.a = vault.init_vault(self.tmp / "a")
        self.roots = {A: self.a}
        with self.on(A):
            vcs.init(self.a, NOW)
            self.bare = self.tmp / "remote.git"
            subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
            senkron.set_remote(self.a, str(self.bare))
            self.branch = git(self.a, "symbolic-ref", "--short", "HEAD").stdout.strip()
            self.assertTrue(senkron.run(self.a, NOW, push=True)["push"])  # tek dal: ilk gönderim
            subprocess.run(["git", "-C", str(self.bare), "symbolic-ref", "HEAD", f"refs/heads/{self.branch}"],
                           check=True)
            self.set_policy(self.a, {"mod": "dalli", "yonetici": A})
            res = self.sync(A)
            self.assertEqual((res["mod"], res["rol"], res["gonderim_hedefi"]), ("dalli", "yonetici", self.branch))
        self.b, self.c = self.tmp / "b", self.tmp / "c"
        for d in (self.b, self.c):
            subprocess.run(["git", "clone", "-q", str(self.bare), str(d)], check=True)
        self.roots.update({B: self.b, C: self.c})

    # ---------------------------------------------------------------- yardımcılar
    @contextlib.contextmanager
    def on(self, cihaz):
        """Bu blokta işlemler `cihaz` adlı makinede yapılıyor sayılır (kimlik + commit damgası)."""
        old = self.taklit.cihaz
        self.taklit.cihaz = cihaz
        vcs._DEVICE = cihaz
        try:
            yield
        finally:
            self.taklit.cihaz = old
            vcs._DEVICE = None

    def set_policy(self, root, cihazlar=None, **extra):
        p = Path(root) / "policy.json"
        pol = json.loads(p.read_text(encoding="utf-8"))
        if cihazlar is not None:
            pol["cihazlar"] = cihazlar
        pol.update(extra)
        p.write_text(json.dumps(pol, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8",
                     newline="")
        res = vcs.commit(Path(root), NOW, "bellek: politika", trusted=(vcs.POLICY_FILE,))
        self.assertTrue(res["committed"], res)

    def tip(self, branch=None):
        r = git(self.bare, "rev-parse", "-q", "--verify", f"refs/heads/{branch or self.branch}")
        return r.stdout.strip() if r.returncode == 0 else None

    def write(self, cihaz, text, **kw):
        root = self.roots[cihaz]
        with self.on(cihaz):
            (rec,) = vault.write(root, [draft(text, **kw)], now=NOW, turn_id="t")
            vcs.commit(root, NOW, f"bellek: {text}")
        return rec

    def sync(self, cihaz, push=True, **kw):
        with self.on(cihaz):
            return senkron.run(self.roots[cihaz], NOW, push=push, **kw)

    def has_note(self, root, rec):
        return (Path(root) / rec.path).is_file()

    def head(self, root):
        return git(root, "rev-parse", "HEAD").stdout.strip()


class HizliSenkron(DalliCase):
    """S-201: sık senkron gürültü üretmez; yalnız sayaç değişmişse commit ve gönderim bekler."""

    def sayac(self, cihaz):
        p = self.roots[cihaz] / "log" / "counters-2026-11.jsonl"
        p.parent.mkdir(exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write(json.dumps({"cihaz": cihaz, "n": p.stat().st_size}) + "\n")

    def gonderdi(self, cihaz, ts=NOW):
        senkron.record(self.roots[cihaz], ts, {"ok": True, "push": True})

    def test_yalniz_sayac_bekler_sonra_gider(self):
        self.write(B, "B fener.")
        self.sync(B)
        self.gonderdi(B)
        self.sayac(B)
        uc, bas = self.tip(f"cihaz/{B}"), self.head(self.b)
        res = self.sync(B, sayac_bekle=True)
        self.assertTrue(res["ok"])
        self.assertFalse(res["push"])
        self.assertEqual((self.tip(f"cihaz/{B}"), self.head(self.b)), (uc, bas))
        self.write(B, "B yeni kayıt.")  # gerçek değişiklik hemen gider
        self.assertTrue(self.sync(B, sayac_bekle=True)["push"])
        self.sayac(B)
        self.gonderdi(B, "2026-11-12T10:59:00Z")  # bir saat doldu
        self.assertTrue(self.sync(B, sayac_bekle=True)["push"])

    def test_iki_cihaz_kendi_kendine_donmez(self):
        rec = self.write(B, "B fener.")
        self.sync(B)
        self.gonderdi(A)
        self.gonderdi(B)
        gonderim = 0
        for _ in range(4):  # her turda iki cihazın da sayacı kirli
            for c in (A, B):
                self.sayac(c)
                res = self.sync(c, sayac_bekle=True)
                self.assertTrue(res["ok"], res)
                gonderim += bool(res["push"])
        self.assertTrue(self.has_note(self.a, rec))
        self.assertLessEqual(gonderim, 1)

    def test_gelen_var(self):
        def uclar():
            return {s.split("\t")[1][len("refs/heads/"):]: s.split("\t")[0]
                    for s in git(self.bare, "show-ref", "--heads").stdout.replace(" ", "\t").splitlines()}
        self.sync(A)
        with self.on(A):
            self.assertFalse(senkron.gelen_var(self.a, uclar()))
        self.write(B, "B fener.")
        self.sync(B)
        with self.on(A):
            self.assertTrue(senkron.gelen_var(self.a, uclar()))
        self.sync(A)
        with self.on(A):
            self.assertFalse(senkron.gelen_var(self.a, uclar()))


    def test_giden_var(self):
        """2026-12-28: oturum dışında yazılan kayıt 5 dakikalık zamanlayıcıyı bekliyordu (112 → ana 207 sn)."""
        def uclar():
            return {s.split("\t")[1][len("refs/heads/"):]: s.split("\t")[0]
                    for s in git(self.bare, "show-ref", "--heads").stdout.replace(" ", "\t").splitlines()}
        self.sync(A)
        self.sync(B)
        for c in (A, B):
            r = self.roots[c]
            with self.on(c):
                self.assertFalse(senkron.giden_var(r, uclar()), c)
                self.sayac(c)
                git(r, "add", "-A")
                git(r, "commit", "-qm", "sayaç")
                self.assertFalse(senkron.giden_var(r, uclar()), c)
            self.write(c, f"{c} yeni kayıt.")
            with self.on(c):
                self.assertTrue(senkron.giden_var(r, uclar()), c)
            self.sync(c)
            with self.on(c):
                self.assertFalse(senkron.giden_var(r, uclar()), c)


class Uydu(DalliCase):
    def test_uydu_yalniz_kendi_dalina_gonderir(self):
        main = self.tip()
        rb = self.write(B, "B uydusundan fener kaydı.")
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual((res["rol"], res["gonderim_hedefi"]), ("uydu", f"cihaz/{B}"))
        self.assertEqual(self.tip(), main)  # ana dala dokunulmadı
        self.assertEqual(self.tip(f"cihaz/{B}"), self.head(self.b))
        self.assertFalse(self.has_note(self.a, rb))
        # Gönderilen commit yeni kimliği damga olarak taşır.
        body = git(self.bare, "log", "-1", "--format=%B", f"cihaz/{B}~1").stdout + \
            git(self.bare, "log", "-1", "--format=%B", f"cihaz/{B}").stdout
        self.assertIn(f"Bellek-Cihaz: {B}", body)

    def test_gonderim_onaysiz_yapilmaz(self):
        self.write(B, "B onaysız fener.")
        res = self.sync(B, push=False)
        self.assertTrue(res["ok"])
        self.assertFalse(res["push"])
        self.assertIsNone(self.tip(f"cihaz/{B}"))

    def test_yonetici_yokken_uydular_birbirini_gorur(self):
        rb = self.write(B, "B uydusundan liman kaydı.")
        self.sync(B)
        rc = self.write(C, "C uydusundan köprü kaydı.")
        res = self.sync(C)
        self.assertTrue(res["ok"], res)
        self.assertIn(f"cihaz/{B}", res["birlesen_dallar"])
        self.assertTrue(self.has_note(self.c, rb))
        self.sync(B)
        self.assertTrue(self.has_note(self.b, rc))
        self.assertEqual(res["bulgu_sayisi"], 0, res["bulgular"])

    def test_uydu_gorunumleri_commit_etmez(self):
        cur = self.b / "current" / "Ornek.md"
        pin = self.b / "pinned" / "Ornek.md"
        for p in (cur, pin):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("yerel\n", encoding="utf-8", newline="")
        with self.on(B):
            res = vcs.commit(self.b, NOW, "bellek: görünüm")
        self.assertFalse(res["committed"])
        self.assertEqual(res["reason"], "held_only")
        self.assertEqual(sorted(res["held"]), ["current/Ornek.md", "pinned/Ornek.md"])
        tracked = git(self.b, "ls-files").stdout.splitlines()
        self.assertNotIn("current/Ornek.md", tracked)
        # Yönetici aynı yolları commit eder.
        (self.a / "pinned").mkdir(exist_ok=True)
        (self.a / "pinned" / "Ornek.md").write_text("yönetici\n", encoding="utf-8", newline="")
        with self.on(A):
            self.assertTrue(vcs.commit(self.a, NOW, "bellek: pinned")["committed"])

    def test_uydu_yerel_gorunumu_gelen_surumle_birakir(self):
        cur = self.a / "current" / "Ornek.md"
        cur.parent.mkdir(parents=True, exist_ok=True)
        cur.write_text("yönetici görünümü\n", encoding="utf-8", newline="")
        with self.on(A):
            vcs.commit(self.a, NOW, "bellek: görünüm")
        self.sync(A)
        local = self.b / "current" / "Ornek.md"
        local.parent.mkdir(parents=True, exist_ok=True)
        local.write_text("uydu yerel görünümü\n", encoding="utf-8", newline="")
        res = self.sync(B)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res.get("birakilan_gorunumler"), ["current/Ornek.md"])
        self.assertEqual(local.read_text(encoding="utf-8"), "yönetici görünümü\n")

    def test_cihaz_kaydi_senkronla_yoneticiye_ulasir(self):
        res = self.sync(B)
        self.assertEqual(res.get("cihaz_kaydi"), f"cihazlar/{B}.json")
        self.assertIsNone(self.sync(B).get("cihaz_kaydi"))  # aynı gün ikinci kez yazılmaz
        self.sync(A)
        self.assertTrue((self.a / "cihazlar" / f"{B}.json").is_file())
        self.assertTrue((self.a / "cihazlar" / f"{A}.json").is_file())

    def test_misafir_cihaz_sabit_dal_adi(self):
        self.roots["duet-web"] = self.c
        self.write("duet-web", "Misafir oturumdan not.")
        res = self.sync("duet-web")
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertIsNotNone(self.tip("cihaz/duet-web"))

    def test_dal_adina_uymayan_kimlik_reddedilir(self):
        for bad in ("../x", "a/b", "x.lock", "", ".gizli", "a..b"):
            with self.assertRaises(ValueError):
                vcs.device_branch(bad)
        self.assertEqual(vcs.device_branch(B), f"cihaz/{B}")


class Yonetici(DalliCase):
    def test_yonetici_birlestirir_ve_dongu_olusmaz(self):
        rb = self.write(B, "B uydusundan ada kaydı.")
        rc = self.write(C, "C uydusundan dağ kaydı.")
        self.sync(B)
        self.sync(C)
        res = self.sync(A)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual(sorted(res["birlesen_dallar"]), [f"cihaz/{B}", f"cihaz/{C}"])
        self.assertEqual(res["bulgu_sayisi"], 0, res["bulgular"])
        self.assertTrue(self.has_note(self.a, rb) and self.has_note(self.a, rc))
        self.assertEqual(self.tip(), self.head(self.a))
        # Uydular ana dala ileri sarar; sonraki turlar boş birleşme commit'i üretmez.
        for _ in range(2):
            for d in (B, C, A):
                self.sync(d)
        tips = {b: self.tip(b) for b in (self.branch, f"cihaz/{B}", f"cihaz/{C}")}
        for d in (B, C, A):
            r = self.sync(d)
            self.assertFalse(r["merge"], (d, r.get("birlesen_dallar")))
        self.assertEqual(tips, {b: self.tip(b) for b in tips})
        self.assertEqual(self.head(self.b), self.tip())
        self.assertEqual(vcs.history_check(self.a), [])

    def test_cihaz_dalindan_yonetici_yolu_alinmaz(self):
        before = (self.a / "policy.json").read_text(encoding="utf-8")
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        rb = self.write(B, "B politika denemesiyle not.")
        self.sync(B)
        res = self.sync(A)
        self.assertTrue(res["ok"], res)
        self.assertTrue(self.has_note(self.a, rb))  # not alındı
        self.assertEqual((self.a / "policy.json").read_text(encoding="utf-8"), before)  # politika alınmadı
        self.assertEqual([e["yol"] for e in res["tutulan_yollar"]], ["policy.json"])
        kayit = senkron.dal_durumu(self.a)["yonetici_bulgulari"]
        self.assertEqual((kayit[0]["dal"], kayit[0]["yol"]), (f"cihaz/{B}", "policy.json"))
        # Uydu ana dalı alınca yöneticinin politikasına döner.
        self.sync(B)
        self.assertEqual((self.b / "policy.json").read_text(encoding="utf-8"), before)

    def _doktor_tutulan(self, cihaz):
        from bellek import doctor
        rep = {"info": {"cihazlar": {}}, "warnings": [], "errors": []}
        with self.on(cihaz):
            doctor._tutulan_yollar(self.roots[cihaz], rep)
        return rep

    def test_doctor_tutulan_yonetici_yolunu_gosterir_ve_kendiliginden_kapanir(self):
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        self.write(B, "B politika denemesi (doktor).")
        self.sync(B)
        self.sync(A)
        rep = self._doktor_tutulan(A)
        self.assertEqual(len(rep["warnings"]), 1, rep)
        self.assertIn("policy.json", rep["warnings"][0])
        self.assertEqual([(e["dal"], e["yol"]) for e in rep["info"]["cihazlar"]["tutulan_yollar"]],
                         [(f"cihaz/{B}", "policy.json")])
        self.assertEqual(rep["errors"], [])
        self.assertTrue(self._doktor_tutulan(A)["warnings"])  # B dalı hâlâ eski uçta: kayıt açık
        # B ana dalı alır ve yöneticinin politikasına döner. Bu, ana dalda zaten olan sürüm: bulgu değildir,
        # gönderim durmaz, B dalı yöneticinin sürümüyle gider; uyarı kendiliğinden kapanır.
        r = self.sync(B)
        self.assertTrue(r["ok"] and r["push"], r)
        self.assertEqual(r["geri_donen_yollar"], ["policy.json"])
        self.sync(A)
        self.assertTrue(senkron.dal_durumu(self.a)["yonetici_bulgulari"])  # iz durur
        rep = self._doktor_tutulan(A)
        self.assertEqual(rep["warnings"], [], rep)
        self.assertNotIn("tutulan_yollar", rep["info"]["cihazlar"])

    def test_alinmayan_politika_uydunun_gonderimini_durdurmaz(self):
        before = (self.a / "policy.json").read_text(encoding="utf-8")
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        rb = self.write(B, "B politika denemesi (gönderim).")
        self.sync(B)
        self.assertEqual(self.sync(A)["tutulan_yollar"][0]["yol"], "policy.json")
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual((res["bulgu_sayisi"], res["geri_donen_yollar"]), (0, ["policy.json"]))
        self.assertEqual((self.b / "policy.json").read_text(encoding="utf-8"), before)
        self.assertEqual(self.tip(f"cihaz/{B}"), self.head(self.b))
        with self.on(B):
            self.assertEqual(vcs.history_check(self.b), [])
        # Sonraki notlar da gider; döngü yok.
        rb2 = self.write(B, "B politikadan sonraki not.")
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertNotIn("geri_donen_yollar", res)
        self.assertTrue(self.sync(A)["ok"])
        self.assertTrue(self.has_note(self.a, rb) and self.has_note(self.a, rb2))

    def test_alinmayan_politika_uydu_yeni_commitle_birlesince_de_gonderir(self):
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        self.write(B, "B politika denemesi (birleşme).")
        self.sync(B)
        self.sync(A)
        rb = self.write(B, "B gönderilmemiş yeni not.")  # B ileri sarılamaz: gerçek birleşme
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertTrue(res["merge"], res)
        self.assertEqual(res["geri_donen_yollar"], ["policy.json"])
        self.assertTrue(self.sync(A)["ok"])
        self.assertTrue(self.has_note(self.a, rb))

    def test_yonetici_politikayi_gercekten_degistirdiyse_onay_ister(self):
        # B'nin değişikliği alınmadı AMA yönetici politikayı kendisi de değiştirdi: B'ye gelen yeni içerik
        # bulgudur, gönderim durur (politika değişikliği insan onayı ister; gevşetilmez).
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        self.write(B, "B politika denemesi (yönetici de değiştirdi).")
        self.sync(B)
        self.sync(A)
        with self.on(A):
            self.set_policy(self.a, ornek_anahtar="yonetici")
        self.sync(A)
        res = self.sync(B)
        self.assertEqual([f["path"] for f in res["bulgular"]], ["policy.json"])
        self.assertFalse(res["push"], res)
        self.assertNotIn("geri_donen_yollar", res)

    def test_uydu_politikayi_ikinci_kez_degistirince_durmaz(self):
        # Yönetici B'nin ilk politika değişikliğini almadı; B ana dalı almadan politikayı bir kez daha değiştirir.
        # Ana dalın "geri dönüşü" ile B'nin yeni değişikliği çakışır: bu iki yönetici değil (yönetici yolu
        # değiştirmedi). B'nin yeni sürümü korunur, açıkça bildirilir, gönderim sürer; yönetici yine almaz.
        before = (self.a / "policy.json").read_text(encoding="utf-8")
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar="ilk")
        self.write(B, "B ilk politika denemesi.")
        self.sync(B)
        self.assertEqual(self.sync(A)["tutulan_yollar"][0]["yol"], "policy.json")
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar="ikinci")
        rb = self.write(B, "B ikinci politikadan sonraki not.")
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertTrue(res["merge"], res)
        self.assertEqual((res["bulgu_sayisi"], res["korunan_yollar"]), (0, ["policy.json"]))
        self.assertNotIn("geri_donen_yollar", res)
        self.assertEqual(json.loads((self.b / "policy.json").read_text(encoding="utf-8"))["ornek_anahtar"], "ikinci")
        self.assertEqual(self.tip(f"cihaz/{B}"), self.head(self.b))
        self.assertEqual(git(self.b, "status", "--porcelain").stdout.strip(), "")
        # Yönetici yeni değişikliği de almaz, kaydını tutar; notu alır.
        ra = self.sync(A)
        self.assertTrue(ra["ok"], ra)
        self.assertEqual([e["yol"] for e in ra["tutulan_yollar"]], ["policy.json"])
        self.assertEqual((self.a / "policy.json").read_text(encoding="utf-8"), before)
        self.assertTrue(self.has_note(self.a, rb))
        self.assertTrue(self._doktor_tutulan(A)["warnings"])
        # B ana dalı alınca yöneticinin sürümüne döner (S-128 ilk düzeltmesi), döngü yok, uyarı kapanır.
        res = self.sync(B)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertEqual(res["geri_donen_yollar"], ["policy.json"])
        self.assertEqual((self.b / "policy.json").read_text(encoding="utf-8"), before)
        self.assertTrue(self.sync(A)["ok"])
        self.assertEqual(self._doktor_tutulan(A)["warnings"], [])

    def test_uydu_ikinci_politika_yonetici_de_degistirdiyse_durur(self):
        # Yönetici politikayı gerçekten değiştirdiyse çakışma gerçek: birleştirme bugünkü gibi iptal edilir.
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar="ilk")
        self.sync(B)
        self.sync(A)
        with self.on(A):
            self.set_policy(self.a, ornek_anahtar="yonetici")
        self.sync(A)
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar="ikinci")
        with self.assertRaises(senkron.SyncError) as ctx:
            self.sync(B)
        self.assertIn("policy.json", str(ctx.exception))
        self.assertNotEqual(git(self.b, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode, 0)
        self.assertEqual(json.loads((self.b / "policy.json").read_text(encoding="utf-8"))["ornek_anahtar"], "ikinci")

    def test_doctor_tutulan_kayit_yoksa_sessiz(self):
        rep = self._doktor_tutulan(A)
        self.assertEqual((rep["warnings"], rep["info"]["cihazlar"]), ([], {}))

    def test_uydu_obur_uydunun_yonetici_yolunu_almaz(self):
        with self.on(B):
            self.set_policy(self.b, ornek_anahtar=True)
        self.sync(B)
        before = (self.c / "policy.json").read_text(encoding="utf-8")
        res = self.sync(C)
        self.assertTrue(res["ok"], res)
        self.assertEqual((self.c / "policy.json").read_text(encoding="utf-8"), before)

    def test_eski_motor_ana_dala_yazar(self):
        eski = mock.patch.object(vcs, "cihaz_durumu",
                                 return_value={"mod": vcs.MOD_TEK, "rol": vcs.ROL_YONETICI, "id": C})
        rc = self.write(C, "Eski motorlu cihazdan not.")
        with eski:
            res = self.sync(C)  # bugünkü (tek dal) senkron: ana dala gönderir
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertNotIn("mod", res)
        res = self.sync(A)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertTrue(self.has_note(self.a, rc))
        self.assertEqual(senkron.dal_durumu(self.a)["ana_dala_yazan"]["cihazlar"], [C])

    def test_ayni_anahtarli_kayit_iki_cihazda(self):
        rb = self.write(B, "Tercih edilen renk mavi.", entity="ornek-proje", attribute="renk")
        rc = self.write(C, "Tercih edilen renk yeşil.", entity="ornek-proje", attribute="renk")
        self.sync(B)
        self.sync(C)
        self.sync(A)
        self.sync(B)
        self.sync(C)
        for root in (self.a, self.b, self.c):
            self.assertTrue(self.has_note(root, rb) and self.has_note(root, rc), root)

    def test_cakisan_policy_iptal_edilir(self):
        # B, A'nın son politikasını çekmeden kendini yönetici yapar; A da aynı anda politikayı değiştirir.
        with self.on(A):
            self.set_policy(self.a, {"mod": "dalli", "yonetici": A}, ornek_anahtar="a")
        self.sync(A)
        with self.on(B):
            self.set_policy(self.b, {"mod": "dalli", "yonetici": B}, ornek_anahtar="b")
        with self.assertRaises(senkron.SyncError) as ctx:
            self.sync(B)
        self.assertIn("policy.json", str(ctx.exception))
        self.assertIn("yönetici", str(ctx.exception))
        self.assertNotEqual(git(self.b, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode, 0)
        self.assertEqual(git(self.b, "rev-list", "--count", "--merges", "-1", "HEAD").stdout.strip(), "0")
        self.assertEqual(json.loads((self.b / "policy.json").read_text(encoding="utf-8"))["ornek_anahtar"], "b")
        self.assertEqual(git(self.b, "status", "--porcelain").stdout.strip(), "")

    def test_yonetici_devri(self):
        rb = self.write(B, "Devirden önce B notu.")
        self.sync(B)
        self.sync(A)
        self.sync(B)
        with self.on(B):
            self.set_policy(self.b, {"mod": "dalli", "yonetici": B})
        res = self.sync(B)
        self.assertEqual((res["rol"], res["gonderim_hedefi"]), ("yonetici", self.branch))
        main = self.tip()
        self.assertEqual(main, self.head(self.b))
        # Eski yönetici geri gelir: ana dalda başkasının yönetici olduğunu görür, kendi dalına gönderir.
        ra = self.write(A, "Eski yöneticinin çevrimdışı notu.")
        res = self.sync(A)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["rol"], "uydu")
        self.assertIn("rol_degisti", res)
        self.assertEqual(res["gonderim_hedefi"], f"cihaz/{A}")
        self.assertEqual(self.tip(), main)
        res = self.sync(B)
        self.assertIn(f"cihaz/{A}", res["birlesen_dallar"])
        self.assertTrue(self.has_note(self.b, ra) and self.has_note(self.b, rb))

    def test_ana_daldan_gelen_baska_politika_degisikligi_bulgudur(self):
        with self.on(A):
            self.set_policy(self.a, ornek_anahtar="yonetici")
        self.sync(A)
        res = self.sync(B)
        self.assertEqual([f["path"] for f in res["bulgular"]], ["policy.json"])
        self.assertFalse(res["push"])

    def test_kontrol_hicbir_sey_degistirmez(self):
        self.write(B, "B kontrol notu.")
        self.sync(B)
        head = self.head(self.a)
        res = self.sync(A, kontrol=True)
        self.assertTrue(res["ok"])
        self.assertIn(f"cihaz/{B}", res["yapilacak"])
        self.assertEqual(self.head(self.a), head)


class TekDalVarsayilan(DalliCase):
    def test_anahtar_yoksa_bugunku_davranis(self):
        with self.on(A):
            pol = json.loads((self.a / "policy.json").read_text(encoding="utf-8"))
            pol.pop("cihazlar")
            (self.a / "policy.json").write_text(json.dumps(pol, indent=2, sort_keys=True) + "\n",
                                                encoding="utf-8", newline="")
            vcs.commit(self.a, NOW, "bellek: politika", trusted=(vcs.POLICY_FILE,))
        res = self.sync(A)
        self.assertNotIn("mod", res)
        self.write(B, "Tek dal B notu.")
        self.sync(B)  # B henüz dallı politikayı taşıyor: kendi dalına
        self.sync(B)
        rc = self.write(C, "Tek dal C notu.")
        self.sync(C)  # C ana dalı çeker: tek dal
        res = self.sync(C)
        self.assertNotIn("mod", res)

    def test_cihaz_modulu_yoksa_tek_dal(self):
        import bellek
        vcs._DEVICE = A  # P1 sonrası damga cihaz modülünden okunur; bu test yalnız rol adaptörünü sınar
        self.addCleanup(setattr, vcs, "_DEVICE", None)
        with mock.patch.dict(sys.modules, {"bellek.cihaz": None}), mock.patch.object(bellek, "cihaz", None):
            del bellek.cihaz
            self.assertIsNone(vcs.cihaz_kaydi_tazele(self.a, NOW))
            self.assertEqual(vcs.cihaz_durumu(self.a)["mod"], vcs.MOD_TEK)
            self.assertFalse(vcs.uydu_dalli(self.b))


class Zamanli(DalliCase):
    def _cli(self, root, *argv):
        import io
        from bellek import cli
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return cli.main(["sync", *argv, "--vault", str(root)])

    def test_zamanli_uyduda_sessiz_cikar(self):
        with self.on(B), mock.patch.object(senkron, "run_auto") as ra:
            self.assertEqual(self._cli(self.b, "--zamanli"), 0)
        ra.assert_not_called()

    def test_zamanli_yoneticide_otomatik_calisir(self):
        with self.on(A), mock.patch.object(senkron, "run_auto", return_value={"ok": True}) as ra:
            self.assertEqual(self._cli(self.a, "--zamanli"), 0)
        ra.assert_called_once()

    def test_zamanlayici_kur_terminal_ister(self):
        from bellek import cli
        with self.on(A), mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch("bellek.zamanlayici.install_sync") as inst:
            self.assertEqual(self._cli(self.a, "--zamanlayici", "kur"), 1)
        inst.assert_not_called()

    def test_zamanlayici_kur_aralik_gecer_ve_sinirli(self):
        # S-136: `--aralik 5` kurulan göreve geçer; sınır dışı aralık hiçbir şey kurmadan reddedilir.
        from bellek import cli
        with self.on(A), mock.patch.object(cli.context, "_interactive_human", return_value=True), \
                mock.patch("bellek.zamanlayici.install_sync",
                           return_value={"zamanlayici": "systemd", "aralik_dk": 5, "uyarilar": []}) as inst:
            self.assertEqual(self._cli(self.a, "--zamanlayici", "kur", "--aralik", "5"), 0)
        inst.assert_called_once()
        self.assertEqual(inst.call_args.args[1], 5)
        with self.on(A), mock.patch.object(cli.context, "_interactive_human", return_value=True), \
                mock.patch("bellek.zamanlayici._run") as run:
            self.assertEqual(self._cli(self.a, "--zamanlayici", "kur", "--aralik", "2"), 2)
        run.assert_not_called()

    def test_aralik_kur_olmadan_reddedilir(self):
        # `--aralik` tek başına ya da `durum` ile verilince sessizce tam senkron koşmaz, hiçbir şey kurulmaz.
        with self.on(A), mock.patch.object(senkron, "run_auto") as ra, \
                mock.patch.object(senkron, "run", create=True) as r, \
                mock.patch("bellek.zamanlayici.install_sync") as inst:
            self.assertEqual(self._cli(self.a, "--aralik", "5"), 2)
            self.assertEqual(self._cli(self.a, "--zamanlayici", "durum", "--aralik", "5"), 2)
        ra.assert_not_called(); r.assert_not_called(); inst.assert_not_called()

    def test_zamanlayici_kur_uyduda_reddedilir(self):
        from bellek import cli
        with self.on(B), mock.patch.object(cli.context, "_interactive_human", return_value=True), \
                mock.patch("bellek.zamanlayici.install_sync") as inst:
            self.assertEqual(self._cli(self.b, "--zamanlayici", "kur"), 1)
        inst.assert_not_called()



class YoneticiZamanlayicisi(unittest.TestCase):
    """10 dakikalık yönetici senkron görevi: işletim sistemi çağrıları taklit edilir, gerçek görev kurulmaz."""

    def setUp(self):
        import xml.etree.ElementTree  # noqa: F401
        from bellek import gece, zamanlayici
        self.gece, self.z = gece, zamanlayici
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-zaman-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / "vault"
        self.vault.mkdir()
        home = self.tmp / "home"
        (home / ".config").mkdir(parents=True)
        env = mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home),
                                           "XDG_CONFIG_HOME": str(home / ".config"), "SystemRoot": "C:\\Windows"})
        env.start()
        self.addCleanup(env.stop)
        self.calls: list[list[str]] = []
        self.xml = b""

    def fake_run(self, argv):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        if "/XML" in argv:
            self.xml = Path(argv[argv.index("/XML") + 1]).read_bytes()
        return 0

    def on(self, platform):
        st = contextlib.ExitStack()
        st.enter_context(mock.patch.object(self.gece, "_PLATFORM", platform))
        st.enter_context(mock.patch.object(self.z, "_run", self.fake_run))
        st.enter_context(mock.patch.object(self.z, "_uid", return_value=501))
        return st

    def test_windows_tekrarlayan_gorev(self):
        import xml.etree.ElementTree as ET
        with self.on("win32"):
            res = self.z.install_sync(self.vault)
        self.assertEqual(res["zamanlayici"], "schtasks")
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        doc = ET.fromstring(self.xml.decode("utf-16"))
        self.assertEqual(doc.find(".//t:Repetition/t:Interval", ns).text, "PT10M")
        args = doc.find(".//t:Arguments", ns).text
        self.assertIn("sync --otomatik --zamanli --vault", args)
        self.assertEqual(doc.find(".//t:MultipleInstancesPolicy", ns).text, "IgnoreNew")
        with self.on("win32"):
            self.assertEqual(self.z.uninstall_sync(), ["schtasks:bellek-senkron"])

    def test_macos_aralikli_launchagent(self):
        import plistlib
        with self.on("darwin"):
            res = self.z.install_sync(self.vault)
            self.assertEqual(res["zamanlayici"], "launchd")
            pl = plistlib.loads(self.z.sync_plist_path().read_bytes())
            self.assertEqual(pl["StartInterval"], 600)
            self.assertIn("--zamanli", pl["ProgramArguments"])
            self.assertTrue(self.z.sync_installed())
            self.assertEqual(len(self.z.uninstall_sync()), 1)
            self.assertFalse(self.z.sync_installed())
        self.assertTrue(any(c[1] == "bootstrap" for c in self.calls))

    def test_linux_systemd_timer(self):
        with self.on("linux"), mock.patch.object(self.gece, "systemd_available", return_value="/usr/bin/systemctl"), \
                mock.patch("shutil.which", return_value="/usr/bin/systemctl"):
            res = self.z.install_sync(self.vault)
            self.assertEqual(res["zamanlayici"], "systemd")
            d = self.z.sync_unit_dir()
            self.assertIn("OnUnitActiveSec=10min", (d / self.z.SYNC_TIMER).read_text(encoding="utf-8"))
            self.assertIn("--zamanli", (d / self.z.SYNC_SERVICE).read_text(encoding="utf-8"))
            self.assertIn(["/usr/bin/systemctl", "--user", "enable", "--now", self.z.SYNC_TIMER], self.calls)
            self.assertEqual(len(self.z.uninstall_sync()), 2)
            self.assertFalse(self.z.sync_installed())

    def test_aralik_her_platformda(self):
        # S-136: 5 dakikalık görev üç platformda da 5 dakikaya kurulur; kurulu aralık geri okunur.
        import plistlib
        import xml.etree.ElementTree as ET
        with self.on("win32"):
            self.assertEqual(self.z.install_sync(self.vault, 5)["aralik_dk"], 5)
        ns = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
        self.assertEqual(ET.fromstring(self.xml.decode("utf-16")).find(".//t:Repetition/t:Interval", ns).text, "PT5M")
        with self.on("darwin"):
            self.z.install_sync(self.vault, 5)
            self.assertEqual(plistlib.loads(self.z.sync_plist_path().read_bytes())["StartInterval"], 300)
            self.assertEqual(self.z.sync_aralik_kurulu(), 5)
        with self.on("linux"), mock.patch.object(self.gece, "systemd_available", return_value="/usr/bin/systemctl"):
            self.assertIsNone(self.z.sync_aralik_kurulu())
            self.z.install_sync(self.vault, 5)
            self.assertIn("OnUnitActiveSec=5min", (self.z.sync_unit_dir() / self.z.SYNC_TIMER).read_text(encoding="utf-8"))
            self.assertEqual(self.z.sync_aralik_kurulu(), 5)
            self.z.install_sync(self.vault)
            self.assertEqual(self.z.sync_aralik_kurulu(), 10, "yeniden kurmak aralığı değiştirir")

    def test_windows_durumu_gorev_zamanlayicisina_sorar(self):
        # Windows'ta görev dosyası yok: `durum` eskiden hep "kurulu değil" derdi. Artık schtasks /Query sorulur.
        import subprocess
        xml = self.z.sync_task_xml(self.vault, 5)
        cevaplar = {"utf16": subprocess.CompletedProcess([], 0, xml, b""),
                    "utf8": subprocess.CompletedProcess([], 0, xml.decode("utf-16").encode("utf-8"), b""),
                    "yok": subprocess.CompletedProcess([], 1, b"", b"ERROR")}
        for ad, cevap in cevaplar.items():
            with self.subTest(ad), self.on("win32"), \
                    mock.patch.object(self.z.subprocess, "run", return_value=cevap) as run:
                kurulu = ad != "yok"
                self.assertEqual(self.z.sync_installed(), kurulu)
                self.assertEqual(self.z.sync_aralik_kurulu(), 5 if kurulu else None)
                argv = run.call_args.args[0]
                self.assertEqual(argv[1:], ["/Query", "/TN", self.z.SYNC_TASK_NAME, "/XML"])
        with self.on("win32"), mock.patch.object(self.z.subprocess, "run", side_effect=OSError("yok")):
            self.assertFalse(self.z.sync_installed())

    def test_aralik_siniri(self):
        for dk in (0, 4, 61, -5, "5", 5.0, True):
            with self.subTest(dk=dk), self.on("linux"), self.assertRaises(self.gece.GeceError):
                self.z.install_sync(self.vault, dk)
        self.assertEqual(self.calls, [], "sınır dışı aralıkta hiçbir şey kurulmaz")

    def test_linux_systemd_yoksa_uyarir(self):
        with self.on("linux"), mock.patch.object(self.gece, "systemd_available", return_value=None):
            res = self.z.install_sync(self.vault)
        self.assertEqual(res["zamanlayici"], "yok")
        self.assertTrue(res["uyarilar"])


if __name__ == "__main__":
    unittest.main()
