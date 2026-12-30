"""S-200 tek onaylı eşleştirme: imzalı yetki paketi. İki cihaz ayrı ev dizinidir; anahtarlar gerçek ssh-keygen ile üretilir."""

import contextlib
import copy
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihaz, cihazyedek, esleme, isler, kabuksinif, kutu, uyduonay, uzakonay, vault, vcs


@unittest.skipUnless(vcs.available() and shutil.which("ssh-keygen") and os.name == "posix", "git, ssh-keygen ve POSIX gerekir")
class Ortam(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="esleme-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.root = vault.init_vault(self.d / "kasa")
        self.giris = self.d / "giris"
        self.assertEqual(uyduonay._keygen(["-q", "-t", "ed25519", "-N", "", "-f", str(self.giris)]).returncode, 0)
        self.host = self.d / "host.pub"
        uyduonay._keygen(["-q", "-t", "ed25519", "-N", "", "-f", str(self.d / "host")])
        p = mock.patch.object(esleme, "HOST_ANAHTARI", self.host)
        p.start()
        self.addCleanup(p.stop)
        with self.ev("ana"):
            uyduonay.anahtar_olustur()
            self.ana = {"id": "c-aaaaaaaa", "ad": "ana", "anahtar": kutu.acik_anahtar(olustur=True)}
        with self.ev("uydu") as ev:
            cihaz.tanit(self.root, "2026-12-27T10:00:00Z", ad="uydu")
            (ev / ".ssh").mkdir()
            shutil.copy(self.giris.with_suffix(".pub"), ev / ".ssh" / "authorized_keys")

    def ev(self, ad):
        import contextlib

        @contextlib.contextmanager
        def k():
            y = self.d / ad
            y.mkdir(exist_ok=True)
            env = {x: v for x, v in os.environ.items() if not x.startswith(("XDG_", "BELLEK_CIHAZ"))}
            with mock.patch.dict(os.environ, {**env, "HOME": str(y), "USERPROFILE": str(y)}, clear=True), \
                    mock.patch.object(uzakonay, "_ev", lambda: y):
                yield y
        return k()

    def bilgi(self):
        with self.ev("uydu"):
            return esleme.bilgi(self.root)

    def paket(self, b=None, **ek):
        kapsam = {"ana": self.ana, "is_al": True, "ajanlar": ["claude"], "is_izin": None, **ek}
        with self.ev("ana"):
            return esleme.paketle(b or self.bilgi(), kapsam, str(self.giris))

    def kabul(self, p):
        with self.ev("uydu"):
            return esleme.kabul(self.root, p)

    def izin(self):
        with self.ev("uydu"):
            return kutu.izin_oku(), isler.izin_oku()

    def ret(self, p, neden):
        once = self.izin()
        with self.assertRaisesRegex(kutu.KutuError, neden):
            self.kabul(p)
        self.assertEqual(self.izin(), once)


class Paket(Ortam):
    def test_onayli_paket_yalniz_yazan_kapsami_acar(self):
        self.kabul(self.paket())
        k, i = self.izin()
        self.assertEqual(k["esler"], {"c-aaaaaaaa": {"ad": "ana", "anahtar": self.ana["anahtar"], "is_al": True}})
        self.assertEqual((k["ajanlar"], k["projeler"]), (["claude"], {}))
        self.assertEqual(i, {"seviye": "kapali", "gonderenler": []})

    def test_is_izni_ayni_onayda(self):
        self.kabul(self.paket(is_izin="bellek"))
        self.assertEqual(self.izin()[1], {"seviye": "bellek", "gonderenler": ["c-aaaaaaaa"]})

    P = {"yol": "/srv/is/depo", "uzak": "git@github.com-depo:u/depo.git", "dal": "main", "gonder": True}

    @contextlib.contextmanager
    def uydu_ayari(self, root_ayari=False):
        with self.ev("uydu"), mock.patch.object(uzakonay, "_guvenilir_oku", lambda: None), \
                mock.patch.object(uyduonay, "_root_yetkisi_var", lambda: root_ayari):
            yield uyduonay.ayar()

    def test_tam_profil_ayni_onayda(self):
        with self.uydu_ayari() as a:
            self.assertIsNone(a)
            kutu.izin_yaz({"esler": {}, "ajanlar": [], "projeler": {"eski": {"yol": "/srv/eski"}}})
        self.kabul(self.paket(tam=True, onay=True, projeler={"depo": self.P, "eski": {**self.P, "yol": "/srv/baska"}}))
        k, _ = self.izin()
        self.assertTrue(k["esler"][self.ana["id"]]["tam"])
        self.assertEqual((k["projeler"]["depo"]["gonder"], k["projeler"]["depo"]["birlestir"]), (True, False))
        self.assertEqual(k["projeler"]["eski"]["yol"], "/srv/eski")  # var olan izin ezilmez
        with self.ev("ana"):
            acik = uyduonay.acik_anahtar()
        with self.uydu_ayari() as a:
            self.assertEqual((a["cihaz"], a["anahtar"]), (cihaz.kimlik()["id"], acik))
            with mock.patch.object(uzakonay, "AYAR_YOLU", str(self.root / "yok.json")):
                self.assertTrue(uyduonay.eslesmeye_bagli())  # `yetki kur` kullanıcıyı uyarır (S-211)
            with mock.patch.object(uzakonay, "AYAR_YOLU", str(self.root)):
                self.assertFalse(uyduonay.eslesmeye_bagli())
        with self.uydu_ayari(root_ayari=True) as a:
            self.assertIsNone(a)  # root'un kurduğu ayar varsa güven yalnız oradan

    def test_eski_kapsam_tam_yetki_ve_onay_kanali_acmaz(self):
        self.kabul(self.paket())
        self.assertNotIn("tam", self.izin()[0]["esler"][self.ana["id"]])
        with self.uydu_ayari() as a:
            self.assertIsNone(a)

    def test_projeye_birlestirme_ve_bozuk_kapsam_gecmez(self):
        for ek in ({"projeler": {"depo": {**self.P, "birlestir": True, "test": ["true"]}}}, {"projeler": {"../x": self.P}},
                   {"projeler": {"d": {**self.P, "yol": "x"}}}, {"projeler": []}, {"tam": "evet"}, {"onay": 1}, {"fazla": True}):
            self.ret(self.paket(**ek), "kapsam")

    def test_tekrar_gonderilen_paket(self):
        p = self.paket()
        self.kabul(p)
        self.ret(p, "kullanılmış|süresi")

    def test_suresi_gecmis(self):
        p = self.paket()
        with mock.patch.object(esleme, "_simdi", lambda: time.time() + esleme.OMUR_SN + 1):
            self.ret(p, "süresi")

    def test_degistirilmis_kapsam(self):
        p = self.paket()
        q = copy.deepcopy(p)
        q["govde"] = p["govde"].replace('"claude"', '"codex"')
        self.assertNotEqual(p["govde"], q["govde"])
        self.ret(q, "imza")

    def test_baska_cihazin_paketi(self):
        b = self.bilgi()
        self.ret(self.paket({**b, "cihaz": "c-bbbbbbbb"}), "başka cihaz")

    def test_baska_host_anahtari(self):
        b = self.bilgi()
        self.ret(self.paket({**b, "host": self.ana["anahtar"]}), "host")

    def test_arada_degisen_izin(self):
        p = self.paket()
        with self.ev("uydu"):
            kutu.izin_yaz({"esler": {}, "ajanlar": ["agy"], "projeler": {}})
        self.ret(p, "değişmiş")

    def test_ajan_kendi_anahtariyla_onaylayamaz(self):
        """Uydudaki ajan paketi kendisi üretir: giriş anahtarı authorized_keys'te yok."""
        b = self.bilgi()
        with self.ev("uydu"):
            uyduonay.anahtar_olustur()
            p = esleme.paketle(b, {"ana": self.ana, "is_al": True, "ajanlar": ["claude"], "is_izin": "serbest"},
                               str(uyduonay.anahtar_yolu()))
        self.ret(p, "giriş anahtarı")

    def test_secenekli_giris_anahtari_sayilmaz(self):
        with self.ev("uydu") as ev:
            y = ev / ".ssh" / "authorized_keys"
            y.write_text('command="true" ' + y.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        self.ret(self.paket(), "giriş anahtarı")

    def test_sonraki_paket_ilk_onaylayana_bagli(self):
        self.kabul(self.paket())
        with self.ev("ana"):
            shutil.rmtree(uyduonay._dizin())
            uyduonay.anahtar_olustur()
        self.ret(self.paket(ajanlar=["claude", "codex"]), "onaylayan")

    def test_amac_adi_baska_imza_gecmez(self):
        p = self.paket()
        with self.ev("ana"), mock.patch.object(esleme, "AMAC", uyduonay.AMAC):
            p["onay"] = esleme._imzala(str(uyduonay.anahtar_yolu()), p["govde"])
        self.ret(p, "imza")

    def test_bozuk_paket(self):
        for p in ({}, {"govde": "{}"}, {"govde": 3, "onay": "", "giris": ""}, None):
            self.ret(p, "biçim")

    def test_gecersiz_ajan_ve_seviye(self):
        self.ret(self.paket(ajanlar=["bash"]), "kapsam")
        self.ret(self.paket(is_izin="hepsi"), "kapsam")


class Kapi(unittest.TestCase):
    def test_ajan_yetki_dosyalarini_ve_imzayi_kullanamaz(self):
        for k in ("echo '{}' > ~/.config/bellek/kutu.json", "cp x ~/.config/bellek/isler.json",
                  "tee -a /home/u/.ssh/authorized_keys < k", "python3 -c \"open('/h/.config/bellek/kutu-yetki.json','w')\"",
                  "ssh-keygen -Y sign -n bellek-uydu-yetki-v1 -f ~/.ssh/id_ed25519 x",
                  "ssh ee@h 'cat >> .ssh/authorized_keys'", "sed -i s/a/b/ ~/.config/bellek/kutu.json"):
            self.assertEqual([b["neden"] for b in kabuksinif.evaluate(k, "/tmp") if b["sinif"] == "sir_sizdirma"],
                             ["onay_anahtari"], k)

    def test_okuma_serbest(self):
        for k in ("cat ~/.config/bellek/kutu.json", "ls -la ~/.ssh/authorized_keys", "python3 -c \"import json; print(json.load(open('/h/.config/bellek/kutu.json')))\"", "grep is_al ~/.config/bellek/kutu.json 2>/dev/null",
                  "ssh-keygen -Y verify -n bellek-uydu-yetki-v1 -f a", "ssh-keygen -lf ~/.ssh/authorized_keys"):
            self.assertEqual([b for b in kabuksinif.evaluate(k, "/tmp") if b["sinif"] == "sir_sizdirma"], [], k)


class Yedek(Ortam):
    def test_imza_anahtarlari_kasaya_yazilmaz(self):
        """Kasa öteki cihazlara gider: ana cihazın imza anahtarı orada olursa uydu kendi onayını üretir."""
        with self.ev("ana"):
            cihaz.tanit(self.root, "2026-12-27T10:00:00Z", ad="ana")
            cihazyedek.al(self.root, "2026-12-27T10:00:00Z")
            adlar = [str(p) for p in (self.root / "cihaz-yedek").rglob("*") if p.is_file()]
        self.assertTrue(adlar)
        self.assertEqual([a for a in adlar if "uydu-onay" in a or "kutu-anahtar" in a], [])

    def test_esin_izin_dosyasindaki_acik_anahtar_sizinti_degildir(self):
        """Uydunun yedeği ana cihazın AÇIK anahtarını taşır (kutu.json, kutu-yetki.json); anahtar yenilenirse eşleşme kopar."""
        with self.ev("ana"):
            a, o = kutu.acik_anahtar(), uyduonay.acik_anahtar()
            y = self.root / "cihaz-yedek" / "c-x" / "dosyalar" / "ev" / ".config" / "bellek" / "kutu.json"
            y.parent.mkdir(parents=True)
            y.write_text(a + o, encoding="utf-8", newline="\n")
            for k in (["init", "-q"], ["add", "-A"], [*vcs.FALLBACK_ID, "commit", "-qm", "x"]):
                self.assertEqual(vcs._git(self.root, *k).returncode, 0)
            self.assertEqual(esleme.anahtarlari_tazele(self.root), [])
            self.assertEqual((kutu.acik_anahtar(), uyduonay.acik_anahtar()), (a, o))

    def test_kasaya_dusmus_anahtar_yenilenir(self):
        with self.ev("ana"):
            a = kutu.acik_anahtar()
            self.assertFalse(esleme.sizmis(self.root, a))
            y = self.root / "cihaz-yedek" / "c-x" / "dosyalar" / "ev" / ".config" / "bellek" / "kutu-anahtar" / "id_ed25519.pub"
            y.parent.mkdir(parents=True)
            y.write_text(a, encoding="utf-8", newline="\n")
            for k in (["init", "-q"], ["add", "-A"], [*vcs.FALLBACK_ID, "commit", "-qm", "x"]):
                self.assertEqual(vcs._git(self.root, *k).returncode, 0)
            self.assertTrue(esleme.sizmis(self.root, a))
            esleme.anahtarlari_tazele(self.root)
            self.assertNotEqual(kutu.acik_anahtar(), a)
            self.assertFalse(esleme.sizmis(self.root, kutu.acik_anahtar()))


class Yenileme(Ortam):
    """Yeni anahtar hazır ve doğrulanmış olmadan eskisi değişmez; sabitlenmiş uydu yeni anahtara eskisinin imzasıyla geçer."""

    def dosyalar(self):
        return {y.name: y.read_bytes() for y in uyduonay._dizin().iterdir() if y.is_file()}

    def yenile(self):
        with self.ev("ana"), mock.patch.object(esleme, "sizmis", lambda r, a: True):
            eski = uyduonay.acik_anahtar()
            esleme.anahtarlari_tazele(self.root)
            self.ana["anahtar"] = kutu.acik_anahtar()
            self.assertNotEqual(uyduonay.acik_anahtar(), eski)
        return eski

    def test_uretim_basarisizsa_eski_cift_kalir(self):
        asil = uyduonay._keygen

        def uretmez(a, *x, **k):
            return None if "-t" in a else asil(a, *x, **k)

        def bozuk(a, *x, **k):  # program "başarılı" der, açık yarı başka anahtarındır
            r = asil(a, *x, **k)
            if "-t" in a:
                shutil.copy(self.giris.with_suffix(".pub"), a[-1] + ".pub")
            return r
        with self.ev("ana"), mock.patch.object(esleme, "sizmis", lambda r, a: True):
            once = self.dosyalar()
            for sahte in (uretmez, bozuk):
                with mock.patch.object(uyduonay, "_keygen", sahte), self.assertRaises(kutu.KutuError):
                    esleme.anahtarlari_tazele(self.root)
                self.assertEqual(self.dosyalar(), once)

    def test_yer_degistirme_yarida_kalirsa(self):
        asil = os.replace

        def olmaz(a, b):
            if str(b).endswith("id_ed25519.pub"):
                raise OSError("disk")
            return asil(a, b)
        with self.ev("ana"), mock.patch.object(esleme, "sizmis", lambda r, a: True):
            once = self.dosyalar()
            with mock.patch.object(os, "replace", olmaz), self.assertRaises(kutu.KutuError):
                esleme.anahtarlari_tazele(self.root)
            self.assertLessEqual(once.items(), self.dosyalar().items())
            self.assertEqual(uyduonay.ozelden_acik(uyduonay.anahtar_yolu()), uyduonay.acik_anahtar())

    def test_surec_iki_dosya_arasinda_olurse_acik_yari_onarilir(self):
        with self.ev("ana"):
            uyduonay.anahtar_yolu().with_suffix(".pub").write_bytes(self.giris.with_suffix(".pub").read_bytes())
            self.assertEqual(uyduonay.anahtar_olustur(), uyduonay.ozelden_acik(uyduonay.anahtar_yolu()))

    def test_sabitlenmis_uydu_yeni_anahtara_gecer(self):
        self.kabul(self.paket())
        self.yenile()
        self.yenile()  # iki kez yenilense de uydunun tanıdığı bulunur
        self.kabul(self.paket(ajanlar=["claude", "codex"]))
        with self.ev("ana"):
            yeni = uyduonay.acik_anahtar()
        with self.ev("uydu"):
            self.assertEqual(kutu._json_oku(esleme._yol(esleme.YETKI_DOSYA))["onaylayan"], yeni)
        self.kabul(self.paket())

    def test_gecis_eski_imza_olmadan_ya_da_sahteyle_olmaz(self):
        self.kabul(self.paket())
        self.yenile()
        p = self.paket()
        self.ret({k: v for k, v in p.items() if k != "eski"}, "onaylayan")
        self.ret({**p, "eski": p["onay"]}, "onaylayan")
        with mock.patch.object(uyduonay, "_root_yetkisi_var", lambda: True):  # root'un sabitlediği buradan değişmez
            self.ret(p, "onaylayan")

    def test_calinan_eski_anahtar_tek_basina_yetmez(self):
        """Eski anahtar kasaya sızmıştır: onu bilen ajan, giriş anahtarı olmadan kendine geçiş yapamaz."""
        self.kabul(self.paket())
        eski = self.yenile()
        with self.ev("ana"):
            calinan = uyduonay.eski_anahtar_yolu(uyduonay.anahtar_yolu(), eski)
        b = self.bilgi()
        with self.ev("uydu"):
            uyduonay.anahtar_olustur()
            shutil.copy2(calinan, uyduonay.eski_anahtar_yolu(uyduonay.anahtar_yolu(), eski))
            p = esleme.paketle(b, {"ana": self.ana, "is_al": True, "ajanlar": ["claude"], "is_izin": "serbest"}, str(uyduonay.anahtar_yolu()))
        self.assertIn("eski", p)
        self.ret(p, "giriş anahtarı")


if __name__ == "__main__":
    unittest.main()
