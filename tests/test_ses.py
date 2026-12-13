"""S-84 isteğe bağlı Türkçe seslendirme: kurulum yardımcıları, sunucu sözleşmesi, CLI (ağ ve torch YOK)."""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from bellek import cli, ses
from bellek.edge import ses_api, ses_sunucu

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


class Helpers(unittest.TestCase):
    def test_install_steps_use_cpu_torch_in_the_given_venv(self):
        steps = ses.install_steps("/v/bin/python")
        self.assertEqual(steps[0][0], "/v/bin/python")
        self.assertIn("--index-url", steps[0])
        self.assertIn(ses.TORCH_INDEX, steps[0])
        self.assertTrue(all("sudo" not in " ".join(s) for s in steps))
        self.assertEqual([p for p in ses.PIP_PACKAGES if p in steps[1]], list(ses.PIP_PACKAGES))
        self.assertIn("normalizer-tr>=0.9.0", steps[1])  # sıra sayılarını kendisi okuyan ilk sürüm (S-123)

    def test_unit_is_user_scope_and_loopback_only(self):
        u = ses.unit_text("/v/bin/python", "/d/ses_sunucu.py", 8890)
        self.assertIn("ExecStart=/v/bin/python -I /d/ses_sunucu.py --port 8890", u)
        self.assertIn("WantedBy=default.target", u)
        self.assertNotIn("0.0.0.0", u)
        self.assertNotIn("OnFailure=", u)
        u_hb = ses.unit_text("/v%1/bin/python", "/d a/ses_sunucu.py", 8890, hata_bildir=True)
        self.assertIn("OnFailure=hata-bildir@%n.service", u_hb)
        self.assertIn('ExecStart=/v%%1/bin/python -I "/d a/ses_sunucu.py" --port 8890', u_hb)

    def test_openchamber_fields(self):
        f = ses.openchamber_fields(8890)
        self.assertEqual(f["Sunucu URL"], "http://127.0.0.1:8890/v1")
        self.assertEqual((f["TTS modeli"], f["Ses"]), ("ema-lightning", "ema"))

    def test_server_pure_helpers(self):
        self.assertEqual(ses_sunucu.clamp_speed(9), 4.0)
        self.assertEqual(ses_sunucu.clamp_speed(0), 0.25)
        self.assertEqual(ses_sunucu.clamp_speed("x"), 1.0)
        self.assertEqual(ses_sunucu.pick_format(None), "mp3")
        self.assertEqual(ses_sunucu.pick_format("opus"), "wav")


