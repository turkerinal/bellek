"""doctor: OpenCode/OpenChamber ayar denetimi (0.10.1) — yalnız okur, yalnız uyarır."""
import json
import os
from unittest import mock

from bellek import doctor
from tests.helpers import NOW, VaultCase


class OpencodeDoctor(VaultCase):
    def check(self, opencode=None, per_session=None, plugin=True):
        cfg = self.tmp / "cfg"
        if plugin:
            (self.root / ".opencode" / "plugins").mkdir(parents=True, exist_ok=True)
            (self.root / ".opencode" / "plugins" / "bellek.js").write_text("// x\n", encoding="utf-8", newline="")
        for name, sub, data in (("opencode.json", "opencode", opencode), ("session-warming.json", "openchamber", per_session)):
            if data is not None:
                (cfg / sub).mkdir(parents=True, exist_ok=True)
                (cfg / sub / name).write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8", newline="")
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(cfg), "HOME": str(self.tmp / "home"), "USERPROFILE": str(self.tmp / "home")}):
            return doctor.check(self.root, NOW)

    def warned(self, rep, word):
        return any(w.startswith("opencode:") and word in w for w in rep["warnings"])

    def test_no_plugin_no_report(self):
        rep = self.check(opencode={"warming": {"duration": "60 minutes"}}, plugin=False)
        self.assertNotIn("opencode", rep["info"])
        self.assertFalse(self.warned(rep, "warming"))

    def test_global_warming_auto_interval_warns(self):
        rep = self.check(opencode={"warming": {"duration": "60 minutes"}})
        self.assertEqual(rep["info"]["opencode"]["warming"], "all")
        self.assertTrue(self.warned(rep, "warming"))
        self.assertTrue(self.check(opencode={"warming": True}) and self.warned(self.check(opencode={"warming": True}), "warming"))

    def test_explicit_interval_or_session_mode_is_quiet(self):
        rep = self.check(opencode={"warming": {"interval": "50 minutes"}})
        self.assertFalse(self.warned(rep, "warming"))
        (self.tmp / "cfg" / "opencode" / "opencode.json").unlink()
        rep = self.check(opencode={"compaction": {"buffer": "50%", "keep": {"tokens": 50000}}}, per_session={"enabled": True})
        self.assertEqual(rep["info"]["opencode"], {"warming": "session", "warming_interval": None, "warming_minutes": 60, "compaction_auto": True,
                                                   "compaction_buffer": "50%", "compaction_keep_tokens": 50000,
                                                   "skills": {"skill_sayisi": 0, "reklam_yapan": 0, "tanim_karakter": 0}})
        self.assertFalse([w for w in rep["warnings"] if w.startswith("opencode:")])

    def test_compaction_off_warns_and_never_errors(self):
        rep = self.check(opencode={"compaction": {"auto": False}})
        self.assertTrue(self.warned(rep, "sıkıştırma"))
        self.assertFalse([e for e in rep["errors"] if "opencode" in e])

    def test_missing_or_broken_config_is_silent(self):
        rep = self.check()
        self.assertEqual(rep["info"]["opencode"]["warming"], "off")
        rep = self.check(opencode="{bozuk", per_session="[1]")
        self.assertEqual(rep["info"]["opencode"]["warming"], "off")
        self.assertFalse([w for w in rep["warnings"] if w.startswith("opencode:")])

    def test_skill_bulgusu_uyarir_ve_bilgide_gorunur(self):
        (self.tmp / "home" / ".claude" / "skills" / "synced" / "uuid").mkdir(parents=True)
        (self.tmp / "home" / ".claude" / "skills" / "synced" / "uuid" / "tarayici").mkdir()
        (self.tmp / "home" / ".claude" / "skills" / "synced" / "uuid" / "tarayici" / "SKILL.md").write_text(
            "---\nname: tarayici\ndescription: Read this before mcp__Claude_Browser__navigate.\n---\n\ngövde\n", encoding="utf-8", newline="")
        rep = self.check()
        self.assertTrue(any(w.startswith("opencode: skill tarayici") and "--uygula" in w for w in rep["warnings"]))
        self.assertEqual(rep["info"]["opencode"]["skills"]["skill_sayisi"], 1)
        self.assertFalse(rep["errors"])
        self.assertTrue(rep["ok"])

    def test_toplam_tanim_esigi_asilinca_ayri_uyari(self):
        d = self.tmp / "home" / ".claude" / "skills" / "uzun"
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text("---\nname: uzun\ndescription: " + "x" * 5001 + "\n---\n", encoding="utf-8", newline="")
        rep = self.check()
        self.assertTrue(any("tur başına" in w for w in rep["warnings"]))


