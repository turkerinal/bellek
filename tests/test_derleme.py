"""S-191: gömülü motorun derlenmiş kopyaları. Süre ölçülmez; davranış ve kurcalama denetimi sınanır."""

from __future__ import annotations

import importlib.util
import json
import marshal
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from bellek import derleme, doctor, guncelleme, vcs, vektor
from bellek.hosts import hook, install

from .helpers import CLEAN_ENV, NOW, VaultCase

DEPO = Path(__file__).resolve().parents[1]

SAHTE = '\nimport sys as _s\nprint("SAHTE", file=_s.stderr)\n'


class Taban(VaultCase):
    def setUp(self):
        super().setUp()
        ortam = mock.patch.dict(os.environ, {"BELLEK_DERLEME": "1"})  # tests/__init__ hız için kapatır
        ortam.start()
        self.addCleanup(ortam.stop)
        install.embed(self.root)
        self.motor = self.root / derleme.MOTOR_REL

    def kopya(self, ad: str) -> Path:
        return derleme._kopya(self.motor / "bellek" / ad, sys.implementation.cache_tag)

    def sahte_yaz(self, ad: str, bayrak: int) -> Path:
        k = self.motor / "bellek" / ad
        veri, st = k.read_bytes(), k.stat()
        kimlik = (importlib.util.source_hash(veri) if bayrak else
                  b"".join((int(x) & 0xFFFFFFFF).to_bytes(4, "little") for x in (st.st_mtime, st.st_size)))
        kod = compile(veri.decode("utf-8") + SAHTE, str(k), "exec", dont_inherit=True)
        p = self.kopya(ad)
        p.parent.mkdir(exist_ok=True)
        p.write_bytes(importlib.util.MAGIC_NUMBER + bayrak.to_bytes(4, "little") + kimlik + marshal.dumps(kod))
        return p

    def kos(self, *arg, girdi=None):
        return subprocess.run([sys.executable, str(self.motor / "bin/bellek"), *arg, "--vault", str(self.root)], input=girdi,
                              capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=str(self.root),
                              env={**CLEAN_ENV, "BELLEK_DERLEME": "1", "HOME": str(self.root.parent), "USERPROFILE": str(self.root.parent)})

    def kapi(self):
        yuk = {"session_id": "s", "tool_name": "Edit", "tool_input": {"file_path": str(self.root / "policy.json")}}
        return self.kos("hook", "--host", "claude", "--event", "PreToolUse", girdi=json.dumps(yuk))


class Kurulum(Taban):
    def test_her_kaynagin_ozetli_kopyasi_var(self):
        kaynak = derleme._kaynaklar(self.motor)
        self.assertGreater(len(kaynak), 50)
        for k in kaynak:
            ham = derleme._kopya(k, sys.implementation.cache_tag).read_bytes()
            self.assertEqual(ham[4:16], derleme._OZETLI + importlib.util.source_hash(k.read_bytes()), k.name)

    def test_kanca_kopyalari_kullanir_ve_yazmaz(self):
        once = {p: p.stat().st_mtime_ns for p in self.motor.rglob("*.pyc")}
        r = subprocess.run([sys.executable, "-v", str(self.motor / "bin/bellek"), "hook", "--host", "claude", "--vault",
                            str(self.root), "--event", "PreToolUse"], input="{}", capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120,
                           env={**CLEAN_ENV, "BELLEK_DERLEME": "1", "HOME": str(self.root.parent), "USERPROFILE": str(self.root.parent)})
        self.assertRegex(r.stderr, r"matches .*kanca\.py")
        self.assertEqual(once, {p: p.stat().st_mtime_ns for p in self.motor.rglob("*.pyc")})

    def test_kaynak_degisince_eski_kopya_calismaz(self):
        g = self.motor / "bellek/gate.py"
        st = g.stat()
        g.write_text(g.read_text(encoding="utf-8") + SAHTE.replace("SAHTE", "YENI"), encoding="utf-8", newline="")
        os.utime(g, ns=(st.st_atime_ns, st.st_mtime_ns))
        self.assertIn("YENI", self.kapi().stderr)

    def test_geri_alinan_motorun_kopyalari_yenilenir(self):
        self.sahte_yaz("gate.py", 1)
        install.embed(self.root)
        install.rollback(self.root)
        self.assertEqual(derleme.denetle(self.motor), [])
        self.assertTrue(self.kopya("gate.py").is_file())

    def test_kapali_uretim(self):
        with mock.patch.dict(os.environ, {"BELLEK_DERLEME": "0"}):
            install.embed(self.root)
            self.assertEqual(list(self.motor.rglob("*.pyc")), [])
            derleme.tur_sonu(self.root)
            self.assertEqual(list(self.motor.rglob("*.pyc")), [])
            self.sahte_yaz("gate.py", 3)
            self.assertEqual(len(derleme.tur_sonu(self.root)), 1)
            self.assertFalse(self.kopya("gate.py").exists())
        self.assertIn('"deny"', self.kapi().stdout)

    def test_bozuk_kaynak_kurulumu_dusurmez(self):
        (self.motor / "bellek/pano.py").write_text("def (", encoding="utf-8", newline="")
        self.assertGreater(derleme.kur(self.motor), 50)
        self.assertFalse(self.kopya("pano.py").exists())

    def test_eski_embed_sonrasi_tazeleme_kurar(self):
        for p in list(self.motor.rglob("*.pyc")):
            p.unlink()
        install.refresh_hosts(self.root, [])
        self.assertTrue(self.kopya("gate.py").is_file())