class Telaffuz(unittest.TestCase):
    """S-123 telaffuz katmanı: sözlük ve güvenli sıra sayısı; normalizer-tr'ye dokunmadan, EMA'dan önce."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": self.tmp.name})
        self.env.start()
        ses_sunucu._sozluk_onbellek = (None, None, None)
        ses_sunucu._sira_gerekli = None
        self.surum = mock.patch.object(ses_sunucu, "normalizer_surumu", return_value=None)  # eski/bilinmeyen kurulum
        self.surum.start()

    def tearDown(self):
        self.surum.stop()
        self.env.stop()
        self.tmp.cleanup()
        ses_sunucu._sozluk_onbellek = (None, None, None)
        ses_sunucu._sira_gerekli = None

    def yaz(self, kelimeler):
        p = Path(ses_sunucu.sozluk_yolu())
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"kelimeler": kelimeler}, ensure_ascii=False), encoding="utf-8", newline="")
        return p

    def test_sira_eki_follows_the_last_spoken_word(self):
        beklenen = {1: "inci", 2: "nci", 3: "üncü", 4: "üncü", 5: "inci", 6: "ncı", 7: "nci", 8: "inci", 9: "uncu",
                    10: "uncu", 12: "nci", 20: "nci", 30: "uncu", 40: "ıncı", 50: "nci", 60: "ıncı", 70: "inci",
                    80: "inci", 90: "ıncı", 100: "üncü", 1100: "üncü", 2000: "inci", 1_000_000: "uncu", 0: "ıncı"}
        self.assertEqual({n: ses_sunucu.sira_eki(n) for n in beklenen}, beklenen)

    def test_reviewed_noun_licenses_the_ordinal(self):
        t = ses_sunucu.telaffuz
        self.assertEqual(t("Dr. Ahmet Bey 3. kattaki toplantıda.", {}), "Dr. Ahmet Bey 3'üncü kattaki toplantıda.")
        self.assertEqual(t("Ofis 12. katında, 2. kez arıyoruz.", {}), "Ofis 12'nci katında, 2'nci kez arıyoruz.")
        self.assertEqual(t("Kanunun 40. maddesi", {}), "Kanunun 40'ıncı maddesi")

    def test_noun_list_is_inside_the_released_upstream_list(self):
        self.assertEqual(len(ses_sunucu.SIRA_ISIMLERI), 69)  # normalizer-tr 0.9.0: 75 yazım, bunların hepsi dahil
        self.assertTrue({"kattaki", "sıradaki", "kademeden", "seanstan"} <= ses_sunucu.SIRA_ISIMLERI)
        self.assertFalse({"yıl", "ifade", "kalem", "bölge", "yılında"} & ses_sunucu.SIRA_ISIMLERI)

    def test_unlisted_word_or_sentence_end_keeps_the_period(self):
        t = ses_sunucu.telaffuz
        for s in ("2026. yıl", "Toplam 25. ifadesi", "Sonuç 3.", "Sonuç 3. Kat planı", "v1.2. kat", "3.5 kat",
                  "12:30. kat"):
            self.assertEqual(t(s, {}), s)

    def test_released_normalizer_reads_ordinals_itself(self):
        """normalizer-tr 0.9.0 ve sonrası #74 listesini kendisi okur: yerel kural metni değiştirmez, sözlük sürer."""
        t = ses_sunucu.telaffuz
        for surum, beklenen in (((0, 8, 2), "ci pi yu 3'üncü kat"), ((0, 9, 0), "ci pi yu 3. kat"),
                                ((0, 10, 0), "ci pi yu 3. kat"), ((1, 0), "ci pi yu 3. kat")):
            ses_sunucu._sira_gerekli = None
            with mock.patch.object(ses_sunucu, "normalizer_surumu", return_value=surum):
                self.assertEqual(t("GPU 3. kat", {}), beklenen, surum)

    def test_normalizer_version_is_read_from_package_metadata(self):
        self.surum.stop()
        try:
            with mock.patch("importlib.metadata.version", return_value="0.10.0"):
                self.assertEqual(ses_sunucu.normalizer_surumu(), (0, 10, 0))
            with mock.patch("importlib.metadata.version", return_value="0.9.0rc1"):
                self.assertEqual(ses_sunucu.normalizer_surumu(), (0, 9, 0))
            with mock.patch("importlib.metadata.version", side_effect=ImportError("yok")):
                self.assertIsNone(ses_sunucu.normalizer_surumu())
            with mock.patch("importlib.metadata.version", return_value="bozuk"):
                self.assertIsNone(ses_sunucu.normalizer_surumu())
        finally:
            self.surum.start()

    def test_default_lexicon_matches_whole_words_and_keeps_suffixes(self):
        t = ses_sunucu.telaffuz
        self.assertEqual(t("GPU'yu ve CPU'yu", {}), "ci pi yu'yu ve si pi yu'yu")
        self.assertEqual(t("Dosya 2,4 MB.", {}), "Dosya 2,4 megabayt.")
        self.assertEqual(t("GPUS ve MBA ve gpu", {}), "GPUS ve MBA ve gpu")  # kısaltma: yalnız tam yazım
        self.assertEqual(t("Wi-Fi ve github", {}), "vayfay ve githab")      # kısaltma değil: harf büyüklüğü serbest

    def test_personal_lexicon_overrides_disables_and_reloads(self):
        p = self.yaz({"OpenChamber": "opın çeymbır", "GPU": "GPU"})
        t = ses_sunucu.telaffuz
        self.assertEqual(t("OpenChamber'da GPU"), "opın çeymbır'da GPU")  # GPU varsayılanı kapatıldı
        p.write_text(json.dumps({"kelimeler": {"OpenChamber": "opençembır"}}, ensure_ascii=False), encoding="utf-8", newline="")
        m = p.stat().st_mtime_ns + 10**9
        os.utime(p, ns=(m, m))  # aynı anda yazımda da değişiklik görülsün
        self.assertEqual(t("OpenChamber GPU"), "opençembır ci pi yu")

    def test_longer_key_wins(self):
        self.assertEqual(ses_sunucu.sozluk_uygula("Node.js ve Node", {"Node": "nod", "Node.js": "nod cey es"}),
                         "nod cey es ve nod")

    def test_broken_or_missing_lexicon_never_blocks_speech(self):
        self.assertEqual(ses_sunucu.kisisel_sozluk(), {})
        p = Path(ses_sunucu.sozluk_yolu())
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bozuk", encoding="utf-8", newline="")
        self.assertEqual(ses_sunucu.telaffuz("GPU 3. kat"), "ci pi yu 3'üncü kat")
        with mock.patch.object(ses_sunucu, "sozluk_uygula", side_effect=RuntimeError("x")):
            self.assertEqual(ses_sunucu.telaffuz("GPU"), "GPU")


