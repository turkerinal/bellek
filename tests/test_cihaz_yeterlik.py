"""112'nin ilk gerçek tam profil denemesinde (2026-12-28) çıkan üç kusur."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import _proc, cihaz, cihazkur, doctor, kutu, yetenek
from bellek.hosts import devir


@unittest.skipIf(os.name == "nt", "uydu Linux'tur")
class AgyOturumu(unittest.TestCase):
    """agy, SSH'de açılan girişi kendi dosyasında tutar ve o dosyaya yalnız SSH ortamı görünce bakar; cron'da 'giriş yok' diyordu."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ev = Path(d.name)
        self.dosya = self.ev / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        self.dosya.parent.mkdir(parents=True)

    def test_yalniz_dosya_oturumu_varken_ve_masaustu_yokken(self):
        e = {"HOME": str(self.ev), "USERPROFILE": str(self.ev), "PATH": "/bin"}
        self.assertEqual(_proc.agy_ortami(e), e)
        self.dosya.write_text("x", encoding="utf-8", newline="\n")
        self.assertTrue(_proc.agy_ortami(e).get("SSH_TTY"))
        self.assertNotIn("SSH_TTY", e)
        for ek in ({"DISPLAY": ":0"}, {"WAYLAND_DISPLAY": "wayland-0"}, {"SSH_CLIENT": "a"}):
            self.assertNotIn("SSH_TTY", _proc.agy_ortami({**e, **ek}))

    def test_is_ve_olcum_ayni_ortami_kullanir(self):
        self.dosya.write_text("x", encoding="utf-8", newline="\n")
        with mock.patch.dict(os.environ, {"HOME": str(self.ev), "USERPROFILE": str(self.ev)}):
            for k in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_TTY", "SSH_CLIENT", "SSH_CONNECTION"):
                os.environ.pop(k, None)
            p = self.ev / "agy"
            p.write_text('#!/bin/sh\n[ -n "$SSH_TTY" ]\n', encoding="utf-8", newline="\n")
            p.chmod(0o755)
            with mock.patch.dict(os.environ, {"PATH": f"{self.ev}:{os.environ['PATH']}"}):
                self.assertTrue(devir.child_env("terminal", "agy").get("SSH_TTY"))
                self.assertNotIn("SSH_TTY", devir.child_env("terminal", "claude"))
                self.assertTrue(yetenek._girisli("agy"))