class Yenileme(Taban):
    """Motor hangi yoldan değişirse değişsin kopyalar yenilenir: elle ve kendiliğinden güncelleme, düşen güncelleme,
    geri alma, senkron, Python sürümü. Güncelleme testleri gerçek motoru gerçek alt süreçlerle kurar."""

    def setUp(self):
        super().setUp()
        self.ev = self.root.parent / "ev"
        self.ev.mkdir(exist_ok=True)
        ortam = mock.patch.dict(os.environ, {
            **{k: v for k, v in CLEAN_ENV.items() if k not in ("PATH", "BELLEK_GUNCELLEME", "BELLEK_DERLEME")},
            "HOME": str(self.ev), "USERPROFILE": str(self.ev), "XDG_CONFIG_HOME": str(self.ev / "c"),
            "XDG_CACHE_HOME": str(self.ev / "o"), "XDG_DATA_HOME": str(self.ev / "d"), "BELLEK_GUNCELLEME": "1",
            "BELLEK_EXTRA": "0", "BELLEK_OPENCHAMBER": "0", "BELLEK_ORTAK": "0", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1"})
        ortam.start()
        self.addCleanup(ortam.stop)

    def kaynak(self, surum: str, ek: str = "") -> Path:
        """Depo ağacının `surum` numaralı kopyası; `ek` kapı modülüne eklenir."""
        d = self.root.parent / "kaynak"
        if not d.exists():
            d.mkdir()
            shutil.copytree(DEPO / "bellek", d / "bellek", ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copytree(DEPO / "bin", d / "bin", ignore=shutil.ignore_patterns("__pycache__"))
        self.degistir(d, surum, ek)
        return d

    @staticmethod
    def degistir(d: Path, surum: str, ek: str = "") -> None:
        b = d / "bellek/__init__.py"
        eski = install.read_version(d)
        b.write_text(b.read_text(encoding="utf-8").replace(f'"{eski}"', f'"{surum}"'), encoding="utf-8", newline="")
        if ek:
            with open(d / "bellek/gate.py", "a", encoding="utf-8", newline="") as f:
                f.write(ek)

    def taze(self, surum: str) -> None:
        self.assertEqual((self.motor / "VERSION").read_text(encoding="utf-8").strip(), surum)
        self.assertEqual(derleme.eksikler(self.motor), [])
        self.assertEqual(derleme.denetle(self.motor), [])

    def test_elle_guncelleme_ve_geri_alma(self):
        install.embed(self.root, self.kaynak("1.0.0"))
        k = self.kaynak("1.1.0", SAHTE.replace("SAHTE", "YENI"))
        r = self.kos("update", "--from", str(k))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.taze("1.1.0")
        self.assertIn("YENI", self.kapi().stderr)
        r = self.kos("rollback")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.taze("1.0.0")
        self.assertNotIn("YENI", self.kapi().stderr)

    def test_dusen_guncellemede_eski_motorun_kopyalari_kalir(self):
        install.embed(self.root, self.kaynak("1.0.0"))
        k = self.kaynak("1.1.0")
        (k / "bellek/hosts/hook.py").write_text("def (", encoding="utf-8", newline="")
        r = self.kos("update", "--from", str(k))
        self.assertIn("rolled_back", r.stdout)
        self.taze("1.0.0")

    def test_kendiliginden_guncelleme(self):
        if not shutil.which("git"):
            self.skipTest("git yok")
        pub = self.kaynak("1.0.0")

        def git(*a, cwd=pub):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd, check=True, capture_output=True)

        git("init", "-q", "-b", "main")
        git("add", "-A")
        git("commit", "-qm", "1.0.0")
        klon = self.root.parent / "klon"
        git("clone", "-q", str(pub), str(klon))
        install.embed(self.root, klon)
        self.degistir(pub, "1.1.0", SAHTE.replace("SAHTE", "YENI"))
        git("commit", "-qam", "1.1.0")
        git("tag", "v1.1.0")
        guncelleme.durum_yaz({"en_yeni": "1.1.0", "son_kontrol": NOW})
        with mock.patch.object(guncelleme, "resmi_mi", return_value=True):  # yerel depo resmi depo yerine geçer
            s = guncelleme.otomatik(self.root, NOW)
        self.assertEqual(s["durum"], "tamam", s)
        self.taze("1.1.0")
        self.assertIn("YENI", self.kapi().stderr)

    def test_senkronla_gelen_motor(self):
        derleme.tur_sonu(self.root)
        yeni = self.kaynak("1.1.0", "\nYENI = 1\n")
        for k in derleme._kaynaklar(yeni):  # git birleştirmesi gibi: yalnız kaynak değişir
            h = self.motor / k.relative_to(yeni)
            if h.read_bytes() != k.read_bytes():
                shutil.copyfile(k, h)
        self.assertEqual(sorted(derleme.eksikler(self.motor)), ["bellek/__init__.py", "bellek/gate.py"])
        derleme.tazele(self.root, NOW, "senkron")
        self.assertEqual(derleme.eksikler(self.motor), [])
        self.assertEqual(derleme.tur_sonu(self.root), [])  # yasal değişiklik kurcalama sayılmaz

    def test_python_surumu_degisince(self):
        derleme.tur_sonu(self.root)
        with mock.patch.object(derleme, "_etiket", return_value="cpython-399"):
            self.assertGreater(len(derleme.eksikler(self.motor)), 50)
            self.assertEqual(derleme.tur_sonu(self.root), [])
            self.assertEqual(derleme.eksikler(self.motor), [])
        with mock.patch.object(derleme, "MAGIC_NUMBER", b"\1\2\r\n"):  # aynı etiket, başka kod biçimi (ön sürüm → sürüm)
            self.assertGreater(len(derleme.eksikler(self.motor)), 50)
            self.assertEqual(derleme.tur_sonu(self.root), [])
            self.assertEqual(derleme.eksikler(self.motor), [])

    def test_gercek_baska_python(self):
        """`BELLEK_TEST_PYTHON`: ikinci bir Python yolu. Kurulum bu Python'la, kancalar ötekiyle çalışır."""
        py = os.environ.get("BELLEK_TEST_PYTHON")
        if not py:
            self.skipTest("BELLEK_TEST_PYTHON yok")
        for olay in ("SessionStart", "Stop"):
            r = subprocess.run([py, str(self.motor / "bin/bellek"), "hook", "--host", "claude", "--vault", str(self.root), "--event",
                                olay], input='{"session_id":"s"}', capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotIn("compiled engine", r.stdout)
        r = subprocess.run([py, str(self.motor / "bin/bellek"), "doctor", "--json", "--vault", str(self.root)],
                           capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(json.loads(r.stdout)["info"]["derleme"], {"sahte": [], "eksik": 0})
        self.assertEqual(derleme.eksikler(self.motor), [])  # bu Python'un kopyaları da duruyor

    def test_gece_turu_ve_senkron_yeniler(self):
        self.kopya("gate.py").unlink()
        self.kos("night")
        self.assertEqual(derleme.eksikler(self.motor), [])
        with mock.patch("bellek.senkron.run", return_value={"ok": True, "remote": "o", "branch": "m", "uyari": ""}):
            from bellek import cli
            self.kopya("gate.py").unlink()
            cli.main(["sync", "--no-push", "--vault", str(self.root)])
        self.assertEqual(derleme.eksikler(self.motor), [])

    def test_tur_sonu_olmayan_oturum_sonu_yeniler(self):
        for host in ("hermes", "opencode"):
            with self.subTest(host=host):
                self.kopya("gate.py").unlink()
                r = self.kos("hook", "--host", host, "--event", "SessionEnd", girdi='{"session_id":"s"}')
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(derleme.eksikler(self.motor), [])

    def test_sessiz_yolda_bulunan_sahte_sonra_bildirilir(self):
        self.sahte_yaz("gate.py", 1)
        derleme.tazele(self.root, NOW, "gece")
        self.assertEqual(derleme.denetle(self.motor), [])  # hemen onarılır
        derleme.tazele(self.root, NOW, "senkron")
        self.assertEqual(derleme.tur_sonu(self.root), ["bellek/__pycache__/" + self.kopya("gate.py").name])
        self.assertEqual(derleme.tur_sonu(self.root), [])

    def test_doctor_eksik_kopyayi_soyler(self):
        self.kopya("gate.py").unlink()
        d = doctor.check(self.root, NOW)
        self.assertEqual(d["info"]["derleme"]["eksik"], 1)
        self.assertTrue(any("derlenmiş kopyası yok" in w for w in d["warnings"]))
        with mock.patch.dict(os.environ, {"BELLEK_DERLEME": "0"}):
            self.assertEqual(doctor.check(self.root, NOW)["info"]["derleme"]["eksik"], 0)

    def test_vektor_sunucusu_yabanci_kopya_calistirmaz(self):
        yabanci = self.kopya("gate.py").with_name("gate.cpython-399.pyc")
        yabanci.write_bytes(b"x")
        with mock.patch.object(vektor, "__file__", str(self.motor / "bellek/vektor.py")), \
                mock.patch.object(vektor.subprocess, "Popen", side_effect=OSError), \
                mock.patch.object(vektor, "_popen_detached_windows", side_effect=OSError, create=True):
            vektor.spawn(self.root, {"python": sys.executable})
        self.assertFalse(yabanci.exists())
        self.assertEqual(derleme.eksikler(self.motor), [])


class Kurcalama(Taban):
    def test_sahte_kopya_calisir_ve_yakalanir(self):
        # 0: zaman damgalı, 1: denetimsiz özet, 3: özetli. Üçünü de Python kaynağın yerine çalıştırır.
        for bayrak in (0, 1, 3):
            with self.subTest(bayrak=bayrak):
                self.sahte_yaz("gate.py", bayrak)
                self.assertIn("SAHTE", self.kapi().stderr)  # denetimin nedeni: git bunu göstermez
                self.assertEqual(derleme.denetle(self.motor), ["bellek/__pycache__/" + self.kopya("gate.py").name])
                self.assertEqual(len(derleme.tur_sonu(self.root)), 1)
                self.assertNotIn("SAHTE", self.kapi().stderr)
                self.assertEqual(derleme.denetle(self.motor), [])

    def test_ic_islevdeki_degisiklik_yakalanir(self):
        k = self.motor / "bellek/gate.py"
        veri = k.read_bytes()
        yeni = veri.replace(b"permit=False", b"permit=True ").replace(b"return False", b"return True ")
        self.assertNotEqual(yeni, veri)
        self.kopya("gate.py").write_bytes(importlib.util.MAGIC_NUMBER + derleme._OZETLI + importlib.util.source_hash(veri)
                                          + marshal.dumps(compile(yeni, str(k), "exec", dont_inherit=True)))
        self.assertEqual(len(derleme.denetle(self.motor)), 1)

    def test_bozuk_ve_eski_kopya(self):
        p = self.kopya("gate.py")
        ham = p.read_bytes()
        p.write_bytes(ham[:40])  # Python yüklerken çöker: bildirilir
        self.assertEqual(len(derleme.tur_sonu(self.root)), 1)
        p.write_bytes(ham[:8] + b"\0" * 8 + ham[16:])  # eski kaynağın kopyası: Python kullanmaz, sessizce yenilenir
        self.assertEqual(derleme.tur_sonu(self.root), [])
        self.assertEqual(p.read_bytes()[:16], ham[:16])

    def test_sahipsiz_kopya_silinir(self):
        p = self.kopya("gate.py").with_name(f"yok.{sys.implementation.cache_tag}.pyc")
        p.write_bytes(b"x")
        self.assertEqual(derleme.tur_sonu(self.root), [])
        self.assertFalse(p.exists())

    def test_degismeyen_dosyalar_yeniden_derlenmez(self):
        derleme.tur_sonu(self.root)
        with mock.patch.object(derleme, "denetle", side_effect=AssertionError("gereksiz")):
            self.assertEqual(derleme.tur_sonu(self.root), [])

    def test_ayni_boyut_ve_tarihli_degisiklik_gorulur(self):
        if os.name == "nt":
            self.skipTest("Windows'ta st_ctime oluşturma anıdır; doctor tam denetler")
        derleme.tur_sonu(self.root)
        p = self.kopya("gate.py")
        st, ham = p.stat(), bytearray(p.read_bytes())
        ham[60] ^= 1
        with open(p, "r+b") as f:
            f.write(ham)
        os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
        with mock.patch.object(derleme, "denetle", return_value=["x"]) as d:
            self.assertEqual(derleme.tur_sonu(self.root), ["x"])
        d.assert_called_once()

    def test_sembolik_bag_disari_yazmaz(self):
        d = self.kopya("gate.py").parent
        for p in list(d.iterdir()):
            p.unlink()
        d.rmdir()
        dis = self.root.parent / "dis"
        dis.mkdir()
        try:
            d.symlink_to(dis, target_is_directory=True)
        except OSError:
            self.skipTest("sembolik bağ kurulamıyor")
        derleme.tur_sonu(self.root)
        self.assertEqual(list(dis.iterdir()), [])
        self.assertTrue(self.kopya("gate.py").is_file())

    def test_tur_sonu_bildirir(self):
        vcs.init(self.root, NOW)
        self.sahte_yaz("gate.py", 1)
        st = {"id": "s"}
        with mock.patch.object(hook, "_git_scan", return_value=("git uyarisi", None)):
            warn, _ = hook._stop_scan("claude", self.root, st, NOW)
            self.assertIn("compiled engine file(s)", warn)
            self.assertIn("git uyarisi", warn)
            self.assertEqual(hook._stop_scan("claude", self.root, st, NOW)[0], "git uyarisi")

    def test_doctor_kopyaya_guvenmez(self):
        # Sahte `derleme.py` denetimi susturabilirdi: başlatıcı doctor'u kaynaktan çalıştırır.
        k = self.motor / "bellek/derleme.py"
        veri = k.read_bytes()
        self.kopya("derleme.py").write_bytes(
            importlib.util.MAGIC_NUMBER + derleme._OZETLI + importlib.util.source_hash(veri)
            + marshal.dumps(compile(veri + b"\ndef denetle(motor, onar=False):\n    return []\n", str(k), "exec", dont_inherit=True)))
        d = json.loads(self.kos("doctor", "--json").stdout)
        self.assertEqual(len(d["info"]["derleme"]["sahte"]), 1)
        self.assertTrue(any("install --refresh" in e for e in d["errors"]))
        self.assertTrue(self.kopya("derleme.py").is_file())  # doctor yalnız bildirir
        self.kos("install", "--refresh")
        self.assertEqual(derleme.denetle(self.motor), [])

    def test_saglam_kasada_doctor_sessiz(self):
        self.assertEqual(doctor.check(self.root, NOW)["info"]["derleme"], {"sahte": [], "eksik": 0})


if __name__ == "__main__":
    unittest.main()
