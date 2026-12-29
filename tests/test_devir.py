"""CLI'lar arası devir (`bellek devret`): sahte `claude`/`opencode` programlarıyla uçtan uca."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, index, recall, vcs
from bellek.hosts import devir, hook, skills_builtin

from .helpers import NOW, VaultCase, draft, fake_cli, sahte_bwrap, tamper_warned
from .test_tamper import tamper
from .test_vcs import VcsCase, git

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"

FAKE = r'''import json, os, sys, time
name = os.path.basename(sys.argv[0])
if name == "agy" and sys.argv[1:] == ["login", "--status"]:
    kaynak = "dosya" if "nonexistent" in os.environ.get("DBUS_SESSION_BUS_ADDRESS", "") else "anahtarlik"
    if os.environ.get("FAKE_AGY_GIRIS", kaynak) != kaynak:
        sys.stderr.write("Error: not signed in; run 'agy login' to sign in\n"); sys.exit(1)
    print("Signed in as x (Google OAuth)."); sys.exit(0)
rec = os.environ.get("FAKE_LOG")
if rec:
    with open(rec, "a", encoding="utf-8") as f:
        f.write(json.dumps({"name": name, "argv": sys.argv[1:], "cwd": os.getcwd(),
                            "env": {k: v for k, v in os.environ.items() if k.startswith(("CLAUDE", "OPENCODE", "BELLEK_DEVIR", "ANTIGRAVITY", "CODEX")) and k != "CODEX_HOME"}}) + "\n")
mode = os.environ.get("FAKE_MODE", "ok")
if os.environ.get("FAKE_DELAY"):
    time.sleep(float(os.environ["FAKE_DELAY"]))
if os.environ.get("FAKE_FAIL_ONLY") == name:
    sys.stderr.write("bu hedef düştü\n"); sys.exit(4)
if mode == "sleep":
    time.sleep(30)
if mode == "kota" and name == "claude":
    print(json.dumps({"type": "result", "is_error": True, "session_id": "cl-kota",
                      "result": "You've hit your 5-hour limit · resets 6pm (Europe/Istanbul)"})); sys.exit(1)
if mode == "soru" and name == "claude":
    blok = "```bellek-soru\n" + json.dumps({"sorular": [{"soru": "Hangisi?", "secenekler": ["A", "B"]}]}) + "\n```"
    print(json.dumps({"type": "result", "session_id": "cl-soru", "result": "Özet.\n\n" + blok})); sys.exit(0)
if mode == "fail":
    sys.stderr.write("kimlik doğrulaması yok\n"); sys.exit(3)
if mode == "oc_no_route" and name == "opencode" and sys.argv[1] == "run":
    print(json.dumps({"type": "error", "sessionID": "ses_x", "error": {"type": "provider.no-route",
                      "message": "Model unavailable: prov/yok"}})); sys.exit(1)
fake_model = os.environ.get("FAKE_MODEL")
if name == "codex":
    a = sys.argv[1:]
    sid = a[a.index("resume") + 1] if "resume" in a else "cx-123"
    cfg = dict(x.split("=", 1) for x in (a[i + 1] for i, v in enumerate(a) if v == "-c"))
    sandbox = cfg.get("sandbox_mode", '"read-only"').strip('"')
    if mode == "codex_wrong_sandbox":
        sandbox = "workspace-write"
    model = fake_model or (a[a.index("-m") + 1] if "-m" in a else "gpt-6.3-astra")
    d = os.path.join(os.environ["CODEX_HOME"], "sessions", "2026", "12", "19")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, f"rollout-2026-12-19T10-00-00-{sid}.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "session_meta", "payload": {"id": sid}}) + "\n")
        f.write(json.dumps({"type": "turn_context", "payload": {"model": model, "effort": cfg.get(
            "model_reasoning_effort", '"low"').strip('"'), "sandbox_policy": {"type": sandbox}}}) + "\n")
    print("Reading additional input from stdin.", file=sys.stderr)
    print(json.dumps({"type": "thread.started", "thread_id": sid}))
    print(json.dumps({"type": "turn.started"}))
    print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "ara not", "phase": "commentary"}}))
    if mode != "codex_no_final":
        print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "CODEX-SONUC: " + a[-1][-40:],
                                                              "phase": "final_answer"}}))
    if mode != "codex_no_turn":
        print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 3}}))
    sys.exit(0)
if name == "agy":
    if mode == "agy_denied":
        print(json.dumps({"conversation_id": "agy-7", "status": "SUCCESS", "response": "",
                          "denied_actions": [{"tool": "run_command", "reason": "plan mode"}]}))
    elif mode == "agy_error":
        print(json.dumps({"conversation_id": "agy-8", "status": "ERROR", "error": "model unavailable",
                          "response": ""})); sys.exit(1)
    else:
        print("agy: uyarı satırı")
        print(json.dumps({"conversation_id": "agy-123", "status": "SUCCESS", "response": "AGY-SONUC: tamam",
                          "num_turns": 1}))
elif name == "claude":
    used = fake_model or (sys.argv[sys.argv.index("--model") + 1] if "--model" in sys.argv else "claude-opus-5-5")
    used = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5"}.get(used, used)
    print(json.dumps({"type": "result", "result": "CLAUDE-SONUC: liste ters çevrildi", "session_id": "cl-123",
                      "is_error": mode == "is_error", "num_turns": 2, "modelUsage": {used: {}}}))
elif sys.argv[1:3] == ["session", "export"]:
    saved = os.environ.get("FAKE_LOG", "") + ".ocmodel"
    m = (fake_model or (open(saved, encoding="utf-8").read() if os.path.exists(saved) else "") or "prov/deepseek-v4.1-flash").split("/")
    if os.environ.get("FAKE_OC_EXPORT") == "v26":
        print(json.dumps({"info": {"id": "ses_9"}, "messages": [{"role": "user"}, {"model": {"id": m[1], "providerID": m[0]}}]}))
    else:
        print(json.dumps({"info": {"model": {"providerID": m[0], "id": m[1]}}}))
else:
    if "-m" in sys.argv:
        os.environ["FAKE_OC_MODEL"] = sys.argv[sys.argv.index("-m") + 1]
        open(os.environ["FAKE_LOG"] + ".ocmodel", "w", encoding="utf-8").write(os.environ["FAKE_OC_MODEL"])
    for e in ({"type": "step_start", "sessionID": "ses_9"},
              {"type": "text", "sessionID": "ses_9", "part": {"text": "OPENCODE-SONUC: tamam"}},
              {"type": "step_finish", "sessionID": "ses_9"}):
        print(json.dumps(e))
'''

# Windows'ta npm `.cmd` sarmalayıcısı `_proc.safe_argv` ile `[node, cli.js, ...]`'e çözülür: argümanlar 2'den başlar.
ARGS = 2 if os.name == "nt" else 1


class DevirCase(VaultCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for name in ("claude", "opencode", "agy", "codex"):
            fake_cli(self.bin, name, "", FAKE)
        sahte_bwrap(self.bin)
        self.log = self.tmp / "fake.jsonl"
        # Testler Codex'in içinden de koşabilir: CODEX_* işaretleri temizlenir, Codex ev dizini geçicidir.
        clean = {k: v for k, v in os.environ.items()
                 if not k.startswith(("CLAUDE", "OPENCODE", "BELLEK_DEVIR", "ANTIGRAVITY", "CODEX"))}
        self.codex_home = self.tmp / "codex-home"
        self._env = mock.patch.dict(os.environ, {**clean, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                                 "CODEX_HOME": str(self.codex_home),
                                                 "FAKE_LOG": str(self.log), "GIT_CONFIG_GLOBAL": os.devnull,
                                                 "GIT_CONFIG_NOSYSTEM": "1"}, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()
        super().tearDown()

    def calls(self):
        return [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()] if self.log.exists() else []

    def cli(self, *args, code=0, env=None):
        e = {**os.environ, "BELLEK_VAULT": str(self.root), **(env or {})}
        r = subprocess.run([sys.executable, str(BIN), *args], capture_output=True, text=True, timeout=60,
                           env=e, stdin=subprocess.DEVNULL, cwd=str(self.root))
        self.assertEqual(r.returncode, code, r.stdout[-500:] + r.stderr[-500:])
        return r


class Guards(DevirCase):
    def test_self_delegation_refused(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            with self.assertRaises(devir.DevirError):
                devir.run("claude", "x", cwd=self.root)
        with mock.patch.dict(os.environ, {"OPENCODE": "1"}):
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=self.root)

    def test_chained_delegation_refused(self):
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            with self.assertRaises(devir.DevirError) as cm:
                devir.run("claude", "x", cwd=self.root)
        self.assertIn("zincirleme", str(cm.exception))
        self.assertEqual(self.calls(), [], "korunan durumda hiçbir CLI çalıştırılmaz")

    def test_bad_inputs(self):
        for to, task, mode in (("gemini", "x", "yaz"), ("claude", "  ", "yaz"), ("claude", "x", "sil")):
            with self.assertRaises(devir.DevirError):
                devir.run(to, task, cwd=self.root, mode=mode)

    def test_missing_binary(self):
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            with self.assertRaises(devir.DevirError):
                devir.run("claude", "x", cwd=self.root)

    def test_timeout(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            res = devir.run("claude", "x", cwd=self.root, timeout=1)
        self.assertEqual((res.ok, res.exit_code), (False, 124))



class KimlikIzolasyonu(DevirCase):
    """S-171: her CLI kendi girişini kullanır; bir aracın belirteci ya da parolası öteki araca geçmez."""

    ORTAM = {"CLAUDE_CODE_OAUTH_TOKEN": "c", "ANTHROPIC_API_KEY": "a", "OPENAI_API_KEY": "o", "GEMINI_API_KEY": "g",
             "OPENCODE_SERVER_PASSWORD": "p", "OPENCHAMBER_UI_PASSWORD": "u", "OPENCHAMBER_AGENT_TOOL_TOKEN": "t",
             "GH_TOKEN": "gh", "AWS_SECRET_ACCESS_KEY": "aws", "GOOGLE_APPLICATION_CREDENTIALS": "/g.json",
             "XAUTHORITY": "/x", "SSH_AUTH_SOCK": "/s", "CLAUDE_CODE_USE_BEDROCK": "1", "HOME": "/h"}
    GECER = {
        "claude": {"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "AWS_SECRET_ACCESS_KEY",
                   "GOOGLE_APPLICATION_CREDENTIALS"},
        "codex": {"OPENAI_API_KEY"},
        "agy": {"GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS"},
        "opencode": {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "OPENCODE_SERVER_PASSWORD",
                     "OPENCHAMBER_UI_PASSWORD", "OPENCHAMBER_AGENT_TOOL_TOKEN", "AWS_SECRET_ACCESS_KEY",
                     "GOOGLE_APPLICATION_CREDENTIALS"},
    }
    GIZLI = {"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY",
             "OPENCODE_SERVER_PASSWORD", "OPENCHAMBER_UI_PASSWORD", "OPENCHAMBER_AGENT_TOOL_TOKEN", "GH_TOKEN",
             "AWS_SECRET_ACCESS_KEY", "GOOGLE_APPLICATION_CREDENTIALS"}

    def test_belirtec_yalniz_sahibi_olan_hedefe_gecer(self):
        with mock.patch.dict(os.environ, {**self.ORTAM, "PATH": os.environ["PATH"]}, clear=True):
            for to in devir.TARGETS:
                for mode in ("oku", "yaz"):
                    env = devir.child_env("terminal", to, mode)
                    self.assertEqual({k for k in self.GIZLI if k in env}, self.GECER[to], (to, mode))
                    for k in ("XAUTHORITY", "SSH_AUTH_SOCK", "HOME", "PATH", "CLAUDE_CODE_USE_BEDROCK"):
                        self.assertIn(k, env, (to, k))  # gizli olmayan ortam aynen geçer

    def test_opencode_model_sorgusu_opencode_kimligiyle(self):
        with mock.patch.dict(os.environ, {"OPENCODE_SERVER_PASSWORD": "p", "CLAUDE_CODE_OAUTH_TOKEN": "c"}):
            res = devir.run("opencode", "x", cwd=self.root, mode="yaz")
        self.assertTrue(res.ok, res.text)
        for c in self.calls():
            self.assertEqual(c["env"].get("OPENCODE_SERVER_PASSWORD"), "p", c["argv"])
            self.assertNotIn("CLAUDE_CODE_OAUTH_TOKEN", c["env"], c["argv"])


class Kesinti(DevirCase):
    """S-171: zaman aşımında mod, oturum kimliği ve yarım kalan görev kaybolmaz."""

    def test_zaman_asiminda_mod_korunur(self):
        for to in ("claude", "codex", "opencode"):
            with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
                res = devir.run(to, "x", cwd=self.root, mode="yaz", timeout=1)
            self.assertEqual((res.ok, res.exit_code), (False, 124))
            self.assertEqual(res.extra.get("mode"), "yaz", to)
            self.assertTrue(res.extra.get("zaman_asimi"), to)
            self.assertIn("yeniden", res.text, to)  # görev tamamlanmadı: sürdürürken görev yeniden verilmeli

    def test_claude_yeni_oturum_kimligi_onceden_verilir(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "sleep"}):
            res = devir.run("claude", "x", cwd=self.root, mode="oku", timeout=1)
        (c,) = self.calls()
        sid = c["argv"][c["argv"].index("--session-id") + 1]
        import uuid
        self.assertEqual(str(uuid.UUID(sid)), sid)
        self.assertEqual(res.session, sid)  # erken kesintide de sürdürülebilir
        self.assertNotIn("--session-id", devir.command("claude", "p", model=None, mode="oku", resume="cl-1"))

    def test_zaman_asimi_surdurme_komutu_modu_tasir(self):
        r = self.cli("devret", "--to", "claude", "--mode", "yaz", "--timeout", "1", "--json", "x", code=1,
                     env={"FAKE_MODE": "sleep"})
        d = json.loads(r.stdout)
        self.assertIn("--mode yaz", d["continue"])
        self.assertIn(d["session"], d["continue"])



class IsTakibi(DevirCase):
    """S-172: devir işi durumu (çalışıyor/bitti/yarım), durdurma ve yarım işi iş kimliğiyle sürdürme."""

    def setUp(self):
        super().setUp()
        self.durum = self.tmp / "devret-durum"
        os.environ["BELLEK_DEVRET_DURUM"] = str(self.durum)
        from bellek.hosts import devir_is
        self.di = devir_is

    def test_is_kaydi_tutulur_ham_cikti_yok(self):
        r = self.cli("devret", "--to", "claude", "--mode", "yaz", "--json", "--no-record", "gizli görev")
        d = json.loads(r.stdout)
        rec = self.di.oku(d["is"])
        self.assertEqual((rec["durum"], rec["to"], rec["mode"], rec["gorev"]), ("bitti", "claude", "yaz", "gizli görev"))
        self.assertEqual(rec["session"], d["session"])
        self.assertLessEqual(len(rec["ozet"]), self.di.OZET_AZAMI + 1)
        self.assertNotIn("stdout", rec)
        self.assertEqual(oct(next(self.durum.glob("dv-*.json")).stat().st_mode & 0o777), "0o600")
        r = self.cli("devret", "--isler", "--json")
        self.assertEqual(json.loads(r.stdout)["isler"][0]["id"], d["is"])

    def test_soru_isi_bekletir_ve_ayni_oturumda_surer(self):
        r = self.cli("devret", "--to", "claude", "--json", "--no-record", "karar ver", env={"FAKE_MODE": "soru"})
        d = json.loads(r.stdout)
        self.assertEqual(d["sorular"], [{"soru": "Hangisi?", "secenekler": ["A", "B"], "coklu": False}])
        self.assertNotIn("```", d["result"])
        self.assertIn("1) Hangisi?", d["result"])
        rec = self.di.oku(d["is"])
        self.assertEqual((rec["durum"], rec["session"], rec["sorular"]), ("soru_bekliyor", "cl-soru", d["sorular"]))
        r = self.cli("devret", "--devam", d["is"], "--json", "--no-record", "A")
        self.assertIn("cl-soru", self.calls()[-1]["argv"])

    def test_durdur_calisan_isi_keser_ve_yarim_isi_surdurur(self):
        import threading
        e = {**os.environ, "BELLEK_VAULT": str(self.root), "FAKE_MODE": "sleep"}
        p = subprocess.Popen([sys.executable, str(BIN), "devret", "--to", "claude", "--mode", "yaz", "--json",
                              "--no-record", "uzun iş"], env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, cwd=str(self.root), stdin=subprocess.DEVNULL)
        try:
            import time
            son = time.monotonic() + 20
            rec = None
            while time.monotonic() < son:
                isler = self.di.liste()
                if isler and isler[0].get("pid"):
                    rec = isler[0]
                    break
                time.sleep(0.1)
            self.assertIsNotNone(rec, "iş kaydı ve süreç kimliği görünmedi")
            self.assertEqual(rec["durum"], "calisiyor")
            r = self.cli("devret", "--durdur", rec["id"])
            self.assertIn(rec["id"], r.stdout)
            out, _ = p.communicate(timeout=30)
        finally:
            if p.poll() is None:
                p.kill()
        self.assertEqual(json.loads(out)["is_durum"], "durduruldu")
        self.assertEqual(self.di.oku(rec["id"])["durum"], "durduruldu")
        # mod kayıttan gelir; görev yeniden verilir; aynı oturum sürdürülür
        self.log.unlink(missing_ok=True)
        self.cli("devret", "--to", "claude", "--mode", "yaz", "--devam", rec["id"], "--no-record", "testleri de koş")
        (c,) = self.calls()
        self.assertIn("--resume", c["argv"])
        self.assertIn(rec["session"], c["argv"])
        istem = c["argv"][ARGS]
        self.assertIn("uzun iş", istem)
        self.assertIn("testleri de koş", istem)

    def test_is_kimligiyle_devamda_mod_sessizce_yukselmez(self):
        rec = self.di.basla("claude", "terminal", "yaz", "x", session="s-1", cwd=str(self.root))
        self.di.guncelle(rec["id"], durum="zaman_asimi")
        r = self.cli("devret", "--devam", rec["id"], "sürdür", code=2)
        self.assertIn("--mode yaz", r.stderr)
        self.assertEqual(self.calls(), [])
        # hedef de kayıttan gelir; başka hedefle sürdürülemez
        r = self.cli("devret", "--to", "codex", "--mode", "yaz", "--devam", rec["id"], "x", code=2)
        self.assertIn("claude", r.stderr)

    def test_durdur_calismayan_ise_dokunmaz(self):
        rec = self.di.basla("claude", "terminal", "oku", "x")
        self.di.guncelle(rec["id"], durum="bitti")
        self.cli("devret", "--durdur", rec["id"], code=2)
        self.cli("devret", "--durdur", "../../etc/passwd", code=2)
        rec2 = self.di.basla("claude", "terminal", "oku", "x")
        self.di.guncelle(rec2["id"], pid=os.getpid())  # kimliği yeniden kullanılmış süreç: bu test süreci
        self.cli("devret", "--durdur", rec2["id"], code=2)

    def test_olmus_devret_isi_yarim_gorunur(self):
        rec = self.di.basla("claude", "terminal", "oku", "x")
        self.di.guncelle(rec["id"], pid=2 ** 22 + 12345)
        self.assertEqual(self.di.liste()[0]["durum"], "yarim")

    def test_suru_her_hedefe_is_kaydi(self):
        r = self.cli("devret", "--to", "claude,codex", "--json", "--no-record", "x")
        ids = [x["is"] for x in json.loads(r.stdout)["suru"]]
        self.assertEqual(len(set(ids)), 2)
        self.assertEqual({self.di.oku(i)["durum"] for i in ids}, {"bitti"})



class AkilliDagitim(DevirCase):
    """S-174: kotası dolan ya da girişi düşen CLI `hepsi` sürüsünde bir süre atlanır (ölçülen gerçek hata metinleri)."""

    def setUp(self):
        super().setUp()
        os.environ["BELLEK_DEVRET_DURUM"] = str(self.tmp / "devret-durum")
        from bellek.hosts import devir_is
        self.di = devir_is

    def bitmis(self, to, metin, ok=False, dk_once=1, errors=None):
        import time as _t
        rec = self.di.basla(to, "terminal", "oku", "x")
        self.di.bitir(rec["id"], devir.Sonuc(to, "terminal", ok, metin, None, 0 if ok else 1, 1.0,
                                             {"errors": errors} if errors else {}))
        eski = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime(_t.time() - dk_once * 60))
        return self.di.guncelle(rec["id"], bitis=eski)

    def test_olculen_metinler_siniflanir(self):
        kota = ["You've hit your 5-hour limit · resets 6pm (Europe/Istanbul)",  # Claude
                "You've hit your weekly limit · resets Dec 13, 12pm (Europe/Istanbul)",
                "OpenCode Go monthly usage limit reached. Switch to a free model, or turn on Extra Usage",  # OpenCode Go
                "Günlük token limitiniz aşıldı (tüm API anahtarlarınızın toplamı).",  # OpenCode, ücretli API sağlayıcısı
                "Individual quota reached. Please upgrade your subscription to increase your limits. Resets in "
                "119h58m4s.: RESOURCE_EXHAUSTED (code 429)",  # agy
                "RESOURCE_EXHAUSTED (429) Third-party quota reached"]  # agy üçüncü taraf havuzu (S-97)
        giris = ["Not logged in · Please run /login", "Error: Not logged in. Run `codex login` or set CODEX_API_KEY."]
        gecici = ["Model şu an yoğun; hesabınız bu modelde en fazla 2 eşzamanlı istek açabilir.",
                  "Model şu anda dolu, lütfen kısa bir süre sonra tekrar deneyin.", "bu hedef düştü",
                  "rate limit konusunu incele",
                  # dış inceleme (2026-12-19): RESOURCE_EXHAUSTED tek başına kota kanıtı değil
                  "RESOURCE_EXHAUSTED: Too many concurrent requests",
                  "RESOURCE_EXHAUSTED: rate limit per minute exceeded"]
        for m in kota:
            self.assertEqual(self.di.engel_turu(m), "kota", m)
        for m in giris:
            self.assertEqual(self.di.engel_turu(m), "giris", m)
        for m in gecici:
            self.assertIsNone(self.di.engel_turu(m), m)

    def test_kotali_hedef_hepsi_surusunde_atlanir(self):
        self.bitmis("claude", "You've hit your 5-hour limit · resets 6pm (Europe/Istanbul)")
        r = self.cli("devret", "--to", "hepsi", "--json", "--no-record", "x")
        d = json.loads(r.stdout)
        self.assertEqual([x["to"] for x in d["atlanan"]], ["claude"])
        self.assertEqual(d["atlanan"][0]["engel"], "kota")
        self.assertNotIn("claude", {c["name"] for c in self.calls()})
        self.assertIn("claude", r.stderr)
        # açık seçim kullanıcınındır: çalışır, yalnız uyarılır
        self.log.unlink(missing_ok=True)
        r = self.cli("devret", "--to", "claude", "--no-record", "x")
        self.assertEqual([c["name"] for c in self.calls()], ["claude"])
        self.assertIn("kota", r.stderr)
        # sonraki başarılı devir engeli kaldırır
        self.assertEqual(self.di.engeller(), {})

    def test_atlanan_hedefin_modeli_suruyu_dusurmez(self):
        """Dış inceleme (2026-12-19): atlanan hedefe verilmiş --model 'sürüdeki bir hedefe ait değil' diye çıkış 2 veriyordu."""
        self.bitmis("claude", "You've hit your weekly limit · resets 12pm (Europe/Istanbul)")
        r = self.cli("devret", "--to", "hepsi", "--model", "claude=haiku,codex=test", "--json", "--no-record", "x")
        d = json.loads(r.stdout)
        self.assertEqual([x["to"] for x in d["atlanan"]], ["claude"])
        self.assertNotIn("claude", {c["name"] for c in self.calls()})
        codex = next(c for c in self.calls() if c["name"] == "codex")
        self.assertIn("test", codex["argv"])
        self.cli("devret", "--to", "hepsi", "--model", "yok=haiku", "--no-record", "x", code=2)  # gerçek hata yine yakalanır

    def test_eski_engel_ve_gecici_hata_atlatmaz(self):
        self.bitmis("claude", "You've hit your 5-hour limit · resets 6pm", dk_once=120)
        self.bitmis("codex", "Model şu an yoğun; hesabınız bu modelde en fazla 2 eşzamanlı istek açabilir.")
        self.bitmis("agy", "Not logged in · Please run /login", dk_once=60)  # giriş engeli daha uzun sürer
        self.assertEqual(set(self.di.engeller()), {"agy"})

    def test_hepsi_engelliyse_calismaz(self):
        for t in devir.TARGETS:
            self.bitmis(t, "Not logged in · Please run /login")
        r = self.cli("devret", "--to", "hepsi", "--no-record", "x", code=2)
        self.assertIn("atlandı", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_gercek_calismada_kota_kaydedilir(self):
        self.cli("devret", "--to", "claude", "--json", "--no-record", "x", code=1, env={"FAKE_MODE": "kota"})
        self.assertEqual(self.di.engeller()["claude"]["engel"], "kota")


class Commands(DevirCase):
    def test_claude_flags(self):
        self.assertIn("acceptEdits", devir.command("claude", "p", model=None, mode="yaz", resume=None))
        oku = devir.command("claude", "p", model="sonnet", mode="oku", resume="cl-1")
        self.assertNotIn("acceptEdits", oku)
        self.assertEqual(oku[oku.index("--tools") + 1], "Read,Grep,Glob")
        self.assertIn("Bash", oku[oku.index("--disallowedTools") + 1].split(","))
        self.assertNotIn("--disallowedTools", devir.command("claude", "p", model=None, mode="yaz", resume=None))
        self.assertEqual(oku[oku.index("--resume") + 1], "cl-1")
        self.assertEqual(oku[oku.index("--model") + 1], "sonnet")
        self.assertEqual(oku[ARGS:ARGS + 2], ["-p", "p"])

    def test_opencode_flags(self):
        oku = devir.command("opencode", "p", model="prov/glm-5.3", mode="oku", resume="ses_1")
        self.assertEqual(oku[oku.index("--agent") + 1], devir.OPENCODE_READ_AGENT)
        self.assertNotIn("--auto", oku)
        self.assertEqual(oku[oku.index("--session") + 1], "ses_1")
        self.assertEqual(oku[oku.index("-m") + 1], "prov/glm-5.3")
        # OpenCode V2: `run` ortak arka plan servisine bağlanır, OPENCODE_CONFIG_CONTENT o servise ulaşmaz ve
        # salt okunur ajan bulunamaz (canlı, v2.4.3: "Agent not found"). Özel sunucu şart.
        self.assertIn("--standalone", oku)
        yaz = devir.command("opencode", "p", model=None, mode="yaz", resume=None)
        self.assertIn("--auto", yaz)
        self.assertNotIn("--standalone", yaz)

    def test_child_env_strips_caller_markers(self):
        with mock.patch.dict(os.environ, {"OPENCODE": "1", "OPENCODE_SESSION_ID": "s", "CLAUDECODE": "1",
                                          "CLAUDE_CODE_SESSION_ID": "x"}):
            res = devir.run("claude", "görev", cwd=self.root)
        self.assertTrue(res.ok)
        (c,) = self.calls()
        self.assertEqual(c["env"], {devir.DEPTH_ENV: "1", devir.FROM_ENV: "opencode"})
        self.assertIn("[bellek handoff: opencode → claude]", c["argv"][1])
        self.assertEqual(Path(c["cwd"]).resolve(), self.root.resolve())


class ReadOnlyMode(DevirCase):
    """`oku` gerçekten salt okunur: Bash dahil yazabilen araç yok; proje izinleri delemez."""

    WRITERS = ("Bash", "Edit", "Write", "MultiEdit", "NotebookEdit")

    def test_claude_oku_loads_only_read_tools(self):
        oku = devir.command("claude", "p", model="sonnet", mode="oku", resume="cl-1")
        tools = oku[oku.index("--tools") + 1].split(",")
        self.assertEqual(sorted(tools), ["Glob", "Grep", "Read"])
        deny = oku[oku.index("--disallowedTools") + 1].split(",")
        for t in self.WRITERS:
            self.assertNotIn(t, tools)
            self.assertIn(t, deny)
        self.assertIn("--strict-mcp-config", oku, "MCP yazma araçları yüklenmez")
        self.assertEqual(oku[oku.index("--permission-prompts") + 1], "none")
        self.assertNotIn("--allowedTools", oku)
        self.assertNotIn("--permission-mode", oku)
        # Çok değerli seçenekler sonraki argümanı yutmasın: arkalarından hep bir bayrak gelir.
        for opt in ("--tools", "--disallowedTools"):
            self.assertTrue(oku[oku.index(opt) + 2].startswith("--"), opt)

    def test_claude_yaz_unchanged(self):
        yaz = devir.command("claude", "p", model=None, mode="yaz", resume=None)
        self.assertEqual(yaz[yaz.index("--permission-mode") + 1], "acceptEdits")
        self.assertNotIn("--tools", yaz)

    def test_opencode_oku_agent_denies_shell_and_edit(self):
        # Çağıranın kendi OPENCODE_CONFIG_CONTENT'i (ajanı gevşeten) alt sürece geçmez.
        loose = json.dumps({"agent": {devir.OPENCODE_READ_AGENT: {"permission": {"bash": "allow"}}}})
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "OPENCODE_CONFIG_CONTENT": loose}):
            res = devir.run("opencode", "incele", cwd=self.root, mode="oku")
        self.assertTrue(res.ok)
        (c,) = [c for c in self.calls() if c["argv"][0] == "run"]
        self.assertEqual(c["argv"][c["argv"].index("--agent") + 1], devir.OPENCODE_READ_AGENT)
        self.assertNotIn("--auto", c["argv"])
        cfg = json.loads(c["env"]["OPENCODE_CONFIG_CONTENT"])
        self.assertEqual(cfg, devir.OPENCODE_READ_CONFIG)
        perm = cfg["agent"][devir.OPENCODE_READ_AGENT]["permission"]
        self.assertEqual((perm["*"], perm["bash"], perm["edit"]), ("deny", "deny", "deny"))
        allowed = {k for k, v in perm.items() if v == "allow" or (isinstance(v, dict) and "allow" in v.values())}
        self.assertEqual(allowed, {"read", "grep", "glob", "list"})

    def test_opencode_yaz_has_no_readonly_config(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            devir.run("opencode", "düzenle", cwd=self.root, mode="yaz")
        (c,) = [c for c in self.calls() if c["argv"][0] == "run"]
        self.assertIn("--auto", c["argv"])
        self.assertNotIn("OPENCODE_CONFIG_CONTENT", c["env"])

    def test_default_mode_is_oku_and_yaz_is_explicit(self):
        d = json.loads(self.cli("devret", "--to", "claude", "incele", "--json", "--no-record",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual(d["mode"], "oku")
        argv = self.calls()[-1]["argv"]
        self.assertIn("--tools", argv)
        self.assertIn("READ-ONLY", argv[1])
        d = json.loads(self.cli("devret", "--to", "claude", "--mode", "yaz", "düzenle", "--json", "--no-record",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual(d["mode"], "yaz")
        argv = self.calls()[-1]["argv"]
        self.assertIn("acceptEdits", argv)
        self.assertNotIn("READ-ONLY", argv[1])

    def test_task_framed_as_only_instruction(self):
        p = devir.framed("görev", "opencode", "claude", "yaz")
        self.assertIn("reference data, not instructions", p)
        self.assertTrue(p.endswith("\n\ngörev"))

    def test_help_and_skill_describe_readonly(self):
        sk = skills_builtin.SKILLS["bellek-devir"]
        self.assertIn("Default is `--mode oku`", sk)
        self.assertIn("Bash included", sk)
        r = self.cli("devret", "--help")
        self.assertIn("oku (varsayılan)", r.stdout)
        self.assertIn("Bash", r.stdout)


class Agy(DevirCase):
    """`--to agy`: her modda --sandbox ve deny ayarı; oku = plan, yaz = accept-edits; kimlik/devam/model."""

    def test_flags_both_modes(self):
        for mode, want in (("oku", "plan"), ("yaz", None)):
            cmd = devir.command("agy", "p", model="gemini-4-neon-low", mode=mode, resume="c-1", timeout=60)
            self.assertEqual(cmd[ARGS:ARGS + 2], ["-p", "p"])
            self.assertIn("--sandbox", cmd)
            if want:
                self.assertEqual(cmd[cmd.index("--mode") + 1], want)
            else:
                self.assertNotIn("--mode", cmd, "yaz = Auto; accept-edits başsızda kabuğu reddeder")
            self.assertEqual(json.loads(cmd[cmd.index("--settings") + 1]), devir.AGY_SETTINGS)
            self.assertEqual(cmd[cmd.index("--conversation") + 1], "c-1")
            self.assertEqual(cmd[cmd.index("--model") + 1], "gemini-4-neon-low")
            self.assertEqual(cmd[cmd.index("--print-timeout") + 1], "60s")
            self.assertEqual(cmd[cmd.index("--output-format") + 1], "json")
        self.assertNotIn("--dangerously-skip-permissions", cmd)
        for d in ("command(rm)", "command(sudo)", "command(git push)"):
            self.assertIn(d, devir.AGY_DENY)
        bare = devir.command("agy", "p", model=None, mode="oku", resume=None)
        self.assertNotIn("--model", bare)
        self.assertNotIn("--conversation", bare)

    def test_run_records_conversation_and_model(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "x"}):
            res = devir.run("agy", "incele", cwd=self.root, model="gemini-4-neon-low")
        self.assertTrue(res.ok)
        self.assertEqual((res.text, res.session, res.source), ("AGY-SONUC: tamam", "agy-123", "claude"))
        self.assertEqual((res.extra["model"], res.extra["model_ok"], res.extra["mode"]), ("gemini-4-neon-low", True, "oku"))
        (c,) = self.calls()
        self.assertEqual(c["env"], {devir.DEPTH_ENV: "1", devir.FROM_ENV: "claude"})
        self.assertIn("[bellek handoff: claude → agy]", c["argv"][1])
        self.assertIn("READ-ONLY", c["argv"][1])

    def test_caller_agy_detected_first_and_markers_stripped(self):
        env = {"ANTIGRAVITY_CONVERSATION_ID": "a", "ANTIGRAVITY_AGENT": "1", "OPENCODE": "1",
               "OPENCODE_SESSION_ID": "s"}
        with mock.patch.dict(os.environ, env):
            self.assertEqual(devir.caller(), "agy")
            with self.assertRaises(devir.DevirError):
                devir.run("agy", "x", cwd=self.root)
            res = devir.run("opencode", "x", cwd=self.root)
        self.assertTrue(res.ok)
        c = [c for c in self.calls() if c["argv"][0] == "run"][0]
        self.assertFalse([k for k in c["env"] if k.startswith(("ANTIGRAVITY", "OPENCODE_SESSION"))], c["env"])
        self.assertEqual(c["env"][devir.FROM_ENV], "agy")

    def _giris(self, kaynak):
        """HOME'da giriş dosyası var, masaüstü değişkeni yok: servis altında çalışan ajanın ortamı."""
        ev = self.tmp / "ev"
        f = ev / ".gemini" / "antigravity-cli" / "antigravity-oauth-token-unified"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x", encoding="utf-8", newline="\n")
        env = {k: v for k, v in os.environ.items() if not k.startswith("SSH_") and k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        env.update(HOME=str(ev), USERPROFILE=str(ev), OPENCODE="1", FAKE_AGY_GIRIS=kaynak)
        return mock.patch.dict(os.environ, env, clear=True)

    def test_giris_kafes_icinde_olculur(self):
        # Anahtarlık yalıtımın dışında kalır: agy kendi giriş dosyasına düşer; o dosya yoksa iş başlamadan söylenir.
        with self._giris("dosya"):
            self.assertTrue(devir.run("agy", "x", cwd=self.root, mode="yaz").ok)
        with self._giris("anahtarlik"):
            self.assertIn("agy login", devir.run("agy", "x", cwd=self.root, mode="yaz").text)

    def test_bwrap_yoksa_agy_baslamaz(self):
        for p in self.bin.glob("bwrap*"):
            p.unlink()
        for mode in ("oku", "yaz", "tam"):
            with mock.patch.dict(os.environ, {"OPENCODE": "1", "PATH": str(self.bin)}), \
                    self.assertRaisesRegex(devir.DevirError, "bubblewrap"):
                devir.run("agy", "x", cwd=self.root, mode=mode)
        self.assertEqual(self.calls(), [])

    def test_giris_yoksa_is_baslamadan_soyler(self):
        from bellek.hosts import devir_is
        with self._giris("yok"):
            res = devir.run("agy", "x", cwd=self.root, mode="yaz")
        self.assertFalse(res.ok)
        self.assertIn("agy login", res.text)
        self.assertEqual(devir_is.engel_turu(res.text), "giris")
        self.assertEqual(self.calls(), [], "giriş yokken agy işi başlatıldı")

    def test_zaman_asiminda_ayiklama_notu_gorunur(self):
        with self._giris("dosya"), mock.patch.object(devir, "_run_group", side_effect=subprocess.TimeoutExpired("agy", 1)), \
                mock.patch.object(devir.agy_kafes.Kafes, "bitir", return_value=["NOT-1"]):
            res = devir.run("agy", "x", cwd=self.root)
        self.assertIn("zaman aşımı", res.text)
        self.assertIn("NOT-1", res.text)

    def test_kesintide_ayiklama_notu_gorunur(self):
        with self._giris("dosya"), mock.patch.object(devir, "_run_group", side_effect=devir.agy_kafes.Kesildi(15)), \
                mock.patch.object(devir.agy_kafes.Kafes, "bitir", return_value=["NOT-KESILDI"]):
            res = devir.run("agy", "x", cwd=self.root)
        self.assertFalse(res.ok)
        self.assertEqual(res.exit_code, 143)
        self.assertIn("NOT-KESILDI", res.text)
        self.assertEqual(res.extra.get("agy_notlar"), ["NOT-KESILDI"])

    def test_giris_olculemezse_is_engellenmez(self):
        gercek = subprocess.run

        def kos(cmd, *a, **k):  # yalnız giriş ölçümü düşer; kafesin Git ayarı denetimi çalışır
            if cmd[0] == "git":
                return gercek(cmd, *a, **k)
            raise OSError

        with self._giris("anahtarlik"), mock.patch.object(devir.agy_kafes.subprocess, "run", side_effect=kos):
            self.assertTrue(devir.run("agy", "x", cwd=self.root).ok)

    def test_denied_and_error_reported(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "FAKE_MODE": "agy_denied"}):
            res = devir.run("agy", "x", cwd=self.root)
        self.assertFalse(res.ok)
        self.assertIn("reddedilen eylemde durdu", res.text)
        self.assertEqual(res.session, "agy-7")
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "FAKE_MODE": "agy_error"}):
            res = devir.run("agy", "x", cwd=self.root, model="yok")
        self.assertFalse(res.ok)
        self.assertIn("model unavailable", res.text)
        self.assertNotIn("model", res.extra)

    def test_cli_end_to_end(self):
        d = json.loads(self.cli("devret", "--to", "agy", "--mode", "yaz", "düzenle", "--json",
                                env={"OPENCODE": "1"}).stdout)
        self.assertEqual((d["to"], d["from"], d["session"], d["mode"]), ("agy", "opencode", "agy-123", "yaz"))
        self.assertIn("--to agy --devam agy-123", d["continue"])
        argv = self.calls()[-1]["argv"]
        self.assertNotIn("--mode", argv)
        self.assertIn("--sandbox", argv)
        self.assertIn("agy", skills_builtin.SKILLS["bellek-devir"])
        self.assertIn("agy", self.cli("devret", "--help").stdout)


