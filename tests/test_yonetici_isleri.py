"""Çok cihazlı kasa, P3: tekil işler (gece LLM denetimi, bakım, yinelenme taraması, motor güncellemesi) yalnız
yönetici cihazda; doctor uyarıları (yönetici sessiz, iki yönetici iddiası, eski motorun ana dala yazması).

Kimlik ve rol çekirdeği (P1, `bellek.cihaz`) `tekil._cihaz_modulu` üzerinden taklit edilir; cihaz adları uydurmadır.
"""

import contextlib
import io
import json
import os
import subprocess
import types
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, cli, doctor, gece, guncelleme, night, tekil

from .helpers import NOW, VaultCase

YON = "cihaz-ornek-a"   # yönetici
UYDU = "cihaz-ornek-b"  # uydu
IDENT = ["-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "commit.gpgsign=false"]


def _fake(yonetici: bool, ben: str | None = None, mod: str = "tek-dal", hata: bool = False):
    def yonetici_mi(root):
        if hata:
            raise RuntimeError("bozuk")
        return yonetici
    return types.SimpleNamespace(yonetici_mi=yonetici_mi, mod=lambda root: mod,
                                 kimlik=lambda: {"id": ben or (YON if yonetici else UYDU), "ad": "x"})


def _politika(root: Path, **cihazlar) -> None:
    p = root / "policy.json"
    pol = json.loads(p.read_text(encoding="utf-8"))
    if cihazlar:
        pol["cihazlar"] = cihazlar
    else:
        pol.pop("cihazlar", None)
    p.write_text(json.dumps(pol, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")


def _kayit(root: Path, cid: str, ad: str) -> None:
    (root / "cihazlar").mkdir(exist_ok=True)
    (root / "cihazlar" / f"{cid}.json").write_text(json.dumps({"ad": ad}), encoding="utf-8", newline="")


class Rol(VaultCase):
    """Rolü taklit eden ortak düzen: politikada yönetici YON, bu cihaz uydu (ya da yönetici)."""

    def rol(self, yonetici: bool, **kw):
        p = mock.patch.object(tekil, "_cihaz_modulu", return_value=_fake(yonetici, **kw))
        p.start()
        self.addCleanup(p.stop)


class KararTest(Rol):
    def test_yonetici_secilmemis_bugunku_gibi(self):
        self.rol(False)
        k = tekil.karar(self.root, "gece")
        self.assertEqual((k["izin"], k["rol"]), (True, ""))

    def test_cekirdek_yoksa_bugunku_gibi(self):
        _politika(self.root, yonetici=YON, mod="tek-dal")
        with mock.patch.object(tekil, "_cihaz_modulu", return_value=None):
            self.assertTrue(tekil.karar(self.root, "gece")["izin"])

    def test_uydu_atlar_ve_nedenini_soyler(self):
        _politika(self.root, yonetici=YON, mod="tek-dal")
        _kayit(self.root, YON, "ev-ornek")
        self.rol(False)
        k = tekil.karar(self.root, "gece")
        self.assertFalse(k["izin"])
        self.assertEqual(k["rol"], "uydu")
        self.assertIn("ev-ornek", k["neden"])
        self.assertIn("gece LLM denetimi", k["neden"])
        self.assertIn("yonetici-ol", k["neden"])

    def test_yonetici_calisir(self):
        _politika(self.root, yonetici=YON)
        self.rol(True)
        self.assertEqual(tekil.karar(self.root, "update")["rol"], "yonetici")

    def test_rol_okunamazsa_izin_ve_sayac(self):
        _politika(self.root, yonetici=YON)
        self.rol(False, hata=True)
        self.assertTrue(tekil.karar(self.root, "gece", NOW)["izin"])
        rows = [c for c in audit.read_counters(self.root) if c.get("name") == "failopen_total"]
        self.assertTrue(any(c["labels"].get("where") == "tekil" for c in rows))

    def test_bozuk_kimlik_yol_kacisi_yok(self):
        _politika(self.root, yonetici="../../etc")
        self.assertIsNone(tekil.yonetici_id(self.root))
        self.assertEqual(tekil.cihaz_adi(self.root, "../x"), "../x")

    def test_mod_varsayilani(self):
        with mock.patch.object(tekil, "_cihaz_modulu", return_value=None):
            self.assertEqual(tekil.mod(self.root), "tek-dal")
            _politika(self.root, mod="dalli")
            self.assertEqual(tekil.mod(self.root), "dalli")


class NightTest(Rol):
    def _cli(self, *argv):
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
            rc = cli.main([*argv, "--vault", str(self.root)])
        return rc, err.getvalue()

    def test_llm_turu_uyduda_atlanir_ve_kaydedilir(self):
        _politika(self.root, yonetici=YON)
        self.rol(False)
        with mock.patch("bellek.commands.nightly._night_llm", side_effect=AssertionError("uyduda çalışmamalı")):
            rc, err = self._cli("night", "--llm")
            rc2, _ = self._cli("night", "--llm", "--bakim")
        self.assertEqual((rc, rc2), (0, 0))
        self.assertIn("uydu", err)
        self.assertIn("uydu", gece.load_last_run(self.root)["son_atlama"]["neden"])
        self.assertIn("bakım", gece.load_last_bakim(self.root)["son_atlama"]["neden"])

    def test_llm_turu_yoneticide_calisir(self):
        _politika(self.root, yonetici=YON)
        self.rol(True)
        with mock.patch("bellek.commands.nightly._night_llm", return_value=0) as m:
            self.assertEqual(self._cli("night", "--llm")[0], 0)
        m.assert_called_once()

    def test_yinelenme_taramasi_uyduda_atlanir_dry_run_calisir(self):
        _politika(self.root, yonetici=YON)
        self.rol(False)
        with mock.patch.object(night, "run", return_value={}) as m:
            self.assertEqual(self._cli("night")[0], 0)
            m.assert_not_called()
            self.assertEqual(self._cli("night", "--dry-run")[0], 0)
            m.assert_called_once()

    def test_oturum_basi_turu_uyduda_yok(self):
        _politika(self.root, yonetici=YON)
        self.rol(False)
        with mock.patch.object(night, "run", side_effect=AssertionError("uyduda çalışmamalı")):
            self.assertIsNone(night.maybe_run(self.root, NOW))

    def test_oturum_basi_turu_varsayilanda_calisir(self):
        with mock.patch.object(night, "run", return_value={"ok": True}) as m:
            self.assertEqual(night.maybe_run(self.root, NOW), {"ok": True})
        m.assert_called_once()


class GuncellemeTest(Rol):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg"),
                                                 "XDG_CACHE_HOME": str(self.tmp / "cache"), "BELLEK_GUNCELLEME": ""})
        self._env.start()
        self.addCleanup(self._env.stop)

    def test_update_uyduda_reddedilir_check_calisir(self):
        from bellek.hosts import install
        _politika(self.root, yonetici=YON)
        self.rol(False)
        out = io.StringIO()
        with mock.patch.object(install, "update", return_value={"status": "up_to_date", "current": "1", "available": "1",
                                                                "source": "x"}) as m, contextlib.redirect_stdout(out):
            rc = cli.main(["update", "--vault", str(self.root)])
            m.assert_not_called()
            rc2 = cli.main(["update", "--check", "--vault", str(self.root)])
            m.assert_called_once()
        self.assertEqual((rc, rc2), (1, 0))
        self.assertIn("senkronla", out.getvalue())

    def test_uygula_uyduda_hicbir_sey_calistirmaz(self):
        _politika(self.root, yonetici=YON)
        self.rol(False)
        res = guncelleme.uygula(self.root, run=mock.Mock(side_effect=AssertionError("çalışmamalı")))
        self.assertFalse(res["tamam"])
        self.assertEqual(res["rol"], "uydu")
        self.assertTrue(res["adimlar"][0]["uyari"])

    def test_bildirim_uyduda_susar_yoneticide_doner(self):
        guncelleme.durum_yaz({"en_yeni": "99.0.0", "son_kontrol": NOW})
        self.assertTrue(guncelleme.bildirim(NOW))
        _politika(self.root, yonetici=YON)
        with mock.patch.object(tekil, "_cihaz_modulu", return_value=_fake(False)):
            guncelleme.spawn_kontrol(self.root, NOW, popen=mock.Mock())
        self.assertTrue(guncelleme.durum(NOW)["uydu"])
        self.assertEqual(guncelleme.bildirim(NOW), "")
        with mock.patch.object(tekil, "_cihaz_modulu", return_value=_fake(True)):
            self.assertFalse(guncelleme.rol_kaydet(self.root))
        self.assertTrue(guncelleme.bildirim(NOW))


class GeceDurumTest(Rol):
    def test_durum_uydu_satiri(self):
        _politika(self.root, yonetici=YON)
        _kayit(self.root, YON, "ev-ornek")
        self.rol(False)
        with mock.patch.object(gece, "load_config", return_value=None):
            d = gece.status(self.root)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(["gece", "durum", "--vault", str(self.root)])
        self.assertEqual(d["tekil"]["rol"], "uydu")
        self.assertIn("ev-ornek", out.getvalue())

    def test_kurulumda_uyari(self):
        _politika(self.root, yonetici=YON)
        self.rol(False)
        warns: list[str] = []
        with mock.patch.dict(os.environ, {"BELLEK_GECE_ZAMANLAYICI": "0"}), \
                mock.patch.object(gece, "_PLATFORM", "win32"):
            gece._install_scheduler(self.root, self.tmp / "env", "03:30", warns)
        self.assertTrue(any("uydu" in w for w in warns))


class DoctorTest(Rol):
    """Yerel git deposu; uzak dallar `update-ref` ile taklit edilir (ağ yok)."""

    def setUp(self):
        super().setUp()
        self.git("init", "-q", "-b", "master")
        self.t = 1_800_000_000  # sabit taban zaman (saniye)

    def git(self, *args, env=None):
        r = subprocess.run(["git", *IDENT, "-C", str(self.root), *args], capture_output=True, text=True,
                           env={**os.environ, **(env or {})})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.strip()

    def commit(self, cihaz: str | None, gun_once: float, ad: str = "x", ref: str | None = None) -> str:
        """`gun_once` gün önce, `cihaz` damgasıyla bir commit (dosya değişikliğiyle)."""
        ts = self.t - int(gun_once * 86400)
        f = self.root / "notes" / f"{ad}-{ts}.md"
        f.write_text(ad, encoding="utf-8", newline="")
        self.git("add", "-A")
        msg = f"bellek: deneme {ad}" + (f"\n\nBellek-Cihaz: {cihaz}" if cihaz else "")
        d = {"GIT_AUTHOR_DATE": f"@{ts} +0000", "GIT_COMMITTER_DATE": f"@{ts} +0000"}
        self.git("commit", "-q", "-m", msg, env=d)
        return self.git("rev-parse", "HEAD")

    def now(self) -> str:
        from datetime import datetime, timezone
        return datetime.fromtimestamp(self.t, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def report(self) -> dict:
        rep = {"errors": [], "warnings": [], "info": {}}
        doctor._cihazlar(self.root, self.now(), rep)
        return rep

    def secim(self, gun_once: float, mod: str = "tek-dal") -> None:
        _politika(self.root, yonetici=YON, mod=mod)
        _kayit(self.root, YON, "ev-ornek")
        self.commit(YON, gun_once, "secim")

    def test_varsayilanda_uyari_yok(self):
        self.commit(None, 5)
        rep = self.report()
        self.assertEqual((rep["warnings"], rep["errors"]), ([], []))
        self.assertEqual(rep["info"]["cihazlar"]["mod"], "tek-dal")

    def test_yonetici_iki_gundur_sessiz(self):
        self.rol(False)
        self.secim(3)
        self.commit(UYDU, 0.1)
        w = self.report()["warnings"]
        self.assertTrue(any("ev-ornek" in x and "3 gündür" in x and "yonetici-ol" in x for x in w), w)

    def test_yonetici_yakinda_goruldu(self):
        self.rol(False)
        self.secim(3)
        self.commit(YON, 1)
        self.assertEqual(self.report()["warnings"], [])

    def test_uzak_daldaki_commit_de_sayilir(self):
        self.rol(False)
        self.secim(5)
        base = self.git("rev-parse", "HEAD")
        sha = self.commit(YON, 0.5, "uzak")
        self.git("update-ref", "refs/remotes/origin/master", sha)
        self.git("reset", "-q", "--hard", base)
        self.assertEqual(self.report()["warnings"], [])

    def test_yoneticinin_kendisi_uyarmaz(self):
        self.rol(True)
        self.secim(9)
        self.assertEqual(self.report()["warnings"], [])

    def test_hic_gorulmedi(self):
        self.rol(False)
        _politika(self.root, yonetici=YON)
        self.commit(UYDU, 4, "secim")
        w = self.report()["warnings"]
        self.assertTrue(any("hiç commit görülmedi" in x for x in w), w)

    def test_damga_onek_eslesmesi_sayilmaz(self):
        self.rol(False)
        self.secim(6)
        self.commit(YON + "x", 0.1)
        self.assertTrue(any("gündür görülmedi" in x for x in self.report()["warnings"]))

    def test_iki_yonetici_iddiasi(self):
        self.rol(True)
        self.secim(1)
        main = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "-b", "deneme")
        _politika(self.root, yonetici=UYDU, mod="tek-dal")
        sha = self.commit(UYDU, 0.5, "iddia")
        self.git("update-ref", f"refs/remotes/origin/cihaz/{UYDU}", sha)
        self.git("update-ref", "refs/remotes/origin/master", main)
        self.git("checkout", "-q", "master")
        w = self.report()["warnings"]
        self.assertTrue(any("iki yönetici iddiası" in x and f"cihaz/{UYDU}" in x for x in w), w)

    def test_bayat_cihaz_dali_iddia_degildir(self):
        self.rol(True)
        self.secim(1)
        sha = self.git("rev-parse", "HEAD")
        self.git("update-ref", f"refs/remotes/origin/cihaz/{UYDU}", sha)  # politika YON diyor: kendi iddiası değil
        self.assertEqual(self.report()["warnings"], [])

    def test_yerel_politika_kendini_yazmis_ana_dal_baskasini(self):
        self.rol(True, ben=UYDU)
        self.secim(1)
        self.git("update-ref", "refs/remotes/origin/master", self.git("rev-parse", "HEAD"))
        _politika(self.root, yonetici=UYDU)
        self.commit(UYDU, 0.2, "yerel")
        w = self.report()["warnings"]
        self.assertTrue(any("iki yönetici iddiası" in x and "bu cihazın politikası" in x for x in w), w)

    def test_politika_cakismasi_hata(self):
        self.rol(True)
        self.secim(1)
        self.git("checkout", "-q", "-b", "b")
        _politika(self.root, yonetici=UYDU)
        self.commit(UYDU, 0.5, "b")
        self.git("checkout", "-q", "master")
        _politika(self.root, yonetici="cihaz-ornek-c")
        self.commit("cihaz-ornek-c", 0.4, "c")
        subprocess.run(["git", *IDENT, "-C", str(self.root), "merge", "-q", "--no-edit", "b"], capture_output=True)
        e = self.report()["errors"]
        self.assertTrue(any("policy.json çakışmada" in x for x in e), e)

    def test_eski_motor_ana_dala_yazdi(self):
        self.rol(True, mod="dalli")
        self.commit(None, 10, "eski")  # geçişten önceki doğrudan yazımlar sayılmaz
        self.secim(3, mod="dalli")
        dal = self.commit(UYDU, 2, "dal")  # cihaz dalından gelen (ileri sarımla) sayılmaz
        self.git("update-ref", f"refs/remotes/origin/cihaz/{UYDU}", dal)
        self.commit(YON, 1.5, "yon")
        self.commit("cihaz-ornek-c", 1, "dogrudan")
        w = self.report()["warnings"]
        hit = [x for x in w if "eski motor ana dala yazdı" in x]
        self.assertEqual(len(hit), 1, w)
        self.assertIn("1 commit", hit[0])
        self.assertIn("cihaz-ornek-c", hit[0])

    def test_tek_dal_modunda_eski_motor_bakilmaz(self):
        self.rol(True)
        self.secim(3)
        self.commit("cihaz-ornek-c", 1, "dogrudan")
        self.assertFalse(any("eski motor" in x for x in self.report()["warnings"]))

    def test_doctor_check_icinde_calisir(self):
        self.rol(False)
        self.secim(4)
        with mock.patch.object(doctor, "_senkron"):
            rep = doctor.check(self.root, self.now())
        self.assertIn("cihazlar", rep["info"])
        self.assertTrue(any("gündür görülmedi" in x for x in rep["warnings"]))


if __name__ == "__main__":
    unittest.main()
