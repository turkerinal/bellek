"""S-198 kasa kutusu: iki cihaz AYRI süreç, ayrı ev dizini, ayrı klon; ortak olan yalnız yerel çıplak uzak depolar.

SSH ve ağ yok. Ajan CLI'si sahtedir (PATH'te `claude`): görev metnindeki yönergeleri uygular, her çalışmayı günlüğe yazar."""

import contextlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
from pathlib import Path

from bellek import kutu, vault, vcs

KOK = Path(__file__).resolve().parent.parent
SAHTE_AJAN = """#!%s
import json, os, re, sys, time
metin = sys.argv[sys.argv.index("-p") + 1]
with open(os.environ["SAHTE_GUNLUK"], "a") as f:
    f.write(re.search(r"IS=(\\S+)", metin)[1] + "\\n")
if "KIP" in metin:
    print("kip:" + (sys.argv[sys.argv.index("--permission-mode") + 1] if "--permission-mode" in sys.argv else "oku"))
for ne, ad, deger in re.findall(r"(YAZ|EKLE|BEKLE|KAPI|SOR) (\\S+)(?: = (.*))?", metin):
    if ne == "YAZ":
        open(ad, "w").write(deger + "\\n")
    elif ne == "EKLE":
        open(ad, "a").write(deger + "\\n")
    elif ne == "BEKLE":
        time.sleep(float(ad))
    elif ne == "SOR":
        sor = deger
    elif ne == "KAPI":
        while not os.path.exists(ad):
            time.sleep(.05)
print("sahte yanit")
if "sor" in globals():
    print("```bellek-soru\\n" + json.dumps({"sorular": [{"soru": sor, "secenekler": ["A", "B"]}]}) + "\\n```")
"""
SERVIS = ("import sys; from bellek import cli, kutu as K, yetenek; yetenek._girisli = lambda x: False; "
          "K.HIZLI_SN = K.YAVAS_SN = .3; K.YAYIN_ARASI_SN = .1; K.NABIZ_SN = 2; K.MOTOR_BEKLE_SN = K.IMZA_BEKLE_SN = .5; sys.exit(cli.main(['kutu', 'calis', '--vault', sys.argv[1]]))")


def git(yol, *a, ok=True):
    r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-C", str(yol), *a],
                       capture_output=True, text=True)
    if ok and r.returncode:
        raise AssertionError(r.stderr)
    return r.stdout.strip()


