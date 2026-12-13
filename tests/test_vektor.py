"""S-79 isteğe bağlı vektör araması: sahte gömücüyle (fastembed/model YOK) depo, soket, birleştirme, fail-open."""
import io
import json
import os
import tempfile
import socket
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import constants as C
from bellek import recall, vektor
from tests.helpers import NOW, VaultCase, draft

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

# Sahte "kavram" uzayı: aynı kavramın sözcükleri aynı boyuta düşer (gerçek modelin eşanlam yakalamasının taklidi).
_CONCEPTS = [("kedi", "hayvan", "evcil"), ("ad", "isim", "ismi"), ("sunucu", "server", "makine"),
             ("parola", "şifre"), ("toplantı", "görüşme"), ("deniz", "tekne"), ("kitap", "roman"), ("zeplin",)]


def fake_embed(texts):
    out = np.zeros((len(texts), len(_CONCEPTS) + 1), dtype=np.float32)
    for n, t in enumerate(texts):
        low = t.lower()
        for d, words in enumerate(_CONCEPTS):
            out[n, d] = sum(low.count(w) for w in words)
        out[n, -1] = 0.05
        out[n] /= np.linalg.norm(out[n])
    return out


@unittest.skipIf(np is None, "numpy yok")
class StoreTest(VaultCase):
    def test_sync_cache_and_search(self):
        from bellek import vektor_sunucu as S
        a = self.w(draft("Kedimizin adı Pamuk."))[0].id
        b = self.w(draft("Sunucu portu 2222."))[0].id
        st = S.Store(self.root, fake_embed, fake_embed, "fake")
        self.assertEqual(st.sync(), 2)
        self.assertEqual(st.sync(), 0)
        hits = st.search("evcil hayvanımızın ismi", [a, b], 0.3, 5)
        self.assertEqual([h[0] for h in hits], [a])
        self.assertEqual(st.search("evcil hayvan", [b], 0.3, 5), [])  # izinli id dışı dönmez
        # Kalıcı önbellek: yeni süreç (yeni Store) yeniden gömmez
        st.close()
        for model, want in (("fake", 0), ("baska", 2)):  # yeni süreç yeniden gömmez; model değişince gömer
            s2 = S.Store(self.root, fake_embed, fake_embed, model)
            self.assertEqual(s2.sync(), want)
            s2.close()