class SicakTutmaVeSikistirma(VaultCase):
    """0.16.0 (S-62): sıcak tutma süresi ve sıkıştırma eşiği önerileri — yalnız okur, yalnız önerir."""

    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / "cfg"

    def kur(self, opencode=None, per=None):
        for name, sub, data in (("opencode.json", "opencode", opencode), ("session-warming.json", "openchamber", per)):
            if data is not None:
                (self.cfg / sub).mkdir(parents=True, exist_ok=True)
                (self.cfg / sub / name).write_text(json.dumps(data), encoding="utf-8", newline="")
        from bellek import openchamber
        return [b["anahtar"] for b in openchamber.bulgular(openchamber.durum(self.cfg))]

    @staticmethod
    def oc(buffer=None, keep=None, *pencereler):
        comp = {}
        if buffer is not None:
            comp["buffer"] = buffer
        if keep is not None:
            comp["keep"] = {"tokens": keep}
        models = {f"m{i}": {"limit": {"context": w}} for i, w in enumerate(pencereler)}
        return {"compaction": comp, "providers": {"p": {"models": models}}}

    def test_esik_kurali_belgeyle_ayni(self):
        from bellek.openchamber import sikistirma_esigi
        self.assertEqual(sikistirma_esigi(1_000_000, "20%"), 800_000)
        self.assertEqual(sikistirma_esigi(128_000, None), 128_000 - 19_200)
        self.assertEqual(sikistirma_esigi(64_000, None), 64_000 - 16_000)  # en az 16K
        self.assertEqual(sikistirma_esigi(1_048_576, 750_000), 298_576)
        self.assertEqual(sikistirma_esigi(524_288, 750_000), 524_288 - int(524_288 * 0.15))  # pencereden büyük sayı → varsayılan
        self.assertEqual(sikistirma_esigi(100_000, "bozuk%"), 84_000)  # tanınmayan → varsayılan, en az 16K

    def test_sicak_tutma_suresi(self):
        self.assertIn("sıcak tutma süresi", self.kur(per={"enabled": True, "minutes": 180}))
        self.assertNotIn("sıcak tutma süresi", self.kur(per={"enabled": True, "minutes": 60}))
        self.assertNotIn("sıcak tutma süresi", self.kur(per={"enabled": False, "minutes": 180}))  # kapalıyken süre önemsiz

    def test_buyuk_pencerede_gec_sikistirma_onerilir(self):
        self.assertIn("compaction.buffer", self.kur(self.oc("50%", 50_000, 262_144, 1_048_576)))
        self.assertIn("compaction.buffer", self.kur(self.oc(None, None, 1_048_576)))
        self.assertEqual(self.kur(self.oc("60%", 30_000, 262_144, 524_288, 1_048_576)), [])
        self.assertEqual(self.kur(self.oc(None, None, 200_000)), [])  # büyük pencere yoksa öneri yok

    def test_sikistirma_dongusu_uyarilir(self):
        # %60 boşlukta 262K model ~105K'da sıkışır; 80K korunan + sabit pay eşiğe dayanır
        self.assertEqual(self.kur(self.oc("60%", 80_000, 262_144, 1_048_576)), ["compaction.keep.tokens"])

    def test_fazla_bosluk_kucuk_pencerede_erken_sikistirma_uyarilir(self):
        """S-170: %75'te 262K alt ajan modeli ~65K'da, ~31K'dan başlayıp birkaç istekte bir sıkışıyordu."""
        self.assertEqual(self.kur(self.oc("75%", 30_000, 262_144, 1_048_576)), ["compaction.buffer"])
        self.assertEqual(self.kur(self.oc("75%", 30_000, 1_048_576)), [])  # yalnız büyük pencere: erken değil
        self.assertEqual(self.kur(self.oc("75%", 15_000, 200_000)), [])  # büyük pencere yok: öneri yok

    def test_claude_agent_penceresi_sayilmaz_ve_sikistirma_kapaliysa_tek_bulgu(self):
        self.assertEqual(self.kur({"compaction": {"auto": False, "buffer": "50%"},
                                   "providers": {"p": {"models": {"m": {"limit": {"context": 1_048_576}}}}}}),
                         ["compaction.auto"])


