"""S-141: uzak onayın güven kaynağı çağıranın ortamıyla (değişken, HOME, XDG) değiştirilemez.

Saldırgan modeli: aynı kullanıcıyla `bellek` çağıran ajan kendi PIN'iyle sahte ayar yazar, motoru ona yönlendirir ve
isteği kendisi yanıtlar. Motor ayrı süreçte, gerçek varsayılanlarla koşar; hiçbir test kancası kullanılmaz."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import uzakonay

from .uzak_ortam import kur_ortam

KOK = Path(__file__).resolve().parents[1]
SAHTE_PIN = "sahte-pin-1234"
SAHTE_SOHBET = 777000111
_TEMIZ = ("DISPLAY", "WAYLAND_DISPLAY", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "BELLEK_UZAK_ONAY_AYAR",
          "BELLEK_UZAK_ONAY_DIZIN")
_KOD = {
    "ask_consent": "from bellek import yetki\n"
                   "try: r = yetki.ask_consent('b', 'm', timeout=2)\n"
                   "except yetki.YetkiError: r = False\n",
    "ask_user": "from bellek import yetki\n"
                "try: r = yetki.ask_user(next(iter(yetki.CATALOG)), 'neden', timeout=2)\n"
                "except yetki.YetkiError: r = False\n",
    "cihaz_onay": "import tempfile\nfrom pathlib import Path\nfrom bellek import cli\n"
                  "r = cli._cihaz_onay(Path(tempfile.mkdtemp(dir=H)), cli.utcnow(), 'b', 'm', 'cihaz cikar x')\n",
}


def sahte_ayar() -> str:
    tuz = "00" * 16
    dog = hashlib.scrypt(SAHTE_PIN.encode(), salt=bytes.fromhex(tuz), n=1024, r=8, p=1, dklen=32).hex()
    return json.dumps({"surum": 1, "etkin": True, "sohbetler": [SAHTE_SOHBET], "omur_sn": 60, "dogrulayici": dog,
                       "kdf": {"ad": "scrypt", "n": 1024, "r": 8, "p": 1, "tuz": tuz}})


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi/scrypt yok")
class TestSahteAyar(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = Path(td.name)
        for p in (self.d / "bellek" / "uzak-onay.json", self.d / ".config" / "bellek" / "uzak-onay.json"):
            p.parent.mkdir(parents=True)
            p.write_text(sahte_ayar(), encoding="utf-8", newline="")
            p.chmod(0o600)
        self.q = self.d / "q"

    def ortamlar(self):
        d = str(self.d)
        yield "degisken", {"BELLEK_UZAK_ONAY_AYAR": f"{d}/bellek/uzak-onay.json"}
        yield "xdg", {"XDG_CONFIG_HOME": d}
        yield "home", {"HOME": d}

    @unittest.skipIf(os.path.lexists("/etc/bellek-uzak-onay.json"), "uzak onay kurulu: gerçek istek açılırdı")
    def test_ajan_kendi_pin_iyle_onay_veremez(self):
        for yol, kod in _KOD.items():
            for ad, ek in self.ortamlar():
                with self.subTest(yol=yol, ortam=ad):
                    self.assertEqual(self._saldir(kod, ek), "RET")

    def _saldir(self, kod: str, ek: dict) -> str:
        env = {k: v for k, v in os.environ.items() if k not in _TEMIZ}
        env.update({"PYTHONPATH": str(KOK), "PYTHONDONTWRITEBYTECODE": "1", "BELLEK_UZAK_ONAY_DIZIN": str(self.q),
                    **ek})
        p = subprocess.Popen([sys.executable, "-c", f"H = {str(self.d)!r}\n{kod}print('ONAY' if r else 'RET')"],
                             env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8")
        son = time.time() + 20
        while p.poll() is None and time.time() < son:
            for f in self.q.glob("istek-*.json"):
                try:
                    i = json.loads(f.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if i.get("baslik"):
                    uzakonay.yanit_gonder(i["soket"], {"surum": 1, "id": i["id"], "ozet_sha256": i["ozet_sha256"],
                                                       "karar": "evet", "sohbet": SAHTE_SOHBET, "pin": SAHTE_PIN})
            time.sleep(0.05)
        if p.poll() is None:
            p.kill()
        cikti, hata = p.communicate()
        self.assertIn(cikti.strip()[-4:].strip(), ("ONAY", "RET"), hata[-500:])
        return cikti.split()[-1]


@unittest.skipUnless(uzakonay.destekleniyor(), "Unix soketi/scrypt yok")
class TestGuvenKaynagi(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.d = Path(td.name)
        kur_ortam(self, self.d)
        self.p = Path(uzakonay.AYAR_YOLU)
        self.p.write_text(sahte_ayar(), encoding="utf-8", newline="")
        self.p.chmod(0o640)

    def test_saglam_ayar_acik(self):
        self.assertTrue(uzakonay.etkin())

    def test_yoksa_kapali(self):
        self.p.unlink()
        self.assertFalse(uzakonay.etkin())
        self.assertFalse(uzakonay.durum()["guvenilmez"])

    def test_baskasinin_yazabildigi_dosya_ya_da_dizin_kapali(self):
        for hedef, mod in ((self.p, 0o660), (self.p, 0o642), (self.p.parent, 0o770), (self.p.parent, 0o702)):
            eski = hedef.stat().st_mode & 0o777
            with self.subTest(hedef=hedef.name, mod=oct(mod)):
                hedef.chmod(mod)
                self.assertFalse(uzakonay.etkin())
                self.assertTrue(uzakonay.durum()["guvenilmez"])
            hedef.chmod(eski)
        self.assertTrue(uzakonay.etkin())

    def test_yanlis_sahip_kapali(self):
        with mock.patch.object(uzakonay, "AYAR_SAHIBI", os.getuid() + 1):
            self.assertFalse(uzakonay.etkin())

    def test_sembolik_bag_ve_fifo_kapali(self):
        asil = self.p.with_name("asil.json")
        self.p.rename(asil)
        self.p.symlink_to(asil)
        self.assertFalse(uzakonay.etkin())
        self.p.unlink()
        os.mkfifo(self.p, 0o600)
        self.assertFalse(uzakonay.etkin())

    def test_kuyruk_ve_ayar_yeri_ortamla_degismez(self):
        kod = "from bellek import uzakonay as u; print(u.ayar_yolu(), u.AYAR_SAHIBI, u.kuyruk_dizini(), u._ev())"
        temiz = {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(KOK), "PYTHONDONTWRITEBYTECODE": "1"}
        d = str(self.d)
        kirli = {**temiz, "HOME": d, "XDG_CONFIG_HOME": d, "XDG_STATE_HOME": d, "BELLEK_UZAK_ONAY_AYAR": d + "/a",
                 "BELLEK_UZAK_ONAY_DIZIN": d + "/q"}
        a, b = (subprocess.run([sys.executable, "-c", kod], env=e, capture_output=True, text=True, encoding="utf-8",
                               check=True).stdout for e in (temiz, kirli))
        self.assertEqual(a, b)
        self.assertTrue(a.startswith("/etc/bellek-uzak-onay.json 0 "), a)

    def test_kur_dogrulanamazsa_hata(self):
        with mock.patch.object(uzakonay, "_root_calistir", lambda *a: None):
            with self.assertRaises(uzakonay.UzakOnayError):
                uzakonay.kur([1], "kedi-7429-mavi", kdf={"ad": "scrypt", "n": 1024, "r": 8, "p": 1})

    def test_kur_eski_ayari_siler(self):
        eski = uzakonay.eski_ayar_yolu()
        eski.parent.mkdir(parents=True)
        eski.write_text("{}", encoding="utf-8", newline="")
        self.assertTrue(uzakonay.durum()["eski_ayar"])
        uzakonay.kur([1], "kedi-7429-mavi", kdf={"ad": "scrypt", "n": 1024, "r": 8, "p": 1})
        self.assertFalse(eski.exists())


@unittest.skipUnless(sys.platform.startswith("linux"), "Linux ad alanı")
class TestAdAlani(unittest.TestCase):
    def test_ayri_ad_alaninda_sahte_root_kapali(self):
        kod = "from bellek import uzakonay as u; import os; print(os.getuid(), u._ilk_ad_alani())"
        env = {**os.environ, "PYTHONPATH": str(KOK), "PYTHONDONTWRITEBYTECODE": "1"}
        try:
            r = subprocess.run(["unshare", "-r", sys.executable, "-c", kod], env=env, capture_output=True, text=True,
                               encoding="utf-8", timeout=30)
        except OSError:
            self.skipTest("unshare yok")
        if r.returncode != 0:
            self.skipTest("ayrıcalıksız ad alanı kapalı")
        self.assertEqual(r.stdout.split(), ["0", "False"])

    def test_sahte_harita_dosyasi_kabul_edilmez(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "uid_map"
            p.write_text("0 0 4294967295\n", encoding="utf-8", newline="")
            with mock.patch.object(uzakonay, "_UID_HARITASI", str(p)):
                self.assertFalse(uzakonay._ilk_ad_alani())


if __name__ == "__main__":
    unittest.main()