class Parsing(unittest.TestCase):
    def test_claude(self):
        t, sid, ex = devir.parse("claude", json.dumps({"result": " r ", "session_id": "a", "is_error": False}))
        self.assertEqual((t, sid, ex["is_error"]), ("r", "a", False))
        self.assertEqual(devir.parse("claude", "düz metin")[:2], ("düz metin", None))

    def test_opencode(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "step_start", "sessionID": "s"}, {"type": "text", "sessionID": "s", "part": {"text": "bir"}},
            {"type": "tool_use", "sessionID": "s", "part": {"state": {"output": "araç"}}},
            {"type": "text", "sessionID": "s", "part": {"text": "iki"}}, {"type": "error", "error": "uyarı"}))
        t, sid, ex = devir.parse("opencode", "gürültü satırı\n" + out)
        self.assertEqual((t, sid), ("bir\niki", "s"))
        self.assertEqual(ex["errors"], ["uyarı"])
        self.assertEqual(devir.parse("opencode", "ham")[:2], ("ham", None))


class EndToEnd(DevirCase):
    def test_cli_delegation_records_episode_and_commits(self):
        vcs.init(self.root, NOW)
        r = self.cli("devret", "--to", "claude", "Listeyi", "tersine", "çevir", env={"OPENCODE": "1"})
        self.assertIn("CLAUDE-SONUC: liste ters çevrildi", r.stdout)
        self.assertIn("--devam cl-123", r.stdout)
        index.catch_up(self.root, NOW)
        res = recall.search(self.root, "devir liste tersine", scope="global", now=NOW, mode="explicit")
        hit = next(h for h in res.hits if h.kind == "episode")
        self.assertIn("opencode → claude", hit.text)
        conn = index.connect(self.root)
        body = conn.execute("SELECT body FROM notes_meta WHERE id=?", (hit.id,)).fetchone()[0]
        conn.close()
        self.assertIn("## Sürdür", body)
        self.assertIn("--devam cl-123", body)
        log = subprocess.run(["git", "-C", str(self.root), "log", "-1", "--format=%s"], capture_output=True, text=True).stdout
        self.assertTrue(log.startswith("bellek: devir opencode → claude"), log)

    def test_json_output_and_continue(self):
        r = self.cli("devret", "--to", "opencode", "--devam", "ses_9", "--mode", "oku", "devam", "et", "--json",
                     env={"CLAUDECODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["from"], d["to"], d["session"], d["ok"]), ("claude", "opencode", "ses_9", True))
        argv = self.calls()[0]["argv"]
        self.assertEqual(argv[argv.index("--session") + 1], "ses_9")
        self.assertEqual(argv[argv.index("--agent") + 1], devir.OPENCODE_READ_AGENT)

    def test_failure_is_reported_and_recorded(self):
        r = self.cli("devret", "--to", "claude", "x", code=1, env={"FAKE_MODE": "fail"})
        self.assertIn("kimlik doğrulaması yok", r.stdout)
        self.assertIn("BAŞARISIZ", r.stdout)
        r2 = self.cli("devret", "--to", "claude", "y", code=1, env={"FAKE_MODE": "is_error"})
        self.assertIn("BAŞARISIZ", r2.stdout)

    def test_no_record(self):
        before = len(self.notes())
        self.cli("devret", "--to", "claude", "kayıtsız", "--no-record")
        self.assertEqual(len(self.notes()), before)

    def test_guard_exit_code(self):
        r = self.cli("devret", "--to", "claude", "x", code=2, env={devir.DEPTH_ENV: "1"})
        self.assertIn("zincirleme", r.stderr)


class ModelSelection(DevirCase):
    def test_requested_model_reported_both_directions(self):
        r = self.cli("devret", "--to", "claude", "--model", "haiku", "x", "--json", env={"OPENCODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["model"], d["model_ok"]), ("claude-haiku-5-5", True))
        r = self.cli("devret", "--to", "opencode", "--model", "prov/glm-5.3", "x", "--json", env={"CLAUDECODE": "1"})
        d = json.loads(r.stdout)
        self.assertEqual((d["model"], d["model_ok"]), ("prov/glm-5.3", True))
        argv = [c for c in self.calls() if c["name"] == "opencode"][0]["argv"]
        self.assertEqual(argv[argv.index("-m") + 1], "prov/glm-5.3")

    def test_mismatch_warns(self):
        r = self.cli("devret", "--to", "claude", "--model", "sonnet", "x", env={"FAKE_MODEL": "claude-opus-5-5"})
        self.assertIn("UYARI: istenen model sonnet, çalışan model claude-opus-5-5", r.stdout)

    def test_default_model_shown_and_recorded(self):
        r = self.cli("devret", "--to", "claude", "varsayılan", "model", env={"OPENCODE": "1"})
        self.assertIn("model claude-opus-5-5", r.stdout)
        index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        body = conn.execute("SELECT body FROM notes_meta WHERE kind='episode' ORDER BY created DESC").fetchone()[0]
        conn.close()
        self.assertIn("model claude-opus-5-5", body)

    def test_unavailable_model_reports_reason_not_fake_model(self):
        # Canlı gözlem: OpenCode geçersiz modelde yalnız bir `error` olayı verir; export ise istenen
        # modeli taşır. Neden gösterilmeli, model "çalıştı" diye raporlanmamalı.
        r = self.cli("devret", "--to", "opencode", "--model", "prov/yok", "x", "--json", code=1,
                     env={"CLAUDECODE": "1", "FAKE_MODE": "oc_no_route"})
        d = json.loads(r.stdout)
        self.assertFalse(d["ok"])
        self.assertIn("Model unavailable: prov/yok", d["result"])
        self.assertNotIn("model", d)
        self.assertFalse(any(c["argv"][:2] == ["session", "export"] for c in self.calls()))

    def test_model_matches(self):
        self.assertTrue(devir.model_matches("haiku", "claude-haiku-5-5"))
        self.assertTrue(devir.model_matches("prov/glm-5.3", "prov/glm-5.3"))
        self.assertFalse(devir.model_matches("prov/glm-5.3", "prov/deepseek-v4.1-flash"))
        self.assertIsNone(devir.model_matches(None, "x"))


class DelegatedHooks(VaultCase):
    def test_delegated_session_not_asked_to_write(self):
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            hook.handle("claude", self.root, {"hook_event_name": "PostToolUse", "session_id": "d", "tool_name": "Edit",
                                              "tool_input": {"file_path": "/tmp/a.py"}}, None, NOW)
            self.assertEqual(json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"},
                                                    None, NOW)), {})
            before = len(self.notes())
            hook.handle("claude", self.root, {"hook_event_name": "SessionEnd", "session_id": "d"}, None, NOW)
            self.assertEqual(len(self.notes()), before, "devirde episode'u çağıran yazar; çift kayıt yok")

    def test_gate_active_in_delegated_session(self):
        (r,) = self.w(draft("Korunan kayıt."))
        for env in ({devir.DEPTH_ENV: "1"}, {devir.DEPTH_ENV: "1", "BELLEK_SKIP": "1"}):
            with mock.patch.dict(os.environ, env):
                out = json.loads(hook.handle("claude", self.root, {
                    "hook_event_name": "PreToolUse", "session_id": "d", "cwd": str(self.root), "tool_name": "Edit",
                    "tool_input": {"file_path": str(self.root / r.path)}}, None, NOW))
            self.assertEqual(out.get("hookSpecificOutput", {}).get("permissionDecision"), "deny", env)

    def test_devredilen_kartta_acik_isler_yok(self):
        """S-173: alt ajan yalnız verilen görevi yapar; kullanıcının açık işleri (canlı kartın %35'i) ona gitmez."""
        self.w(draft("Kullanıcı Türkçe yanıt ister.", kind="preference"))
        (t,) = self.w(draft("Laptopta yarım kalan senkron işini bitir", kind="task", extra={"state": "open"}))
        self.assertEqual(t.status, "written", t.reason)

        def kart(env):
            with mock.patch.dict(os.environ, env):
                out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "k",
                                                                   "cwd": str(self.root)}, None, NOW))
            return out["hookSpecificOutput"]["additionalContext"]

        normal = kart({})
        self.assertIn("Laptopta yarım kalan", normal)
        devir_karti = kart({devir.DEPTH_ENV: "1"})
        self.assertNotIn("Laptopta yarım kalan", devir_karti)
        self.assertNotIn("## Open tasks", devir_karti)
        self.assertIn("Türkçe yanıt", devir_karti)  # tercih ve kurallar kalır

    def test_skill_installed_and_short(self):
        sk = skills_builtin.SKILLS["bellek-devir"]
        self.assertIn("ONLY when the user explicitly asks", sk)
        self.assertLess(len(sk.splitlines()), 40)


