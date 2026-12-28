"""Yarım cihaz kurulumunu geri alma: yalnız o kurulumun ekledikleri kalkar. "Uzak" cihaz ayrı bir ev dizinidir; systemd sahtedir."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazgeri as C, cihazkur as K, gece, kutu, uyduonay
from tests import test_esleme

ANA = "c-aaaaaaaa"
AYAR = ".config/bellek/"


class Uzak(test_esleme.Ortam):
    def setUp(self):
        super().setUp()
        self.h = self.d / "yeni"
        self.sahte = self.d / "sahte"
        for x in (self.h, self.sahte):
            x.mkdir()
        self.gunluk = self.d / "systemd.txt"
        for ad in ("systemctl", "loginctl"):
            y = self.sahte / ad
            y.write_text(f'#!/bin/sh\necho "{ad} $*" >> "{self.gunluk}"\n[ "$1" = show-user ] && echo no\nexit 0\n', encoding="utf-8", newline="\n")
            y.chmod(0o755)
        self.yaz(".bashrc", "asil\n")
        self.yaz(".claude/settings.json", "{}")
        self.yaz(".ssh/config", "Host eski\n  User x\n")
        self.no = "1"
        self.once = self.hal()

    # -- "uzak" yüzü
    def calis(self, betik, zaman=60, ortam="bash"):
        env = {"HOME": str(self.h), "USERPROFILE": str(self.h), "PATH": f"{self.sahte}:/usr/local/bin:/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1", "LANG": "C.UTF-8"}
        r = subprocess.run([sys.executable, "-"] if ortam == "python" else ["bash", "-s"], input=betik, capture_output=True, text=True,
                           encoding="utf-8", env=env, timeout=zaman)
        if r.returncode:
            raise K.KurError(r.stderr)
        return r.stdout

    def kapat(self):
        pass

    def yaz(self, p, m):
        y = self.h / p
        y.parent.mkdir(parents=True, exist_ok=True)
        y.write_text(m, encoding="utf-8", newline="\n")

    def oku(self, p):
        return (self.h / p).read_text(encoding="utf-8")

    def hal(self):
        return {str(y.relative_to(self.h)): y.read_bytes() for y in sorted(self.h.rglob("*"))
                if y.is_file() and ".local/state" not in str(y)}

    def adim(self, ad, is_=None, bitir=True):
        C.uzak(self, "basla", adim=ad, no=self.no)
        if is_:
            is_()
        if bitir:
            C.uzak(self, "bitti")

    def geri(self):
        return C.uzak(self, "geri", ana=ANA, no=self.no)

    def git(self, *a, d=None):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=d or self.d, check=True, capture_output=True)

    def depo(self, hedef):
        kaynak = self.d / "kaynak"
        if not kaynak.exists():
            self.git("init", "-q", "-b", "main", str(kaynak))
            self.git("commit", "-q", "--allow-empty", "-m", "ilk", d=kaynak)
        (self.h / hedef).parent.mkdir(parents=True, exist_ok=True)
        self.git("clone", "-q", str(kaynak), str(self.h / hedef))


class Dosyalar(Uzak):
    def test_her_sey_eski_haline_doner(self):
        self.adim("ortam", lambda: (self.yaz(".bashrc", "asil\nek\n"), self.yaz(".claude/skills/a/SKILL.md", "s"),
                                    self.yaz(".claude/settings.json", '{"a":1}')))
        self.adim("proje:p", lambda: self.depo("bellek-projects/p"))
        self.adim("cli:opencode", lambda: self.yaz(".opencode/bin/opencode", "x"))
        self.adim("servis", lambda: self.yaz(".config/systemd/user/bellek-kutu.service", "[Unit]\n"))
        r = self.geri()
        self.assertEqual(self.hal(), self.once)
        self.assertFalse((self.h / "bellek-projects").exists())
        self.assertFalse((self.h / ".claude/skills").exists())
        self.assertIn("disable --now bellek-kutu.service", self.gunluk.read_text(encoding="utf-8"))
        self.assertIn("disable-linger", self.gunluk.read_text(encoding="utf-8"))
        self.assertFalse([x for x in r["kalan"] if "kopyası" not in x], r)
        self.assertTrue(self.geri()["yok"])  # ikinci kez: yapacak iş yok

    def test_bellegin_kendi_klasorleri_ve_bos_dizinler_kalmaz(self):
        self.yaz(".local/share/bellek/onceki/a", "önceden")
        self.adim("bellek", lambda: [self.yaz(x, "x") for x in (
            ".local/share/bellek/bellek-servis/a.py", ".local/state/bellek/cihaz-yedek.json", ".local/state/bellek-servis/yedek/a", ".config/bellek/cihaz.json",
            ".config/systemd/user/bellek-servis.timer", ".local/share/systemd/timers/stamp-bellek-servis.timer")])
        self.yaz(".config/bellek/servis-paketi.kilit", "")
        self.geri()
        self.assertEqual(self.hal(), {**self.once, ".local/share/bellek/onceki/a": "önceden".encode()})
        for x in (".config", ".local/share/systemd", ".local/share/bellek/bellek-servis", ".local/state/bellek", ".local/state/bellek-servis"):
            self.assertFalse((self.h / x).exists(), x)

    def test_adim_ortasinda_olen_kurulum(self):
        self.adim("ortam", lambda: self.yaz(".codex/config.toml", "x"), bitir=False)
        self.geri()
        self.assertEqual(self.hal(), self.once)

    def test_kesilen_kurulum_surdurulunce_ilk_hal_unutulmaz(self):
        self.adim("ortam", lambda: self.yaz(".bashrc", "bir\n"), bitir=False)
        self.adim("ortam", lambda: self.yaz(".bashrc", "iki\n"))
        self.geri()
        self.assertEqual(self.oku(".bashrc"), "asil\n")

    def test_baskasinin_degistirdigine_dokunulmaz(self):
        self.adim("ortam", lambda: (self.yaz(".bashrc", "asil\nek\n"), self.yaz(".claude/CLAUDE.md", "kurulum")))
        self.yaz(".bashrc", "asil\nek\nkullanıcı\n")
        self.yaz(".claude/CLAUDE.md", "kullanıcı")
        self.yaz(".config/fish/benim.fish", "kullanıcı")
        r = self.geri()
        self.assertEqual(self.oku(".bashrc"), "asil\nek\nkullanıcı\n")
        self.assertEqual(self.oku(".claude/CLAUDE.md"), "kullanıcı")
        self.assertEqual(self.oku(".config/fish/benim.fish"), "kullanıcı")
        self.assertTrue([x for x in r["kalan"] if ".bashrc" in x])

    def test_adimlar_arasinda_kullanicinin_ekledigi_kalir(self):
        self.adim("ortam", lambda: self.yaz(".codex/config.toml", "x"))
        self.yaz(".claude/agents/benim.md", "kullanıcı")
        self.adim("servis")
        self.geri()
        self.assertEqual(self.oku(".claude/agents/benim.md"), "kullanıcı")
        self.assertFalse((self.h / ".codex/config.toml").exists())

    def test_kasa_silinir_ama_ortak_kancalar_kaldirilmaz(self):
        """Kasadaki kanca dosyaları ana cihazla ortaktır: burada kaldırmak eşitlemeyle ana cihazdan da silerdi."""
        kaynak = self.d / "kaynak"
        self.git("init", "-q", "-b", "main", str(kaynak))
        (kaynak / "bellek").write_text(f'#!/bin/sh\necho "$*" >> "{self.d}/komut.txt"\n', encoding="utf-8", newline="\n")
        (kaynak / "bellek").chmod(0o755)
        self.git("add", "bellek", d=kaynak)
        self.git("commit", "-q", "-m", "b", d=kaynak)
        self.adim("kasa", lambda: self.depo("bellek-vault"))
        self.adim("bellek")
        self.geri()
        self.assertFalse((self.h / "bellek-vault").exists())
        self.assertEqual(set((self.d / "komut.txt").read_text(encoding="utf-8").split("\n")), {"sync", ""})

    def test_onceden_olan_ve_isi_olan_klasor_silinmez(self):
        self.depo("bellek-projects/eski")
        self.adim("proje:eski")
        self.adim("proje:isli", lambda: self.depo("bellek-projects/isli"))
        self.adim("proje:commitli", lambda: self.depo("bellek-projects/commitli"))
        self.yaz("bellek-projects/isli/not.txt", "iş")
        self.git("commit", "-q", "--allow-empty", "-m", "bos", d=self.h / "bellek-projects/commitli")
        r = self.geri()
        for x in ("eski", "isli", "commitli"):
            self.assertTrue((self.h / "bellek-projects" / x / ".git").is_dir(), x)
        self.assertEqual(len([x for x in r["kalan"] if "bellek-projects" in x]), 2, r)

    def test_onceki_oturum_kalir_kurulumun_actigi_kapanir(self):
        self.yaz(".codex/auth.json", "eski")
        self.adim("giris:claude", lambda: self.yaz(".claude/.credentials.json", "yeni"))
        self.yaz(".codex/auth.json", "tazelendi")
        self.yaz(".claude/.credentials.json", "tazelendi")
        r = self.geri()
        self.assertEqual(self.oku(".codex/auth.json"), "tazelendi")
        self.assertFalse((self.h / ".claude/.credentials.json").exists())
        kop = [x.split(": ")[1] for x in r["kalan"] if "kopyası" in x]  # giriş bilgisinin kopyası tutulmaz
        self.assertFalse([y for k in kop for y in Path(k).rglob("*") if y.is_file() and "tazelendi" in y.read_text(encoding="utf-8")])

    def test_biten_kurulumun_izi_sonrakine_karismaz(self):
        self.adim("ortam", lambda: self.yaz(".codex/config.toml", "ilk kurulum"))
        self.no = "2"
        self.adim("ortam", lambda: self.yaz(".claude/CLAUDE.md", "ikinci"))
        self.geri()
        self.assertEqual(self.oku(".codex/config.toml"), "ilk kurulum")
        self.assertFalse((self.h / ".claude/CLAUDE.md").exists())


class Izinler(Uzak):
    B = "\n# bellek: u/{0}\nHost github.com-{0}\n  HostName github.com\n  IdentityFile $HOME/.ssh/id_ed25519_{0}\n  IdentitiesOnly yes\n"

    def ayar(self, ad, v=None):
        if v is None:
            return json.loads(self.oku(f"{AYAR}{ad}.json"))
        self.yaz(f"{AYAR}{ad}.json", json.dumps(v))

    def test_yalniz_eklenen_izinler_kalkar(self):
        eski = {"esler": {"c-bbbbbbbb": {"ad": "b", "is_al": True}}, "projeler": {"a": {"yol": "/a"}}, "ajanlar": ["codex"]}
        self.ayar("kutu", eski)
        self.ayar("isler", {"seviye": "oku", "gonderenler": ["c-bbbbbbbb"]})
        self.ayar("kutu-yetki", {"onaylayan": "E", "sira": 3})
        yeni = {"esler": {**eski["esler"], ANA: {"ad": "ana", "is_al": True}}, "projeler": {"a": {"yol": "/a"}, "p": {"yol": "/p"}},
                "ajanlar": ["claude", "codex"]}

        def esles():
            self.ayar("kutu", yeni)
            self.ayar("isler", {"seviye": "serbest", "gonderenler": ["c-bbbbbbbb", ANA]})
            self.ayar("kutu-yetki", {"onaylayan": "Y", "sira": 7})
            self.yaz(".ssh/config", self.oku(".ssh/config") + self.B.format("p"))
        self.adim("esles", esles)
        yeni["esler"]["c-cccccccc"] = {"ad": "c", "is_al": False}  # kurulumdan sonra başka biri üçüncü eşi ekledi
        self.ayar("kutu", yeni)
        self.geri()
        v = self.ayar("kutu")
        self.assertEqual(set(v["esler"]), {"c-bbbbbbbb", "c-cccccccc"})
        self.assertEqual((v["projeler"], v["ajanlar"]), (eski["projeler"], ["codex"]))
        self.assertEqual(self.ayar("isler"), {"seviye": "oku", "gonderenler": ["c-bbbbbbbb"]})
        self.assertEqual(self.ayar("kutu-yetki"), {"onaylayan": "E", "sira": 7})  # eski paket yeniden geçmesin
        self.assertEqual(self.oku(".ssh/config"), "Host eski\n  User x\n")

    def test_bos_cihazda_izin_dosyasi_kalmaz(self):
        def esles():
            self.ayar("kutu", {"esler": {ANA: {"is_al": True}}, "projeler": {}, "ajanlar": ["claude"]})
            self.ayar("isler", {"seviye": "serbest", "gonderenler": [ANA]})
            self.ayar("kutu-yetki", {"onaylayan": "Y", "sira": 1})
        self.adim("esles", esles)
        self.geri()
        self.assertEqual(self.hal(), self.once)


class Ana(Uzak):
    """Ana cihaz yüzü: kayıt kesintiden önce yazılır; geri alma eksik kalırsa kaldığı yerden sürer."""

    def ortam(self, gh, host=lambda *a: ("HOST", True)):
        self.kapanan = []
        kimlik = {"id": ANA, "ad": "ana", "tanitildi": True, "misafir": False}
        for p in (mock.patch.object(K, "_gh", gh), mock.patch.object(K, "host_anahtari", host),
                  mock.patch.object(K, "Ssh", lambda *a: self), mock.patch.object(C.cihaz, "kimlik", lambda: kimlik),
                  mock.patch.object(gece, "systemd_available", lambda: None),
                  mock.patch.object(kutu, "servis_kaldir", lambda: self.kapanan.append("kutu"))):
            p.start()
            self.addCleanup(p.stop)

    def kayit(self, *baska):
        v = kutu.izin_oku()
        es = {"ad": "yeni", "anahtar": kutu.acik_anahtar(), "is_al": False}
        v["esler"] = {"c-dddddddd": es, **{x: {**es, "ad": x} for x in baska}}
        kutu.izin_yaz(v)
        kay = C.Kayit(K._durum_yolu("a@h", 22))
        kay.yaz(no="1", host="HOST", cihaz="c-dddddddd", es_once=None, es_sonra=kutu.izin_oku()["esler"]["c-dddddddd"],
                kutu_yeni=True, cihaz_yeni=True)
        return kay

    def al(self, evet=True):
        return C.geri_al(self.root, "a@h", kimlik="k", onay=lambda m: evet, yaz=lambda s: None)

    def test_anahtar_izin_ve_kayit(self):
        anahtarlar, bozuk = {7: "ssh-ed25519 BENIM", 8: "ssh-ed25519 BASKA"}, [True]

        def gh(*a, **k):
            if "DELETE" in a:
                if bozuk[0]:
                    return subprocess.CompletedProcess(a, 1, "", "")
                anahtarlar.pop(int(a[-1].rsplit("/", 1)[1]))
                return subprocess.CompletedProcess(a, 0, "", "")
            return subprocess.CompletedProcess(a, 0, "\n".join(json.dumps([i, x]) for i, x in anahtarlar.items()), "")
        with self.ev("ana"):
            kay = self.kayit("c-eeeeeeee")
            kay.depo("u/p", "ssh-ed25519 BENIM")
            kay.depo("u/p", "ssh-ed25519 BENIM")
            self.assertEqual(len(C.Kayit(kay.yol).v["depolar"]), 1)
            self.adim("ortam", lambda: self.yaz(".codex/config.toml", "x"))
            self.ortam(gh)
            self.assertTrue(self.al(False)["red"])
            self.assertTrue((self.h / ".codex/config.toml").exists())
            self.assertFalse(self.al()["tamam"])
            self.assertEqual(set(kutu.izin_oku()["esler"]), {"c-eeeeeeee"})
            self.assertEqual(self.kapanan, [])  # başka eş var: kutu servisi kalır
            self.assertEqual(self.hal(), self.once)
            bozuk[0] = False
            r = self.al()
            self.assertTrue(r["tamam"], r)
            self.assertEqual(r["cikar"], "c-dddddddd")
            self.assertEqual(anahtarlar, {8: "ssh-ed25519 BASKA"})
            self.assertFalse(kay.yol.exists())
            with self.assertRaises(K.KurError):
                self.al()

    def test_onay_uydusu_ve_role(self):
        """Yeni uydu kalkar, önceki uydu kalır; röle ancak hiç uydu kalmadıysa kapanır."""
        def uydu(c):
            uyduonay.uydu_yaz({"cihaz": c, "ad": c[2:], "ssh": uyduonay.KASA, "bellek": str(self.root / "bellek")})
        for eski in (True, False):
            with self.ev("ana"):
                kay = self.kayit()
                kay.yaz(uydu_once=None, role_yeni=True)
                if eski:
                    uydu("c-eeeeeeee")
                uydu("c-dddddddd")
                self.ortam(None)
                role = []
                with mock.patch.object(K, "role_kaldir", lambda: role.append("kapat")), mock.patch.object(K, "role_servisi", lambda r: role.append("tazele")):
                    self.assertTrue(self.al()["tamam"])
                self.assertEqual([u["cihaz"] for u in uyduonay.uydular()], ["c-eeeeeeee"] if eski else [])
                self.assertEqual(role, [] if eski else ["kapat"])
                uyduonay.uydu_sil("c-eeeeeeee")

    def test_eslesmeden_once_kesilen_cihazin_kaydi_kapanir(self):
        with self.ev("ana"):
            C.Kayit(K._durum_yolu("a@h", 22)).yaz(no="1", host="HOST", cihaz_yeni=True)
            self.adim("bellek", lambda: self.yaz(f"{AYAR}cihaz.json", '{"id": "c-ffffffff"}'))
            self.ortam(None)
            r = self.al()
            self.assertEqual((r["tamam"], r["cikar"]), (True, "c-ffffffff"))

    def test_uzaga_ulasilamazsa_yetki_yine_kesilir(self):
        def yok(*a, **k):
            raise K.KurError("kapalı")
        with self.ev("ana"):
            kay = self.kayit()
            self.ortam(None, yok)
            r = self.al()
            self.assertFalse(r["tamam"])
            self.assertIsNone(r["cikar"])
            self.assertEqual(kutu.izin_oku()["esler"], {})
            self.assertEqual(self.kapanan, ["kutu"])
            self.assertNotIn("onay", kutu._json_oku(kay.yol))
            self.assertEqual(uyduonay.uydular(), [])


if __name__ == "__main__":
    unittest.main()
