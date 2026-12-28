"""Gece LLM çağrı tavanı: `BELLEK_LLM_MAX_CALLS` ile konan sınır bayat kayıt baskısında da aşılmaz; belgeler
tavanı kodla aynı yazar (S-126 tavanı 100 yaptı, belgeler 20'de kalmıştı). Sahte CLI; ağ yok.
"""
import contextlib
import io
import json
import re
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from bellek import cli, gece, index, llm
from bellek import constants as C

from .helpers import VaultCase, draft, fake_cli
from .test_llm_night import _FAKE_CLI_SCRIPT

KOK = Path(__file__).resolve().parent.parent
T0 = "2026-11-10T10:00:00Z"
EK = C.get("bakim_baski_ek_cagri")
TAVAN = C.get("llm_cli_max_calls")


class Tavan(VaultCase):
    """Tavan ilk `load_config`te öğrenilir; kaynağı (kullanıcı ya da varsayılan) ortak bütçeye taşınmalı."""

    def setUp(self):
        super().setUp()
        self.log = self.tmp / "cli.jsonl"
        fake_cli(self.tmp / "fakebin", "claude", "", _FAKE_CLI_SCRIPT)

    def _ortam(self, tavan: str) -> dict:
        return {"HOME": str(self.tmp), "USERPROFILE": str(self.tmp), "XDG_CACHE_HOME": str(self.tmp / "cache"),
                "PATH": str(self.tmp / "fakebin"), "FAKE_CLI_LOG": str(self.log), "BELLEK_LLM_ZINCIR": "",
                "BELLEK_LLM_MODEL": "", "BELLEK_LLM_CLI": "claude", "BELLEK_LLM_MAX_CALLS": tavan,
                "FAKE_CLI_REPLY": json.dumps({"karar": "tut"})}

    def _cagri(self) -> int:
        return len(self.log.read_text(encoding="utf-8").splitlines()) if self.log.exists() else 0

    def _bayat(self, n: int) -> None:
        """Alıntısı kaynağından silinmiş `n` kayıt: hepsi bayat, oran %100 (baskı)."""
        for i in range(n):
            f = self.tmp / f"n{i}.md"
            f.write_text(f"Servis {i} kapı {4000 + i} üzerinde dinler.\n", encoding="utf-8", newline="")
            self.w(draft(f"Servis {i} kapı {4000 + i} üzerinde dinler.", source={
                "type": "file", "ref": str(f), "quote": f"Servis {i} kapı {4000 + i} üzerinde dinler"}), now=T0)
            f.write_text("Bu belge baştan yazıldı.\n", encoding="utf-8", newline="")
        index.catch_up(self.root, T0)

    def _bakim(self, tavan: str) -> dict:
        with mock.patch.dict("os.environ", self._ortam(tavan), clear=False), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["night", "--llm", "--bakim", "--vault", str(self.root)]), 0)
        return json.loads((self.root / gece.BAKIM_STATUS_REL).read_text(encoding="utf-8"))

    def test_baskida_kullanici_tavani_asilmaz(self):
        self._bayat(6)
        durum = self._bakim("2")
        self.assertEqual(durum["doktor_baski"]["ek_cagri"], 0)
        self.assertEqual(self._cagri(), 2)

    def test_baskida_varsayilan_tavan_bir_kez_artar(self):
        self._bayat(4)
        with mock.patch.dict(C.CONSTANTS, {"llm_cli_max_calls": {**C.CONSTANTS["llm_cli_max_calls"], "value": 2}}):
            durum = self._bakim("")
        self.assertEqual(durum["doktor_baski"]["ek_cagri"], EK)
        self.assertEqual(self._cagri(), 4)

    def test_tavanin_kaynagi_iki_yolda_da_izlenir(self):
        for tavan, limit, ek in (("", TAVAN, EK), ("20", 20, 0), (str(TAVAN), TAVAN, 0), ("0", 0, 0)):
            with self.subTest(tavan=tavan), mock.patch.dict("os.environ", self._ortam(tavan), clear=False):
                b = llm.load_config().budget()  # koşu dışı: yapılandırma kendi bütçesini kurar
                self.assertEqual((b.limit, b.extend(EK), b.limit), (limit, ek, limit + ek))
                with llm.cli_call_budget() as ortak:  # gece koşusu: tavan ortak bütçeye sonradan yazılır
                    self.assertIs(llm.load_config().budget(), ortak)
                    llm.load_config()  # ikinci adım kaynağı değiştirmez
                    self.assertEqual((ortak.limit, ortak.extend(EK), ortak.limit), (limit, ek, limit + ek))


class Belgeler(unittest.TestCase):
    """Kullanıcıya tavanı söyleyen her belge güncel sayıyı yazar."""

    DOSYALAR = ("README.md", "README.tr.md", "INSTALL.md", "docs/setup.md", "docs/setup.tr.md",
                "docs/automation.md", "docs/automation.tr.md", "bellek/llm.py")
    CAGRI = re.compile(r"\b(\d+)\s+(?:CLI\s+)?(?:calls?\b|çağrı)")

    def test_belgeler_kodla_ayni_tavani_yazar(self):
        for ad in self.DOSYALAR:
            with self.subTest(belge=ad):
                sayilar = {int(x) for x in self.CAGRI.findall((KOK / ad).read_text(encoding="utf-8"))}
                self.assertIn(TAVAN, sayilar)
                self.assertLessEqual(sayilar, {TAVAN, TAVAN + EK})

    def test_otomasyon_belgesi_baski_ve_ayari_anlatir(self):
        for ad in ("docs/automation.md", "docs/automation.tr.md"):
            with self.subTest(belge=ad):
                metin = (KOK / ad).read_text(encoding="utf-8")
                self.assertTrue(re.search(rf"\b{TAVAN + EK}\b", metin), "baskı tavanı yazmıyor")
                for ad_ in ("BELLEK_LLM_MAX_CALLS", gece.env_path().name):
                    self.assertTrue(ad_ in metin, f"{ad_} yazmıyor")

    def test_belgedeki_ayar_satiri_zamanlayiciya_ulasir(self):
        """`gece.env` satırı: systemd birimi dosyayı EnvironmentFile ile, öteki sistemler `--env-file` ile yükler."""
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / "gece.env"
            env.write_text('BELLEK_LLM_CLI="claude"\nBELLEK_LLM_MAX_CALLS=20\n', encoding="utf-8", newline="")
            self.assertEqual(gece.load_env_file(env)["BELLEK_LLM_MAX_CALLS"], "20")
            for bakim in (False, True):
                self.assertRegex(gece.service_text(Path(d), env, bakim_turu=bakim), r"(?m)^EnvironmentFile=.*gece\.env")


if __name__ == "__main__":
    unittest.main()