@unittest.skipIf(np is None, "numpy yok")
class SocketTest(VaultCase):
    def setUp(self):
        super().setUp()
        # POSIX: kısa yol (unix soket yolu ≤108 bayt); Windows'ta /tmp yok, uç nokta dosyası geçici dizine yazılır
        self.run = Path(tempfile.mkdtemp(prefix="bv-", dir=None if os.name == "nt" else "/tmp"))
        cfgdir = self.tmp / "cfg"
        (cfgdir / "bellek").mkdir(parents=True)
        (cfgdir / "bellek" / "vektor.json").write_text(json.dumps({"enabled": True, "python": "/yok/python"}), encoding="utf-8", newline="")
        self.env = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.run), "XDG_CONFIG_HOME": str(cfgdir),
                                                "BELLEK_VEKTOR": "1"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        import shutil
        shutil.rmtree(self.run, ignore_errors=True)
        super().tearDown()

    def test_round_trip_and_recall_merge(self):
        from bellek import vektor_sunucu as S
        a = self.w(draft("Kedimizin adı Pamuk."))[0].id
        self.w(draft("Sunucu portu 2222."))
        th = threading.Thread(target=S.serve, args=(self.root,),
                              kwargs={"idle_s": 30, "embed": (fake_embed, fake_embed), "model": "fake", "out": io.StringIO()},
                              daemon=True)
        th.start()
        for _ in range(100):
            if vektor.request(self.root, {"op": "ping"}, 0.2):
                break
            time.sleep(0.05)
        st = vektor.request(self.root, {"op": "stat"}, 1)
        self.assertEqual(st["count"], 2)
        self.assertEqual(st["device"], "test")  # S-83: durum gerçekleşen cihazı gösterir
        # Sözcüksel arama bu sorguda hiçbir şey bulamaz; vektör katmanı bulur.
        res = recall.search(self.root, "evcil hayvanımızın ismi", scope="global", now=NOW, log=False, explain=True)
        self.assertEqual([h.id for h in res.hits], [a])
        self.assertIn("vector", res.hits[0].explain)
        self.assertEqual(res.candidates, res.returned + res.omitted_budget + res.omitted_threshold)
        # Kayıt eklenince sunucu eşitler
        c = self.w(draft("En sevdiğim roman Tutunamayanlar."))[0].id
        res = recall.search(self.root, "kitap", scope="global", now=NOW, log=False, vector=True, mode="explicit")
        self.assertIn(c, [h.id for h in res.hits])
        self.assertEqual(vektor.request(self.root, {"op": "quit"}, 1), {"ok": True})
        th.join(5)
        self.assertFalse(th.is_alive())
        self.assertFalse(vektor.socket_path(self.root).exists())

    def test_exits_when_vault_deleted(self):
        """Yetim sunucu: vault (geçici/test) silinince idle_s'yi beklemeden kapanır; ~700 MB RAM 2 saat tutulmaz."""
        from bellek import vektor_sunucu as S
        import shutil
        self.w(draft("Kedimizin adı Pamuk."))
        out = io.StringIO()
        with mock.patch.object(S, "VAULT_CHECK_S", 0.1, create=True):
            th = threading.Thread(target=S.serve, args=(self.root,),
                                  kwargs={"idle_s": 30, "embed": (fake_embed, fake_embed), "model": "fake", "out": out},
                                  daemon=True)
            th.start()
            for _ in range(100):
                if vektor.request(self.root, {"op": "ping"}, 0.2):
                    break
                time.sleep(0.05)
            self.assertEqual(vektor.request(self.root, {"op": "ping"}, 1), {"ok": True})
            sock = vektor.socket_path(self.root)
            shutil.rmtree(self.root)
            th.join(5)
        alive = th.is_alive()
        if alive:  # kırmızıda iş parçacığı askıda kalmasın
            vektor.request(self.root, {"op": "quit"}, 1)
            th.join(5)
        self.assertFalse(alive, "vault silindi ama sunucu açık kaldı")
        self.assertIn("vault silinmiş", out.getvalue())
        self.assertFalse(sock.exists())

    def _start(self, S, out, idle_s=30):
        th = threading.Thread(target=S.serve, args=(self.root,),
                              kwargs={"idle_s": idle_s, "embed": (fake_embed, fake_embed), "model": "fake", "out": out},
                              daemon=True)
        th.start()
        for _ in range(100):
            if vektor.request(self.root, {"op": "ping"}, 0.2):
                break
            time.sleep(0.05)
        self.assertEqual(vektor.request(self.root, {"op": "ping"}, 1), {"ok": True})
        return th

    @unittest.skipIf(os.name == "nt", "UNIX soketi devralma: Windows'ta taşıma TCP (TcpSocketTest sınar)")
    def test_exits_when_socket_taken_over(self):
        """Soketi başka süreç devraldıysa (yol silinip yeniden bağlandı) eski sunucu erişilemez kalır; kapanmalı ve
        yeni sahibin soketini silmemeli."""
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        out = io.StringIO()
        with mock.patch.object(S, "VAULT_CHECK_S", 0.1, create=True):
            th = self._start(S, out)
            sock = vektor.socket_path(self.root)
            sock.unlink()
            other = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            other.bind(str(sock))
            try:
                th.join(5)
                alive = th.is_alive()
                still = sock.exists()
            finally:
                other.close()
                sock.unlink(missing_ok=True)
        if alive:
            th.join(0)
        self.assertFalse(alive, "soketi devralınan sunucu açık kaldı")
        self.assertTrue(still, "eski sunucu yeni sahibin soketini sildi")

    def test_second_server_refused_while_first_busy(self):
        """İlk sunucu meşgulken ping zaman aşımına uğrarsa ikinci sunucu soketi çalmamalı (vault başına kilit)."""
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        out_a, out_b = io.StringIO(), io.StringIO()
        th = self._start(S, out_a)
        try:
            with mock.patch.object(S, "_alive", return_value=False):
                rc = S.serve(self.root, idle_s=0.2, embed=(fake_embed, fake_embed), model="fake", out=out_b)
            self.assertEqual(rc, 0)
            self.assertIn("zaten çalışıyor", out_b.getvalue())
            self.assertEqual(vektor.request(self.root, {"op": "ping"}, 1), {"ok": True})
        finally:
            vektor.request(self.root, {"op": "quit"}, 1)
            th.join(5)

    def test_idle_timeout_still_applies(self):
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        out = io.StringIO()
        with mock.patch.object(S, "VAULT_CHECK_S", 0.05, create=True):
            t0 = time.monotonic()
            S.serve(self.root, idle_s=0.3, embed=(fake_embed, fake_embed), model="fake", out=out)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("boşta, kapanıyor", out.getvalue())

    def test_no_server_spawns_and_fails_open(self):
        self.w(draft("Kedimizin adı Pamuk."))
        with mock.patch.object(vektor, "spawn") as sp:
            res = recall.search(self.root, "evcil hayvanımızın ismi", scope="global", now=NOW, log=False)
        self.assertEqual(res.hits, [])
        sp.assert_called_once()