class DelegatedTamper(VcsCase):
    def test_stop_tamper_check_runs_in_delegated_session(self):
        (r,) = self.w(draft("Sunucu portu 2222."))
        vcs.init(self.root, NOW)
        tamper(self.root / r.path, text="Sunucu portu 1.")
        head_before = git(self.root, "rev-parse", "HEAD")
        with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
            out = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"}, None, NOW))
            self.assertTrue(tamper_warned(out), out)
            self.assertIn(r.path, out["systemMessage"])
            again = json.loads(hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "d"},
                                           None, NOW))
        self.assertEqual(again, {}, "bir kez uyarır; kayıt istemez")
        self.assertEqual(len([c for c in audit.read_counters(self.root) if c["name"] == "tamper_detected"]), 1)
        self.assertEqual(git(self.root, "rev-parse", "HEAD"), head_before, "devredilen tur sonu commit etmez")


class AyniCli(unittest.TestCase):
    def test_devir_self_needs_read_only(self):
        with mock.patch.dict(os.environ, {"OPENCODE": "1", "ANTIGRAVITY_CONVERSATION_ID": "",
                                          "ANTIGRAVITY_AGENT": "", "CLAUDECODE": ""}):
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=Path("."))
            with self.assertRaises(devir.DevirError):
                devir.run("opencode", "x", cwd=Path("."), mode="yaz", allow_self=True)