FAKE_WORKER = [sys.executable, str(Path(__file__).resolve().parent / "fake_ses_worker.py")]


class WorkerFixture(unittest.TestCase):
    """Çalışan durumunu izole eder, testlerde sahte çalışan süreci kullanır (torch gerekmez)."""

    def setUp(self):
        self.saved = (ses_sunucu._worker, ses_sunucu.WORKER_CMD,
                      ses_sunucu._last_used, ses_sunucu._idle_s, ses_sunucu._idle_stop.is_set())
        ses_sunucu._worker = None
        ses_sunucu.WORKER_CMD = list(FAKE_WORKER)
        ses_sunucu._last_used = 0.0
        ses_sunucu._idle_s = ses_sunucu.IDLE_SECONDS
        ses_sunucu._idle_stop.clear()

    def tearDown(self):
        ses_sunucu.stop_idle_watch()
        ses_sunucu.stop_worker("test bittiği için ")
        ses_sunucu._worker, ses_sunucu.WORKER_CMD, ses_sunucu._last_used, ses_sunucu._idle_s, was_set = self.saved
        if not was_set:
            ses_sunucu._idle_stop.clear()


def serve(handler) -> tuple[ses_sunucu.ThreadingHTTPServer, int]:
    srv = ses_sunucu.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def post(port, body, path="/v1/audio/speech"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.headers["Content-Type"], r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.headers["Content-Type"], e.read()


class ServerContract(WorkerFixture):
    def setUp(self):
        super().setUp()
        self.srv, self.port = serve(ses_sunucu.Handler)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def test_speech_ok_default_mp3(self):
        code, ctype, body = post(self.port, {"model": "x", "voice": "y", "input": "Merhaba", "speed": 99})
        self.assertEqual((code, ctype, body), (200, "audio/x-test", b"AUDIO-mp3"))

    def test_speech_text_passes_the_pronunciation_layer(self):
        with mock.patch.object(ses_sunucu, "synthesize", return_value=(b"A", "audio/x-test", 1.0)) as syn, \
                mock.patch.object(ses_sunucu, "kisisel_sozluk", return_value={}):
            self.assertEqual(post(self.port, {"input": "GPU 3. katta"})[0], 200)
        self.assertEqual(syn.call_args[0][0], "ci pi yu 3'üncü katta")

    def test_wav_format(self):
        self.assertEqual(post(self.port, {"input": "a", "response_format": "wav"})[2], b"AUDIO-wav")

    def test_empty_input_and_unknown_path(self):
        self.assertEqual(post(self.port, {"input": "  "})[0], 400)
        self.assertEqual(post(self.port, {"input": "a"}, path="/v1/other")[0], 404)

    def test_worker_error_returns_500_and_worker_survives(self):
        self.assertEqual(post(self.port, {"input": "BOZUK"})[0], 500)
        worker = ses_sunucu._worker
        self.assertIsNone(worker.poll())
        self.assertEqual(post(self.port, {"input": "a"})[0], 200)
        self.assertIs(ses_sunucu._worker, worker)  # hata çalışanı düşürmez

    def test_health_and_models(self):
        self.assertTrue(ses_api.health(self.port))
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/v1/models", timeout=5) as r:
            self.assertEqual(json.loads(r.read())["data"][0]["id"], "ema-lightning")

    def test_health_reports_model_state_and_restarts_the_window(self):
        d = ses_api.info(self.port)
        self.assertEqual((d["ok"], d["loaded"], d["model"], d["idle_minutes"]), (True, False, "ema-lightning", 120))
        self.assertNotIn("idle_minutes_left", d)
        post(self.port, {"input": "a"})
        d = ses_api.info(self.port)
        self.assertTrue(d["loaded"])
        self.assertLessEqual(d["idle_minutes_left"], 120)


class Lifecycle(WorkerFixture):
    """S-104: model ayrı çalışanda; 2 saat kullanılmazsa kapanır, sonraki istek yeniden açar."""

    def test_default_idle_window_is_two_hours(self):
        self.assertEqual(ses_sunucu.IDLE_SECONDS, 7200)

    def test_worker_is_not_started_before_the_first_request(self):
        self.assertFalse(ses_sunucu.status()["loaded"])
        self.assertIsNone(ses_sunucu._worker)
        post_body = ses_sunucu.synthesize("Merhaba", 1.0, "mp3")
        self.assertEqual(post_body[0], b"AUDIO-mp3")
        self.assertTrue(ses_sunucu.status()["loaded"])
        worker = ses_sunucu._worker
        ses_sunucu.synthesize("Merhaba", 1.0, "mp3")
        self.assertIs(ses_sunucu._worker, worker)  # sıcakken yeniden açmaz

    def test_idle_closes_the_worker_and_next_request_restarts_it(self):
        ses_sunucu.synthesize("Merhaba", 1.0, "mp3")
        old = ses_sunucu._worker
        first = ses_sunucu._last_used
        self.assertFalse(ses_sunucu.maybe_unload(now=first + 119 * 60))
        self.assertTrue(ses_sunucu.maybe_unload(now=first + 121 * 60))
        self.assertIsNotNone(old.poll())  # süreç gerçekten kapandı, RAM serbest
        self.assertFalse(ses_sunucu.status()["loaded"])
        ses_sunucu.synthesize("Merhaba", 1.0, "mp3")  # sonraki istek yeniden açar
        self.assertNotEqual(ses_sunucu._worker.pid, old.pid)
        self.assertGreater(ses_sunucu._last_used, first)  # 2 saat baştan başladı

    def test_window_restarts_after_each_use(self):
        ses_sunucu.synthesize("a", 1.0, "mp3")
        t = ses_sunucu._last_used
        self.assertFalse(ses_sunucu.maybe_unload(now=t + 7199))
        self.assertTrue(ses_sunucu.maybe_unload(now=t + 7201))

    def test_crashed_worker_is_restarted_once_for_the_same_request(self):
        ses_sunucu.synthesize("a", 1.0, "mp3")
        ses_sunucu._worker.kill()
        ses_sunucu._worker.wait()
        self.assertEqual(ses_sunucu.synthesize("a", 1.0, "mp3")[0], b"AUDIO-mp3")
        self.assertTrue(ses_sunucu.status()["loaded"])

    def test_dead_worker_pipes_are_closed_on_restart(self):
        # İkinci denetim 2026-12-12: ölmüş çalışanın boruları kapatılmadan bırakılıyordu (dosya tanıtıcısı sızıntısı).
        ses_sunucu.synthesize("a", 1.0, "mp3")
        dead = ses_sunucu._worker
        dead.kill()
        dead.wait()
        ses_sunucu.ensure_worker()
        self.assertIsNot(ses_sunucu._worker, dead)
        self.assertTrue(dead.stdin.closed)
        self.assertTrue(dead.stdout.closed)

    def test_stop_worker_closes_both_pipes(self):
        ses_sunucu.synthesize("a", 1.0, "mp3")
        p = ses_sunucu._worker
        self.assertTrue(ses_sunucu.stop_worker())
        self.assertTrue(p.stdin.closed)
        self.assertTrue(p.stdout.closed)

    def test_http_health_does_not_start_the_worker(self):
        srv, port = serve(ses_sunucu.Handler)
        try:
            self.assertIsNotNone(ses_api.info(port))
            self.assertIsNone(ses_sunucu._worker)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_http_request_after_idle_answers_with_a_reloaded_worker(self):
        srv, port = serve(ses_sunucu.Handler)
        try:
            self.assertEqual(post(port, {"input": "a"})[0], 200)
            self.assertTrue(ses_sunucu.maybe_unload(now=ses_sunucu._last_used + 7201))
            self.assertEqual(post(port, {"input": "b"})[0], 200)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_idle_watch_waits_until_the_exact_deadline(self):
        ses_sunucu.synthesize("a", 1.0, "mp3")
        last = ses_sunucu._last_used
        self.assertEqual(ses_sunucu._idle_wait(7200, last), float(ses_sunucu.IDLE_TICK))  # yoklama en çok 60 sn
        self.assertEqual(ses_sunucu._idle_wait(7200, last + 7199), 1.0)  # son saniye: tam sürede at
        self.assertEqual(ses_sunucu._idle_wait(7200, last + 7400), 1.0)  # süre geçtiyse hemen at
        ses_sunucu.stop_worker()
        self.assertEqual(ses_sunucu._idle_wait(7200, 0), float(ses_sunucu.IDLE_TICK))

    def test_idle_watch_is_a_daemon_and_can_be_stopped(self):
        t = ses_sunucu.start_idle_watch(7200)
        self.assertTrue(t.daemon)
        self.assertEqual(ses_sunucu._idle_s, 7200)
        ses_sunucu.stop_idle_watch()
        t.join(timeout=2)
        self.assertFalse(t.is_alive())


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": f"{self.tmp.name}/c", "XDG_DATA_HOME": f"{self.tmp.name}/d",
                                                "BELLEK_VAULT": self.tmp.name})
        self.env.start()
        self.quiet = mock.patch("sys.stdout", new=__import__("io").StringIO())
        self.quiet.start()

    def tearDown(self):
        self.quiet.stop()
        self.env.stop()
        self.tmp.cleanup()

    def args(self, op, **kw):
        return argparse.Namespace(op=op, python=None, port=None, servissiz=False, json=True, vault=None, **kw)

    def test_durum_when_not_installed(self):
        r = subprocess.run([sys.executable, str(BIN), "ses", "durum", "--json"], capture_output=True, text=True, timeout=60,
                           env=os.environ.copy(), stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        d = json.loads(r.stdout)
        self.assertFalse(d["enabled"])
        self.assertFalse(d["running"])

    def test_kur_without_service_writes_config_and_copies_server(self):
        calls = []

        def fake_run(cmd, **kw):
            calls.append(cmd)
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch("subprocess.run", fake_run), mock.patch("shutil.which", return_value=None):
            self.assertEqual(cli.cmd_ses(self.args("kur")), 0)
        cfg = ses.load_config()
        self.assertEqual(cfg["port"], 8890)
        self.assertTrue(Path(cfg["server"]).is_file())
        self.assertFalse(ses.unit_path().exists())  # systemctl yok: servis kurulmaz
        self.assertTrue(any("torch" in c for c in calls))

    def test_durum_reports_whether_the_model_is_in_ram(self):
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None):
            cli.cmd_ses(self.args("kur"))
        for loaded in (True, False):
            sys.stdout.seek(0)
            sys.stdout.truncate()
            with mock.patch.object(ses_api, "info", return_value={"ok": True, "loaded": loaded, "idle_minutes": 120}):
                self.assertEqual(cli.cmd_ses(self.args("durum")), 0)
            self.assertEqual(json.loads(sys.stdout.getvalue())["model_loaded"], loaded)

    def test_kur_failure_writes_no_config(self):
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1)):
            self.assertEqual(cli.cmd_ses(self.args("kur")), 1)
        self.assertIsNone(ses.load_config())

    def test_kaldir_removes_everything(self):
        with mock.patch("subprocess.run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value=None):
            cli.cmd_ses(self.args("kur"))
            self.assertEqual(cli.cmd_ses(self.args("kaldir")), 0)
        self.assertIsNone(ses.load_config())
        self.assertFalse(ses.data_dir().exists())


    def test_no_systemctl_call_without_own_unit_file(self):
        calls = []
        with mock.patch("subprocess.run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value="/usr/bin/systemctl"):
            self.assertEqual(cli.cmd_ses(self.args("kaldir")), 0)
        self.assertEqual(calls, [])

    def test_systemctl_used_when_own_unit_exists(self):
        ses.unit_path().parent.mkdir(parents=True, exist_ok=True)
        ses.unit_path().write_text("x", encoding="utf-8", newline="")
        calls = []
        with mock.patch("subprocess.run", lambda cmd, **kw: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0)), \
                mock.patch("shutil.which", return_value="/usr/bin/systemctl"):
            cli.cmd_ses(self.args("kaldir"))
        self.assertTrue(any("disable" in c for c in calls))
        self.assertFalse(ses.unit_path().exists())


if __name__ == "__main__":
    unittest.main()