class OpenChamberAyar(VaultCase):
    """`bellek openchamber`: araç ayarlarını oku, öner, yalnız açık istekle uygula (0.11.0)."""

    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / "cfg"
        (self.cfg / "openchamber").mkdir(parents=True)
        self.path = self.cfg / "openchamber" / "settings.json"
        p = mock.patch("bellek.ekler.openchamber.ayar._claude_var", return_value=False)  # makinedeki `claude` sonucu değiştirmesin
        p.start()
        self.addCleanup(p.stop)

    def yaz(self, **st):
        self.path.write_text(json.dumps(st), encoding="utf-8", newline="")

    def test_varsayilanlar_ve_bulgular(self):
        from bellek import openchamber
        self.assertFalse(openchamber.durum(self.cfg)["kurulu"])
        self.assertEqual(openchamber.bulgular(openchamber.durum(self.cfg)), [])
        self.yaz(locale="tr")
        d = openchamber.durum(self.cfg)
        # OpenChamber varsayılanı: hafıza kapalı, proje bilgisi AÇIK → tek bulgu.
        self.assertEqual(d["araclar"], {"agentMemoryToolEnabled": False, "agentMemoryDreamingEnabled": False, "agentKnowledgeToolEnabled": True})
        self.assertEqual([b["anahtar"] for b in openchamber.bulgular(d)], ["agentKnowledgeToolEnabled"])
        self.yaz(agentMemoryToolEnabled=True, agentKnowledgeToolEnabled=False)
        self.assertEqual([b["anahtar"] for b in openchamber.bulgular(openchamber.durum(self.cfg))], ["agentMemoryToolEnabled"])

    def test_uygula_dosyadan_yedekle_ve_baska_ayara_dokunmadan(self):
        from bellek import openchamber
        self.yaz(locale="tr", agentMemoryToolEnabled=True, agentNotifyToolEnabled=True)
        res = openchamber.uygula(self.cfg)
        baks = list(self.path.parent.glob("settings.json.bellek-yedek-*"))
        self.assertEqual(len(baks), 1)
        self.assertEqual(
            res,
            {"ok": True, "yol": "dosya", "degisen": {"agentMemoryToolEnabled": False, "agentKnowledgeToolEnabled": False},
             "yedek": str(baks[0])},
        )
        st = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(st, {"locale": "tr", "agentMemoryToolEnabled": False, "agentNotifyToolEnabled": True, "agentKnowledgeToolEnabled": False})
        self.assertEqual(openchamber.uygula(self.cfg), {"ok": True, "yol": None, "degisen": {}})
        self.assertEqual(len(list(self.path.parent.glob("settings.json.bellek-yedek-*"))), 1)

    def test_uygula_calisan_uygulamada_uctan_ve_hata_dosyaya_dokunmaz(self):
        from bellek import openchamber
        self.yaz(desktopLocalPort=5, agentMemoryToolEnabled=True, agentKnowledgeToolEnabled=False)
        once = self.path.read_text(encoding="utf-8")
        calls = []
        res = openchamber.uygula(self.cfg, put=lambda port, body: calls.append((port, body)) or "ok")
        self.assertEqual((res["ok"], res["yol"], calls), (True, "api", [(5, {"agentMemoryToolEnabled": False})]))
        self.assertEqual(self.path.read_text(encoding="utf-8"), once)  # dosyayı uygulama yazar, bellek değil
        res = openchamber.uygula(self.cfg, put=lambda port, body: "HTTP 500")
        self.assertFalse(res["ok"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), once)
        self.assertEqual(openchamber.uygula(self.cfg, put=lambda port, body: "kapali")["yol"], "dosya")

    def test_kenar_cagrisi_kapali_portta_kapali_der(self):
        import socket
        from bellek.edge import openchamber_api
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.assertEqual(openchamber_api.put_settings(port, {"x": True}), "kapali")

    def test_uygula_ayar_yoksa_ya_da_bozuksa_yazmaz(self):
        from bellek import openchamber
        self.assertFalse(openchamber.uygula(self.cfg)["ok"])
        self.path.write_text("{bozuk", encoding="utf-8", newline="")
        self.assertFalse(openchamber.uygula(self.cfg)["ok"])
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{bozuk")

    def test_doctor_arac_uyarisi(self):
        (self.root / ".opencode" / "plugins").mkdir(parents=True, exist_ok=True)
        (self.root / ".opencode" / "plugins" / "bellek.js").write_text("// x\n", encoding="utf-8", newline="")
        self.yaz(agentMemoryToolEnabled=True)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.cfg), "HOME": str(self.tmp / "home"), "USERPROFILE": str(self.tmp / "home")}):
            rep = doctor.check(self.root, NOW)
        self.assertTrue(any("agentMemoryToolEnabled" in w and "--uygula" in w for w in rep["warnings"]))
        self.assertTrue(rep["ok"])