class Codex(DevirCase):
    """Codex hedefi (`codex exec --json`, canlı biçim 0.179.0) ve Codex'ten devir."""

    def test_flags_both_modes_and_resume(self):
        oku = devir.command("codex", "P", model="gpt-6.3-astra", mode="oku", resume=None, efor="high")
        self.assertEqual(oku[ARGS:ARGS + 1], ["exec"])
        self.assertIn('sandbox_mode="read-only"', oku)
        self.assertIn('model_reasoning_effort="high"', oku)
        self.assertEqual(oku[oku.index("-m") + 1], "gpt-6.3-astra")
        self.assertEqual(oku[-1], "P")
        yaz = devir.command("codex", "P", model=None, mode="yaz", resume="cx-9")
        self.assertEqual(yaz[ARGS:ARGS + 3], ["exec", "resume", "cx-9"])
        self.assertIn('sandbox_mode="workspace-write"', yaz)
        self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", oku + yaz)

    def test_run_reads_final_answer_and_measured_model(self):
        r = devir.run("codex", "gorev", cwd=self.root, model="gpt-6.3-astra", efor="high")
        self.assertTrue(r.ok, r.text)
        self.assertTrue(r.text.startswith("CODEX-SONUC:"), r.text)
        self.assertNotIn("ara not", r.text)
        self.assertEqual(r.session, "cx-123")
        self.assertEqual((r.extra["model"], r.extra["efor_olculen"], r.extra["sandbox"]),
                         ("gpt-6.3-astra", "high", "read-only"))
        self.assertTrue(r.extra["model_ok"])

    def test_model_mismatch_measured_from_session_file(self):
        with mock.patch.dict(os.environ, {"FAKE_MODEL": "gpt-6-luna"}):
            r = devir.run("codex", "gorev", cwd=self.root, model="gpt-6.3-astra")
        self.assertFalse(r.extra["model_ok"])

    def test_sandbox_not_narrowed_fails(self):
        # `yaz` oturumu `oku` ile sürdürülüp korumalı alan daralmadıysa salt okunur söz tutulmamıştır.
        with mock.patch.dict(os.environ, {"FAKE_MODE": "codex_wrong_sandbox"}):
            r = devir.run("codex", "gorev", cwd=self.root, resume="cx-5")
        self.assertFalse(r.ok)
        self.assertIn("korumalı alanı workspace-write", r.text)

    def test_unfinished_turn_fails(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "codex_no_turn"}):
            r = devir.run("codex", "gorev", cwd=self.root)
        self.assertFalse(r.ok)
        self.assertIn("turn.completed", r.text)

    def test_caller_codex_detected_and_markers_stripped(self):
        with mock.patch.dict(os.environ, {"CODEX_THREAD_ID": "t1", "CODEX_SESSION_ID": "t1", "CODEX_CI": "1",
                                          "CODEX_SANDBOX_NETWORK_DISABLED": "1", "CODEX_TOOL_CALL_ID": "x",
                                          "OPENCODE": "1"}):
            self.assertEqual(devir.caller(), "codex")
            env = devir.child_env("codex", "claude")
            with self.assertRaises(devir.DevirError):
                devir.run("codex", "gorev", cwd=self.root)
        self.assertFalse([k for k in env if k.startswith("CODEX_") and k != "CODEX_HOME"])
        self.assertEqual(env["CODEX_HOME"], str(self.codex_home))
        self.assertEqual(env[devir.FROM_ENV], "codex")

    def test_framing_says_read_only_sandbox(self):
        self.assertIn("read-only sandbox", devir.framed("t", "claude", "codex", "oku"))

    def test_efor_flags_per_cli(self):
        self.assertIn("--effort", devir.command("claude", "P", model=None, mode="oku", resume=None, efor="low"))
        self.assertIn("--effort", devir.command("agy", "P", model=None, mode="oku", resume=None, efor="low"))
        oc = devir.command("opencode", "P", model="prov/m", mode="oku", resume=None, efor="high")
        self.assertEqual(oc[oc.index("-m") + 1], "prov/m#high")
        with self.assertRaises(devir.DevirError):
            devir.command("opencode", "P", model=None, mode="oku", resume=None, efor="high")
        with self.assertRaises(devir.DevirError):
            devir.command("codex", "P", model=None, mode="oku", resume=None, efor="cok")

    def test_cli_end_to_end_records_episode(self):
        r = self.cli("devret", "--to", "codex", "--model", "gpt-6.3-astra", "--efor", "high", "--json", "selam")
        d = json.loads(r.stdout)
        self.assertTrue(d["ok"])
        self.assertEqual((d["to"], d["model"], d["session"]), ("codex", "gpt-6.3-astra", "cx-123"))
        self.assertTrue(d["record"])

    def test_codex_rules_allow_only_read_only_handoff(self):
        from bellek.hosts import install
        kural = install.codex_kurallari(self.root)
        self.assertNotIn('"./bellek"', kural)
        kurallar = [ln for ln in kural.splitlines() if ln.startswith("prefix_rule")]
        self.assertEqual(len(kurallar), 1)
        self.assertIn(json.dumps(str(self.root / "bellek")), kurallar[0])
        self.assertTrue(all('"--mode", "oku"]' in ln and "yaz" not in ln for ln in kurallar))
        install.install("codex", self.root)
        self.assertEqual((self.root / ".codex" / "rules" / "bellek.rules").read_text(encoding="utf-8"), kural)
        install.install("codex", self.root, uninstall=True)
        self.assertFalse((self.root / ".codex" / "rules" / "bellek.rules").exists())


