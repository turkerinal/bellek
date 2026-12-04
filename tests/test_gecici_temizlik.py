"""Geçici kasa ve test artıkları (2026-11-30 RAM denetimi).

Olay: bir ajan `mktemp -d /tmp/opencode/dil.XXXX` ile deneme kasası kurdu, sonraki komutu gerçek HOME ile koştu;
gerçek `~/.config/bellek/vektor.json` okundu ve deneme kasası için ~700 MB, 2 saat boşta yaşayan vektör sunucusu
açıldı. Kasa hiç silinmediği için "kasa silinince kapan" koruması devreye girmedi. Ayrıca test takımı her koşuda
/tmp'ye düzinelerce `tmp*` dizini bırakıyordu; `/tmp/bellek-<uid>/` altında yüzlerce bayat `.spawn` kilidi vardı.

Kurallar:
- Geçici dizindeki (/tmp, /var/tmp, /dev/shm, $TMPDIR) kasada vektör varsayılan KAPALI; yalnız BELLEK_VEKTOR=1 açar.
- Sunucu geçici kasada çok daha kısa boşta kalma süresiyle kapanır; her çıkış yolunda `.spawn` kilidini siler.
- Test takımı geçici dosyalarını tek bir koşu kökünde açar ve çıkışta siler; ayrık güncelleme süreci başlatmaz.
"""
try:
    import fcntl
except ImportError:  # Windows
    fcntl = None
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import constants as C
from bellek import vektor
from tests.helpers import CLEAN_ENV, NOW, VaultCase, draft

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

KOK = Path(__file__).resolve().parent.parent


def _fake_embed(texts):
    out = np.ones((len(texts), 2), dtype=np.float32)
    return out / np.linalg.norm(out, axis=1, keepdims=True)