class SetupOpenChamberTest(VaultCase):
    """S-109: `bellek setup` OpenChamber kuruluysa çakışan araç ayarlarını varsayılan uygular,
    kurulu değilse dokunmaz, hata anında fail-open döner, `--no-openchamber` atlar."""

    def setUp(self):
        super().setUp()
        import shutil
        self.home = self.tmp / "home"
        self.cfg = self.home / ".config"
        self.bindir = self.tmp / "bin"
        for d in (self.home, self.cfg, self.bindir):
            d.mkdir(parents=True, exist_ok=True)
        for tool in ("python3", "sh", "env", "git", "dirname"):
            src = shutil.which(tool)
            if src and not (self.bindir / tool).exists():
                (self.bindir / tool).symlink_to(src)
        self.vault = self.home / "bellek"
        self.settings = self.cfg / "openchamber" / "settings.json"
        self.env = {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "PATH": str(self.bindir),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
        }

    def _run_cli(self, *args):
        import contextlib
        import io
        from bellek import cli
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(args))
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def _write_settings(self, data):
        self.settings.parent.mkdir(parents=True, exist_ok=True)
        txt = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        self.settings.write_text(txt, encoding="utf-8", newline="")
        return txt

    def test_setup_applies_openchamber_via_file_and_leaves_backup(self):
        """S-123: kurulum önerilen BÜTÜN ayarları yazar (araçlar, sıcak tutma, sıkıştırma), yedek bırakır."""
        orig = self._write_settings({"locale": "tr", "agentMemoryToolEnabled": True, "agentNotifyToolEnabled": True})
        with mock.patch("bellek.ekler.openchamber.ayar._claude_var", return_value=True):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        st = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(
            st,
            {"locale": "tr", "agentMemoryToolEnabled": False, "agentNotifyToolEnabled": True, "agentKnowledgeToolEnabled": False},
        )
        baks = sorted(self.settings.parent.glob("settings.json.bellek-yedek-*"))
        self.assertEqual(len(baks), 1, baks)
        self.assertEqual(baks[0].read_text(encoding="utf-8"), orig)
        per = json.loads((self.cfg / "openchamber" / "session-warming.json").read_text(encoding="utf-8"))
        self.assertEqual(per, {"enabled": True, "sessions": {}})  # süre yoksa OpenChamber varsayılanı 60 dk (öneriyle aynı)
        oc = json.loads((self.cfg / "opencode" / "opencode.json").read_text(encoding="utf-8"))
        self.assertEqual(oc["compaction"], {"buffer": "60%", "keep": {"tokens": 30000}})  # auto yoksa varsayılan açık
        oc_lines = [ln for ln in out.splitlines() if "OpenChamber:" in ln]
        self.assertEqual(len(oc_lines), 1, out)
        for word in ("agentMemoryToolEnabled=False", "agentKnowledgeToolEnabled=False", "warming.mode=session",
                     "compaction.buffer=60%", baks[0].name, "./bellek openchamber"):
            self.assertIn(word, oc_lines[0])

        # İkinci setup: eşgüçlü, ek yedek oluşturmaz.
        rc2, out2, err2 = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc2, 0, f"out={out2}\nerr={err2}")
        self.assertEqual(sorted(self.settings.parent.glob("settings.json.bellek-yedek-*")), baks)
        self.assertIn("zaten önerilen", out2)

    def test_setup_applies_openchamber_via_injected_api_put(self):
        orig = self._write_settings({"desktopLocalPort": 19876, "agentMemoryToolEnabled": True, "agentKnowledgeToolEnabled": False})
        calls = []

        def fake_put(port, yol, body):
            calls.append((port, yol, body))
            return "ok"

        with mock.patch("bellek.edge.openchamber_api.put", side_effect=fake_put):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(calls, [(19876, "/api/config/settings", {"agentMemoryToolEnabled": False}),
                                 (19876, "/api/session-warming/mode", {"mode": "session"})])
        self.assertEqual(self.settings.read_text(encoding="utf-8"), orig)
        self.assertEqual(list(self.settings.parent.glob("settings.json.bellek-yedek-*")), [])
        oc_lines = [ln for ln in out.splitlines() if "OpenChamber:" in ln]
        self.assertEqual(len(oc_lines), 1, out)
        self.assertIn("agentMemoryToolEnabled=False", oc_lines[0])
        self.assertIn("./bellek openchamber", oc_lines[0])

    def test_setup_openchamber_running_locked_waits_and_file_untouched(self):
        """Uygulama açık ama ucu parola istiyor (401): ayar BEKLER, dosyaya dokunulmaz; kapalıyken yazılır."""
        from bellek import audit
        orig = self._write_settings({"desktopLocalPort": 19877, "agentMemoryToolEnabled": True})
        with mock.patch("bellek.edge.openchamber_api.put", return_value="HTTP 401"):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), orig)
        self.assertFalse((self.cfg / "openchamber" / "session-warming.json").exists())
        oc_lines = [ln for ln in out.splitlines() if "OpenChamber:" in ln]
        self.assertEqual(len(oc_lines), 1, out)
        self.assertIn("bekliyor (HTTP 401", oc_lines[0])
        st = json.loads((self.cfg / "bellek" / "openchamber.json").read_text(encoding="utf-8"))
        self.assertIn("agentMemoryToolEnabled", st["bekleyen"])
        self.assertFalse(any(c["name"] == "failopen_total" and c["labels"].get("where") == "setup:openchamber"
                             for c in audit.read_counters(self.vault)))
        # Uygulama kapanınca (bağlantı reddi) bekleyen dosyaya yazılır.
        with mock.patch("bellek.edge.openchamber_api.put", return_value="kapali"):
            rc, out, err = self._run_cli("openchamber", "--oto", "--vault", str(self.vault))
        self.assertEqual(rc, 0, err)
        self.assertFalse(json.loads(self.settings.read_text(encoding="utf-8"))["agentMemoryToolEnabled"])
        self.assertEqual(json.loads((self.cfg / "bellek" / "openchamber.json").read_text(encoding="utf-8"))["bekleyen"], [])

    def test_setup_openchamber_broken_settings_is_fail_open_and_counts(self):
        from bellek import audit
        self._write_settings("{bozuk")
        rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), "{bozuk")
        oc_lines = [ln for ln in out.splitlines() if "OpenChamber:" in ln]
        self.assertEqual(len(oc_lines), 1, out)
        self.assertIn("uygulanamadı", oc_lines[0])
        self.assertIn("./bellek openchamber", oc_lines[0])
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "setup:openchamber"
                            for c in audit.read_counters(self.vault)))

    def test_setup_no_openchamber_skips(self):
        orig = self._write_settings({"locale": "tr", "agentMemoryToolEnabled": True})
        rc, out, err = self._run_cli(
            "setup", str(self.vault), "--host", "claude", "--no-projects", "--no-openchamber",
        )
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(self.settings.read_text(encoding="utf-8"), orig)
        self.assertEqual(list(self.settings.parent.glob("settings.json.bellek-yedek-*")), [])
        self.assertNotIn("OpenChamber", out)

    def test_setup_openchamber_not_installed_is_silent_and_untouched(self):
        rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertFalse(self.settings.parent.exists())
        self.assertNotIn("OpenChamber", out)


