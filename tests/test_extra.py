"""Ek paketler (S-116): katalog çekme, listeleme/arama/gösterme/kurma ve tur başı keşif ipucu.

Ağ YOK: `BELLEK_EXTRA_KAYNAK` geçici bir yerel git deposunu gösterir.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

from bellek import cli, extra, guncelleme, inject, index
from .helpers import KANAL_YOK, NOW, VaultCase, draft, onay_taklidi
BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"

KATALOG = {
    "surum": 1,
    "depo": "https://example.invalid/ek-paketler",
    "paketler": [
        {
            "ad": "demo-paket", "surum": "1.2.3", "yol": "paketler/demo-paket",
            "ozet": {"tr": "Demo paketi Türkçe özet", "en": "Demo package English summary"},
            "aciklama": {"tr": "Demo açıklaması.", "en": "Demo description."},
            "anahtarlar": ["demo paket", "demo-paket", "ornek kota"],
            "gerekenler": ["Python 3"], "kurulum": "AGENTS.md",
        },
        {
            "ad": "kacis-paket", "surum": "1.0.0", "yol": "../kacis",
            "ozet": {"tr": "Kaçış", "en": "Escape"},
            "aciklama": {"tr": "x", "en": "x"}, "anahtarlar": ["kacis"], "kurulum": "AGENTS.md",
        },
        {
            "ad": "kotu/ad", "surum": "1.0.0", "yol": "paketler/kotu",
            "ozet": {"tr": "Kötü", "en": "Bad"},
            "aciklama": {"tr": "x", "en": "x"}, "anahtarlar": ["kotu"], "kurulum": "AGENTS.md",
        },
    ],
}


class ExtraCase(VaultCase):
    def setUp(self):
        super().setUp()
        if shutil.which("git") is None:
            self.skipTest("git yok")
        self._eski_kaynak = os.environ.get("BELLEK_EXTRA_KAYNAK")
        self.repo = Path(tempfile.mkdtemp(prefix="bellek-extra-kaynak-"))
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        (self.repo / "paketler" / "demo-paket").mkdir(parents=True)
        (self.repo / "paketler" / "demo-paket" / "AGENTS.md").write_text("# Demo kurulum\n", encoding="utf-8", newline="")
        (self.repo / "katalog.json").write_text(json.dumps(KATALOG, ensure_ascii=False), encoding="utf-8", newline="")
        self._git("init", "-q")
        self._git("add", ".")
        self._git("-c", "user.name=test", "-c", "user.email=test@localhost", "commit", "-q", "-m", "ilk")
        os.environ["BELLEK_EXTRA_KAYNAK"] = str(self.repo)

    def tearDown(self):
        if self._eski_kaynak is None:
            os.environ.pop("BELLEK_EXTRA_KAYNAK", None)
        else:
            os.environ["BELLEK_EXTRA_KAYNAK"] = self._eski_kaynak
        super().tearDown()

    def _git(self, *args):
        r = subprocess.run(["git", "-C", str(self.repo), *args], capture_output=True, text=True, timeout=60,
                           stdin=subprocess.DEVNULL, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def resmi_say(self):
        """Yerel test deposu resmi katalog yerine geçer; komut bu süreçte koşar."""
        p = mock.patch.object(extra, "resmi", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.cli = self.surec_ici

    def surec_ici(self, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            kod = cli.main([*args, "--vault", str(self.root)])
        self.assertEqual(kod, code, f"{args}: {out.getvalue()} {err.getvalue()}")
        return out.getvalue()

    def cli(self, *args, code=0, json_out=False):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])],
                           capture_output=True, text=True, timeout=60, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout


class Guncelle(ExtraCase):
    def test_note_written_and_traversal_skipped(self):
        out = self.cli("extra", "guncelle")
        self.assertIn("1 paket", out)
        note = json.loads((self.root / ".bellek" / "extra" / "katalog.json").read_text(encoding="utf-8"))
        self.assertEqual([p["ad"] for p in note["paketler"]], ["demo-paket"])
        self.assertTrue(note.get("guncellendi"))
        self.assertNotIn("kacis", json.dumps(note, ensure_ascii=False))

    def test_catalog_missing_fetches_automatically(self):
        """0.95.0: katalog yoksa `goster` kendiliğinden çeker; elle `guncelle` gerekmez."""
        out = self.cli("extra", "goster", "demo-paket")
        self.assertIn("demo-paket (1.2.3)", out)
        self.assertTrue((self.root / ".bellek" / "extra" / "katalog.json").exists())


class Komutlar(ExtraCase):
    def test_liste_ara_goster(self):
        self.cli("extra", "guncelle")
        liste = self.cli("extra", "liste")
        self.assertIn("demo-paket (1.2.3)", liste)
        beklenen = "Demo package English summary" if extra.dil() == "en" else "Demo paketi Türkçe özet"
        self.assertIn(beklenen, liste)
        data = self.cli("extra", "liste", json_out=True)
        self.assertEqual([p["ad"] for p in data], ["demo-paket"])
        ara = self.cli("extra", "ara", "demo", "paket")
        self.assertIn("demo-paket", ara)
        yok = self.cli("extra", "ara", "alakasiz")
        self.assertIn("eşleşen paket yok", yok)
        goster = self.cli("extra", "goster", "demo-paket")
        self.assertIn("Demo açıklaması." if extra.dil() == "tr" else "Demo description.", goster)
        self.assertIn("Python 3", goster)
        self.assertIn("example.invalid", goster)
        self.cli("extra", "goster", "yok-boyle", code=2)

    def test_liste_runs_guncelle_when_note_missing(self):
        self.assertFalse((self.root / ".bellek" / "extra" / "katalog.json").exists())
        out = self.cli("extra", "liste")
        self.assertIn("demo-paket", out)
        self.assertTrue((self.root / ".bellek" / "extra" / "katalog.json").exists())

    def test_kur_refuses_existing_and_updates_without_deleting(self):
        hedef = Path(self.tmp) / "hedef"
        self.resmi_say()
        out = self.cli("extra", "kur", "demo-paket", "--hedef", str(hedef))
        self.assertIn(str(hedef), out)
        self.assertIn("Sonraki adım (ajan)", out)
        self.assertTrue((hedef / "AGENTS.md").is_file())
        self.assertFalse((hedef / ".git").exists())
        # var olan hedef: izin yok
        self.cli("extra", "kur", "demo-paket", "--hedef", str(hedef), code=2)
        # kullanıcı dosyası korunur, paket dosyası tazelenir
        (hedef / "kullanici.txt").write_text("bana ait\n", encoding="utf-8", newline="")
        (hedef / "AGENTS.md").write_text("eski\n", encoding="utf-8", newline="")
        self.cli("extra", "kur", "demo-paket", "--hedef", str(hedef), "--guncelle")
        self.assertEqual((hedef / "kullanici.txt").read_text(encoding="utf-8"), "bana ait\n")
        self.assertIn("Demo kurulum", (hedef / "AGENTS.md").read_text(encoding="utf-8"))
        self.cli("extra", "kur", "yok-boyle", "--hedef", str(hedef), "--guncelle", code=2)


class BaskaGelistirici(ExtraCase):
    """S-184: resmi olmayan kaynaktan kurulum her zaman kullanıcıya sorulur."""

    def kur(self, onay, code):
        hedef = Path(self.tmp) / "yabanci"
        with mock.patch("bellek.yetki.ask_consent", **onay_taklidi(onay)) as sor:
            self.surec_ici("extra", "kur", "demo-paket", "--hedef", str(hedef), code=code)
        return hedef, sor

    def test_onaysiz_kurulmaz(self):
        for onay in (False, KANAL_YOK):
            hedef, sor = self.kur(onay, 1)
            self.assertTrue(sor.called)
            self.assertFalse(hedef.exists())
        self.assertEqual(extra.kurulu_kayitlar(self.root), {})
        with self.assertRaises(extra.ExtraError):
            extra.kur(self.root, "demo-paket", hedef, now=NOW)

    def test_onayla_kurulur_soru_kaynagi_gosterir_ve_otonom_modda_da_sorulur(self):
        from bellek import duzey
        hedef, sor = self.kur(True, 0)
        self.assertTrue((hedef / "AGENTS.md").is_file())
        self.assertIn(str(self.repo), sor.call_args.args[1])
        self.assertIn("1.2.3", sor.call_args.args[1])
        self.assertEqual(duzey.baglam_duzeyi(sor.call_args.kwargs["baglam"]), duzey.PIN)
        self.assertEqual(extra.kurulu_kayitlar(self.root)["demo-paket"]["kaynak"], str(self.repo))

    def test_resmi_katalog_sormaz(self):
        self.resmi_say()
        self.assertEqual(self.kur(False, 0)[1].called, False)
        self.assertNotIn("kaynak", extra.kurulu_kayitlar(self.root)["demo-paket"])

    def test_ajan_yonergesi_kaynaga_gore(self):
        def cikti(ad, code=0):
            with mock.patch("bellek.yetki.ask_consent", return_value=True):
                return self.surec_ici("extra", "kur", "demo-paket", "--hedef", str(Path(self.tmp) / ad), code=code)
        self.assertIn("yalnız onayıyla uygula", cikti("a"))
        self.assertNotIn("do not ask twice", extra.hint(self.root, "demo paket", "h1")[0])
        self.resmi_say()
        o = cikti("b")
        self.assertIn("yeniden sorma", o)
        self.assertIn("root", o)
        shutil.rmtree(Path(self.tmp) / "b")
        self.assertIn("do not ask twice", extra.hint(self.root, "demo paket", "h2")[0])


class Kesif(ExtraCase):
    def _goster(self, prompt, session="s"):
        return inject.prompt_context(self.root, prompt, "global", now=NOW, session=session, turn_id="t")

    def test_hint_once_per_session_and_standalone(self):
        extra.guncelle(self.root, NOW)
        txt, st = self._goster("demo paket kotası lazım")
        self.assertIn("bellek extra:", txt)
        self.assertIn("demo-paket", txt)
        self.assertIn("Demo package English summary", txt)
        self.assertEqual(st.get("extra"), ["demo-paket"])
        # aynı oturumda ikinci kez gösterilmez
        txt2, st2 = self._goster("demo paket kotası yine")
        self.assertNotIn("bellek extra:", txt2)
        self.assertFalse(st2.get("extra"))
        # başka oturumda yeniden gösterilir
        txt3, st3 = self._goster("demo paket kotası", session="s2")
        self.assertIn("bellek extra:", txt3)

    def test_no_hint_for_unrelated_or_missing_catalog(self):
        extra.guncelle(self.root, NOW)
        txt, st = self._goster("tamamen ilgisiz bir cümle")
        self.assertEqual(txt, "")
        self.assertFalse(st.get("extra"))
        (self.root / ".bellek" / "extra" / "katalog.json").unlink()
        txt, _ = self._goster("demo paket kotası", session="s3")
        self.assertNotIn("bellek extra:", txt)

    def test_hint_with_record_hits_and_ack_only(self):
        extra.guncelle(self.root, NOW)
        self.w(draft("demo paket kotası kaydı"))
        txt, st = self._goster("demo paket kotası")
        self.assertIn("records related to this message", txt)
        self.assertIn("bellek extra:", txt)
        self.assertTrue(st.get("extra"))
        # salt onay mesajı: ne kayıt ne ipucu
        txt, st = self._goster("tamam", session="s4")
        self.assertEqual(txt, "")

    def test_no_hint_for_installed_package(self):
        hedef = Path(self.tmp) / "kurulu-hedef"
        extra.kur(self.root, "demo-paket", hedef, now=NOW, onay=lambda b: True)
        txt, st = self._goster("demo paket kotası", session="k1")
        self.assertNotIn("bellek extra:", txt)
        # hedef silinince yeniden önerilir
        shutil.rmtree(hedef)
        txt, st = self._goster("demo paket kotası", session="k2")
        self.assertIn("bellek extra:", txt)
        # varsayılan projeler klasöründe aynı adlı klasör de kurulu sayılır
        (self.root.parent / "bellek-projects" / "demo-paket").mkdir(parents=True)
        txt, st = self._goster("demo paket kotası", session="k3")
        self.assertNotIn("bellek extra:", txt)

    def test_no_hint_for_package_in_configured_projects_dir(self):
        extra.guncelle(self.root, NOW)
        cfg_home = self.tmp / "xdg-cfg"
        ozel = self.tmp / "ozel-projeler"
        (ozel / "demo-paket").mkdir(parents=True)
        (cfg_home / "bellek").mkdir(parents=True)
        (cfg_home / "bellek" / "config.json").write_text(
            json.dumps({"vault": str(self.root), "projects": str(ozel)}), encoding="utf-8", newline=""
        )
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg_home)}):
            txt, _ = self._goster("demo paket kotası", session="k-ozel")
        self.assertNotIn("bellek extra:", txt)

    def test_shown_file_keeps_latest_200(self):
        extra.guncelle(self.root, NOW)
        g = {f"oturum-{i}": ["x"] for i in range(205)}
        (self.root / ".bellek" / "extra" / "gosterilen.json").write_text(
            json.dumps(g), encoding="utf-8", newline="")
        self._goster("demo paket kotası", session="yeni")
        d = json.loads((self.root / ".bellek" / "extra" / "gosterilen.json").read_text(encoding="utf-8"))
        self.assertLessEqual(len(d), 200)
        self.assertIn("yeni", d)


class Tazele(ExtraCase):
    def test_missing_note_refreshes(self):
        self.assertFalse((self.root / ".bellek" / "extra" / "katalog.json").exists())
        res = extra.tazele_gerekirse(self.root, NOW)
        self.assertTrue(res["tazelendi"])
        self.assertEqual(res["neden"], "yok")
        self.assertIsNotNone(extra.katalog(self.root))

    def test_fresh_note_skips(self):
        extra.guncelle(self.root, NOW)
        res = extra.tazele_gerekirse(self.root, NOW)
        self.assertEqual(res, {"tazelendi": False, "neden": "taze"})

    def test_old_note_refreshes(self):
        extra.guncelle(self.root, NOW)
        note = json.loads((self.root / ".bellek" / "extra" / "katalog.json").read_text(encoding="utf-8"))
        note["guncellendi"] = "2026-11-01T00:00:00Z"  # > 24 saat
        (self.root / ".bellek" / "extra" / "katalog.json").write_text(json.dumps(note), encoding="utf-8", newline="")
        res = extra.tazele_gerekirse(self.root, NOW)
        self.assertTrue(res["tazelendi"])
        self.assertEqual(res["neden"], "eski")
        yeni = json.loads((self.root / ".bellek" / "extra" / "katalog.json").read_text(encoding="utf-8"))
        self.assertEqual(yeni["guncellendi"], NOW)

    def test_unreachable_source_is_quiet(self):
        os.environ["BELLEK_EXTRA_KAYNAK"] = str(Path(self.tmp) / "yok")
        res = extra.tazele_gerekirse(self.root, NOW)
        self.assertEqual(res, {"tazelendi": False, "neden": "ulaşılamadı"})


class KontrolCagrisi(ExtraCase):
    """`bellek guncelleme kontrol` katalogu tazeler; kapatma yolları ona dokunmaz."""

    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(Path(self.tmp) / "cfg"),
                                                 "XDG_CACHE_HOME": str(Path(self.tmp) / "cache"),
                                                 "BELLEK_GUNCELLEME": ""})
        self._env.start()
        os.environ.pop("BELLEK_EXTRA", None)
        self._extra_env = None

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def _kontrol(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            rc = cli.main(["guncelleme", "kontrol", "--vault", str(self.root), *args])
        return rc, buf.getvalue()

    def test_enabled_check_refreshes_catalog(self):
        with mock.patch.object(guncelleme, "kontrol", return_value={"yapildi": True}), \
                mock.patch.object(extra, "tazele_gerekirse", return_value={"tazelendi": True, "neden": "yok"}) as t:
            rc, out = self._kontrol("--json")
        self.assertEqual(rc, 0)
        t.assert_called_once_with(self.root.resolve(), mock.ANY, max_yas_saat=1)
        self.assertEqual(json.loads(out)["extra"], {"tazelendi": True, "neden": "yok"})

    def test_bellek_extra_zero_skips(self):
        os.environ["BELLEK_EXTRA"] = "0"
        with mock.patch.object(guncelleme, "kontrol", return_value={"yapildi": True}), \
                mock.patch.object(extra, "tazele_gerekirse") as t:
            rc, out = self._kontrol("--json")
        self.assertEqual(rc, 0)
        t.assert_not_called()
        self.assertNotIn("extra", json.loads(out))

    def test_disabled_check_skips(self):
        with mock.patch.dict(os.environ, {"BELLEK_GUNCELLEME": "0"}), \
                mock.patch.object(extra, "tazele_gerekirse") as t:
            rc, out = self._kontrol("--json")
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out)["neden"], "kapalı")  # BELLEK_GUNCELLEME semantiği korunur
        t.assert_not_called()