@unittest.skipIf(np is None, "numpy yok")
class TcpSocketTest(SocketTest):
    """Windows taşıması (0.57.0): yerel TCP + uç nokta dosyası. `BELLEK_VEKTOR_TCP=1` ile aynı yol Linux'ta da sınanır;
    SocketTest'in bütün testleri bu taşımada da koşar."""

    def setUp(self):
        super().setUp()
        self.tcp_env = mock.patch.dict(os.environ, {"BELLEK_VEKTOR_TCP": "1"})
        self.tcp_env.start()

    def tearDown(self):
        self.tcp_env.stop()
        super().tearDown()

    def test_exits_when_socket_taken_over(self):
        """Uç nokta dosyasını başka bir sunucu devraldıysa eski sunucu kapanır ve yeni sahibin dosyasını silmez."""
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        with mock.patch.object(S, "VAULT_CHECK_S", 0.1, create=True):
            th = self._start(S, io.StringIO())
            ep = vektor.endpoint_path(self.root)
            yeni = {"port": 9, "token": "x" * 32, "pid": os.getpid()}
            ep.write_text(json.dumps(yeni), encoding="utf-8", newline="")
            th.join(5)
            alive = th.is_alive()
            kalan = vektor.read_endpoint(self.root)
        self.assertFalse(alive, "uç noktası devralınan sunucu açık kaldı")
        self.assertEqual(kalan, yeni, "eski sunucu yeni sahibin uç nokta dosyasını sildi")

    def test_endpoint_is_loopback_private_and_token_required(self):
        from bellek import vektor_sunucu as S
        self.w(draft("Kedimizin adı Pamuk."))
        th = self._start(S, io.StringIO())
        try:
            ep = vektor.read_endpoint(self.root)
            self.assertEqual(ep["pid"], os.getpid())
            self.assertGreaterEqual(len(ep["token"]), 32)
            if os.name != "nt":
                self.assertEqual(vektor.endpoint_path(self.root).stat().st_mode & 0o777, 0o600)
            # anahtarsız istek: sunucu yanıt vermeden kapatır
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect((vektor.LOOPBACK, ep["port"]))
            s.sendall(b'{"v": 1, "op": "stat"}\n')
            self.assertEqual(s.recv(4096), b"")
            s.close()
            # yanlış anahtar da reddedilir
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(2)
            s.connect((vektor.LOOPBACK, ep["port"]))
            s.sendall(json.dumps({"v": 1, "op": "stat", "t": "y" * 48}).encode() + b"\n")
            self.assertEqual(s.recv(4096), b"")
            s.close()
            self.assertEqual(vektor.request(self.root, {"op": "ping"}, 1), {"ok": True})
        finally:
            vektor.request(self.root, {"op": "quit"}, 1)
            th.join(5)
        self.assertIsNone(vektor.read_endpoint(self.root), "kapanan sunucu uç nokta dosyasını bırakmamalı")

    def test_dead_server_endpoint_fails_fast_without_connecting(self):
        """Windows'ta dinlenmeyen porta bağlanma ~2 sn sürer (ölçüldü): ölü pid'li uç noktada hiç bağlanılmaz."""
        ep = vektor.endpoint_path(self.root)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text(json.dumps({"port": 9, "token": "x" * 32, "pid": 2 ** 22 + 12345}), encoding="utf-8", newline="")
        with mock.patch.object(vektor.socket, "socket", side_effect=AssertionError("bağlanılmamalıydı")):
            t0 = time.monotonic()
            self.assertIsNone(vektor.request(self.root, {"op": "ping"}, 2))
        self.assertLess(time.monotonic() - t0, 0.2)

    def test_live_pid_but_closed_port_is_bounded(self):
        """Pid canlı ama port dinlenmiyorsa bağlanma CONNECT_TIMEOUT ile kesilir (kanca bütçesi)."""
        k = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        k.bind((vektor.LOOPBACK, 0))
        port = k.getsockname()[1]
        k.close()
        ep = vektor.endpoint_path(self.root)
        ep.parent.mkdir(parents=True, exist_ok=True)
        ep.write_text(json.dumps({"port": port, "token": "x" * 32, "pid": os.getpid()}), encoding="utf-8", newline="")
        t0 = time.monotonic()
        self.assertIsNone(vektor.request(self.root, {"op": "ping"}, 5))
        self.assertLess(time.monotonic() - t0, vektor.CONNECT_TIMEOUT + 0.5)

    def test_bad_endpoint_files_are_ignored(self):
        ep = vektor.endpoint_path(self.root)
        ep.parent.mkdir(parents=True, exist_ok=True)
        for bozuk in ("{", "[]", '{"port": 0, "token": "xxxxxxxxxxxxxxxxxxxx", "pid": 1}',
                      '{"port": 80, "token": "kisa", "pid": 1}', '{"port": 80, "token": "xxxxxxxxxxxxxxxxxxxx"}'):
            ep.write_text(bozuk, encoding="utf-8", newline="")
            self.assertIsNone(vektor.read_endpoint(self.root), bozuk)
            self.assertIsNone(vektor.request(self.root, {"op": "ping"}, 0.5))