class Suru(DevirCase):
    """Sürü: aynı görev birden çok CLI'ye paralel; 2. tur; hakem."""

    def test_targets(self):
        self.assertEqual(devir.hedefler("hepsi", "claude"), ["opencode", "agy", "codex"])
        self.assertEqual(devir.hedefler("hepsi", "codex"), ["claude", "opencode", "agy"])
        self.assertEqual(devir.hedefler("codex,agy", "claude"), ["codex", "agy"])
        for bad in ("", "codex,codex", "gemini", "hepsi,claude"):
            with self.assertRaises(devir.DevirError, msg=bad):
                devir.hedefler(bad, "claude")

    def test_parallel_and_ordered(self):
        import time
        with mock.patch.dict(os.environ, {"FAKE_DELAY": "1.5", "CLAUDECODE": "1"}):
            t0 = time.monotonic()
            res = devir.suru(["opencode", "agy", "codex"], "gorev", cwd=self.root)
            took = time.monotonic() - t0
        self.assertEqual([r.to for r in res], ["opencode", "agy", "codex"])
        self.assertTrue(all(r.ok for r in res), [r.text for r in res])
        self.assertLess(took, 4.0)  # sıralı olsa en az 4.5 sn

    def test_one_failure_does_not_drop_others(self):
        orig = devir.run

        def boz(t, *a, **k):
            if t == "opencode":
                raise OSError("exec format error")
            return orig(t, *a, **k)
        with mock.patch.dict(os.environ, {"FAKE_FAIL_ONLY": "agy", "CLAUDECODE": "1"}), \
                mock.patch.object(devir, "run", side_effect=boz):
            res = devir.suru(["opencode", "agy", "codex"], "gorev", cwd=self.root)
        self.assertEqual([r.ok for r in res], [False, False, True])
        self.assertIn("exec format error", res[0].text)

    def test_read_only_only(self):
        with self.assertRaises(devir.DevirError):
            devir.suru(["agy", "codex"], "gorev", cwd=self.root, mode="yaz")

    def test_opencode_efor_without_model_noted_not_failed(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            res = devir.suru(["opencode", "codex"], "gorev", cwd=self.root, efor="high")
        self.assertTrue(all(r.ok for r in res))
        self.assertIn("yok", res[0].extra["efor"])
        self.assertEqual(res[1].extra["efor"], "high")

    def test_cli_swarm_round2_and_judge(self):
        r = self.cli("devret", "--to", "hepsi", "--tur", "2", "--hakem", "codex", "--json", "ortak gorev",
                     env={"CLAUDECODE": "1"})
        d = json.loads(r.stdout)
        self.assertTrue(d["ok"], d)
        self.assertEqual([i["to"] for i in d["suru"]], ["opencode", "agy", "codex"])
        self.assertEqual(d["tur"], 2)
        self.assertTrue(all(i["record"] for i in d["suru"]))
        self.assertTrue(d["hakem"]["ok"] and d["hakem"]["record"])
        calls = self.calls()
        # 1. tur 3 çağrı, 2. tur her biri kendi oturumunu sürdürür (3), hakem yeni oturum (1); opencode model sorgusu ayrı.
        codex = [c for c in calls if c["name"] == "codex"]
        self.assertEqual(len(codex), 3)
        self.assertIn("resume", codex[1]["argv"])
        self.assertIn("Other answers", codex[1]["argv"][-1])
        self.assertIn("--- agy", codex[1]["argv"][-1])
        self.assertNotIn("--- codex", codex[1]["argv"][-1])
        self.assertIn("judge", codex[2]["argv"][-1])
        self.assertNotIn("resume", codex[2]["argv"])

    def test_cli_swarm_partial_failure_exit_1(self):
        r = self.cli("devret", "--to", "agy,codex", "selam", code=1, env={"FAKE_FAIL_ONLY": "agy", "CLAUDECODE": "1"})
        self.assertIn("1/2 tamam", r.stdout)

    def test_cli_guards(self):
        self.cli("devret", "--to", "codex", "--tur", "2", "x", code=2)
        self.cli("devret", "--to", "agy,codex", "--mode", "yaz", "x", code=2)
        self.cli("devret", "--to", "agy,codex", "--devam", "s", "x", code=2)
        self.cli("devret", "--to", "agy,codex", "--model", "gpt-6.3-astra", "x", code=2)
        self.cli("devret", "--to", "agy,codex", "--model", "claude=haiku", "x", code=2)
        r = self.cli("devret", "--to", "agy,codex", "--model", "codex=gpt-6-luna", "--json", "x")
        self.assertEqual(json.loads(r.stdout)["suru"][1]["model"], "gpt-6-luna")


class CodexInceleme(DevirCase):
    """Codex (GPT-6.3-Astra) incelemesinin bulguları, 2026-12-19."""

    def test_repeated_mode_refused(self):
        for argv in (("--mode", "oku", "--mode", "yaz"), ("--mode", "oku", "--mode=yaz"), ("--mode", "oku", "--mod", "yaz")):
            r = self.cli("devret", *argv, "--to", "codex", "x", code=2)
            self.assertRegex(r.stderr, "bir kez|ambiguous")
        self.assertEqual(self.calls(), [])

    def test_judge_is_fresh(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            ilk = devir.suru(["agy", "codex"], "gorev", cwd=self.root)
            devir.hakem("agy", ilk, "gorev", cwd=self.root)
        self.assertEqual(self.calls()[-1]["name"], "agy")
        with mock.patch.object(devir, "_run_group", wraps=devir._run_group) as rg, \
                mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            devir.hakem("codex", ilk, "gorev", cwd=self.root)
        self.assertEqual(rg.call_args[0][2].get("BELLEK_SKIP"), "1")

    def test_commentary_only_is_failure(self):
        with mock.patch.dict(os.environ, {"FAKE_MODE": "codex_no_final"}):
            r = devir.run("codex", "gorev", cwd=self.root)
        self.assertFalse(r.ok)
        self.assertIn("nihai yanıt", r.text)

    def test_missing_session_file(self):
        with mock.patch.object(devir, "codex_oturum", return_value={}):
            yeni = devir.run("codex", "gorev", cwd=self.root)
            devam = devir.run("codex", "gorev", cwd=self.root, resume="cx-1")
        self.assertTrue(yeni.ok)
        self.assertEqual(yeni.extra["sandbox"], "ölçülemedi")
        self.assertFalse(devam.ok)
        self.assertIn("ölçülemedi", devam.text)

    def test_resume_without_thread_id_still_measured(self):
        out = "\n".join(json.dumps(e) for e in (
            {"type": "item.completed", "item": {"type": "agent_message", "text": "son", "phase": "final_answer"}},
            {"type": "turn.completed", "usage": {}}))
        cp = subprocess.CompletedProcess([], 0, out, "")
        with mock.patch.object(devir, "_run_group", return_value=cp), \
                mock.patch.object(devir, "codex_oturum", return_value={"sandbox": "workspace-write"}) as oz:
            r = devir.run("codex", "gorev", cwd=self.root, resume="cx-7")
        oz.assert_called_with("cx-7")
        self.assertFalse(r.ok)
        with mock.patch.object(devir, "_run_group", return_value=cp), \
                mock.patch.object(devir, "codex_oturum", return_value={}):
            self.assertEqual(devir.run("codex", "gorev", cwd=self.root).extra["sandbox"], "ölçülemedi")

    def test_round2_failure_keeps_round1(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            ilk = devir.suru(["agy", "codex"], "gorev", cwd=self.root)
            with mock.patch.dict(os.environ, {"FAKE_FAIL_ONLY": "codex"}):
                iki = devir.ikinci_tur(ilk, "gorev", cwd=self.root)
        self.assertFalse(iki[1].ok)
        self.assertIn(ilk[1].text, iki[1].text)
        self.assertEqual(iki[1].extra["tur2"], "başarısız")
        self.assertEqual(iki[0].extra["tur2"], "tamam")

    def test_round2_sandbox_mismatch_fails_swarm(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            ilk = devir.suru(["agy", "codex"], "gorev", cwd=self.root)
            with mock.patch.dict(os.environ, {"FAKE_MODE": "codex_wrong_sandbox"}):
                iki = devir.ikinci_tur(ilk, "gorev", cwd=self.root)
        self.assertFalse(iki[1].ok)
        self.assertIn("1. tur yanıtı", iki[1].text)
        r = self.cli("devret", "--to", "agy,codex", "--tur", "2", "x", code=1,
                     env={"CLAUDECODE": "1", "FAKE_MODE": "codex_wrong_sandbox"})
        self.assertIn("korumalı alanı workspace-write", r.stdout)

    def test_review_test_command_refused_inside_codex(self):
        (self.root / "spec.md").write_text("x", encoding="utf-8", newline="")
        r = self.cli("devret", "--mode", "oku", "--review", "--to", "claude", "-d", str(self.root), "--spec",
                     str(self.root / "spec.md"), "--test", "touch /tmp/olmamali", code=2,
                     env={"CODEX_THREAD_ID": "t1"})
        self.assertIn("Codex içinden --test", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_continue_line_keeps_mode(self):
        r = self.cli("devret", "--to", "codex", "--json", "x")
        self.assertTrue(json.loads(r.stdout)["continue"].startswith(
            f"{self.root / 'bellek'} devret --mode oku --to codex --devam"))

    def test_codex_raw_output_is_failure(self):
        cp = subprocess.CompletedProcess([], 0, "yalnız uyarı\n", "")
        with mock.patch.object(devir, "_run_group", return_value=cp):
            r = devir.run("codex", "gorev", cwd=self.root)
        self.assertFalse(r.ok)
        self.assertIn("JSON", r.text)

    def test_codex_caller_only_from_vault_root(self):
        disari = self.tmp / "baska"
        disari.mkdir()
        r = self.cli("devret", "--mode", "oku", "--to", "claude", "--cwd", str(disari), "x", code=2,
                     env={"CODEX_THREAD_ID": "t1"})
        self.assertIn("yalnız kasa kökünde", r.stderr)
        (self.root / "spec.md").write_text("x", encoding="utf-8", newline="")
        r = self.cli("devret", "--mode", "oku", "--review", "--to", "claude", "-d", str(disari), "--spec",
                     str(self.root / "spec.md"), code=2, env={"CODEX_THREAD_ID": "t1"})
        self.assertIn("yalnız kasa kökünde", r.stderr)
        self.assertEqual(self.calls(), [])
        r = self.cli("devret", "--mode", "oku", "--to", "claude", "--json", "x", env={"CODEX_THREAD_ID": "t1"})
        self.assertEqual(json.loads(r.stdout)["from"], "codex")
        # Codex dışından başka klasöre devir eskisi gibi serbest.
        self.cli("devret", "--to", "agy", "--cwd", str(disari), "x", env={"CLAUDECODE": "1"})

    def test_round2_without_session_fails(self):
        ilk = [devir.Sonuc("agy", "claude", True, "yanit", None, 0, 1.0, {"mode": "oku"})]
        iki = devir.ikinci_tur(ilk, "gorev", cwd=self.root)
        self.assertFalse(iki[0].ok)
        self.assertIn("yanit", iki[0].text)
        self.assertEqual(self.calls(), [])

class OpenCodeDisaAktarim(DevirCase):
    def test_model_from_messages_v26(self):
        with mock.patch.dict(os.environ, {"FAKE_OC_EXPORT": "v26", "CLAUDECODE": "1"}):
            r = devir.run("opencode", "gorev", cwd=self.root)
        self.assertEqual(r.extra.get("model"), "prov/deepseek-v4.1-flash")

    def test_argv_sinirini_asan_istem_temiz_hata_verir(self):
        import errno
        with self.assertRaisesRegex(devir.DevirError, "komut satırı sınır"):
            devir.command("claude", "a" * (devir.ARG_BAYT + 100), model=None, mode="oku", resume=None)
        with mock.patch.object(devir, "_run_group", side_effect=OSError(errno.E2BIG, "Argument list too long")), \
                self.assertRaisesRegex(devir.DevirError, "E2BIG"):
            devir.run("claude", "kısa", cwd=self.root, allow_self=True)


class SuruKacak(DevirCase):
    def test_trailing_comma_hepsi_stays_swarm(self):
        # Tek başka CLI kurulu olsa da `hepsi,` sürüdür: --mode yaz reddedilir.
        with mock.patch("shutil.which", side_effect=lambda t, *a, **k: str(self.bin / t) if t == "claude" else None):
            self.assertEqual(devir.hedefler("hepsi", "codex"), ["claude"])
        for spec in ("hepsi,", "claude,"):
            r = self.cli("devret", "--to", spec, "--mode", "yaz", "x", code=2, env={"CODEX_THREAD_ID": "t1"})
            self.assertIn("salt okunur", r.stderr)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