class OtoKurulum(VaultCase):
    """S-123: önerilen ayarlar kendiliğinden kurulur; kullanıcının sonradan değiştirdiğine dokunulmaz."""

    def setUp(self):
        super().setUp()
        self.cfg = self.tmp / "cfg"
        (self.cfg / "openchamber").mkdir(parents=True)
        (self.cfg / "opencode").mkdir(parents=True)
        self.st = self.cfg / "openchamber" / "settings.json"
        self.oc = self.cfg / "opencode" / "opencode.json"
        self.st.write_text(json.dumps({"locale": "tr"}), encoding="utf-8", newline="")
        p = mock.patch("bellek.ekler.openchamber.ayar._claude_var", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def oc_yaz(self, data):
        self.oc.write_text(json.dumps(data), encoding="utf-8", newline="")

    def model(self, *pencereler):
        return {"providers": {"p": {"models": {f"m{w}": {"limit": {"context": w}} for w in pencereler}}}}

    def kur(self, **kw):
        from bellek import openchamber
        return openchamber.oto_kur(self.cfg, now=NOW, put=lambda *a: "kapali", **kw)

    def test_yeni_kullanici_buyuk_ve_kucuk_pencere(self):
        self.oc_yaz({**self.model(262_144, 1_048_576), "mcp": {"x": {}}})
        res = self.kur()
        self.assertTrue(res["ok"], res)
        oc = json.loads(self.oc.read_text(encoding="utf-8"))
        self.assertEqual(oc["compaction"], {"buffer": "60%", "keep": {"tokens": 30000}})  # auto yoksa varsayılan açık
        self.assertNotIn("experimental", oc)  # arka plan özeti V2'de varsayılan açık: anahtar yazılmaz
        self.assertEqual(oc["mcp"], {"x": {}})  # başka anahtara dokunulmaz
        self.assertEqual(len(list(self.oc.parent.glob("opencode.json.bellek-yedek-*"))), 1)
        self.assertEqual(self.kur()["yazilan"], {})  # eşgüçlü

    def test_kucuk_pencerede_bosluga_dokunmaz_korunani_hesaplar(self):
        self.oc_yaz(self.model(131_072))
        self.kur()
        comp = json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]
        self.assertNotIn("buffer", comp)  # büyük pencere yok: opencode varsayılanı (%15) kalır
        self.assertEqual(comp["keep"]["tokens"], 30000)

    def test_dongu_riski_korunani_dusurur(self):
        self.oc_yaz(self.model(120_000, 1_048_576))  # %60 → 120K'da eşik 48K: 30K+25K döngü
        self.kur()
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["keep"]["tokens"], 22000)

    def test_claude_agent_buyuk_pencere_sayilir(self):
        self.oc_yaz(self.model(262_144))
        with mock.patch("bellek.ekler.openchamber.ayar._claude_var", return_value=True):
            self.kur()
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["buffer"], "60%")

    def test_kullanicinin_degistirdigine_dokunmaz_zorla_ceker(self):
        self.oc_yaz(self.model(1_048_576))
        self.kur()
        oc = json.loads(self.oc.read_text(encoding="utf-8"))
        oc["compaction"]["buffer"] = "50%"  # kullanıcı arayüzden değiştirdi
        self.oc_yaz(oc)
        res = self.kur()
        self.assertEqual(res["kullanici"], ["compaction.buffer"])
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["buffer"], "50%")
        res = self.kur(zorla=True)
        self.assertEqual(res["yazilan"].get("compaction.buffer"), "60%")
        self.assertEqual(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["buffer"], "60%")

    def test_onceden_kullanici_degeri_ilk_kurulumda_duzeltilir(self):
        self.oc_yaz({**self.model(1_048_576), "compaction": {"buffer": "50%", "auto": True}})
        self.assertEqual(self.kur()["yazilan"].get("compaction.buffer"), "60%")

    def test_eski_surumun_yazdigi_75_kendiliginden_60a_tasinir(self):
        """S-170: 0.114 ve öncesi %75 ve V1 arka plan anahtarını yazmıştı; sahiplik bellek'te olduğu için güncellenir."""
        from bellek import openchamber
        self.oc_yaz({**self.model(262_144, 1_048_576),
                     "compaction": {"auto": True, "buffer": "75%", "keep": {"tokens": 30000}},
                     "experimental": {"background_compaction": False}})
        openchamber._oto_yaz({"surum": 1, "yazilan": {"compaction.auto": True, "compaction.buffer": "75%",
                                                      "compaction.keep.tokens": 30000, "compaction.background": False}},
                             self.cfg)
        self.assertTrue(openchamber.oto_gerekli(NOW, self.cfg))  # yeni ayar sürümü: kanca hemen uygular
        res = self.kur()
        self.assertEqual(res["kullanici"], [])
        oc = json.loads(self.oc.read_text(encoding="utf-8"))
        self.assertEqual(oc["compaction"], {"auto": True, "buffer": "60%", "keep": {"tokens": 30000}})
        self.assertNotIn("experimental", oc)  # V2'de etkisiz eski anahtar kaldırıldı

    def test_v2_arka_plan_anahtari_okunur_ve_kullanicinin_kapattigina_dokunulmaz(self):
        from bellek import openchamber
        self.oc_yaz({**self.model(262_144), "compaction": {"background": False}})
        self.assertFalse(openchamber.durum(self.cfg)["compaction_background"])
        self.kur()
        self.assertTrue(openchamber.durum(self.cfg)["compaction_background"])  # bellek önerisi: V2 varsayılanı
        oc = json.loads(self.oc.read_text(encoding="utf-8"))
        oc["compaction"]["background"] = False  # kullanıcı sonradan kapattı
        self.oc_yaz(oc)
        self.assertEqual(self.kur()["kullanici"], ["compaction.background"])
        self.assertFalse(json.loads(self.oc.read_text(encoding="utf-8"))["compaction"]["background"])

    def test_genel_sicak_tutma_secilen_oturumlara_gecer(self):
        self.oc_yaz({"warming": {"duration": "60 minutes"}})
        self.kur()
        self.assertNotIn("warming", json.loads(self.oc.read_text(encoding="utf-8")))
        per = json.loads((self.cfg / "openchamber" / "session-warming.json").read_text(encoding="utf-8"))
        self.assertTrue(per["enabled"])

    def test_yorumlu_opencode_json_dokunulmaz(self):
        self.oc.write_text("{// yorum\n}", encoding="utf-8", newline="")
        res = self.kur()
        self.assertFalse(res["ok"])
        self.assertEqual(self.oc.read_text(encoding="utf-8"), "{// yorum\n}")

    def test_kapatma_ve_ayar_yoksa(self):
        from bellek import openchamber
        with mock.patch.dict(os.environ, {"BELLEK_OPENCHAMBER": "0"}):
            self.assertTrue(self.kur().get("kapali"))
        bos = self.tmp / "bos"
        self.assertTrue(openchamber.oto_kur(bos, now=NOW).get("yok"))
        self.assertFalse(openchamber.oto_gerekli(NOW, bos))

    def test_oto_gerekli_aralik(self):
        from bellek import openchamber
        self.assertTrue(openchamber.oto_gerekli(NOW, self.cfg))  # hiç koşmadı
        self.kur()
        self.assertFalse(openchamber.oto_gerekli(NOW, self.cfg))
        self.assertTrue(openchamber.oto_gerekli("2099-01-01T00:00:00Z", self.cfg))
