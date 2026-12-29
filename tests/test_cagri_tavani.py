"""Gece LLM çağrı tavanı: varsayılan 10000, hiçbir durumda aşılmaz, iki arka uçta da geçerlidir, yeniden kurulumda
silinmez; belgeler kodla aynı sayıyı yazar. Sahte CLI ve sahte uç nokta; ağ yok.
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

    def _bakim(self, tavan: str, ok: bool = True, **ortam) -> dict:
        with mock.patch.dict("os.environ", {**self._ortam(tavan), **ortam}, clear=False), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(cli.main(["night", "--llm", "--bakim", "--vault", str(self.root)]), 0 if ok else 1)
        return json.loads((self.root / gece.BAKIM_STATUS_REL).read_text(encoding="utf-8"))

    def test_baskida_tavan_asilmaz(self):
        self._bayat(6)
        self.assertEqual(self._bakim("2")["doktor_baski"], {"oran": 1.0})
        self.assertEqual(self._cagri(), 2)

    def test_varsayilan_tavan_isi_yarida_kesmez(self):
        self._bayat(6)
        self._bakim("")
        self.assertEqual(self._cagri(), 6)

    def test_kota_bitince_bos_deneme_surmez(self):
        n = C.get("llm_ard_hata_max")
        self._bayat(n + 4)
        durum = self._bakim("", ok=False, FAKE_CLI_REPLY="kota bitti")
        self.assertEqual(self._cagri(), n)
        self.assertIn("doktor bakımı hata", durum["error"])

    def test_basarili_cagri_hata_sayacini_sifirlar(self):
        b = llm._CallBudget(100)
        for ok in [False] * (C.get("llm_ard_hata_max") - 1) + [True, False]:
            b.consume()
            b.sonuc(ok)
        self.assertFalse(b.exhausted())

    def test_tavan_iki_arka_ucta_da_ortam_ya_da_varsayilandir(self):
        http = {"BELLEK_LLM_CLI": "", "BELLEK_LLM_KEY": "k", "BELLEK_LLM_BASE": "https://ornek.test/v1"}
        for uc in ({}, http):
            for tavan, limit in (("", TAVAN), ("20", 20), ("0", 0)):
                with self.subTest(uc=bool(uc), tavan=tavan), \
                        mock.patch.dict("os.environ", {**self._ortam(tavan), **uc}, clear=False):
                    self.assertEqual(llm.load_config().budget().limit, limit)
                    with llm.cli_call_budget() as ortak:  # gece koşusu: adımlar tek bütçeyi paylaşır
                        self.assertIs(llm.load_config().budget(), ortak)
                        self.assertEqual(ortak.limit, limit)
            with mock.patch.dict("os.environ", {**self._ortam("çok"), **uc}, clear=False), \
                    self.assertRaises(llm.LLMUnavailable):
                llm.load_config()

    def test_uc_nokta_istekleri_de_sayilir(self):
        """Yedek hesaba geçiş de bir istektir; tavan dolunca istek gitmez."""
        cfg = llm.Config(base="https://ornek.test/v1", key="a", alt_keys=("b",), max_calls=3)
        gonderilen = []

        def ac(req, timeout):
            gonderilen.append(req)
            raise TimeoutError
        with mock.patch.object(llm._OPENER, "open", ac):
            with self.assertRaises(RuntimeError):
                llm.chat_json(cfg, "x")
            with self.assertRaises(llm.CallLimitReached):
                llm.chat_json(cfg, "x")
        self.assertEqual(len(gonderilen), 3)

    def test_yeniden_kurulum_tavani_silmez(self):
        ep = self.tmp / "gece.env"
        gece._env_yaz(ep, ["BELLEK_LLM_CLI=claude"])
        self.assertNotIn("BELLEK_LLM_MAX_CALLS", gece.load_env_file(ep))
        ep.write_text("BELLEK_LLM_CLI=claude\nBELLEK_LLM_MAX_CALLS=100\n", encoding="utf-8", newline="")
        gece._env_yaz(ep, ["BELLEK_LLM_CLI=opencode"])
        self.assertEqual(gece.load_env_file(ep), {"BELLEK_LLM_CLI": "opencode", "BELLEK_LLM_MAX_CALLS": "100"})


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
                self.assertLessEqual(sayilar, {TAVAN, C.get("llm_ard_hata_max")})

    def test_otomasyon_belgesi_ayari_ve_oteki_sinirlari_anlatir(self):
        for ad in ("docs/automation.md", "docs/automation.tr.md"):
            metin = (KOK / ad).read_text(encoding="utf-8")
            for beklenen in ("BELLEK_LLM_MAX_CALLS", gece.env_path().name, f"{C.get('gece_azami_sure_saat')} ",
                             f"{C.get('llm_ard_hata_max')} "):
                with self.subTest(belge=ad, beklenen=beklenen):
                    self.assertIn(beklenen, metin)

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