class _VektorAcik(unittest.TestCase):
    """Cihaz ayarı açık (gerçek makinedeki gibi), BELLEK_VEKTOR tanımsız."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="bellek-gt-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        cfg = self.d / "cfg" / "bellek"
        cfg.mkdir(parents=True)
        (cfg / "vektor.json").write_text(json.dumps({"enabled": True, "python": "/yok/python"}), encoding="utf-8", newline="")
        (self.d / "run").mkdir()
        env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.d / "cfg"),
                                           "XDG_RUNTIME_DIR": str(self.d / "run")})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("BELLEK_VEKTOR", None)


class GeciciKasaVektorKapali(_VektorAcik):
    def test_is_temp_vault(self):
        for p in ("/tmp/opencode/dil.XP3d/v", "/var/tmp/x/v", "/dev/shm/v", os.path.join(tempfile.gettempdir(), "v")):
            self.assertTrue(vektor.is_temp_vault(Path(p)), p)
        for p in ("/home/u/bellek", "/home/u/tmp/bellek", "/srv/tmpx/v"):
            self.assertFalse(vektor.is_temp_vault(Path(p)), p)

    @unittest.skipUnless(vektor.supported(), "vektör bu platformda kapsam dışı: hep kapalı")
    def test_temp_vault_off_by_default(self):
        tmp_root = Path("/tmp/opencode/dil.XXXX/v")
        self.assertTrue(vektor.enabled())  # cihaz ayarı açık
        self.assertFalse(vektor.enabled(tmp_root))
        self.assertTrue(vektor.enabled(Path("/home/u/bellek")))
        with mock.patch.object(vektor, "spawn") as sp, mock.patch.object(vektor, "request") as rq:
            self.assertIsNone(vektor.search(tmp_root, "x", ["a"], 0.3, 5, 0.1))
            vektor.warm(tmp_root)
        sp.assert_not_called()
        rq.assert_not_called()

    @unittest.skipUnless(vektor.supported(), "vektör bu platformda kapsam dışı: hep kapalı")
    def test_explicit_env_enables_temp_vault(self):
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "1"}):
            self.assertTrue(vektor.enabled(Path("/tmp/x/v")))

    @unittest.skipUnless(vektor.supported(), "vektör bu platformda kapsam dışı: hep kapalı")
    def test_durum_says_off_for_temp_vault(self):
        from bellek import vault
        root = vault.init_vault(self.d / "v")
        env = {**CLEAN_ENV, "XDG_CONFIG_HOME": str(self.d / "cfg"), "XDG_RUNTIME_DIR": str(self.d / "run"),
               "PYTHONPATH": str(KOK)}
        env.pop("BELLEK_VEKTOR")
        r = subprocess.run([sys.executable, "-m", "bellek", "vektor", "durum", "--vault", str(root)], cwd=str(KOK),
                           env=env, capture_output=True, text=True, timeout=60)
        self.assertIn("geçici dizinde", r.stdout + r.stderr)

    def test_recall_does_not_spawn_for_temp_vault(self):
        from bellek import recall, vault
        root = vault.init_vault(self.d / "v")
        vault.write(root, [draft("Kedimizin adı Pamuk.")], now=NOW, turn_id="t")
        with mock.patch.object(vektor, "spawn") as sp:
            recall.search(root, "evcil hayvan", scope="global", now=NOW, log=False)
        sp.assert_not_called()


class BostaKalma(unittest.TestCase):
    def test_idle_for(self):
        tmp_s = C.get("vektor_idle_tmp_s")
        self.assertLessEqual(tmp_s, 600)
        self.assertLess(tmp_s * 10, C.get("vektor_idle_s"))
        self.assertEqual(vektor.idle_for(Path("/tmp/x/v")), tmp_s)
        self.assertEqual(vektor.idle_for(Path("/home/u/bellek")), C.get("vektor_idle_s"))

    def test_cli_serve_uses_idle_for(self):
        src = (KOK / "bellek" / "cli.py").read_text(encoding="utf-8")
        self.assertIn("idle_s=vektor.idle_for(root)", src)


@unittest.skipIf(np is None, "numpy yok")
@unittest.skipUnless(vektor.supported() and fcntl, "vektör sunucusu bu platformda yok (UNIX soketi)")
class SunucuGeciciKasa(VaultCase):
    def setUp(self):
        super().setUp()
        self.run = Path(tempfile.mkdtemp(prefix="bv-", dir="/tmp"))
        self.addCleanup(shutil.rmtree, self.run, True)
        env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.run), "BELLEK_VEKTOR": "1"})
        env.start()
        self.addCleanup(env.stop)

    def test_serve_caps_idle_for_temp_vault(self):
        """Çağıran 2 saat verse bile geçici kasadaki sunucu kısa süre boşta kalınca kapanır."""
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        out = io.StringIO()
        with mock.patch.dict(C.CONSTANTS["vektor_idle_tmp_s"], {"value": 0.3}), \
                mock.patch.object(S, "VAULT_CHECK_S", 0.05):
            t0 = time.monotonic()
            S.serve(self.root, idle_s=7200, embed=(_fake_embed, _fake_embed), model="fake", out=out)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("boşta, kapanıyor", out.getvalue())
        self.assertFalse(vektor.socket_path(self.root).with_suffix(".spawn").exists())

    def test_spawn_lock_removed_when_already_running(self):
        from bellek import vektor_sunucu as S
        sock = vektor.socket_path(self.root)
        sock.parent.mkdir(parents=True, exist_ok=True)
        spawn = sock.with_suffix(".spawn")
        spawn.write_text("1", encoding="utf-8", newline="")
        fd = os.open(str(sock.with_suffix(".lock")), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # Kilit aynı süreçte tutulsa da flock dosya tanımlayıcısı başınadır: ikinci open kilidi alamaz.
            rc = S.serve(self.root, idle_s=1, embed=(_fake_embed, _fake_embed), model="fake", out=io.StringIO())
        finally:
            os.close(fd)
        self.assertEqual(rc, 0)
        self.assertFalse(spawn.exists(), "zaten çalışıyor yolunda .spawn kilidi kaldı")

    def test_spawn_lock_removed_when_model_load_fails(self):
        from bellek import vektor_sunucu as S
        spawn = vektor.socket_path(self.root).with_suffix(".spawn")
        spawn.parent.mkdir(parents=True, exist_ok=True)
        spawn.write_text("1", encoding="utf-8", newline="")
        with mock.patch.object(S, "fastembed_model", side_effect=RuntimeError("model yok")):
            with self.assertRaises(RuntimeError):
                S.serve(self.root, idle_s=1, out=io.StringIO())
        self.assertFalse(spawn.exists(), "model yüklenemeyince .spawn kilidi kaldı")


class SpawnKilidi(unittest.TestCase):
    def test_lock_removed_when_popen_fails(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}), \
                mock.patch("subprocess.Popen", side_effect=OSError("yok")):
            root = Path(d) / "v"
            (root / ".index").mkdir(parents=True)
            self.assertFalse(vektor.spawn(root, {"python": "/x/python"}))
            self.assertFalse(vektor.socket_path(root).with_suffix(".spawn").exists())


class TestTakimiArtikBirakmaz(unittest.TestCase):
    """Test alt kümesini temiz bir TMPDIR ile koşar; bittikten sonra TMPDIR boş kalmalı."""

    def test_suite_leaves_no_temp_dirs(self):
        t = Path(tempfile.mkdtemp(prefix="bellek-gt-tmpdir-"))
        self.addCleanup(shutil.rmtree, t, True)
        # Windows'ta tempfile TMPDIR'e değil TMP/TEMP'e bakar.
        env = {**CLEAN_ENV, "TMPDIR": str(t), "TMP": str(t), "TEMP": str(t), "HOME": os.environ.get("HOME", "/nonexistent")}
        mods = (["tests.test_yetki_yetim"] if sys.platform == "linux" else []) + [  # yetki yalnız Linux'ta
            "tests.test_denetim_s74_f.AgentsMarkers", "tests.test_denetim_s74_f.BackfillRobust", "tests.test_guncelleme"]
        r = subprocess.run([sys.executable, "-m", "unittest", "-q", *mods], cwd=str(KOK), env=env,
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        time.sleep(0.5)  # ayrık bir çocuk süreç geç yazarsa da yakalansın
        self.assertEqual(sorted(os.listdir(t)), [], "test koşusu TMPDIR'de artık bıraktı")

    def test_clean_env_has_tmpdir_and_no_update_check(self):
        self.assertIn("TMPDIR", CLEAN_ENV)
        self.assertEqual(CLEAN_ENV.get("BELLEK_GUNCELLEME"), "0")
        self.assertEqual(os.environ.get("BELLEK_GUNCELLEME"), "0")


if __name__ == "__main__":
    unittest.main()