class WindowsSpawnTest(unittest.TestCase):
    def test_detached_popen_breaks_away_from_job_and_falls_back(self):
        calls = []

        def fake_popen(cmd, **kw):
            calls.append(kw["creationflags"])
            if kw["creationflags"] & vektor._CREATE_BREAKAWAY_FROM_JOB:
                raise PermissionError("iş kopmaya izin vermiyor")
            return "proc"

        with mock.patch("subprocess.Popen", side_effect=fake_popen):
            self.assertEqual(vektor._popen_detached_windows(["py"], None, {}, "."), "proc")
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[0] & vektor._CREATE_BREAKAWAY_FROM_JOB)
        self.assertTrue(calls[1] & vektor._DETACHED_PROCESS)
        self.assertFalse(calls[1] & vektor._CREATE_BREAKAWAY_FROM_JOB)

    def test_venv_python_per_platform(self):
        v = Path("v")  # yamadan önce: os.name="nt" iken Path() Linux'ta WindowsPath kurmaya çalışır
        beklenen = v / "Scripts" / "python.exe"
        with mock.patch.object(vektor.os, "name", "nt"):
            got = vektor.venv_python(v)
        self.assertEqual(got, beklenen)
        if os.name != "nt":
            self.assertEqual(vektor.venv_python(v), v / "bin" / "python")

    def test_pid_alive(self):
        self.assertTrue(vektor.pid_alive(os.getpid()))
        self.assertFalse(vektor.pid_alive(2 ** 22 + 12345))


class MemTest(unittest.TestCase):
    def test_mem_mb_reports_rss_on_every_platform(self):
        """`vektor durum` RAM satırı: Linux'ta /proc, Windows'ta GetProcessMemoryInfo (0.57.0 öncesi Windows'ta None)."""
        from bellek import vektor_sunucu as S
        m = S.mem_mb()
        self.assertGreater(m.get("VmRSS") or 0, 1)
        self.assertGreaterEqual(m.get("VmHWM") or 0, m["VmRSS"])


class VcRedistTest(unittest.TestCase):
    def test_eksik_and_install_stops_before_download(self):
        from bellek import vcredist
        self.assertFalse(vcredist.eksik(loader=lambda d: None))

        def yok(d):
            if d == "msvcp140.dll":
                raise OSError("yok")
        self.assertTrue(vcredist.eksik(loader=yok))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(vcredist, "eksik", return_value=True), \
                mock.patch("subprocess.run") as run:
            res = vektor.install(Path(d), quiet=True)
        self.assertEqual(res["stage"], "vcredist")
        self.assertIn("Visual C++", res["reason"])
        run.assert_not_called()

    def test_kur_prefers_winget_then_signed_download(self):
        import subprocess
        from bellek import vcredist
        durum = {"eksik": True}
        seen = []

        def run(cmd, **kw):
            seen.append(cmd[0])
            if cmd[0] == "winget":
                return subprocess.CompletedProcess(cmd, 1, "", "kaynak yok")
            durum["eksik"] = False
            return subprocess.CompletedProcess(cmd, 0, "", "")
        res = vcredist.kur(run=run, which=lambda n: "C:/winget.exe", denetle=lambda: durum["eksik"])
        self.assertEqual((res["ok"], res["yol"]), (True, "indirme"))
        self.assertEqual(seen, ["winget", "powershell"])
        betik = vcredist._ps_betigi("x64")
        self.assertIn("https://aka.ms/vs/17/release/vc_redist.x64.exe", betik)
        self.assertIn("Get-AuthenticodeSignature", betik)
        self.assertIn("O=Microsoft Corporation", betik)
        self.assertIn("-Verb RunAs", betik)
        self.assertEqual(vcredist.kur(run=run, which=lambda n: None, denetle=lambda: False)["yol"], "gerekmez")

    def test_kur_reports_failure(self):
        import subprocess
        from bellek import vcredist
        res = vcredist.kur(run=lambda cmd, **kw: subprocess.CompletedProcess(cmd, 97, "", "imza geçersiz"),
                           which=lambda n: None, denetle=lambda: True)
        self.assertFalse(res["ok"])
        self.assertIn("97", res["neden"])


class TestHygiene(unittest.TestCase):
    def test_clean_env_subprocesses_disable_vector(self):
        """Temiz ortamla (env={"PATH": ...}) koşan test alt süreçleri tests/__init__'in BELLEK_VEKTOR=0'ını kaybeder,
        geliştiricinin gerçek vektor.json'ını okur ve her geçici vault için ~700 MB, 2 saat yaşayan sunucu açar."""
        import re
        bad = []
        for p in sorted(Path(__file__).parent.glob("test_*.py")):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r'env=\{"PATH"', line) and "BELLEK_VEKTOR" not in line and "CLEAN_ENV" not in line:
                    bad.append(f"{p.name}:{n}")
        self.assertEqual(bad, [], "temiz env BELLEK_VEKTOR=0 içermeli (helpers.CLEAN_ENV)")