@unittest.skipIf(os.name == "nt", "uydu Linux'tur")
class CodexKurulumu(unittest.TestCase):
    """Codex 0.180 komutları ayrı `codex-code-mode-host` ile çalıştırır; yalnız ana program kurulunca iş komut çalıştıramıyordu.
    Korumalı alan için de bwrap ister: sistemde yoksa `codex-resources/bwrap`a bakar (Debian 13, 2026-12-28)."""

    def test_uc_program_da_ozetiyle_kurulur(self):
        kod = cihazkur.KLI_KUR["codex"].split("<<'PY'\n")[1].rsplit("\nPY", 1)[0]
        sahte = '''
import hashlib, io, json, platform, tarfile, urllib.request as u
def paket(ad):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        i = tarfile.TarInfo(ad); i.size = len(ad); t.addfile(i, io.BytesIO(ad.encode()))
    return b.getvalue()
K = "https://github.com/openai/codex/releases/download/v/"
P = {f"{x}-{platform.machine()}-unknown-linux-musl": 0 for x in ("codex", "codex-code-mode-host", "bwrap")}
P = {a: paket(a) for a in P}
Y = {"assets": [{"name": a + ".tar.gz", "browser_download_url": K + a, "digest": "sha256:" + hashlib.sha256(b).hexdigest()} for a, b in P.items()]}
u.urlopen = lambda a, timeout: io.BytesIO(json.dumps(Y).encode() if "api.github" in a else P[a[len(K):]])
'''
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / ".local" / "bin").mkdir(parents=True)
            r = subprocess.run([sys.executable, "-c", sahte + kod], env={**os.environ, "HOME": d}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for x in ("codex", "codex-code-mode-host", "codex-resources/bwrap"):
                p = Path(d) / ".local" / "bin" / x
                self.assertTrue(p.read_text(encoding="utf-8").startswith(p.name + "-"))
                self.assertEqual(p.stat().st_mode & 0o7777, 0o755)  # setuid yok
            self.assertEqual(len(json.loads((p.parent / "bellek-kurulum.json").read_text(encoding="utf-8"))), 3)

    def test_eksik_yardimci_program_kesifte_gorunur(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / ".local" / "bin"
            b.mkdir(parents=True)
            def bak():
                r = subprocess.run([sys.executable, "-c", cihazkur.CODEX_TAM + "print(codex_tam())"], capture_output=True, text=True,
                                   env={**os.environ, "HOME": d, "PATH": f"{b}:{d}/sistem"})
                return r.stdout.strip() or r.stderr
            def koy(p):
                p.parent.mkdir(exist_ok=True)
                p.write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
                p.chmod(0o755)
            for x in ("codex", "codex-code-mode-host", "codex-resources/bwrap"):
                koy(b / x)
                self.assertEqual(bak(), str(x == "codex-resources/bwrap"))
            (b / x).unlink()
            self.assertEqual(bak(), "False")
            koy(Path(d) / "sistem" / "bwrap")  # dağıtımın bwrap'ı da yeter
            self.assertEqual(bak(), "True")
        self.assertIn(cihazkur.CODEX_TAM.strip(), cihazkur.KESIF)

    def test_elle_guncellenince_eski_kalan_yardimci_gorunur(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d) / ".local" / "bin"
            (b / "codex-resources").mkdir(parents=True)
            adlar = ("codex", "codex-code-mode-host", "codex-resources/bwrap")
            def koy(x, ns):
                (b / x).write_text("#!/bin/sh\n", encoding="utf-8", newline="\n")
                (b / x).chmod(0o755)
                os.utime(b / x, ns=(ns, ns))
            for x in adlar:
                koy(x, 10**18)
            with mock.patch.dict(os.environ, {"HOME": d, "USERPROFILE": d, "PATH": str(b)}):
                self.assertEqual(cihazkur.codex_eksik(), [])  # damgasız eski kurulum: bilinmeyen için uyarı yok
                exec(cihazkur.CODEX_DAMGA, {})  # noqa: S102 - uzakta çalışan parçanın kendisi
                self.assertEqual(cihazkur.codex_eksik(), [])
                koy("codex", 2 * 10**18)
                self.assertEqual(cihazkur.codex_eksik(), ["codex-code-mode-host", "bwrap"])
                self.assertFalse(cihazkur.codex_tam())  # `cihaz kur` yeniden kurar
                rapor = {"warnings": []}
                doctor._codex(rapor)
                self.assertIn("codex-code-mode-host, bwrap", rapor["warnings"][0])
                ana = {"motor": "1", "arac": {"codex": True}, "giris": {}}
                uydu = {**ana, "tam": ["c-1"], "ajanlar": list(yetenek.GIRIS)}
                self.assertEqual(yetenek.fark(ana, uydu, "c-1"), [])
                f, = yetenek.fark(ana, {**uydu, "codex_eksik": cihazkur.codex_eksik()}, "c-1")
                self.assertIn("bwrap", f["ne"])
                koy(adlar[1], 2 * 10**18)
                self.assertEqual(cihazkur.codex_eksik(), ["bwrap"])
                koy(adlar[2], 2 * 10**18)
                self.assertEqual(cihazkur.codex_eksik(), [])
                (b / "codex").rename(b / "asil")
                (b / "codex").symlink_to(b / "asil")
                (b / adlar[1]).unlink()
                self.assertEqual(cihazkur.codex_eksik(), [])  # başka kurucunun bağlantısı: bizim düzenimiz değil


class GidenKayit(unittest.TestCase):
    def test_yerel_kayit_senkronu_baslatir(self):
        with tempfile.TemporaryDirectory() as d, mock.patch("bellek.senkron.gelen_var", return_value=False), \
                mock.patch("bellek.senkron.giden_var", return_value=True), mock.patch("bellek.senkron._head", side_effect=["1", "1", "2"]), \
                mock.patch("bellek.senkron.spawn_auto", return_value={"tetiklendi": True}) as bas:
            for beklenen in (1, 1, 2):  # aynı uç yinelenmez, yeni kayıt beklemez
                kutu._kasa_tetikle(Path(d), {"main": "a"})
                self.assertEqual(bas.call_count, beklenen)


class IzinDegisince(unittest.TestCase):
    def test_karsilastirma_ozeti_hemen_yenilenir(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(cihaz, "_config_dir", lambda: Path(d)), \
                mock.patch.object(kutu, "onaylari_esle"), mock.patch.object(kutu, "getir", return_value=[]), \
                mock.patch.object(kutu, "yayinla"), mock.patch.object(kutu, "acik_anahtar", return_value="x"), \
                mock.patch.object(kutu, "durum_oku", return_value={"isler": {}}), mock.patch.object(kutu, "degistir"), \
                mock.patch.object(kutu, "_temizle"), mock.patch.object(kutu, "_acele", return_value=False), mock.patch.object(kutu.Servis, "_is_baslat"), \
                mock.patch.object(kutu.Servis, "_hata"), mock.patch.object(kutu.Servis, "_yetenek_olc") as olc:
            s = kutu.Servis(Path(d))
            s.tur(), s.tur()
            self.assertEqual(olc.call_count, 1)
            kutu.izin_yolu().write_text("{}", encoding="utf-8", newline="\n")
            s.tur(), s.tur()
            self.assertEqual(olc.call_count, 2)


if __name__ == "__main__":
    unittest.main()
