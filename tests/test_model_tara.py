"""S-208: araç taraması. Sahte CLI'ler gerçek sürümlerde ölçülen çıktı biçimlerini verir (2026-12-29: Claude Code 2.1.358,
Codex 0.180.0, OpenCode 1.19.6 ve 2.x; agy biçimi `agy-kota` ek paketinden). Ağ ve gerçek CLI yoktur."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek.hosts import model_tara as T

from .helpers import fake_cli

NOW = "2026-12-29T10:00:00Z"
FIYAT = {"claude-haiku-5-5": [0.1, 0.5, "2026-10-07"], "claude-sonnet-5-6": [2, 10, "2026-12-21"],
         "gpt-6-luna": [0.1, 0.5, "2026-09-22"], "gemini-4-carbon": [4, 20, "2026-11-10"]}

CLAUDE = r'''
import json, os, sys
a = sys.argv[1:]
if os.environ.get("ESKI") and "--safe-mode" in a:
    sys.stderr.write("error: unknown option '--safe-mode'"); sys.exit(1)
if a[:2] == ["auth", "status"]:
    print(json.dumps({"loggedIn": os.environ.get("GIRISSIZ") is None, "authMethod": "claude.ai"})); sys.exit(0)
assert os.environ["BELLEK_KANCA"] == "0" and "CODEX_API_KEY" not in os.environ
print("bozuk satır", flush=True)
for ln in sys.stdin:
    d = json.loads(ln)
    r = {"subtype": "success", "request_id": d["request_id"]}
    if d["request"]["subtype"] == "initialize":
        r["response"] = {"claude_code_version": "2.1.358", "models": [
            {"value": "default", "resolvedModel": "claude-sonnet-5-6"},
            {"value": "sonnet[1m]", "resolvedModel": "claude-sonnet-5-6[1m]"},
            {"value": "haiku", "resolvedModel": "claude-haiku-5-5", "displayName": "Haiku 5.5",
             "supportedEffortLevels": ["low", "medium", "high", "xhigh", "max"]},
            {"value": "claude-eski-1", "resolvedModel": "claude-eski-1", "displayName": "Eski", "supportedEffortLevels": None}]}
    else:
        r["response"] = {"rate_limits": json.loads(os.environ.get("KOTA", "null"))}
    print(json.dumps({"type": "control_response", "response": r}), flush=True)
open(os.environ["KAPANIS"], "w").close()  # girdi kapanınca düzgün çıkış: gerçek CLI oturum dosyasını burada siler
'''
CODEX = r'''
import json, os, sys
assert sys.argv[1:] == ["app-server"]
for ln in sys.stdin:
    d = json.loads(ln)
    m, i = d["method"], d.get("id")
    if m == "initialize": r = {"result": {"userAgent": "bellek/0.180.0 (Ubuntu)"}}
    elif m == "model/list":
        print(json.dumps({"method": "configWarning", "params": {}, "id": 2}), flush=True)
        r = {"result": {"data": [
            {"id": "gpt-6-luna", "model": "gpt-6-luna", "displayName": "GPT-6-Luna", "hidden": False, "upgrade": None,
             "supportedReasoningEfforts": [{"reasoningEffort": e} for e in ("low", "medium", "ultra")]},
            {"id": "gizli", "model": "gizli", "hidden": True}], "nextCursor": None}}
    elif m == "account/read": r = {"result": {"account": None if os.environ.get("GIRISSIZ") else {"type": "chatgpt"},
                                              "requiresOpenaiAuth": True}}
    elif m == "account/rateLimits/read":
        r = ({"error": {"code": -32600, "message": "authentication required"}} if os.environ.get("GIRISSIZ") else
             {"result": {"rateLimits": {"primary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 1798570000},
                                        "secondary": {"usedPercent": 96.5, "windowDurationMins": 10080, "resetsAt": 1798900000}}}})
    else: continue
    print(json.dumps({"id": i, **r}), flush=True)
'''
AGY = r'''
import os, sys
a = sys.argv[1:]
if a[:2] == ["login", "--status"]:
    if os.environ.get("GIRISSIZ"): print("not signed in"); sys.exit(1)
    print("signed in"); sys.exit(0)
if a == ["models"]:
    print("gemini-4-carbon-low           Gemini Carbon (Low)\ngemini-4-carbon-high          Gemini Carbon (High)\n"
          "claude-sonnet-5-6             Claude Sonnet 5.6\nModels updated.")
elif a == ["--version"]: print("1.6.5")
elif a[-1] == "/usage":
    print("Gemini models\tFive hour limit\t92% remaining\t2026-12-29T18:33:36Z\nGemini models\tWeekly limit\t10%\t1970-01-01T00:00:00Z\n"
          "Claude and GPT models\tWeekly limit\t55%\t2027-01-02 00:00")
'''
OC2 = r'''
import json, os, sys
a = sys.argv[1:]
if a == ["--version"]: print("2.7.0")
elif a[-1] == "/api/model":
    # Komut kalıcı servisi açabilir: susturulmuş ya da ajan işaretli ortam sonraki sohbetlere geçmemeli.
    assert not {"BELLEK_KANCA", "BELLEK_SKIP", "BELLEK_DEVIR_DERINLIK", "CLAUDECODE"} & set(os.environ) and "CODEX_API_KEY" in os.environ
    p = os.environ["SAYAC"]; n = int(open(p).read()) if os.path.exists(p) else 0; open(p, "w").write(str(n + 1))
    print(json.dumps({"data": [] if n == 0 else [
        {"providerID": "opencode-go", "modelID": "glm-5.4", "id": "glm-5.4", "name": "GLM 5.4", "enabled": True, "status": "active",
         "capabilities": {"tools": True, "output": ["text"]}, "cost": [{"input": 1.4, "output": 4.4}],
         "time": {"released": 1796256000000}, "variants": [{"id": "low"}, {"id": "high"}]},
        {"providerID": "openai", "id": "gpt-6-luna", "name": "Luna", "status": "active", "cost": [], "variants": [],
         "capabilities": {"tools": True, "output": ["text"]}, "time": {"released": 1790000000000}},
        {"providerID": "openai", "id": "resim", "status": "active", "cost": [], "capabilities": {"output": ["image"]}},
        {"providerID": "ozelim", "id": "x-1", "status": "active", "enabled": False, "capabilities": {}}]}))
else: print(json.dumps({"data": {"go": {"rolling": {"percent": 30, "resetsAt": 1798570000000}, "weekly": {"percent": 5}}}}))
'''
OC1 = r'''
import json, sys
a = sys.argv[1:]
if a == ["--version"]: print("1.19.6")
elif a == ["models", "--verbose"]:
    print("opencode-go/glm-5.4\n" + json.dumps({"id": "glm-5.4", "providerID": "opencode-go", "name": "GLM 5.4", "status": "active",
        "cost": {"input": 1.4, "output": 4.4}, "capabilities": {"toolcall": True, "output": {"text": True}},
        "release_date": "2026-12-03", "variants": {"high": {}, "max": {}}}, indent=2)
        + "\nopencode-go/eski\n" + json.dumps({"id": "eski", "providerID": "opencode-go", "status": "deprecated",
        "cost": {"input": 0, "output": 0}, "capabilities": {"toolcall": True}, "variants": {}}, indent=2))
else: sys.exit(3)
'''


class Taban(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        # PATH'te yalnız sahteler: geliştiricinin gerçek CLI'si çağrılmasın.
        # /usr/bin da yok: dağıtım paketinden kurulan gerçek `opencode` oradadır ve servisini açıp testi dakikalarca bekletirdi.
        yol = str(self.bin) if os.name != "nt" else \
            os.pathsep.join([str(self.bin), os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")])
        e = mock.patch.dict(os.environ, {"PATH": yol, "XDG_STATE_HOME": str(self.tmp / "st"), "CODEX_API_KEY": "gizli",
                                         "XDG_CACHE_HOME": str(self.tmp / "ca"), "SAYAC": str(self.tmp / "sayac"), "KAPANIS": str(self.tmp / "kapanis")})
        e.start()
        self.addCleanup(e.stop)

    def tara(self, cli=None, govde="", **ortam):
        if cli:
            fake_cli(self.bin, cli, "", govde)
        with mock.patch.dict(os.environ, ortam):
            d = T.tara(NOW, indir=lambda: FIYAT)
        return d["araclar"][cli] if cli else d


class Araclar(Taban):
    def test_makinedeki_gercek_araclar_gorulmez(self):
        self.assertEqual({c: a["durum"] for c, a in self.tara()["araclar"].items()}, dict.fromkeys(T.CLILER, T.YOK))

    def test_claude_modelleri(self):
        a = self.tara("claude", CLAUDE)
        self.assertEqual((a["durum"], a["surum"]), ("hazir", "2.1.358"))
        haiku, eski = a["modeller"]
        self.assertEqual((haiku["model"], haiku["id"], haiku["cikti"], haiku["takma"]), ("haiku", "claude-haiku-5-5", 0.5, True))
        self.assertEqual((eski["eforlar"], eski["cikti"]), ([], None))  # fiyatı bilinmeyen model de listede
        self.assertEqual(a["kota"], [])  # belirteçle girişte kota bildirilmez
        self.assertTrue((self.tmp / "kapanis").exists())

    def test_claude_kotasi_denetim_yanitindan(self):
        r = {"limits": [{"kind": "session", "percent": 5, "resets_at": "2026-12-29T18:00:00Z"},
                        {"kind": "weekly_scoped", "percent": 50, "scope": {"model": {"display_name": "Opus"}}}, {"kind": "yeni"}],
             "seven_day": {"used_percentage": 70, "resets_at": 1798900000}}
        a = self.tara("claude", CLAUDE, KOTA=json.dumps(r))
        self.assertEqual([(k["pencere"], k["kullanim"], k["sifirlanma"]) for k in a["kota"]],
                         [("5s", 0.05, 1798567200), ("7g-opus", 0.5, None), ("7g", 0.7, 1798900000)])

    def test_kota_bicimi_degisirse_modeller_kalir(self):
        a = self.tara("claude", CLAUDE, KOTA=json.dumps({"limits": [{"percent": 5, "scope": "opus"}]}))
        self.assertEqual((a["durum"], len(a["modeller"]), a["kota"]), ("hazir", 2, []))

    def test_sifirlanma_ani(self):
        for v in ("2026-12-29T18:00:00Z", "2026-12-29T21:00:00.5+03:00", "2026-12-29 13:00-0500", 1798567200, 1798567200000):
            self.assertEqual(T._an(v), 1798567200)
        self.assertIsNone(T._an(0))

    def test_claude_eski_surum_ve_girissiz(self):
        self.assertEqual(self.tara("claude", CLAUDE, ESKI="1")["durum"], "hazir")
        self.assertEqual(self.tara("claude", CLAUDE, GIRISSIZ="1")["durum"], "giris")

    def test_api_hesabi_otomatik_secime_girmez(self):
        for cli, program in (("claude", CLAUDE.replace("claude.ai", "api_key")),
                             ("codex", CODEX.replace("chatgpt", "apiKey"))):
            with self.subTest(cli=cli):
                a = self.tara(cli, program)
                self.assertTrue(a["modeller"])
                self.assertFalse(any(m.get("abonelik") for m in a["modeller"]))

    def test_codex(self):
        a = self.tara("codex", CODEX)
        self.assertEqual((a["durum"], a["surum"], [m["model"] for m in a["modeller"]]), ("hazir", "0.180.0", ["gpt-6-luna"]))
        self.assertEqual(a["modeller"][0]["eforlar"], ["low", "medium"])  # bellek'in tanımadığı `ultra` sunulmaz
        self.assertEqual([(k["havuz"], k["pencere"], k["kullanim"]) for k in a["kota"]], [("openai", "5s", 0.4), ("openai", "7g", 0.965)])
        self.assertEqual(self.tara("codex", CODEX, GIRISSIZ="1")["durum"], "giris")

    def test_agy(self):
        a = self.tara("agy", AGY)
        self.assertEqual([(m["model"], m["id"], m["efor_sabit"], m["havuz"], m["cikti"]) for m in a["modeller"]], [
            ("gemini-4-carbon-low", "gemini-4-carbon", "low", "agy-gemini", 20),
            ("gemini-4-carbon-high", "gemini-4-carbon", "high", "agy-gemini", 20),
            ("claude-sonnet-5-6", "claude-sonnet-5-6", None, "agy-diger", 10)])
        self.assertEqual([(k["havuz"], k["pencere"], k["kullanim"], k["sifirlanma"] is None) for k in a["kota"]],
                         [("agy-gemini", "5s", 0.08, False), ("agy-gemini", "7g", 0.9, True), ("agy-diger", "7g", 0.45, False)])
        self.assertEqual(self.tara("agy", AGY, GIRISSIZ="1")["durum"], "giris")

    def test_opencode_2_bos_katalogda_yeniden_sorar(self):
        with mock.patch.object(T, "OC_BEKLE", (0, 0, 0)):
            a = self.tara("opencode", OC2, BELLEK_DEVIR_DERINLIK="1", CLAUDECODE="1")
        self.assertEqual((self.tmp / "sayac").read_text(encoding="utf-8"), "2")
        glm, luna = a["modeller"]  # resim modeli ve kapalı sağlayıcı yok
        self.assertEqual((glm["model"], glm["tarih"], glm["abonelik"], glm["eforlar"]),
                         ("opencode-go/glm-5.4", "2026-12-03", True, ["low", "high"]))
        self.assertEqual((luna["model"], luna["cikti"], luna["abonelik"], luna["havuz"]), ("openai/gpt-6-luna", 0.5, False, "openai"))
        self.assertEqual([(k["havuz"], k["pencere"], k["kullanim"], k["sifirlanma"]) for k in a["kota"]],
                         [("opencode-go", "5s", 0.3, 1798570000), ("opencode-go", "7g", 0.05, None)])

    def test_opencode_1(self):
        glm, eski = self.tara("opencode", OC1)["modeller"]
        self.assertEqual((glm["model"], glm["cikti"], glm["eforlar"], glm["eski"]), ("opencode-go/glm-5.4", 4.4, ["high", "max"], False))
        self.assertTrue(eski["eski"])


class Tarama(Taban):
    def test_arizali_arac_otekini_durdurmaz_ve_modelleri_korunur(self):
        self.tara("claude", CLAUDE)
        fake_cli(self.bin, "claude", "", "raise SystemExit(1)")
        fake_cli(self.bin, "codex", "", CODEX)
        d = self.tara()["araclar"]
        self.assertEqual((d["claude"]["durum"], len(d["claude"]["modeller"])), ("hata", 2))
        self.assertIn("alınamadı", d["claude"]["hata"])
        self.assertEqual((d["codex"]["durum"], d["agy"]["durum"]), ("hazir", "yok"))

    def test_bir_kez_kaybolan_model_kalkmis_sayilmaz(self):
        self.tara("claude", CLAUDE)
        yeni = CLAUDE.replace('"claude-eski-1"', '"claude-yeni-1"')
        ilk = {m["model"]: m.get("kayip") for m in self.tara("claude", yeni)["modeller"]}
        self.assertEqual(ilk, {"haiku": None, "claude-yeni-1": None, "claude-eski-1": True})
        self.assertNotIn("claude-eski-1", [m["model"] for m in self.tara("claude", yeni)["modeller"]])

    def test_takilan_arac_sure_dolunca_kapanir(self):
        fake_cli(self.bin, "codex", "", "import time\ntime.sleep(60)")
        b = time.monotonic()
        self.assertEqual(T._konus("codex", ["app-server"], [{"id": 1}], {1}, 0.5), {})
        self.assertLess(time.monotonic() - b, 20)

    @unittest.skipIf(os.name == "nt", "POSIX süreç grubu")
    def test_boruyu_tutan_torun_taramayi_bekletmez(self):
        fake_cli(self.bin, "codex", "", "import subprocess, sys\n"
                 "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(25)'], start_new_session=True)")
        b = time.monotonic()
        self.assertEqual(T._konus("codex", ["app-server"], [{"id": 1}], {1}, 0.5), {})
        self.assertLess(time.monotonic() - b, 15)

    def test_dosyalar_ozel(self):
        self.tara("codex", CODEX)
        metin = (T.dizin() / "envanter.json").read_text(encoding="utf-8")
        self.assertNotIn("gizli", metin)
        if os.name != "nt":
            self.assertEqual((T.dizin() / "envanter.json").stat().st_mode & 0o077, 0)


class Fiyat(Taban):
    def test_ayiklama_ve_haftalik_indirme(self):
        ham = {"anthropic": {"models": {"a-1": {"cost": {"input": 1, "output": 5}, "release_date": "2026-01-01"},
                                        "bedava": {"cost": {"input": 0, "output": 0}}, "yok": {}}}, "baska": {"models": {"b": {}}}}
        self.assertEqual(T.fiyat_ayikla(ham), {"a-1": [1, 5, "2026-01-01"]})
        say = mock.Mock(return_value=FIYAT)
        for _ in range(2):
            self.assertEqual(T.fiyatlar(indir=say), (FIYAT, ""))
        self.assertEqual(say.call_count, 1)

    def test_indirilemezse_eldeki_liste(self):
        def patla():
            raise OSError("ağ yok")
        self.assertEqual(T.fiyatlar(indir=patla), ({}, "fiyat listesi alınamadı (OSError)"))
        T.yaz("fiyat", {"an": 0, "modeller": FIYAT})
        self.assertEqual(T.fiyatlar(indir=patla), (FIYAT, "fiyat listesi alınamadı (OSError)"))

    def test_opencode_onbellegi_agdan_once(self):
        p = self.tmp / "ca" / "opencode" / "models.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"openai": {"models": {"g-1": {"cost": {"input": 1, "output": 2}}}}}), encoding="utf-8", newline="\n")
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("ağa çıkıldı")):
            self.assertEqual(T.fiyatlar()[0], {"g-1": [1, 2, None]})

    def test_kimlik_ve_aile(self):
        self.assertEqual(T.fiyat_bul(FIYAT, "anthropic/claude-haiku-5-5-20261007")[1], 0.5)
        self.assertIsNone(T.fiyat_bul(FIYAT, "bilinmeyen"))
        for kimlik, aile in (("gpt-6.2-sol", "gpt-sol"), ("claude-opus-4-5-20251101", "claude-opus"), ("glm-5.4", "glm"),
                             ("kimi-k3.1-pro", "kimi-pro"), ("gemini-helium", "gemini-helium"), ("qwen4-max", "qwen-max"),
                             ("deepseek-v4.1-flash", "deepseek-flash"), ("qwen4-coder-480b", "qwen-coder-480b")):
            self.assertEqual(T.aile(kimlik), aile)


if __name__ == "__main__":
    unittest.main()