class Cihaz:
    def __init__(self, t, ad):
        self.t, self.ad, self.ev = t, ad, t.d / ad
        self.ev.mkdir()
        self.kasa, self.gunluk = self.ev / "kasa", self.ev / "gunluk.txt"
        git(t.d, "clone", "-q", str(t.kasa_uzak), str(self.kasa))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "BELLEK_CIHAZ", "GIT_"))}
        self.env |= {"HOME": str(self.ev), "USERPROFILE": str(self.ev), "PATH": f"{t.bin}{os.pathsep}{os.environ['PATH']}", "PYTHONPATH": str(KOK),
                     "SAHTE_GUNLUK": str(self.gunluk), "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        self.p = None
        self.cli("cihaz", "tanit", "--ad", ad)

    def cli(self, *a, girdi="", kod=0):
        r = subprocess.run([sys.executable, "-m", "bellek", *a, "--vault", str(self.kasa)], env=self.env, cwd=self.kasa,
                           input=girdi, capture_output=True, text=True, timeout=60)
        self.t.assertEqual(r.returncode, kod, r.stdout + r.stderr)
        return r.stdout if not kod else r.stderr

    def ac(self, servis=SERVIS):
        with open(self.ev / "servis.log", "a") as g:
            self.p = subprocess.Popen([sys.executable, "-c", servis, str(self.kasa)], env=self.env, cwd=self.kasa,
                                      stdout=subprocess.DEVNULL, stderr=g)

    def yenile(self):
        """Deneme cihazının imza anahtarını ürünün kendi yoluyla yeniletir (kasaya düşmüş sayılır)."""
        kod = "import os, sys; from pathlib import Path; from bellek import esleme, kutu, uzakonay; uzakonay._ev = lambda: Path(os.environ['HOME']); esleme.sizmis = lambda r, a: True; esleme.anahtarlari_tazele(sys.argv[1]); print(kutu.acik_anahtar())"
        yeni = subprocess.run([sys.executable, "-c", kod, str(self.kasa)], env=self.env, capture_output=True, text=True, check=True).stdout.strip()
        self.t.assertNotEqual(yeni, self.acik)
        self.acik = yeni

    def kapat(self, oldur=False):
        if self.p and self.p.poll() is None:
            self.p.kill() if oldur else self.p.terminate()
            self.p.wait(40)

    def ver(self, kime, metin, ad, proje="depo", **ek):
        a = [x for k, v in ek.items() for x in (f"--{k}", v)]
        return json.loads(self.cli("kutu", "ver", kime, "--ajan", "claude", "--baslik", ad, "--metin", f"IS={ad}\n{metin}",
                                   "--json", *(["--proje", proje] if proje else []), *a))["id"]

    def durum(self):
        return json.loads(self.cli("kutu", "durum", "--json"))

    def isi(self, iid):
        return next(r for r in self.durum()["isler"] if r["id"] == iid)

    def bekle(self, iid, *durumlar, sn=20):
        son = time.time() + sn
        while time.time() < son:
            r = self.isi(iid)
            if r["durum"] in durumlar:
                return r
            time.sleep(.1)
        raise AssertionError(f"{self.ad}: {r}\n{(self.ev / 'servis.log').read_text(encoding='utf-8')}")

    def calisanlar(self):
        return self.gunluk.read_text(encoding="utf-8").split() if self.gunluk.exists() else []

    def izin(self, es, **proje):
        """İnsan onayının sonucu olan yerel izin (onay yolu `Izin` testinde)."""
        y = self.ev / ".config" / "bellek" / "kutu.json"
        y.write_text(json.dumps({"esler": {es.kimlik: {"ad": es.ad, "anahtar": es.acik, "is_al": True}},
                                 "ajanlar": ["claude"], "projeler": {"depo": proje} if proje else {}}), encoding="utf-8", newline="")


@unittest.skipUnless(vcs.available() and shutil.which("ssh-keygen") and os.name == "posix", "git, ssh-keygen ve POSIX gerekir")
class Ortam(unittest.TestCase):
    TEST = [sys.executable, "-c", "import pathlib,sys; sys.exit(any('BOZUK' in p.read_text(encoding='utf-8') for p in pathlib.Path().glob('*.txt')))"]

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="kutu-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        self.bin = self.d / "bin"
        self.bin.mkdir()
        (self.bin / "claude").write_text(SAHTE_AJAN % sys.executable, encoding="utf-8", newline="")
        (self.bin / "claude").chmod(0o755)
        self.kasa_uzak, self.proje_uzak = self.d / "kasa.git", self.d / "proje.git"
        for u in (self.kasa_uzak, self.proje_uzak):
            git(self.d, "init", "-q", "--bare", "-b", "main", str(u))
            c = self.d / "ilk"
            git(self.d, "clone", "-q", str(u), str(c))
            if u == self.kasa_uzak:
                shutil.copytree(vault.init_vault(self.d / "sablon"), c, dirs_exist_ok=True,
                                ignore=shutil.ignore_patterns(".git"))
            else:
                (c / "ortak.txt").write_text("ilk\n", encoding="utf-8", newline="")
            git(c, "add", "-A")
            git(c, "commit", "-qm", "ilk")
            git(c, "push", "-q", "origin", "HEAD:main")
            shutil.rmtree(c)
        self.a, self.b = Cihaz(self, "ana"), Cihaz(self, "yedek")
        for c in (self.a, self.b):
            self.addCleanup(c.kapat, True)
            v = json.loads(c.cli("kutu", "kur", "--json"))
            c.kimlik, c.acik = v["cihaz"], v["anahtar"]
        for c, es in ((self.a, self.b), (self.b, self.a)):
            shutil.copy(es.kasa / "cihazlar" / f"{es.kimlik}.json", c.kasa / "cihazlar")
            c.proje = c.ev / "is" / "depo"
            self.izinli(c)

    def izinli(self, c, **ek):
        c.izin(self.b if c is self.a else self.a, **{"yol": str(c.proje), "uzak": str(self.proje_uzak), "test": self.TEST,
                                                    "birlestir": True, **ek})

    def ac(self):
        self.a.ac()
        self.b.ac()

    def dosya(self, ad, dal="main"):
        return git(self.proje_uzak, "show", f"{dal}:{ad}")

    def dallar(self):
        return git(self.proje_uzak, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()

    @contextlib.contextmanager
    def kopuk(self):
        """GitHub'a ulaşılamıyor."""
        self.kasa_uzak.rename(self.d / "yok")
        try:
            yield
        finally:
            (self.d / "yok").rename(self.kasa_uzak)


class UctanUca(Ortam):
    def test_imzali_oturum_ozeti(self):
        from bellek import kutu_oturum as ko, session
        for host in ko.ARACLAR:
            st = dict(key=session.session_key(host), host=host, prompts=["dosya içeriği"])
            ko.baslat(st, "Telegram test Cookie: sakli_deger")
            session.save(self.b.kasa, st)
        self.ac()
        son = time.time() + 30
        while time.time() < son:
            es = self.a.durum()["esler"][0]
            if es.get("oturumlar"):
                break
            time.sleep(.3)
        self.assertEqual({r["arac"] for r in es["oturumlar"]}, set(ko.ARACLAR))
        self.assertNotIn("sakli_deger", str(es))
        self.assertNotIn("dosya içeriği", str(es))
        self.assertEqual({r["durum"] for r in es["oturumlar"]}, {"çalışıyor"})

    def test_iki_cihaza_ayni_anda_is(self):
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur\nYAZ b.txt = yedekten", "b-isi")
        y = self.b.ver("ana", f"KAPI {self.d}/dur\nYAZ a.txt = anadan", "a-isi")
        self.a.bekle(x, "suruyor")   # veren cihaz "aldı ve sürüyor"u görür
        self.b.bekle(y, "suruyor")
        self.assertTrue(self.a.durum()["esler"][0]["acik"])
        (self.d / "dur").touch()
        r = self.a.bekle(x, "bitti")
        self.assertIn("test geçti", r["ozet"])
        self.assertEqual(r["yapan_ad"], "yedek")
        self.b.bekle(y, "bitti")
        self.assertEqual((self.dosya("a.txt"), self.dosya("b.txt")), ("anadan", "yedekten"))
        self.assertEqual(self.dallar(), ["main"])
        self.assertEqual((self.a.calisanlar(), self.b.calisanlar()), (["a-isi"], ["b-isi"]))
        # İşler kasanın geçmişine girmez (bekleyen cihaz kayıtları gidebilir); uzakta cihaz başına tek ref var.
        gecmis = git(self.kasa_uzak, "log", "-p", "main")
        for iz in (x, y, "a-isi", "b-isi"):
            self.assertNotIn(iz, gecmis)
        self.assertEqual(len(git(self.kasa_uzak, "for-each-ref", "refs/bellek-kutu").splitlines()), 2)
        self.assertEqual(git(self.kasa_uzak, "rev-list", "--count", f"refs/bellek-kutu/{self.a.kimlik}"), "1")

    def test_ayni_dosyada_cakisma_ezilmez_ve_surdurulur(self):
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur\nYAZ ortak.txt = yedek", "b-isi")
        y = self.b.ver("ana", "YAZ ortak.txt = ana", "a-isi")
        self.a.bekle(x, "suruyor")
        self.b.bekle(y, "bitti")
        (self.d / "dur").touch()
        r = self.a.bekle(x, "cakisma")
        self.assertIn("ortak.txt", r["ozet"])
        self.assertEqual((self.dosya("ortak.txt"), self.dosya("ortak.txt", r["dal"])), ("ana", "yedek"))
        # Kullanıcı çözüm isterse aynı daldan, öteki cihazda bile sürer; iki tarafın değişikliği ajanın önündedir.
        z = self.b.ver("ana", "YAZ ortak.txt = ana+yedek", "coz", devam=x)
        self.b.bekle(z, "bitti")
        self.assertEqual(self.dosya("ortak.txt"), "ana+yedek")
        self.assertEqual(self.dallar(), ["main"])

    def test_cozulmemis_isaret_birlestirilmez(self):
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur\nYAZ ortak.txt = yedek", "b-isi")
        self.a.bekle(x, "suruyor")
        self.b.bekle(self.b.ver("ana", "YAZ ortak.txt = ana", "a-isi"), "bitti")
        (self.d / "dur").touch()
        self.a.bekle(x, "cakisma")
        z = self.a.ver("yedek", "YAZ baska.txt = x", "coz", devam=x)
        self.assertIn("çözemedi", self.a.bekle(z, "cakisma")["ozet"])
        self.assertEqual(self.dosya("ortak.txt"), "ana")

    def test_gecmeyen_test_birlesmez(self):
        self.ac()
        r = self.a.bekle(self.a.ver("yedek", "YAZ b.txt = BOZUK", "x"), "hata")
        self.assertIn("Test geçmedi", r["ozet"])
        self.assertNotIn("b.txt", git(self.proje_uzak, "ls-tree", "--name-only", "main"))
        self.assertEqual(self.dosya("b.txt", r["dal"]), "BOZUK")

    def test_soru_veren_cihaza_doner_ve_yanitlanmadan_birlesmez(self):
        self.ac()
        x = self.a.ver("yedek", "YAZ b.txt = yarim\nSOR ad = Hangisi", "soran")
        r = self.a.bekle(x, "inceleme")
        self.assertEqual(r["sorular"], [{"soru": "Hangisi", "secenekler": ["A", "B"], "coklu": False}])
        self.assertNotIn("b.txt", git(self.proje_uzak, "ls-tree", "--name-only", "main"))
        y = self.a.ver("yedek", "YAZ b.txt = tam", "yanit", devam=x)
        self.a.bekle(y, "bitti")
        self.assertEqual(self.dosya("b.txt"), "tam")
        z = self.a.bekle(self.a.ver("yedek", "SOR ad = Hangisi", "projesiz", proje=""), "bitti")
        self.assertEqual(z["sorular"][0]["soru"], "Hangisi")

    def test_uzun_kopma(self):
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur\nYAZ b.txt = 1", "surerken")
        self.a.bekle(x, "suruyor")
        with self.kopuk():
            y = self.a.ver("yedek", "YAZ c.txt = 2", "kopukken")
            (self.d / "dur").touch()
            self.b.bekle(x, "bitti")                          # yerel iş ağsız da biter
            time.sleep(3)
            self.assertEqual(self.a.isi(x)["durum"], "suruyor")  # haber henüz ulaşmadı
            self.assertEqual(self.a.isi(y)["durum"], "bekliyor")
            self.assertTrue(self.a.durum()["hata"])
        self.a.bekle(x, "bitti")
        self.a.bekle(y, "bitti")
        self.assertEqual(self.b.calisanlar(), ["surerken", "kopukken"])
        self.assertEqual(self.a.durum()["hata"], "")

    def test_yinelenen_is_bir_kez(self):
        x = self.a.ver("yedek", "YAZ b.txt = 1", "tek", anahtar="tg:501")
        self.assertEqual(self.a.ver("yedek", "YAZ b.txt = 1", "tek", anahtar="tg:501"), x)
        self.ac()
        self.a.bekle(x, "bitti")
        # Yerel durum dosyası yitse ve eski kutu sürse de bitmiş iş yeniden çalışmaz.
        for i in range(2):
            self.b.kapat()
            if i:
                shutil.rmtree(next((self.b.ev / ".local/state/bellek/kutu").iterdir()))
            self.b.ac()
            time.sleep(1.5)
        self.assertEqual(self.b.calisanlar(), ["tek"])

    def test_is_surerken_cihaz_olurse_yeniden_calismaz(self):
        self.ac()
        x = self.a.ver("yedek", "KAPI /yok/boyle", "yarim")
        self.a.bekle(x, "suruyor")
        self.b.kapat(oldur=True)
        subprocess.run(["pkill", "-f", f"^{sys.executable} {self.bin}/claude"], check=False)
        self.b.ac()
        self.assertIn("yeniden başlatılmadı", self.a.bekle(x, "kesildi")["ozet"])
        self.assertEqual(self.b.calisanlar(), ["yarim"])

    def test_kapali_cihaza_verilen_is_bekler_acilinca_calisir_iptal_edilebilir(self):
        self.a.ac()
        x = self.a.ver("yedek", "YAZ b.txt = 1", "sonra")
        y = self.a.ver("yedek", "YAZ b.txt = 2", "vazgec")
        time.sleep(1)
        self.assertEqual(self.a.isi(x)["durum"], "bekliyor")
        self.assertFalse(self.a.durum()["esler"][0]["acik"])
        self.a.cli("kutu", "iptal", y)
        time.sleep(1)
        self.b.ac()
        self.a.bekle(x, "bitti")
        self.a.bekle(y, "iptal")
        self.assertEqual(self.b.calisanlar(), ["sonra"])
        z = self.a.ver("yedek", "KAPI /yok/boyle", "durdurulan")
        self.a.bekle(z, "suruyor")
        self.a.cli("kutu", "iptal", z)
        self.a.bekle(z, "iptal")

    def test_projesiz_is_ve_ileti(self):
        self.ac()
        self.assertIn("sahte yanit", self.a.bekle(self.a.ver("yedek", "bak", "soru", proje=""), "bitti")["ozet"])
        for _ in range(2):
            self.a.cli("kutu", "ilet", "yedek", "--anahtar", "7", "--metin", "-", girdi='{"update_id": 7}')
        son = time.time() + 15
        while not (g := json.loads(self.b.cli("kutu", "gelen"))) and time.time() < son:
            time.sleep(.1)
        self.assertEqual([i["veri"] for i in g], [{"update_id": 7}])
        self.b.cli("kutu", "gordu", self.a.kimlik, "--anahtar", "7")
        time.sleep(1.5)
        self.assertEqual(json.loads(self.b.cli("kutu", "gelen")), [])
        self.a.cli("kutu", "bildirildi", self.a.durum()["isler"][0]["id"], "--durum", "bitti")
        self.assertTrue(self.a.durum()["isler"][0]["soylendi"])


class DurumKaybi(Ortam):
    """Yerel durum yiter, bozulur ya da eskirse: başlamış iş yinelenmez, başlamadığı kesin iş yine çalışır."""

    def yer(self, c):
        return next((c.ev / ".local/state/bellek/kutu").iterdir())

    def oldur(self, c):
        c.kapat(oldur=True)
        subprocess.run(["pkill", "-f", f"^{sys.executable} {self.bin}/claude"], check=False)

    def biten(self, ad="tek"):
        """Biten iş; veren cihaz sonucu almadan kapanmıştır, kutusunda iş hâlâ açık durur."""
        kapi = self.d / f"dur-{ad}"
        x = self.a.ver("yedek", f"KAPI {kapi}", ad, proje="")
        self.ac()
        self.a.bekle(x, "suruyor")
        self.a.kapat()
        kapi.touch()
        self.b.bekle(x, "bitti")
        time.sleep(1)  # sonuç kutuya gitsin
        return x

    def saglam(self, *onceki):
        """Eski iş yinelenmedi; servis yeni işi almayı sürdürüyor."""
        if self.a.p.poll() is not None:
            self.a.ac()
        self.a.bekle(self.a.ver("yedek", "bak", "yeni", proje=""), "bitti")
        self.assertEqual(self.b.calisanlar(), [*onceki, "yeni"])

    def test_agsiz_acilista_yiten_durum(self):
        x = self.biten()
        self.b.kapat()
        with self.kopuk():
            shutil.rmtree(self.yer(self.b))
            self.b.ac()
            time.sleep(2.5)
        time.sleep(6)  # veren cihaz hâlâ kapalı: kutusunda iş açık
        self.assertEqual(self.b.calisanlar(), ["tek"])
        self.saglam("tek")
        self.assertEqual(self.a.isi(x)["durum"], "bitti")

    def test_servisten_once_komut_durum_dosyasini_acar(self):
        self.biten()
        self.b.kapat()
        (self.yer(self.b) / "durum.json").unlink()
        y = self.b.ver("ana", "bak", "karsi", proje="")
        self.b.ac()
        time.sleep(2)
        self.saglam("tek")
        self.b.bekle(y, "bitti")

    def test_bozuk_ve_eski_durum_dosyasi(self):
        self.biten("ilk")
        self.b.kapat()
        p = self.yer(self.b) / "durum.json"
        eski = p.read_bytes()
        self.biten("iki")
        for ham in (b"{yarim", eski):
            self.b.kapat()
            p.write_bytes(ham)
            self.b.ac()
            time.sleep(2)
            self.assertEqual(self.b.calisanlar(), ["ilk", "iki"], ham[:10])
        self.saglam("ilk", "iki")

    def test_servis_calisirken_yiten_durum(self):
        self.biten()
        (self.yer(self.b) / "durum.json").unlink()
        time.sleep(2)
        self.saglam("tek")

    def iki_is(self):
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur", "suren", proje="")
        self.a.bekle(x, "suruyor")
        y = self.a.ver("yedek", "bak", "sirada", proje="")
        self.a.bekle(y, "alindi")
        return x, y

    def test_haberi_gitmemis_kosu_yinelenmez(self):
        """Eşitleme gecikmesi: uzak kutu işi hâlâ `alindi` gösterir ama iş ağsızken başlamıştır."""
        x, y = self.iki_is()
        with self.kopuk():
            (self.d / "dur").touch()
            self.b.bekle(y, "bitti")
            self.oldur(self.b)
            (self.yer(self.b) / "durum.json").unlink()
        self.b.ac()
        self.a.bekle(x, "kesildi")
        self.a.bekle(y, "kesildi")
        self.saglam("suren", "sirada")

    def test_baslamamis_is_kaybolmaz(self):
        x, y = self.iki_is()
        self.oldur(self.b)
        (self.yer(self.b) / "durum.json").unlink()
        self.b.ac()
        self.a.bekle(x, "kesildi")
        self.a.bekle(y, "bitti")
        self.assertEqual(self.b.calisanlar(), ["suren", "sirada"])

    def test_yeniden_baslayan_servis_siradaki_isi_yapar(self):
        x, y = self.iki_is()
        self.oldur(self.b)
        self.b.ac()
        self.a.bekle(x, "kesildi")
        self.a.bekle(y, "bitti")
        self.assertEqual(self.b.calisanlar(), ["suren", "sirada"])

    def test_iz_de_yittiyse_kullaniciya_sorulur(self):
        x, y = self.iki_is()
        self.oldur(self.b)
        shutil.rmtree(self.yer(self.b))
        self.b.ac()
        self.a.bekle(x, "kesildi")
        self.assertIn("bilinmiyor", self.a.bekle(y, "kesildi")["ozet"])
        self.saglam("suren")

    def test_kendi_kutusu_dogrulanamiyorsa_eski_is_calismaz(self):
        self.biten()
        self.b.kapat()
        shutil.rmtree(self.yer(self.b))
        self.b.yenile()
        self.izinli(self.a)
        self.b.ac()
        time.sleep(2)
        self.saglam("tek")


class Guven(Ortam):
    def test_yerel_izin_belirler(self):
        self.izinli(self.b)
        y = self.b.ev / ".config/bellek/kutu.json"
        asil = json.loads(y.read_text(encoding="utf-8"))
        self.ac()
        for degisim, beklenen in (({"ajanlar": []}, "claude ajanına izin yok"), ({"projeler": {}}, "projesine izin yok"),
                                  ({"esler": {self.a.kimlik: {**asil["esler"][self.a.kimlik], "is_al": False}}}, "iş almıyor")):
            y.write_text(json.dumps({**asil, **degisim}), encoding="utf-8", newline="")
            r = self.a.bekle(self.a.ver("yedek", "YAZ b.txt = 1", "x"), "reddedildi")
            self.assertIn(beklenen, r["ozet"])
        self.assertEqual(self.b.calisanlar(), [])

    def test_birlestirme_ve_gonderme_izni_ayri(self):
        self.ac()
        self.izinli(self.b, birlestir=False, gonder=True)
        r = self.a.bekle(self.a.ver("yedek", "YAZ b.txt = 1", "x"), "inceleme")
        self.assertEqual(self.dosya("b.txt", r["dal"]), "1")
        self.izinli(self.b, birlestir=False)
        self.a.bekle(self.a.ver("yedek", "YAZ b.txt = 1", "y"), "inceleme")
        self.assertEqual(len(self.dallar()), 2)
        self.assertNotIn("b.txt", git(self.proje_uzak, "ls-tree", "--name-only", "main"))

    def test_sahte_ve_eski_kutu_gecmez(self):
        ref = f"refs/bellek-kutu/{self.a.kimlik}"
        self.ac()
        self.a.bekle(self.a.ver("yedek", "YAZ b.txt = 1", "gercek"), "bitti")
        eski = git(self.kasa_uzak, "rev-parse", ref)
        self.a.kapat()
        time.sleep(1.5)  # b son (daha yeni) kutuyu görsün
        # Depoya yazabilen biri: kutuyu değiştirir (imza tutmaz) ya da eski imzalı kutuyu yeniden koyar.
        c = self.d / "saldirgan"
        git(self.d, "init", "-q", str(c))
        git(c, "fetch", "-q", str(self.kasa_uzak), ref)
        git(c, "checkout", "-q", "FETCH_HEAD")
        v = json.loads((c / "kutu.json").read_text(encoding="utf-8"))
        v["sira"] += 10 ** 9
        (c / "kutu.json").write_text(json.dumps(v), encoding="utf-8", newline="")
        git(c, "commit", "-qam", "x")
        git(c, "push", "-qf", str(self.kasa_uzak), f"HEAD:{ref}")
        time.sleep(1.5)
        self.assertIn("imzası doğrulanamadı", self.b.durum()["hata"])
        git(self.kasa_uzak, "update-ref", ref, eski)
        time.sleep(1.5)
        self.assertIn("eski kutu", self.b.durum()["hata"])
        self.assertEqual(self.b.calisanlar(), ["gercek"])

    def test_sir_kutuya_yazilmaz(self):
        self.assertIn("gizli bilgi", self.a.cli("kutu", "ver", "yedek", "--ajan", "claude", "--metin",
                                                "token ghp_" + "a1B2" * 9, kod=2))
        self.assertIn("gizli bilgi", self.a.cli("kutu", "ilet", "yedek", "--anahtar", "1", "--metin",
                                                json.dumps("ghp_" + "a1B2" * 9), kod=2))

    def test_izin_genisletmek_insan_onayi_ister(self):
        y = self.b.ev / ".config/bellek/kutu.json"
        once = y.read_text(encoding="utf-8")
        for a in (("izin", "claude,codex"), ("proje", "yeni", "--yol", "/x"), ("es-ekle", "ana", "--anahtar", self.a.acik)):
            self.b.cli("kutu", *a, kod=1)
        self.assertEqual(y.read_text(encoding="utf-8"), once)
        self.b.cli("kutu", "izin", "kapali")   # daraltmak sormaz
        self.assertEqual(json.loads(y.read_text(encoding="utf-8"))["ajanlar"], [])
        self.b.cli("kutu", "proje", "p", "--yol", "/x", "--birlestir", kod=2)  # testsiz birleştirme izni yok

    def test_projesiz_is_yalniz_tam_yetkide_yazar(self):
        self.ac()
        r = self.a.bekle(self.a.ver("yedek", "KIP", "dar", proje=""), "bitti")
        self.assertIn("kip:oku", r["ozet"])
        y = self.b.ev / ".config/bellek/kutu.json"
        v = json.loads(y.read_text(encoding="utf-8"))
        v["esler"][self.a.kimlik]["tam"] = True
        y.write_text(json.dumps(v), encoding="utf-8", newline="")
        r = self.a.bekle(self.a.ver("yedek", "KIP", "genis", proje=""), "bitti")
        self.assertIn("kip:auto", r["ozet"])

    def test_yetenek_farki_kutudan_gelir(self):
        self.ac()
        son, o = time.time() + 30, {}
        while time.time() < son and not o.get("uydu"):
            time.sleep(.3)
            o = json.loads(self.a.cli("cihaz", "fark", "yedek", "--json"))
        self.assertEqual(o["uydu"]["motor"], o["ana"]["motor"])
        self.assertIn("tam yetki", [x["ne"] for x in o["fark"]])

    def test_izin_parametresiz_yalniz_gosterir(self):
        y = self.b.ev / ".config/bellek/kutu.json"
        once = y.read_text(encoding="utf-8")
        o = self.b.cli("kutu", "izin")
        self.assertIn("claude", o)
        self.assertIn("ana", o)
        self.assertIn("depo", o)
        self.assertEqual(y.read_text(encoding="utf-8"), once)

    def test_anahtar_yenilenince_uyari_cikmaz(self):
        for c in (self.a, self.b):
            c.ac(SERVIS.replace("K.NABIZ_SN = 2", "K.NABIZ_SN = 600").replace("K.IMZA_BEKLE_SN = .5", "K.IMZA_BEKLE_SN = 5"))
        self.a.bekle(self.a.ver("yedek", "YAZ b.txt = 1", "once"), "bitti")
        time.sleep(1)
        self.b.yenile()
        time.sleep(1)       # eski anahtarı tanıyan eş, yeni imzalı kutuyu görür
        self.izinli(self.a)
        time.sleep(6)       # nabız beklenmeden yeni anahtarla yayın
        self.assertEqual(self.a.durum()["hata"], "")
        self.assertNotIn("imzası doğrulanamadı", (self.a.ev / "servis.log").read_text(encoding="utf-8"))
        self.a.bekle(self.a.ver("yedek", "YAZ c.txt = 1", "sonra"), "bitti")

    def test_guncellenen_motorla_servis_kendini_yeniler(self):
        m = self.d / "motor"
        shutil.copytree(KOK / "bellek", m / "bellek", ignore=shutil.ignore_patterns("__pycache__"))
        self.b.env["PYTHONPATH"] = str(m)
        self.ac()
        x = self.a.ver("yedek", f"KAPI {self.d}/dur\nYAZ b.txt = 1", "surerken")
        self.a.bekle(x, "suruyor")
        y = m / "bellek" / "__init__.py"
        y.write_text(re.sub(r"__version__ = .*", '__version__ = "99.0.0"', y.read_text(encoding="utf-8")), encoding="utf-8", newline="")
        time.sleep(2)
        self.assertNotEqual(self.a.durum()["esler"][0]["motor"], "99.0.0")  # süren iş kesilmez
        (self.d / "dur").touch()
        self.a.bekle(x, "bitti")
        son = time.time() + 15
        while self.a.durum()["esler"][0]["motor"] != "99.0.0" and time.time() < son:
            time.sleep(.2)
        self.assertEqual(self.a.durum()["esler"][0]["motor"], "99.0.0")
        self.assertTrue(self.a.durum()["esler"][0]["acik"])
        self.a.bekle(self.a.ver("yedek", "YAZ c.txt = 1", "sonra"), "bitti")
        self.assertEqual(self.b.calisanlar(), ["surerken", "sonra"])

    def test_servis_birimi(self):
        m = kutu.servis_metni(self.a.kasa)
        self.assertIn(f"ExecStart={self.a.kasa.resolve()}/bellek kutu calis", m.replace('"', ""))
        self.assertIn("KillMode=mixed", m)
        # systemd --user PATH'i ~/.local/bin içermeyebilir (Debian): ajanın dizini birime yazılır.
        with mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}/usr/bin"}):
            self.assertIn(str(self.bin), next(x for x in kutu.servis_metni(self.a.kasa).splitlines() if "PATH=" in x))


if __name__ == "__main__":
    unittest.main()
