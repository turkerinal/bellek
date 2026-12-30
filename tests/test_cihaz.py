"""Çok cihazlı bellek P1: cihaz kimliği, kasadaki kayıt, yönetici/uydu rolü ve `bellek cihaz` komutu.

Kimlik dosyası yalıtılmış `XDG_CONFIG_HOME` altındadır; testler geliştiricinin gerçek kimliğine dokunmaz.
Cihaz adları uydurmadır (cihaz-ornek-a gibi); makine adı hiçbir yere yazılmaz.
"""

import contextlib
import io
import json
import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihaz, cihazparola, cli, gate, vcs

from .helpers import KANAL_YOK, NOW, VaultCase, draft, onay_taklidi

LATER = "2026-11-13T09:00:00Z"


class CihazCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.cfg = Path(tempfile.mkdtemp(prefix="bellek-cihaz-cfg-"))
        self._env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.cfg), "XDG_STATE_HOME": str(self.cfg / "durum")})
        self._env.start()
        # Makinede kurulu gerçek parola aracısı ve gerçek parola listesi testin sonucunu değiştirmez.
        m = mock.patch.object(cihazparola, "_araci_yolu", return_value=str(self.cfg / "cihaz-araci"))
        m.start()
        self.addCleanup(m.stop)
        os.environ.pop("BELLEK_CIHAZ", None)
        vcs._DEVICE = None

    def tearDown(self):
        self._env.stop()
        vcs._DEVICE = None
        shutil.rmtree(self.cfg, ignore_errors=True)
        super().tearDown()

    def misafir(self, etiket="duet-web"):
        return mock.patch.dict(os.environ, {"BELLEK_CIHAZ": etiket})

    def run_cli(self, *argv, human=False, onay=True):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli.context, "_interactive_human", return_value=human), \
                mock.patch("bellek.yetki.ask_consent", **onay_taklidi(onay)) as ask, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["cihaz", *argv, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue(), ask

    def policy(self):
        return json.loads((self.root / "policy.json").read_text(encoding="utf-8"))


class Kimlik(CihazCase):
    def test_untanitilmis_eski_damga_aynen(self):
        k = cihaz.kimlik()
        self.assertFalse(k["tanitildi"])
        self.assertEqual(k["id"], cihaz.eski_ozet())
        self.assertRegex(k["id"], r"^cihaz-[0-9a-f]{10}$")
        self.assertEqual(vcs.device_id(), k["id"], "kimlik dosyası yoksa damga 0.77 ile aynı")
        self.assertFalse(cihaz.kimlik_yolu().exists(), "kimlik() dosya yazmaz")

    def test_tanit_kalici_ve_rastgele(self):
        res = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        cid = res["kimlik"]["id"]
        self.assertRegex(cid, r"^c-[0-9a-f]{8}$")
        self.assertTrue(res["yeni"])
        vcs._DEVICE = None
        self.assertEqual(cihaz.kimlik()["id"], cid, "kimlik süreçler arası kalıcı")
        self.assertEqual(vcs.device_id(), cid, "commit damgası yeni kimliği taşır")
        again = cihaz.tanit(self.root, LATER)
        self.assertFalse(again["yeni"])
        self.assertEqual(again["kimlik"]["id"], cid, "ikinci tanıtım kimliği değiştirmez")
        self.assertEqual(cihaz.kimlik()["ad"], "cihaz-ornek-a")

    def test_ad_degisince_kimlik_sabit(self):
        cid = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")["kimlik"]["id"]
        cihaz.ad_degistir(self.root, LATER, "cihaz-ornek-b")
        self.assertEqual(cihaz.kimlik()["id"], cid)
        self.assertEqual(cihaz.kayit_oku(self.root, cid)["ad"], "cihaz-ornek-b")

    def test_kimlik_dosyasi_kasaya_girmez(self):
        cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        self.assertFalse(any(p.name == cihaz.KIMLIK_DOSYA for p in self.root.rglob("*")))
        self.assertTrue(str(cihaz.kimlik_yolu()).startswith(str(self.cfg)))
        if os.name != "nt":
            self.assertEqual(cihaz.kimlik_yolu().stat().st_mode & 0o777, 0o600)

    def test_bozuk_kimlik_dosyasi_eski_damgaya_doner(self):
        cihaz.kimlik_yolu().parent.mkdir(parents=True)
        cihaz.kimlik_yolu().write_text('{"id": "../../etc"}', encoding="utf-8", newline="")
        k = cihaz.kimlik()
        self.assertFalse(k["tanitildi"])
        self.assertEqual(k["id"], cihaz.eski_ozet())

    def test_gecersiz_ad_reddedilir(self):
        for bad in ("", "-x", "a/b", "a" * 33, "c-aaaaaaaa", "çok güzel"):
            with self.assertRaises(cihaz.CihazError, msg=bad):
                cihaz.tanit(self.root, NOW, ad=bad)
        self.assertFalse(cihaz.kimlik_yolu().exists(), "geçersiz adla kimlik üretilmez")

    def test_gecici_ad_makine_adi_icermez(self):
        with mock.patch("platform.node", return_value="gizli-makine-adi"):
            res = cihaz.tanit(self.root, NOW)
        k = res["kimlik"]
        self.assertNotIn("gizli", k["ad"])
        rec = (self.root / res["yol"]).read_text(encoding="utf-8")
        self.assertNotIn("gizli-makine-adi", rec)
        self.assertIn(cihaz.eski_ozet("gizli-makine-adi"), json.loads(rec)["eski"])

    def test_ayni_ad_iki_cihazda_olmaz(self):
        cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        other = {"id": "c-bbbbbbbb", "ad": "cihaz-ornek-b", "durum": "etkin"}
        (self.root / "cihazlar" / "c-bbbbbbbb.json").write_text(json.dumps(other), encoding="utf-8", newline="")
        with self.assertRaises(cihaz.CihazError):
            cihaz.ad_degistir(self.root, LATER, "cihaz-ornek-b")


class EskiOzet(CihazCase):
    def test_eski_damga_yeni_kimlige_eslenir(self):
        vcs.init(self.root, NOW)
        eski = vcs.device_id()  # tanıtımdan önceki commit'ler eski damgayı taşır
        self.w(draft("Tanıtımdan önce yazılmış bir kayıt."))
        vcs.commit(self.root, NOW, "eski motorla commit")
        cid = cihaz.tanit(self.root, LATER, ad="cihaz-ornek-a")["kimlik"]["id"]
        self.assertIn(eski, cihaz.kayit_oku(self.root, cid)["eski"])
        self.assertEqual(cihaz.bul(self.root, eski)["id"], cid)
        row = [r for r in cihaz.liste(self.root) if r["id"] == cid][0]
        self.assertTrue(row["bu_cihaz"])
        self.assertIsNotNone(row["son_gorulme"], "eski damgalı commit son görülme sayılır")

    def test_son_gorulme_yeni_damga(self):
        vcs.init(self.root, NOW)
        cid = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")["kimlik"]["id"]
        self.w(draft("Yeni kimlikle yazılmış bir kayıt."))
        vcs.commit(self.root, NOW, "yeni motorla commit")
        log = vcs._git(self.root, "log", "-1", "--format=%B").stdout
        self.assertIn(f"{vcs.DEVICE_TRAILER}: {cid}", log)
        self.assertIsNotNone(cihaz.son_gorulme(self.root, [cid]))
        self.assertIsNone(cihaz.son_gorulme(self.root, ["c-dddddddd"]))


class Misafir(CihazCase):
    def test_etiket_misafir_kimlik(self):
        with self.misafir():
            k = cihaz.kimlik()
            self.assertTrue(k["misafir"])
            self.assertEqual(k["id"], "duet-web")
            self.assertEqual(vcs.device_id(), "duet-web", "etiket kuralı 0.77 ile aynı")
            res = cihaz.tanit(self.root, NOW)
        self.assertFalse(cihaz.kimlik_yolu().exists(), "misafir yerel kimlik dosyası yazmaz")
        rec = cihaz.kayit_oku(self.root, "duet-web")
        self.assertTrue(rec["misafir"])
        self.assertFalse(rec["ozel_kayit"])
        self.assertTrue(res["yazildi"])

    def test_etiket_temizlenir(self):
        with self.misafir("web oturum/1"):
            self.assertEqual(cihaz.kimlik()["id"], "web-oturum-1")

    def test_misafir_ozel_kapali_yonetici_olamaz(self):
        with self.misafir():
            self.assertFalse(cihaz.ozel_izinli(self.root))
            with self.assertRaises(cihaz.CihazError):
                cihaz.yonetici_yaz(self.root, NOW)
            with self.assertRaises(cihaz.CihazError):
                cihaz.ad_degistir(self.root, NOW, "baska-ad")

    def test_misafir_yonetici_kimligi_tasisa_da_uydu(self):
        cihaz._ayar_yaz(self.root, yonetici="duet-web")
        with self.misafir():
            self.assertEqual(cihaz.rol(self.root), cihaz.UYDU)


class Roller(CihazCase):
    def test_varsayilan_bugunku_davranis(self):
        self.assertEqual(cihaz.mod(self.root), "tek-dal")
        self.assertEqual(cihaz.rol(self.root), cihaz.YONETICI, "yönetici seçilmemişse her cihaz yönetici")
        self.assertTrue(cihaz.yonetici_mi(self.root))
        self.assertTrue(cihaz.ozel_izinli(self.root))
        self.assertNotIn("cihazlar", self.policy(), "okumak politikaya yazmaz")

    def test_yonetici_secilince_obur_cihaz_uydu(self):
        cid = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")["kimlik"]["id"]
        cihaz.yonetici_yaz(self.root, NOW)
        self.assertEqual(self.policy()["cihazlar"]["yonetici"], cid)
        self.assertEqual(cihaz.rol(self.root), cihaz.YONETICI)
        cihaz.kimlik_yolu().unlink()  # başka bir cihaz gibi
        vcs._DEVICE = None
        cihaz.tanit(self.root, LATER, ad="cihaz-ornek-b")
        self.assertEqual(cihaz.rol(self.root), cihaz.UYDU)
        self.assertFalse(cihaz.yonetici_mi(self.root))
        roller = {r["ad"]: r["rol"] for r in cihaz.liste(self.root)}
        self.assertEqual(roller, {"cihaz-ornek-a": "yonetici", "cihaz-ornek-b": "uydu"})

    def test_bozuk_politika_tek_dal_ve_uydu(self):
        (self.root / "policy.json").write_text("{bozuk", encoding="utf-8", newline="")
        self.assertEqual(cihaz.mod(self.root), "tek-dal")
        self.assertEqual(cihaz.rol(self.root), cihaz.UYDU, "okunamayan politikada tekil işler durur")
        self.assertIn("hata", cihaz.ayar(self.root))

    def test_bilinmeyen_mod_tek_dal(self):
        cihaz._ayar_yaz(self.root, mod="karisik")
        self.assertEqual(cihaz.mod(self.root), "tek-dal")

    def test_politika_kurallari_korunur_kapi_degismez(self):
        before = self.policy()
        cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        cihaz.yonetici_yaz(self.root, NOW)
        after = self.policy()
        self.assertEqual({k: v for k, v in after.items() if k != "cihazlar"}, before)
        eff = gate.load_policy(self.root)
        self.assertEqual(eff["rules"], gate.DEFAULT_POLICY["rules"])
        self.assertEqual(gate.policy_gaps(gate.load_policy_file(self.root)), {"missing": [], "looser": {}})

    def test_dalli_mod_yonetici_ister(self):
        with self.assertRaises(cihaz.CihazError):
            cihaz.mod_yaz(self.root, "dalli")
        cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        cihaz.yonetici_yaz(self.root, NOW)
        cihaz.mod_yaz(self.root, "dalli")
        self.assertEqual(cihaz.mod(self.root), "dalli")

    def test_ozel_karar_politikadan(self):
        cid = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")["kimlik"]["id"]
        cihaz.ozel_yaz(self.root, False)
        self.assertFalse(cihaz.ozel_izinli(self.root))
        self.assertFalse(self.policy()["cihazlar"]["ozel"][cid] is True)
        cihaz.kayit_tazele(self.root, LATER)
        self.assertFalse(cihaz.kayit_oku(self.root, cid)["ozel_kayit"])

    def test_yonetici_cikarilamaz(self):
        cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")
        cihaz.yonetici_yaz(self.root, NOW)
        with self.assertRaises(cihaz.CihazError):
            cihaz.cikar(self.root, LATER, "cihaz-ornek-a")


class Kayit(CihazCase):
    def test_kayit_gunde_bir_tazelenir(self):
        cid = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a")["kimlik"]["id"]
        self.assertFalse(cihaz.kayit_tazele(self.root, NOW.replace("12:00", "18:00"))["yazildi"],
                         "aynı gün aynı motor: dosyaya dokunulmaz")
        r = cihaz.kayit_tazele(self.root, LATER)
        self.assertTrue(r["yazildi"])
        self.assertEqual(cihaz.kayit_oku(self.root, cid)["guncelleme"], LATER[:10])

    def test_tanitilmamis_cihaz_kayit_acmaz(self):
        self.assertFalse(cihaz.kayit_tazele(self.root, NOW)["yazildi"])
        self.assertFalse((self.root / "cihazlar").exists())

    def test_kayit_alanlari(self):
        res = cihaz.tanit(self.root, NOW, ad="cihaz-ornek-a", surekli_acik=True)
        rec = res["kayit"]
        self.assertEqual(set(rec) >= {"id", "ad", "os", "motor", "yetenekler", "ozel_kayit", "eski", "durum",
                                      "guncelleme"}, True)
        self.assertTrue(rec["yetenekler"]["surekli_acik"])
        self.assertEqual(rec["durum"], "etkin")

    def test_gecersiz_kimlikle_yol_kurulmaz(self):
        for bad in ("../x", ".gizli", "a/b", ""):
            with self.assertRaises(cihaz.CihazError, msg=bad):
                cihaz.kayit_yolu(self.root, bad)

    def test_adla_kimligi_uyusmayan_dosya_yok_sayilir(self):
        d = self.root / "cihazlar"
        d.mkdir()
        (d / "c-bbbbbbbb.json").write_text(json.dumps({"id": "c-11111111", "ad": "sahte"}), encoding="utf-8", newline="")
        self.assertEqual(cihaz.kayitlar(self.root), [])


class Komut(CihazCase):
    def test_durum_ve_tanit_ajandan_calisir(self):
        rc, out, err, _ = self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        self.assertEqual(rc, 0, err)
        self.assertIn("tanıtıldı", out)
        rc, out, _, _ = self.run_cli("durum", "--json")
        d = json.loads(out)
        self.assertEqual(d["kimlik"]["ad"], "cihaz-ornek-a")
        self.assertEqual(d["rol"], "yonetici")
        self.assertEqual(d["mod"], "tek-dal")
        rc, out, _, _ = self.run_cli("liste")
        self.assertIn("cihaz-ornek-a", out)

    def test_tanit_commit_eder(self):
        vcs.init(self.root, NOW)
        rc, _, err, _ = self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        self.assertEqual(rc, 0, err)
        self.assertEqual(vcs.pending(self.root), [])
        files = vcs._git(self.root, "show", "--name-only", "--format=", "HEAD").stdout
        self.assertRegex(files, r"cihazlar/c-[0-9a-f]{8}\.json")

    def test_onaysiz_yonetici_degisikligi_reddedilir(self):
        self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        rc, _, err, ask = self.run_cli("yonetici-ol", human=False, onay=KANAL_YOK)
        self.assertEqual(rc, 1)
        self.assertIn("insan onayı", err)
        self.assertIn("./bellek cihaz yonetici-ol", err)
        self.assertNotIn("cihazlar", self.policy())
        # S-144: kanal varsa ajan oturumundan da sorulur; kararı kullanıcı verir, düzey PIN'dir.
        rc, _, _, ask = self.run_cli("yonetici-ol", human=False, onay=False)
        self.assertEqual(rc, 1)
        self.assertEqual(ask.call_args.kwargs["baglam"]["duzey"], "pin")
        self.assertNotIn("cihazlar", self.policy())

    def test_reddedilen_onay_yazmaz(self):
        self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        rc, _, err, ask = self.run_cli("yonetici-ol", human=True, onay=False)
        self.assertEqual(rc, 1)
        ask.assert_called_once()
        self.assertNotIn("cihazlar", self.policy())

    def test_insan_onayiyla_yonetici(self):
        vcs.init(self.root, NOW)
        self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        cid = cihaz.kimlik()["id"]
        rc, out, err, ask = self.run_cli("yonetici-ol", human=True, onay=True)
        self.assertEqual(rc, 0, err)
        ask.assert_called_once()
        self.assertEqual(self.policy()["cihazlar"]["yonetici"], cid)
        self.assertEqual(vcs.pending(self.root), [], "politika değişikliği motor commit'iyle işlenir")
        self.assertEqual(vcs.guarded_paths(self.root), [], "motorun kendi politika yazımı kurcalama sayılmaz")

    def test_tanitilmamis_yonetici_olamaz(self):
        rc, _, err, ask = self.run_cli("yonetici-ol", human=True)
        self.assertEqual(rc, 1)
        self.assertIn("tanıtılmamış", err)
        ask.assert_not_called()

    def test_mod_ve_ozel_ac_onay_ister_kapat_istemez(self):
        self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        rc, _, _, _ = self.run_cli("ozel", "kapat", human=False)
        self.assertEqual(rc, 0)
        self.assertFalse(cihaz.ozel_izinli(self.root))
        rc, _, err, _ = self.run_cli("ozel", "ac", human=False, onay=KANAL_YOK)
        self.assertEqual(rc, 1)
        self.assertFalse(cihaz.ozel_izinli(self.root))
        rc, _, err, _ = self.run_cli("mod", "dalli", human=True)
        self.assertEqual(rc, 1)
        self.assertIn("yönetici", err)
        self.run_cli("yonetici-ol", human=True)
        rc, _, err, _ = self.run_cli("mod", "dalli", human=False, onay=KANAL_YOK)
        self.assertEqual(rc, 1)
        self.assertEqual(cihaz.mod(self.root), "tek-dal")
        rc, _, err, _ = self.run_cli("mod", "dalli", human=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(cihaz.mod(self.root), "dalli")

    def oteki_cihaz(self):
        self.run_cli("tanit", "--ad", "cihaz-ornek-a")
        other = {"id": "c-bbbbbbbb", "ad": "cihaz-ornek-b", "durum": "etkin"}
        (self.root / "cihazlar" / "c-bbbbbbbb.json").write_text(json.dumps(other), encoding="utf-8", newline="")

    def test_cikar_parola_aracisi_kuruluyken(self):
        """Aracı kuruluysa parola iptali de istenir; onaysız istenmez, yazılamayan iptal hata koduyla biter."""
        for yanit, beklenen in (({"durum": "tamam", "adlar": []}, 0), ({"durum": "hata", "ileti": "disk dolu"}, 1)):
            with self.subTest(yanit=yanit), mock.patch.object(cihazparola, "araci_durumu", return_value="guncel"), \
                    mock.patch.object(cihazparola, "bagli", return_value={}), \
                    mock.patch.object(cihazparola, "_araci", return_value=yanit) as araci:
                self.oteki_cihaz()
                self.assertEqual(self.run_cli("cikar", "cihaz-ornek-b", human=False, onay=KANAL_YOK)[0], 1)
                araci.assert_not_called()
                rc, out, err, _ = self.run_cli("cikar", "cihaz-ornek-b", human=True)
                self.assertEqual(rc, beklenen, err)
                self.assertEqual("TAMAMLANMADI" in out + err, bool(beklenen))
                araci.assert_called_once_with({"islem": "iptal", "ad": "cihaz-ornek-b", "cihaz": "c-bbbbbbbb"})
                self.assertEqual(cihaz.kayit_oku(self.root, "c-bbbbbbbb")["durum"], "cikarildi")

    def test_cikar_onay_ister(self):
        self.assertEqual(cihazparola.araci_durumu(), "yok", "makinedeki gerçek aracı görülmez")
        self.oteki_cihaz()
        rc, _, _, _ = self.run_cli("cikar", "cihaz-ornek-b", human=False, onay=KANAL_YOK)
        self.assertEqual(rc, 1)
        self.assertEqual(cihaz.kayit_oku(self.root, "c-bbbbbbbb")["durum"], "etkin")
        rc, out, err, _ = self.run_cli("cikar", "cihaz-ornek-b", human=True)
        self.assertEqual(rc, 0, err)
        self.assertEqual(cihaz.kayit_oku(self.root, "c-bbbbbbbb")["durum"], "cikarildi")
        self.assertIn("ÇIKARILDI", self.run_cli("liste")[1])


class Gizlilik(unittest.TestCase):
    def test_kod_ve_testte_gercek_kimlik_yok(self):
        """Kodda ve testlerde gerçek bir cihaz kimliği (c- + 8 onaltılık) bulunmaz: test kimlikleri tek karakterin
        tekrarıdır (`c-00000000`, `c-bbbbbbbb`), yayın gizlilik betiğinin yer tutucu kuralıyla aynı."""
        base = Path(__file__).resolve().parent.parent
        pat = re.compile(r"\bc-[0-9a-f]{8}\b")
        for p in [base / "bellek" / "cihaz.py", Path(__file__)]:
            for m in pat.findall(p.read_text(encoding="utf-8")):
                self.assertEqual(len(set(m[2:])), 1, f"{p.name}: {m}")


if __name__ == "__main__":
    unittest.main()