class MergeTest(VaultCase):
    def setUp(self):
        super().setUp()
        texts = ["Zeplin raporu Ankara semalarındaki pazartesi uçuşunu anlatır.",
                 "Zeplin raporuna göre motor titreşimi arttı.",
                 "Eski zeplin raporu arşiv klasöründe duruyor.",
                 "Zeplin raporunun ekinde rüzgâr ölçümleri var.",
                 "İkinci zeplin raporu yakıt tüketimini karşılaştırır."]
        self.lex = [self.w(draft(t))[0].id for t in texts]
        for n, t in enumerate(["Mutfak dolabı", "Bisiklet zinciri", "Kahve makinesi", "Bahçe hortumu", "Kış lastiği",
                               "Kitaplık rafı", "Çay demliği", "Masa lambası", "Yazıcı kartuşu", "Halı yıkama",
                               "Kedi maması", "Diş fırçası", "Güneş gözlüğü", "Termos şişesi", "Kalem kutusu"]):
            self.w(draft(f"{t} {n + 2} gün önce yenilendi."))
        self.v1 = self.w(draft("Hava gemisi gözlemi Kapadokya üzerinde yapıldı."))[0].id
        self.v2 = self.w(draft("Balon turu sabah erken başlar."))[0].id

    def search(self, ret, **kw):
        with mock.patch.object(recall.vektor, "search", return_value=ret) as m:
            res = recall.search(self.root, "zeplin raporu", scope="global", now=NOW, log=False, vector=True,
                                explain=True, **kw)
        return res, m

    def test_order_lex_keep_then_vector_then_lex(self):
        base, _ = self.search(None)
        lex_order = [h.id for h in base.hits]
        self.assertEqual(sorted(lex_order), sorted(self.lex))
        res, m = self.search([(self.v1, 0.6), (lex_order[4], 0.55), (self.v2, 0.5)])
        keep = C.get("vektor_lex_keep")
        self.assertEqual([h.id for h in res.hits], lex_order[:keep] + [self.v1, lex_order[4]])
        self.assertEqual(res.hits[keep].explain["vector"], 0.6)
        # muhasebe: v1 ve v2 aday olur; lex[4] öne alındı
        self.assertEqual(res.candidates, base.candidates + 2)
        self.assertEqual(res.candidates, res.returned + res.omitted_budget + res.omitted_threshold)
        self.assertEqual(res.omitted_budget, 2)  # lex[3] ve dolum dışı kalan v2
        ids = m.call_args[0][2]
        self.assertIn(self.v1, ids)
        self.assertEqual(m.call_args[0][3], C.get("vektor_tau_strict"))

    def test_fail_open_identical(self):
        off = recall.search(self.root, "zeplin raporu", scope="global", now=NOW, log=False, vector=False)
        for ret in (None, []):
            res, _ = self.search(ret)
            self.assertEqual([h.id for h in res.hits], [h.id for h in off.hits])
            self.assertEqual((res.candidates, res.omitted_budget, res.omitted_threshold, res.reason),
                             (off.candidates, off.omitted_budget, off.omitted_threshold, off.reason))

    def test_exclude_scope_and_as_of(self):
        _, m = self.search([], exclude_ids={self.v1})
        self.assertNotIn(self.v1, m.call_args[0][2])
        res, m = self.search([(self.v1, 0.9)], as_of=NOW)
        m.assert_not_called()
        self.assertNotIn(self.v1, [h.id for h in res.hits])
        with mock.patch.object(recall.vektor, "search") as m2:
            recall.search(self.root, "zeplin", scope="global", now=NOW, log=False, vector=False)
            recall.search(self.root, "zeplin", scope="global", now=NOW, log=False)  # BELLEK_VEKTOR=0 (tests/__init__)
        m2.assert_not_called()

    def test_cli_scoped_query_carries_project_name(self):
        # Deney 5 (2026-12-03): CLI'da (explicit) proje kapsamlı sorgu vektöre proje adıyla gider; dil bağımsız biçim
        # "<kapsam>: <sorgu>". Kanca (strict) ve global sorgu değişmez (kancada alakasız sonuç 2 katına çıkıyordu).
        cases = [("explicit", "proje-x", "proje-x: zeplin raporu"), ("strict", "proje-x", "zeplin raporu"),
                 ("explicit", "global", "zeplin raporu")]
        for mode, scope, want in cases:
            with mock.patch.object(recall.vektor, "search", return_value=[]) as m:
                recall.search(self.root, "zeplin raporu", scope=scope, now=NOW, log=False, vector=True, mode=mode)
            self.assertEqual(m.call_args[0][1], want, (mode, scope))

    def test_logged_once(self):
        with mock.patch.object(recall.vektor, "search", return_value=[(self.v1, 0.6)]):
            recall.search(self.root, "zeplin raporu", scope="global", now=NOW, vector=True)
        from bellek import index
        conn = index.connect(self.root)
        try:
            rows = conn.execute("SELECT returned, hit_ids FROM recall_log").fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertIn(self.v1, rows[0]["hit_ids"])


class ConfigTest(unittest.TestCase):
    @unittest.skipUnless(vektor.supported(), "vektör araması bu platformda kapsam dışı (UNIX soketi yok)")
    def test_env_off_and_bad_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bellek" / "vektor.json"
            p.parent.mkdir()
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d, "BELLEK_VEKTOR": "1"}):
                self.assertIsNone(vektor.load_config())
                p.write_text("{bozuk", encoding="utf-8", newline="")
                self.assertIsNone(vektor.load_config())
                p.write_text(json.dumps({"enabled": True, "python": "/x/python"}), encoding="utf-8", newline="")
                self.assertTrue(vektor.enabled())
                with mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "0"}):
                    self.assertFalse(vektor.enabled())

    def test_spawn_rate_limited(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": d}), \
                mock.patch("subprocess.Popen") as po:
            root = Path(d) / "v"
            (root / ".index").mkdir(parents=True)
            cfg = {"python": "/x/python"}
            self.assertTrue(vektor.spawn(root, cfg))
            self.assertFalse(vektor.spawn(root, cfg))
            self.assertEqual(po.call_count, 1)
            self.assertIn("serve", po.call_args[0][0])

    def test_device_and_install_steps(self):
        """S-83: GPU isteğe bağlı; bilinmeyen/eksik cihaz CPU'dur. İki onnxruntime paketi aynı klasörü paylaşır:
        GPU yolunda CPU paketi kaldırılıp GPU paketi en son yeniden yazılır; CPU yolunda tersi."""
        self.assertEqual(vektor.device_of(None), "cpu")
        self.assertEqual(vektor.device_of({"device": "cuda"}), "cuda")
        self.assertEqual(vektor.device_of({"device": "tpu"}), "cpu")
        flat = lambda steps: [" ".join(s[1:]) for s in steps]
        g = flat(vektor.install_steps("/v/python", "cuda"))
        self.assertIn("uninstall -q -y onnxruntime", g[1])
        self.assertIn(vektor.ORT_GPU_PIN, g[2])
        self.assertIn(f"--force-reinstall --no-deps onnxruntime-gpu=={vektor.ORT_VERSION}", g[-1])
        c = flat(vektor.install_steps("/v/python", "cpu"))
        self.assertIn("uninstall -q -y onnxruntime-gpu", c[0])
        self.assertIn(vektor.FASTEMBED_PIN, c[1])
        self.assertIn(f"--force-reinstall --no-deps {vektor.ORT_CPU_PIN}", c[-1])

    def test_idle_is_two_hours(self):
        from bellek import constants as C
        self.assertEqual(C.get("vektor_idle_s"), 7200)  # S-83: kullanıcı 120 dk istedi


@unittest.skipUnless(vektor.supported(), "vektör araması bu platformda kapsam dışı (UNIX soketi yok)")
class SetupVektorTest(unittest.TestCase):
    """setup varsayılan CPU vektör kurulumu, --no-vektor / BELLEK_VEKTOR=0, --vektor uyumluluğu ve fail-open."""

    def setUp(self):
        import shutil
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-setup-vek-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.vault = self.home / "bellek"
        self.bindir = self.tmp / "bin"
        self.bindir.mkdir()
        # Hermetik PATH: makinedeki gerçek opencode/claude/systemctl sızmaz.
        for tool in ("python3", "sh", "env", "git", "dirname"):
            src = shutil.which(tool)
            if src and not (self.bindir / tool).exists():
                (self.bindir / tool).symlink_to(src)
        self.env = mock.patch.dict(os.environ, {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "PATH": str(self.bindir),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "XDG_RUNTIME_DIR": str(self.tmp / "run"),
            "BELLEK_GUNCELLEME": "0",
        })
        self.env.start()
        os.environ.pop("BELLEK_VEKTOR", None)
        self.addCleanup(self.env.stop)

    def _run_cli(self, *args):
        import contextlib
        from bellek import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(args))
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    def _fake_success_run(self, seen):
        import subprocess
        real_run = subprocess.run

        def fake_run(cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and cmd and (
                ("-m" in cmd and ("venv" in cmd or "pip" in cmd))
                or ("-c" in cmd and any("fastembed_model" in str(x) for x in cmd))
            ):
                seen.append(list(cmd))
                if "venv" in cmd:
                    vpy = Path(cmd[-1]) / "bin" / "python"
                    vpy.parent.mkdir(parents=True, exist_ok=True)
                    vpy.write_text("#!/bin/sh\n", encoding="utf-8", newline="")
                    return subprocess.CompletedProcess(cmd, 0, "", "")
                if "-c" in cmd:
                    mc = vektor.model_cache_dir()
                    mc.mkdir(parents=True, exist_ok=True)
                    (mc / "model_q4.onnx").write_bytes(b"ok")
                    return subprocess.CompletedProcess(cmd, 0, '{"boyut": 768, "device": "cpu"}\n', "")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return real_run(cmd, *a, **kw)

        return fake_run

    def test_setup_on_unsupported_platform_skips_quietly(self):
        # Windows: vektör kapsam dışıdır; kurulum denenmez, fail-open sayacı ve "vektör atlandı" commit'i yazılmaz.
        from bellek import audit
        with mock.patch.object(vektor, "supported", return_value=False), \
                mock.patch.object(vektor, "install") as inst, mock.patch.object(audit, "count") as cnt:
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        inst.assert_not_called()
        self.assertFalse([c for c in cnt.call_args_list if c.kwargs.get("where") == "setup:vektor"])
        self.assertIn("vektör: bu platformda desteklenmiyor", out)

    def test_setup_without_flags_runs_cpu_install_and_writes_config(self):
        seen = []
        with mock.patch("subprocess.run", side_effect=self._fake_success_run(seen)):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertTrue(vektor.config_path().is_file())
        cfg = json.loads(vektor.config_path().read_text(encoding="utf-8"))
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["device"], "cpu")
        self.assertFalse(any(vektor.ORT_GPU_PIN in c for c in seen), "setup GPU kurmamalı")
        self.assertIn("vektör:", out)

    def test_setup_vektor_flag_accepted_backward_compat(self):
        seen = []
        with mock.patch("subprocess.run", side_effect=self._fake_success_run(seen)):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects", "--vektor")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertTrue(vektor.config_path().is_file())
        self.assertIn("vektör:", out)

    def test_setup_without_flags_failure_is_fail_open_cleans_venv_and_counts(self):
        import subprocess
        from bellek import audit, doctor, vcs
        real_run = subprocess.run

        def fake_run(cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and cmd and "-m" in cmd and "venv" in cmd:
                vpy = Path(cmd[-1]) / "bin" / "python"
                vpy.parent.mkdir(parents=True, exist_ok=True)
                vpy.write_text("#!/bin/sh\n", encoding="utf-8", newline="")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if isinstance(cmd, (list, tuple)) and cmd and "-m" in cmd and "pip" in cmd and "install" in cmd:
                return subprocess.CompletedProcess(cmd, 1, "", "ERROR: No matching distribution found for fastembed\n")
            if isinstance(cmd, (list, tuple)) and cmd and "-m" in cmd and "pip" in cmd and "uninstall" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return real_run(cmd, *a, **kw)

        with mock.patch("subprocess.run", side_effect=fake_run):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0, f"vektör arızası setup'ı düşürmemeli: out={out}\nerr={err}")
        self.assertFalse((vektor.data_dir() / "venv").exists(), "yarım venv silinmeli")
        self.assertFalse(vektor.config_path().exists(), "başarısız kurulumda vektor.json yazılmamalı")
        vlines = [ln for ln in out.splitlines() if "vektör:" in ln]
        self.assertEqual(len(vlines), 1, out)
        self.assertIn("bellek vektor kur", vlines[0])
        counters = audit.read_counters(self.vault)
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "setup:vektor" for c in counters), counters)
        # Recall sözcüksel olarak çalışmaya devam etmeli ve doctor TAMAM dönmeli.
        rc_rec, _, err_rec = self._run_cli("recall", "deneme", "--vault", str(self.vault))
        self.assertEqual(rc_rec, 0, err_rec)
        if vcs.is_repo(self.vault):
            self.assertEqual(vcs.pending(self.vault), [], "setup kirli dosya bırakmamalı")
        rep = doctor.check(self.vault, NOW)
        self.assertTrue(rep["ok"], rep["errors"])

    def test_setup_no_vektor_flag_and_env_zero_skip_vector(self):
        import subprocess
        seen = []
        real_run = subprocess.run

        def spy_run(cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and any(x in cmd for x in ("venv", "pip")):
                seen.append(cmd)
            return real_run(cmd, *a, **kw)

        with mock.patch("subprocess.run", side_effect=spy_run):
            rc, out, err = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects", "--no-vektor")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertEqual(seen, [], "--no-vektor venv/pip çalıştırmamalı")
        self.assertFalse(vektor.config_path().exists())
        self.assertNotIn("vektör:", out)

        v2 = self.home / "bellek-env0"
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR": "0"}), mock.patch("subprocess.run", side_effect=spy_run):
            rc2, out2, err2 = self._run_cli("setup", str(v2), "--host", "claude", "--no-projects")
            rc3, out3, err3 = self._run_cli("setup", str(v2), "--host", "claude", "--no-projects", "--vektor")
        self.assertEqual((rc2, rc3), (0, 0), f"err2={err2}\nerr3={err3}")
        self.assertEqual(seen, [], "BELLEK_VEKTOR=0 kurulumda indirmeyi kapalı tutmalı")
        self.assertNotIn("vektör:", out2)
        self.assertNotIn("vektör:", out3)

    def test_setup_vektor_skips_if_already_installed(self):
        import subprocess
        venv_py = vektor.data_dir() / "venv" / "bin" / "python"
        venv_py.parent.mkdir(parents=True, exist_ok=True)
        venv_py.write_text("#!/bin/sh\n", encoding="utf-8", newline="")
        mc = vektor.model_cache_dir()
        mc.mkdir(parents=True, exist_ok=True)
        (mc / "model_q4.onnx").write_bytes(b"ok")
        vektor.config_path().parent.mkdir(parents=True, exist_ok=True)
        vektor.config_path().write_text(json.dumps({"enabled": True, "python": str(venv_py), "device": "cpu"}), encoding="utf-8", newline="")
        seen = []
        real_run = subprocess.run

        def spy_run(cmd, *a, **kw):
            if isinstance(cmd, (list, tuple)) and any(x in cmd for x in ("venv", "pip")):
                seen.append(cmd)
            return real_run(cmd, *a, **kw)

        with mock.patch("subprocess.run", side_effect=spy_run):
            rc, out, _ = self._run_cli("setup", str(self.vault), "--host", "claude", "--no-projects")
        self.assertEqual(rc, 0)
        self.assertEqual(seen, [], "zaten kuruluysa yeniden kurmamalı")
        self.assertIn("zaten kurulu", out)


if __name__ == "__main__":
    unittest.main()


class ServeElle(VaultCase):
    """`bellek vektor serve` sistem Python'unda elle çalıştırılınca iç hata kaydı değil yol gösteren ileti."""

    def test_gomme_paketi_yoksa_ileti_ve_kayit_yok(self):
        import contextlib
        import importlib.util
        from bellek import cli
        gercek = importlib.util.find_spec
        err = io.StringIO()
        with mock.patch.object(importlib.util, "find_spec",
                               side_effect=lambda ad, *a, **k: None if ad == "fastembed" else gercek(ad, *a, **k)), \
                mock.patch("bellek.vektor_sunucu.serve") as srv, contextlib.redirect_stderr(err):
            rc = cli.main(["vektor", "serve", "--vault", str(self.root)])
        self.assertEqual(rc, 1)
        srv.assert_not_called()
        self.assertIn("fastembed", err.getvalue())
        self.assertIn("bellek vektor kur", err.getvalue())
        self.assertFalse((self.root / ".index" / "hatalar.json").exists())


@unittest.skipUnless(hasattr(os, "getuid") and hasattr(socket, "AF_UNIX"), "POSIX dizin sahipliği")
class CalismaDiziniTest(unittest.TestCase):
    """Soket dizini başkasının yazabildiği (ya da bağlantı olan) yerdeyse istemci bağlanmaz, sunucu kurulmaz."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-vcd-"))
        self.root = self.tmp / "v"
        self.root.mkdir()
        self.d = self.tmp / "run"
        self.d.mkdir()
        self.sock = self.d / "s.sock"
        self.gercek_socket_path = vektor.socket_path
        p = mock.patch.object(vektor, "socket_path", lambda root: self.sock)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def _dinle(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.bind(str(self.sock))
        s.listen(1)
        self.addCleanup(s.close)

    def test_herkesin_yazdigi_dizine_baglanmaz(self):
        os.chmod(self.d, 0o777)
        self._dinle()
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR_TCP": ""}):
            got = vektor.connect(self.root, 0.5)
        if got:
            got[0].close()
        self.assertIsNone(got, "başka kullanıcının kurabileceği sokete sorgu gönderilmemeli")
        self.assertFalse(vektor.spawn(self.root, {}))
        out = io.StringIO()
        from bellek import vektor_sunucu as S
        self.assertEqual(S.serve(self.root, idle_s=1, embed=(lambda *a: [], lambda *a: []), sock=self.sock, out=out), 1)
        self.assertIn("özel değil", out.getvalue())

    def test_baglanti_dizin_reddedilir_ozel_dizin_kabul(self):
        gercek = self.tmp / "gercek"
        gercek.mkdir(mode=0o700)
        os.symlink(gercek, self.tmp / "bag")
        self.assertFalse(vektor.calisma_dizini_guvenli(self.tmp / "bag"))
        os.chmod(self.d, 0o700)
        self.assertTrue(vektor.calisma_dizini_guvenli(self.d))
        self.assertTrue(vektor.calisma_dizini_guvenli(self.tmp / "yok"))
        self._dinle()
        with mock.patch.dict(os.environ, {"BELLEK_VEKTOR_TCP": ""}):
            got = vektor.connect(self.root, 0.5)
        self.assertIsNotNone(got)
        got[0].close()

    def test_herkesin_yazdigi_xdg_runtime_kullanilmaz(self):
        os.chmod(self.d, 0o777)
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(self.d)}):
            yol = self.gercek_socket_path(self.root)
        self.assertNotEqual(yol.parent, self.d)
        self.assertEqual(yol.parent.name, f"bellek-{os.getuid()}")
