"""Otomatik senkron ve GitHub kurulumu (S-61): onay modeli, private doğrulaması, kanca tetiklemesi.

AĞ YOKTUR: `gh` sahte bir betikle (temp PATH) ya da `github` fonksiyonları mock'lanarak taklit edilir;
"uzak" temp dizindeki yerel bir bare depodur. Hiçbir test gerçek GitHub'a/git remote'a bağlanmaz.
"""

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import constants as C, github, githubkur, onay, senkron, shellgate, vault, vcs

from .helpers import NOW, draft, fake_cli


def _olu_pid() -> int:
    """Bitmiş ve toplanmış (zombi değil) bir çocuk sürecin pid'i: canlılık denetiminde ölü görünür."""
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"
ISOLATED = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "BELLEK_NO_GIT": ""}
IDENT = ("-c", "user.name=test", "-c", "user.email=test@localhost")


def git(root, *args):
    return subprocess.run(["git", *IDENT, "-C", str(root), *args], capture_output=True, text=True)


def fake_gh(path: Path, *, private=True, exists=True, size=0, auth_ok=True, calls: Path | None = None) -> Path:
    """Sahte `gh`: auth status / api repos / repo create / config get. Çağrılar `calls` dosyasına yazılır."""
    log_path = calls or (path.parent / "calls.txt")
    sh_body = f"""
echo "$@" >> {log_path}
case "$1" in
  auth) exit {0 if auth_ok else 1} ;;
  config) echo https; exit 0 ;;
  api)
    if [ "$2" = "user" ]; then echo sahip; exit 0; fi
    case "$2" in
      repos/*)
        if [ "{1 if exists else 0}" = "1" ]; then
          echo '{{"private": {str(private).lower()}, "size": {size}}}'; exit 0
        fi
        echo "HTTP 404: Not Found" >&2; exit 1 ;;
    esac
    exit 0 ;;
  repo) exit 0 ;;
esac
exit 0
"""
    py_body = (
        "import json, sys\n"
        f"with open({str(log_path)!r}, 'a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(sys.argv[1:]) + '\\n')\n"
        "a = sys.argv[1:]\n"
        "if not a:\n"
        "    sys.exit(0)\n"
        "if a[0] == 'auth':\n"
        f"    sys.exit({0 if auth_ok else 1})\n"
        "if a[0] == 'config':\n"
        "    print('https'); sys.exit(0)\n"
        "if a[0] == 'api':\n"
        "    if len(a) > 1 and a[1] == 'user':\n"
        "        print('sahip'); sys.exit(0)\n"
        "    if len(a) > 1 and a[1].startswith('repos/'):\n"
        f"        if {bool(exists)!r}:\n"
        f"            print(json.dumps({{'private': {bool(private)!r}, 'size': {int(size)!r}}})); sys.exit(0)\n"
        "        sys.stderr.write('HTTP 404: Not Found\\n'); sys.exit(1)\n"
        "    sys.exit(0)\n"
        "sys.exit(0)\n"
    )
    return fake_cli(path.parent, path.name, sh_body, py_body)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-oto-"))
        self._env = mock.patch.dict(os.environ, ISOLATED)
        self._env.start()
        for k in ("GITHUB_TOKEN", "GH_TOKEN", "CLAUDECODE", "CODEX_SANDBOX", "OPENCODE", "BELLEK_AGENT",
                  "DISPLAY", "WAYLAND_DISPLAY"):
            os.environ.pop(k, None)
        self.root = vault.init_vault(self.tmp / "v")
        vcs.init(self.root, NOW)
        self.bare = self.tmp / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.bare)], check=True)
        self.branch = git(self.root, "symbolic-ref", "--short", "HEAD").stdout.strip()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls.txt"

    def tearDown(self):
        self._env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write(self, text, root=None):
        root = Path(root or self.root)
        (rec,) = vault.write(root, [draft(text)], now=NOW, turn_id="t")
        vcs.commit(root, NOW, f"bellek: {text}")
        return rec

    def gh(self, **kw):
        return fake_gh(self.bin / "gh", calls=self.calls, **kw)

    def pathenv(self):
        return mock.patch.dict(os.environ, {"PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}"})


class GithubModule(Base):
    def test_remote_slug_forms(self):
        cases = {
            "https://github.com/sahip/depo.git": "sahip/depo",
            "https://github.com/sahip/depo": "sahip/depo",
            "git@github.com:sahip/depo.git": "sahip/depo",
            "ssh://git@github.com/sahip/depo.git": "sahip/depo",
            "https://user:pw@github.com/sahip/depo/": "sahip/depo",
            str(self.bare): None,
            "https://gitlab.com/sahip/depo.git": None,
            "ext::sh -c pwn": None,
            "": None,
        }
        for url, want in cases.items():
            self.assertEqual(github.remote_slug(url), want, url)

    def test_auth_prefers_gh_and_hides_token(self):
        self.gh()
        with self.pathenv():
            a = github.auth()
        self.assertTrue(a["ok"])
        self.assertEqual(a["yontem"], "gh")
        self.assertEqual(a["kullanici"], "sahip")
        # Belirteç alt süreç ortamına GEÇMEZ, iletiye de girmez.
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "gizli-belirtec"}):
            self.assertNotIn("gizli-belirtec", json.dumps(github._env()))
            self.assertNotIn("gizli-belirtec", github._scrub("hata gizli-belirtec"))

    def test_no_auth_reported(self):
        with mock.patch.object(github, "gh", return_value=None):
            a = github.auth()
        self.assertFalse(a["ok"])
        self.assertIn("gh kurulu değil", a["hata"])

    def test_repo_state_and_private(self):
        self.gh(private=True, exists=True, size=12)
        with self.pathenv():
            st = github.repo_state("sahip", "depo")
            self.assertEqual((st["durum"], st["private"]), ("var", True))
            self.assertTrue(st["dolu"])
            self.assertTrue(github.repo_is_private("sahip", "depo"))
        self.gh(private=True, exists=False)
        with self.pathenv():
            self.assertEqual(github.repo_state("sahip", "depo")["durum"], "yok")
            self.assertIsNone(github.repo_is_private("sahip", "depo"))

    def test_public_repo_reported_public(self):
        self.gh(private=False, exists=True)
        with self.pathenv():
            self.assertFalse(github.repo_is_private("sahip", "depo"))


class Kur(Base):
    def test_public_repo_refused(self):
        self.gh(private=False, exists=True, size=10)
        with self.pathenv():
            with self.assertRaises(githubkur.KurError) as ctx:
                githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        self.assertIn("PUBLIC", str(ctx.exception))
        self.assertEqual(senkron.list_remotes(self.root), [])
        self.assertIsNone(__import__("bellek.gate", fromlist=["gate"]).load_policy_file(self.root).get("senkron"))  # 0.95.0: ayar yazılmadı (varsayılan açık, gönderim kapılarla korunur)

    def test_unknown_state_aborts(self):
        # gh yok, token yok → durum "bilinmiyor": kurulum başlamaz.
        with mock.patch.object(github, "gh", return_value=None):
            with self.assertRaises(githubkur.KurError) as ctx:
                githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        self.assertIn("kimliği yok", str(ctx.exception))

    def test_second_device_gets_clone_instructions(self):
        # Uzak depo dolu ve ilgisiz geçmişli: yabancı geçmiş itilmez.
        other = self.tmp / "other"
        subprocess.run(["git", "init", "-q", str(other)], check=True)
        (other / "x.txt").write_text("başka geçmiş", encoding="utf-8", newline="")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "başka")
        git(other, "remote", "add", "origin", str(self.bare))
        git(other, "push", "-q", "origin", f"HEAD:refs/heads/{self.branch}")
        subprocess.run(["git", "-C", str(self.bare), "symbolic-ref", "HEAD", f"refs/heads/{self.branch}"], check=True)
        self.write("Bu cihazın kendi kaydı.")        # gh/api yerel bare'ı göstermiyor; ağ adımını geçmek için clone_url'u bare'a çevir.
        with self.pathenv(), mock.patch.object(github, "clone_url", return_value=str(self.bare)):
            self.gh(private=True, exists=True, size=10)
            with self.assertRaises(githubkur.KurError) as ctx:
                githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        self.assertIn("github baglan", str(ctx.exception))
        self.assertIn("setup", str(ctx.exception))
        self.assertEqual(senkron.list_remotes(self.root), [])

    def test_full_flow_private_remote_and_auto_sync(self):
        """Kurulum: private doğrula → uzak yaz → gizlilik → ilk push → otomatik senkron (policy.json)."""
        self.write("İlk gönderilecek kayıt.")
        with self.pathenv(), mock.patch.object(github, "clone_url", return_value=str(self.bare)):
            self.gh(private=True, exists=True, size=0)
            res = githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        self.assertTrue(res["ok"], res)
        self.assertEqual(senkron.remote_url(self.root, "origin"), str(self.bare))
        self.assertTrue(senkron.otomatik_etkin(self.root))
        pol = json.loads((self.root / "policy.json").read_text(encoding="utf-8"))
        self.assertEqual(pol["senkron"], {"otomatik": True, "uzak": "origin"})
        # İlk gönderim uzak dala ulaştı (sonradan policy commit'i geldi: uç HEAD'e eşit olmayabilir).
        tree = git(self.bare, "ls-tree", "-r", "--name-only", f"refs/heads/{self.branch}").stdout
        self.assertIn("policy.json", tree)
        self.assertTrue([x for x in tree.splitlines() if x.startswith("notes/")], tree)
        # Kurulum commit'i policy.json'u motor yazımı olarak aldı: kurcalama bulgusu yok.
        from bellek import doctor
        self.assertEqual(doctor.check(self.root, NOW)["errors"], [])

    def test_secret_blocks_first_push(self):
        from bellek import gizlilik
        self.write("Sır taşıyan kayıt.")
        fake = {"ok": False, "secrets": [{"path": "pinned/x.md", "line": 1, "pattern": "github_token"}],
                "abs_paths": 0, "emails": 0, "scanned": {}}
        with self.pathenv(), mock.patch.object(github, "clone_url", return_value=str(self.bare)), \
                mock.patch.object(gizlilik, "push_check", return_value=fake):
            self.gh(private=True, exists=True, size=0)
            with self.assertRaises(githubkur.KurError) as ctx:
                githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        self.assertIn("gizlilik", str(ctx.exception))
        self.assertIsNone(__import__("bellek.gate", fromlist=["gate"]).load_policy_file(self.root).get("senkron"))  # 0.95.0: ayar yazılmadı (varsayılan açık, gönderim kapılarla korunur)
        tip = git(self.bare, "rev-parse", "--verify", "-q", f"refs/heads/{self.branch}")
        self.assertNotEqual(tip.returncode, 0, "sır varken hiçbir şey gönderilmez")


class Otomatik(Base):
    def enable(self, otomatik=True):
        """Onayı policy.json'a yaz ve motor commit'iyle işle (gerçek akıştaki `githubkur.kur` gibi)."""
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, otomatik, "origin")
        vcs.commit(self.root, NOW, "bellek: otomatik senkron", trusted=(vcs.POLICY_FILE,))

    def test_policy_key_does_not_change_gate(self):
        from bellek import gate
        before = gate.policy_sha256(self.root)
        senkron.otomatik_yaz(self.root, True, "origin")
        self.assertNotEqual(gate.policy_sha256(self.root), before)  # politika metni değişti...
        for t in ("notes/x.md", "policy.json", "bellek", "log/2026-01-01.jsonl", "src/a.py"):
            self.assertEqual(gate.decide(self.root, "policy", {"target": t}).permit,
                             gate.decide_with(gate.DEFAULT_POLICY, self.root, "policy", {"target": t}).permit, t)
        # ...ama kapı kararları DEĞİŞMEZ; yeni anahtar sadece fazladan bir alandır.
        gaps = gate.policy_gaps(gate.load_policy_file(self.root))
        self.assertEqual(gaps, {"missing": [], "looser": {}})

    def test_sync_auto_pushes_without_tty_when_enabled(self):
        self.write("Otomatik gönderilecek kayıt.")
        self.enable()
        with mock.patch.object(github, "repo_is_private", return_value=True):
            res = senkron.run_auto(self.root, NOW)
        self.assertTrue(res["ok"] and res["push"], res)
        self.assertTrue(senkron.load_state(self.root)["son"]["ok"])

    def test_sync_auto_refused_when_disabled(self):
        self.write("Elle gönderilecek kayıt.")
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, False, "origin")  # 0.95.0: varsayılan açık; yalnız açık kapatma reddeder
        with self.assertRaises(senkron.SyncError) as ctx:
            senkron.run_auto(self.root, NOW)
        self.assertIn("otomatik senkron açık değil", str(ctx.exception))
        tip = git(self.bare, "rev-parse", "--verify", "-q", f"refs/heads/{self.branch}")
        self.assertNotEqual(tip.returncode, 0, "otomatik kapalıyken gönderim yok")

    def test_public_remote_disables_auto(self):
        self.write("Public depoya gitmemeli.")
        self.enable()
        with mock.patch.object(github, "repo_is_private", return_value=False), \
                mock.patch.object(senkron, "remote_url", return_value="https://github.com/sahip/depo.git"):
            res = senkron.run_auto(self.root, NOW)
        self.assertFalse(res["ok"])
        self.assertFalse(res["push"])
        self.assertIn("PUBLIC", res["push_engellendi"])
        self.assertFalse(senkron.otomatik_etkin(self.root), "public depo: otomatik senkron kapatılır")
        self.assertFalse(senkron.load_state(self.root)["son"]["ok"])

    def test_cli_sync_auto_skips_github_remote_when_offline_but_fresh_cache(self):
        """Doğrulama yapılamıyor ama son başarılı doğrulama 7 günden yeni: gönderim yapılır."""
        self.write("Eski onayla gönderim.")
        self.enable()
        senkron.save_state(self.root, {"gizlilik": {"slug": "sahip/depo", "private": True, "ts": NOW}})
        url = "https://github.com/sahip/depo.git"
        with mock.patch.object(github, "repo_is_private", return_value=None), \
                mock.patch.object(senkron, "anonim_okunur", return_value=None):
            k = senkron.gizlilik_karari(self.root, url, "2026-11-17T12:00:00Z")
        self.assertTrue(k["ok"])
        self.assertEqual(k["nasil"], "eski_onay")

    def test_privacy_cache(self):
        url = "https://github.com/sahip/depo.git"
        with mock.patch.object(github, "repo_is_private", return_value=True) as api:
            k1 = senkron.gizlilik_karari(self.root, url, NOW)
            k2 = senkron.gizlilik_karari(self.root, url, "2026-11-12T12:30:00Z")
            self.assertEqual((k1["nasil"], k2["nasil"]), ("api", "onbellek"))
            self.assertEqual(api.call_count, 1)
            # S-115: önbellek 1 saat; depo herkese açılırsa gönderim en geç bir saat içinde durur.
            self.assertEqual(C.get("senkron_gizlilik_cache_saat"), 1)
            self.assertEqual(senkron.gizlilik_karari(self.root, url, "2026-11-12T13:00:01Z")["nasil"], "api")
            self.assertEqual(api.call_count, 2)
        # Süre dolunca yeniden sorulur; API erişilemezse ve önbellek 7 günden eskiyse gönderim atlanır.
        with mock.patch.object(github, "repo_is_private", return_value=None), \
                mock.patch.object(senkron, "anonim_okunur", return_value=None):
            k3 = senkron.gizlilik_karari(self.root, url, "2026-11-17T12:00:01Z")
            self.assertTrue(k3["ok"], k3)  # < 7 gün: eski onayla devam
            k4 = senkron.gizlilik_karari(self.root, url, "2026-11-30T12:00:00Z")
        self.assertFalse(k4["ok"])
        self.assertEqual(k4["nasil"], "bilinmiyor")

    def test_local_remote_has_no_privacy_concept(self):
        self.assertTrue(senkron.gizlilik_karari(self.root, str(self.bare), NOW)["nasil"] == "yerel")

    def test_cli_otomatik_disable_is_allowed_without_tty(self):
        self.enable()
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), "senkron", "otomatik", "--kapat"], capture_output=True,
                           text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(senkron.otomatik_etkin(self.root))
        self.assertIn("KAPATILDI", r.stdout)

    def test_cli_otomatik_enable_needs_consent(self):
        self.enable(False)
        senkron.set_remote(self.root, str(self.bare))
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), "senkron", "otomatik", "--ac"], capture_output=True,
                           text=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
        self.assertEqual(r.returncode, 1)
        self.assertIn("onay", r.stderr)
        self.assertFalse(senkron.otomatik_etkin(self.root))


class Kanca(Base):
    """Kanca: onaylıysa ayrık süreç başlatır; aralık/kilit ile debounce; asla bloklamaz."""

    def enable(self):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        vcs.commit(self.root, NOW, "bellek: otomatik senkron", trusted=(vcs.POLICY_FILE,))

    def fake_popen(self):
        calls = []

        class P:
            # Sabit sayı (eskiden 4242) makinede yaşayan bir süreç ya da İŞ PARÇACIĞI kimliğine denk gelebiliyordu
            # (Linux'ta kill(tid, 0) başarılı): sahte çocuk "çalışıyor" sayılıp test ortama göre düşüyordu.
            # Bilerek bitmiş ve toplanmış bir çocuğun pid'i: kısa süre içinde yeniden kullanılmaz.
            pid = _olu_pid()

        def popen(cmd, **kw):
            calls.append((cmd, kw))
            return P()
        return calls, popen

    def test_spawn_detached_and_debounced(self):
        self.enable()
        calls, popen = self.fake_popen()
        r1 = senkron.spawn_auto(self.root, NOW, popen=popen)
        self.assertTrue(r1["tetiklendi"])
        cmd, kw = calls[0]
        self.assertIn("sync", cmd)
        self.assertIn("--otomatik", cmd)
        self.assertTrue(kw["start_new_session"])
        for k in ("stdin", "stdout", "stderr"):
            self.assertEqual(kw[k], subprocess.DEVNULL)
        # Aralık içinde (300 sn) tetik KAYBOLMAZ (S-69): aralık dolunca çalışacak gecikmeli tek süreç başlar.
        r2 = senkron.spawn_auto(self.root, "2026-11-12T12:01:00Z", popen=popen)
        self.assertTrue(r2["tetiklendi"])
        self.assertEqual(r2["gecikmeli"], 241)  # 300 - 60 + 1
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0][calls[1][0].index("--gecikme") + 1], "241")
        # Aralık dolduğunda bekletme yok.
        senkron.spawn_auto(self.root, "2026-11-12T12:05:01Z", popen=popen)
        self.assertNotIn("--gecikme", calls[2][0])
        self.assertEqual(len(calls), 3)
        # Aralık geçti ama kilit canlı (başka bir süreç senkronluyor): yine tetiklenmez.
        senkron.kilit_yolu(self.root).write_text(json.dumps({"pid": 1, "ts": "2026-11-12T12:05:00Z"}),
                                                  encoding="utf-8", newline="")
        try:
            with mock.patch("bellek.locking._pid_alive", return_value=True):
                r3 = senkron.spawn_auto(self.root, "2026-11-12T12:10:00Z", popen=popen)
        finally:
            senkron.kilit_birak(self.root)
        self.assertFalse(r3["tetiklendi"])
        self.assertEqual(r3["neden"], "çalışıyor")

    def test_no_spawn_when_disabled_or_no_remote(self):
        calls, popen = self.fake_popen()
        self.assertEqual(senkron.spawn_auto(self.root, NOW, popen=popen)["neden"], "uzak yok")  # varsayılan açık
        senkron.otomatik_yaz(self.root, False, "origin")
        self.assertEqual(senkron.spawn_auto(self.root, NOW, popen=popen)["neden"], "kapalı")
        senkron.otomatik_yaz(self.root, True, "origin")
        self.assertEqual(senkron.spawn_auto(self.root, NOW, popen=popen)["neden"], "uzak yok")
        self.assertEqual(calls, [])

    def test_hook_session_start_and_stop_spawn(self):
        from bellek.hosts import hook
        self.enable()
        calls, popen = self.fake_popen()
        real = senkron.spawn_auto

        def fake_spawn(r, n, **kw):
            return real(r, n, popen=popen, **kw)

        with mock.patch.object(senkron, "spawn_auto", side_effect=fake_spawn):
            out = hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1"}, None, NOW)
            self.assertTrue(out)
            self.assertEqual(len(calls), 1)
            self.assertIn("--otomatik", calls[0][0])
            # Stop: tur sonu commit'inden sonra aralık dolmadıysa tetik kaybolmaz, gecikmeli süreç başlar (S-69).
            hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": "s1"}, None,
                        "2026-11-12T12:01:00Z")
        self.assertEqual(len(calls), 2)
        self.assertIn("--gecikme", calls[1][0])

    def test_session_end_waits_for_the_five_minute_floor(self):
        # 2026-12-13 (kullanıcı kuralı): kasa senkronu 5 dakikada bir — oturum sonu aralığı ATLAMAZ.
        # Son fırsat kaybolmaz: aralık dolunca çalışacak gecikmeli süreç başlar (S-69 kuyruğu).
        from bellek.hosts import hook
        self.enable()
        calls, popen = self.fake_popen()
        real = senkron.spawn_auto

        def fake_spawn(r, n, **kw):
            return real(r, n, popen=popen, **kw)

        with mock.patch.object(senkron, "spawn_auto", side_effect=fake_spawn):
            hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1"}, None, NOW)
            hook.handle("claude", self.root, {"hook_event_name": "SessionEnd", "session_id": "s1"}, None,
                        "2026-11-12T12:01:30Z")
        self.assertEqual(len(calls), 2)
        self.assertIn("--gecikme", calls[1][0])
        self.assertEqual(calls[1][0][calls[1][0].index("--gecikme") + 1], "211")  # 300 - 90 + 1

    def test_session_idle_summary_is_synced(self):
        # Oturum boşta/sonu özeti commit edilince de senkron tetiklenir (önceden bir sonraki oturumu bekliyordu).
        from bellek.hosts import hook
        self.enable()
        seen = []
        with mock.patch.object(senkron, "spawn_auto", side_effect=lambda r, n, **kw: seen.append(n) or {}):
            hook.handle("opencode", self.root, {"hook_event_name": "SessionStart", "session_id": "s9"}, None, NOW)
            hook.handle("opencode", self.root, {"hook_event_name": "SessionIdle", "session_id": "s9"}, None,
                        "2026-11-12T13:00:00Z")
        self.assertIn("2026-11-12T13:00:00Z", seen)

    def test_hook_never_fails_when_spawn_breaks(self):
        from bellek.hosts import hook
        self.enable()
        with mock.patch.object(senkron, "spawn_auto", side_effect=RuntimeError("patladı")):
            out = hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1"}, None, NOW)
        self.assertIn("additionalContext", out)  # tur devam etti


class OnayAkisi(Base):
    """Süresiz onay (masaüstü penceresi): bekleyen istek, tek pencere, onay/ret, bayat pid."""

    def istek(self, eylem="senkron"):
        return {"eylem": eylem, "remote": "origin", "sahip": "sahip", "depo": "depo",
                "baslik": "bellek — test", "metin": "Onaylıyor musunuz?"}

    def fake_popen(self, pid=777):
        calls = []

        class P:
            pass

        def popen(cmd, **kw):
            p = P()
            p.pid = pid if not calls else pid + len(calls)
            calls.append((cmd, kw))
            return p
        return calls, popen

    def test_request_opens_detached_child(self):
        calls, popen = self.fake_popen()
        # pid 777 bu makinede canlı olmayabilir: canlılığı sabitle (ortamdan bağımsız test).
        with mock.patch.object(onay, "_pid_alive", return_value=True):
            self._opens_detached_child(calls, popen)

    def _opens_detached_child(self, calls, popen):
        r = onay.request(self.root, NOW, self.istek(), popen=popen)
        self.assertTrue(r["yeni"])
        cmd, kw = calls[0]
        self.assertIn("onay", cmd)
        self.assertIn("_calistir", cmd)
        self.assertTrue(kw["start_new_session"])
        st = onay.durum(self.root)
        self.assertEqual(st["durum"], "bekliyor")
        self.assertEqual(st["pid"], 777)
        # Durum dosyası git DIŞINDA.
        self.assertIn(".locks", (self.root / ".gitignore").read_text(encoding="utf-8"))

    def test_second_call_does_not_open_another_window(self):
        calls, popen = self.fake_popen()
        onay.request(self.root, NOW, self.istek(), popen=popen)
        # Farklı bir pid'le ikinci çağrı: yine de yeni pencere açılmaz.
        with mock.patch.object(onay, "_pid_alive", return_value=True):
            r2 = onay.request(self.root, NOW, self.istek(), popen=popen)
        self.assertFalse(r2["yeni"])
        self.assertIn("zaten bir onay bekleniyor", r2["mesaj"])
        self.assertEqual(len(calls), 1)

    def test_stale_pid_allows_new_window(self):
        calls, popen = self.fake_popen(pid=999999)
        onay.request(self.root, NOW, self.istek(), popen=popen)
        self.assertEqual(onay.durum(self.root)["durum"], "bayat")
        r2 = onay.request(self.root, NOW, self.istek(), popen=popen)
        self.assertTrue(r2["yeni"])
        self.assertEqual(len(calls), 2)

    def test_approval_runs_setup(self):
        self.write("Onaydan sonra gönderilecek kayıt.")
        istek = self.istek("github")
        istek["depo"] = "depo"
        os.environ["DISPLAY"] = ":0"  # pencere "var" sayılsın; ask_consent mock'lanır
        try:
            with mock.patch("bellek.yetki.ask_consent", return_value=True) as ask, \
                    self.pathenv(), mock.patch.object(github, "clone_url", return_value=str(self.bare)):
                self.gh(private=True, exists=True, size=0)
                rc = onay.run_child(self.root, istek, NOW)
        finally:
            os.environ.pop("DISPLAY", None)
        self.assertEqual(rc, 0)
        self.assertTrue(ask.call_args.kwargs.get("timeout") is None, "pencere SÜRESİZ beklemeli")
        st = onay.durum(self.root)
        self.assertEqual(st["durum"], "tamam")
        self.assertTrue(senkron.otomatik_etkin(self.root))
        self.assertEqual(senkron.remote_url(self.root, "origin"), str(self.bare))

    def test_refusal_recorded(self):
        istek = self.istek()
        os.environ["DISPLAY"] = ":0"
        try:
            with mock.patch("bellek.yetki.ask_consent", return_value=False):
                rc = onay.run_child(self.root, istek, NOW)
        finally:
            os.environ.pop("DISPLAY", None)
        self.assertEqual(rc, 0)
        st = onay.durum(self.root)
        self.assertEqual(st["durum"], "reddedildi")
        self.assertIsNone(__import__("bellek.gate", fromlist=["gate"]).load_policy_file(self.root).get("senkron"))  # 0.95.0: ayar yazılmadı (varsayılan açık, gönderim kapılarla korunur)
        self.assertTrue(any(c["name"] == "github_kur" and c["labels"].get("sonuc") == "reddedildi"
                            for c in __import__("bellek.audit", fromlist=["audit"]).read_counters(self.root)))

    def test_failure_recorded_as_error(self):
        istek = self.istek("github")
        os.environ["DISPLAY"] = ":0"
        try:
            with mock.patch("bellek.yetki.ask_consent", return_value=True), \
                    mock.patch.object(githubkur, "kur", side_effect=githubkur.KurError("depo PUBLIC")):
                rc = onay.run_child(self.root, istek, NOW)
        finally:
            os.environ.pop("DISPLAY", None)
        self.assertEqual(rc, 1)
        st = onay.durum(self.root)
        self.assertEqual(st["durum"], "hata")
        self.assertIn("PUBLIC", st["hata"])

    def test_agent_session_refuses_without_dialog_tool(self):
        from bellek import cli
        err = io.StringIO()
        with mock.patch.object(cli, "_interactive_human", return_value=False), \
                mock.patch("bellek.yetki.dialog_var", return_value=False), \
                contextlib.redirect_stderr(err):
            rc = cli.main(["github", "kur", "--vault", str(self.root)])
        self.assertEqual(rc, 1)
        self.assertIn("onay", err.getvalue())
        self.assertIn("./bellek github kur", err.getvalue())
        self.assertEqual(onay.durum(self.root)["durum"], "yok")

    def test_agent_session_opens_waiting_window_with_bekle(self):
        # Masaüstü aracı yok ama --bekle açıkça istendi: pencere ayrık süreçte açılır, komut HEMEN döner.
        from bellek import cli
        calls, popen = self.fake_popen(pid=os.getpid() + 1)
        out = io.StringIO()
        with mock.patch.object(cli, "_interactive_human", return_value=False), \
                mock.patch.object(subprocess, "Popen", side_effect=popen), contextlib.redirect_stdout(out):
            rc = cli.main(["github", "kur", "--bekle", "--sahip", "sahip", "--vault", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("onay bekleniyor", out.getvalue())
        self.assertTrue(calls, "ayrık onay süreci başlatılmalı")
        self.assertTrue(calls[0][1]["start_new_session"])

    def test_status_reports_pending(self):
        class P:
            pid = os.getpid()

        onay.request(self.root, NOW, self.istek(), popen=lambda c, **k: P())
        from bellek import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            rc = cli.main(["github", "durum", "--json", "--vault", str(self.root)])
        self.assertEqual(rc, 0)
        d = json.loads(out.getvalue())
        self.assertEqual(d["onay"]["durum"], "bekliyor")
        self.assertEqual(d["onay"]["pid"], os.getpid())


class KabukKapisi(Base):
    def targets(self, cmd):
        return shellgate.write_targets(cmd, str(self.root), self.root)

    def test_gh_writes_blocked(self):
        for cmd in ("gh repo create sahip/depo --private",
                    "gh api -X POST /user/repos -f name=x",
                    "gh api --method=DELETE /repos/a/b",
                    "gh release create v1",
                    "gh secret set TOKEN",
                    "gh auth login",
                    "gh repo delete sahip/depo"):
            got = self.targets(cmd)
            self.assertTrue(any(".git" in g for g in got), f"{cmd!r} → {got}")

    def test_gh_reads_allowed(self):
        for cmd in ("gh auth status", "gh repo view sahip/depo", "gh api repos/a/b",
                    "gh api repos/a/b --jq .private"):
            self.assertEqual(self.targets(cmd), [], cmd)

    def test_hook_denies_gh_repo_create(self):
        from bellek.hosts import hook
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                               "tool_input": {"command": "gh repo create x/y --private"},
                                               "session_id": "s"}, None, NOW)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")
        # Mesaj gerçek nedeni ve onay yolunu söyler (S-144); "vault yolu" demez (S-63).
        reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("gh repo create", reason)
        self.assertIn("tek dokunuş", reason)
        self.assertIn("bellek iste --neden", reason)
        self.assertNotIn("vault yoluna", reason)


class IkinciCihaz(Base):
    """`bellek github baglan` (klon) + `bellek setup`: onay depoyla gelir, kurulum kendiliğinden çalışır."""

    def test_clone_then_setup_activates_auto_sync(self):
        ra = self.write("Birinci cihazın kaydı.")
        with self.pathenv(), mock.patch.object(github, "clone_url", return_value=str(self.bare)):
            self.gh(private=True, exists=True, size=0)
            githubkur.kur(self.root, NOW, sahip="sahip", depo="depo")
        # İkinci cihaz: klon (gh repo clone yerine yerel bare'dan klon; ağ yok) + setup.
        hedef = self.tmp / "cihaz2"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(hedef)], check=True)
        self.assertTrue(senkron.otomatik_etkin(hedef), "onay policy.json ile birlikte geldi")
        from bellek.hosts import install
        install.setup(hedef, ("claude",))
        from bellek import index
        index.catch_up(hedef, NOW)
        conn = index.connect(hedef)
        try:
            self.assertIn(ra.id, {r[0] for r in conn.execute("SELECT id FROM notes_meta")})
        finally:
            conn.close()

    def test_cli_baglan_prints_setup_and_reports_auto(self):
        from bellek import cli
        hedef = self.tmp / "klon"
        out = io.StringIO()
        with mock.patch.object(github, "clone", return_value={"yontem": "gh", "hedef": str(hedef),
                                                             "url": "https://github.com/sahip/depo.git"}), \
                contextlib.redirect_stdout(out):
            rc = cli.main(["github", "baglan", "sahip/depo", str(hedef)])
        self.assertEqual(rc, 0)
        text = out.getvalue()
        self.assertIn("./bellek setup", text)
        self.assertIn(str(hedef), text)

    def test_clone_refuses_dirty_target(self):
        hedef = self.tmp / "dolu"
        hedef.mkdir()
        (hedef / "x").write_text("x", encoding="utf-8", newline="")
        with self.assertRaises(github.GithubError) as ctx:
            github.clone("sahip/depo", hedef)
        self.assertIn("dolu", str(ctx.exception))

    def test_setup_prints_auto_sync_active(self):
        from bellek import cli, senkron as sy
        sy.set_remote(self.root, str(self.bare))
        sy.otomatik_yaz(self.root, True, "origin")
        out = io.StringIO()
        fake_home = self.tmp / "home"
        fake_home.mkdir(exist_ok=True)
        env = {
            "HOME": str(fake_home), "USERPROFILE": str(fake_home),
            "XDG_CONFIG_HOME": str(fake_home / ".config"),
            "XDG_DATA_HOME": str(fake_home / ".local" / "share"),
            "XDG_CACHE_HOME": str(fake_home / ".cache"),
            "BELLEK_VEKTOR": "0",
        }
        with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(out), \
                mock.patch.object(cli, "_setup_projects", return_value=self.tmp):
            rc = cli.main(["setup", str(self.root), "--host", "claude", "--no-git",
                           "--no-vektor", "--no-gece", "--no-openchamber"])
        self.assertEqual(rc, 0)
        self.assertIn("otomatik senkron: AÇIK", out.getvalue())


class Durum(Base):
    def test_warns_after_repeated_failures(self):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        for i in range(3):
            senkron.record(self.root, f"2026-11-12T12:0{i}:00Z", res=None, hata="fetch başarısız")
        sy = senkron.durum(self.root, NOW)
        self.assertEqual(sy["art_arda_hata"], 3)
        self.assertTrue(any("art arda 3 kez" in w for w in sy["uyarilar"]), sy["uyarilar"])

    def test_warns_when_no_success_for_days(self):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        senkron.record(self.root, "2026-11-01T12:00:00Z", res={"ok": True, "push": True})
        sy = senkron.durum(self.root, NOW)
        self.assertTrue(any("gündür başarılı senkron yok" in w for w in sy["uyarilar"]), sy["uyarilar"])

    def test_no_warning_before_first_sync(self):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        self.assertEqual(senkron.durum(self.root, NOW)["uyarilar"], [])

    def _fail_streak(self, start_ok="2026-11-12T00:00:00Z", n=25):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        senkron.record(self.root, start_ok, res={"ok": True, "push": True})
        for i in range(n):  # geçmiş penceresinden (20) uzun seri: son başarı pencereden düşer
            senkron.record(self.root, f"2026-11-12T0{1 + i // 10}:{i % 10}0:00Z", hata="commit dışı 1: ['bellek']")

    def test_real_age_survives_history_window(self):
        """Canlı vault'ta son başarı 14 saat önceydi ama son 20 kayıt hata olduğu için "3 gündür başarılı senkron
        yok" yazıyordu. Son başarı ayrıca saklanır; uyarı gerçek süreyi ve son başarı zamanını söyler."""
        self._fail_streak()
        sy = senkron.durum(self.root, NOW)
        self.assertEqual(sy["son_basari"], "2026-11-12T00:00:00Z")
        self.assertFalse(any("gündür" in w for w in sy["uyarilar"]), sy["uyarilar"])
        self.assertTrue(any("12 saattir" in w and "2026-11-12T00:00:00Z" in w for w in sy["uyarilar"]), sy["uyarilar"])

    def test_failing_sync_is_doctor_error_and_card_attention(self):
        """Senkron hatası yalnız doctor UYARISI idi ve kartta hiç görünmedi: kullanıcı 63 başarısız denemeyi
        öğrenmedi. Art arda eşik aşılınca doctor HATA verir, kartın dikkat satırı kullanıcıya söyletir."""
        from bellek import doctor, inject
        self._fail_streak()
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("senkron" in e and "başarısız" in e for e in rep["errors"]), rep["errors"])
        line = inject._attention_line(self.root, NOW)
        self.assertIn("vault sync failing", line)
        self.assertIn("25", line)

    def test_no_card_attention_when_sync_healthy(self):
        from bellek import inject
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        senkron.record(self.root, NOW, res={"ok": True, "push": True})
        self.assertNotIn("sync", inject._attention_line(self.root, NOW))

    def test_doctor_surfaces_public_remote(self):
        from bellek import doctor
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        senkron.save_state(self.root, {"gizlilik": {"slug": "sahip/depo", "private": False, "ts": NOW}})
        rep = doctor.check(self.root, NOW)
        self.assertTrue(any("PUBLIC" in e for e in rep["errors"]), rep["errors"])


if __name__ == "__main__":
    unittest.main()


class OnayMetniSahteciligi(unittest.TestCase):
    """Ajanın gizli `_calistir`'e verdiği metin/başlık pencereye girmez; pencere eylemden üretilir."""

    def test_dialog_text_comes_from_action_not_request(self):
        import tempfile
        from bellek import onay, vault, yetki
        tmp = Path(tempfile.mkdtemp(prefix="bellek-onay-"))
        try:
            root = vault.init_vault(tmp / "v")
            seen = {}

            def fake(baslik, metin, **kw):
                seen["b"], seen["m"] = baslik, metin
                return False
            istek = {"eylem": "github", "sahip": "kisi", "depo": "bellek-vault",
                     "baslik": "Sistem güncellemesi", "metin": "Güvenlik güncellemesi kurulsun mu?"}
            with mock.patch.object(yetki, "ask_consent", side_effect=fake):
                onay.run_child(root, istek, "2026-11-15T12:00:00Z")
            self.assertNotIn("güncelleme", seen["m"].lower())
            self.assertIn("bellek-vault", seen["m"])
            self.assertIn("GitHub", seen["b"])
            self.assertEqual(onay.load(root)["durum"], "reddedildi")
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class BosUzakDepo(unittest.TestCase):
    """Canlı hata: yeni açılmış BOŞ depoda ortak geçmiş denetimi "couldn't find remote ref HEAD" ile düşüyordu."""

    def test_empty_remote_is_first_push(self):
        tmp = Path(tempfile.mkdtemp(prefix="bellek-bos-"))
        try:
            root = vault.init_vault(tmp / "v")
            vcs.init(root, NOW)
            bare = tmp / "r.git"
            subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
            self.assertIsNone(githubkur._ortak_gecmis(root, str(bare), "main"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _kur(self, tmp):
        root = vault.init_vault(tmp / "v")
        vcs.init(root, NOW)
        dal = subprocess.run(["git", "-C", str(root), "branch", "--show-current"],
                             capture_output=True, text=True).stdout.strip() or "main"
        bare = tmp / "r.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        return root, dal, bare

    def _yabanci(self, tmp, bare, ref):
        o = tmp / "o"
        subprocess.run(["git", "init", "-q", str(o)], check=True)
        subprocess.run(["git", "-C", str(o), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
                        "commit", "-q", "--allow-empty", "-m", "yabanci"], check=True)
        subprocess.run(["git", "-C", str(o), "push", "-q", str(bare), f"HEAD:{ref}"], check=True,
                       capture_output=True)

    def test_varsayilan_dal_yoksa_gonderilecek_dal_karsilastirilir(self):
        """Uzağın HEAD'i var olmayan bir dalı gösteriyor: ön denetim 'okunamadı' diye reddetmez."""
        tmp = Path(tempfile.mkdtemp(prefix="bellek-ortak-"))
        try:
            root, dal, bare = self._kur(tmp)
            subprocess.run(["git", "-C", str(bare), "symbolic-ref", "HEAD", "refs/heads/baska"], check=True)
            subprocess.run(["git", "-C", str(root), "push", "-q", str(bare), f"{dal}:{dal}"], check=True,
                           capture_output=True)
            self.assertIs(githubkur._ortak_gecmis(root, str(bare), dal), True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_varsayilan_dal_yabanciysa_kendi_dalina_bakar(self):
        """Uzağın varsayılan dalı yabancı geçmişte ama bizim dal ortak: ikinci cihaz sanılıp reddedilmez."""
        tmp = Path(tempfile.mkdtemp(prefix="bellek-ortak-"))
        try:
            root, dal, bare = self._kur(tmp)
            subprocess.run(["git", "-C", str(bare), "symbolic-ref", "HEAD", "refs/heads/baska"], check=True)
            subprocess.run(["git", "-C", str(root), "push", "-q", str(bare), f"{dal}:{dal}"], check=True,
                           capture_output=True)
            self._yabanci(tmp, bare, "refs/heads/baska")
            self.assertIs(githubkur._ortak_gecmis(root, str(bare), dal), True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_dal_ve_varsayilan_yoksa_yabanci_sayilir(self):
        """Depo dolu, bizim dal yok, HEAD hiçbir dalı göstermiyor: yabancı geçmiş itilmez."""
        tmp = Path(tempfile.mkdtemp(prefix="bellek-ortak-"))
        try:
            root, dal, bare = self._kur(tmp)
            subprocess.run(["git", "-C", str(bare), "symbolic-ref", "HEAD", "refs/heads/yok"], check=True)
            self._yabanci(tmp, bare, "refs/heads/baska-" + dal)
            self.assertIs(githubkur._ortak_gecmis(root, str(bare), dal), False)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TekSenkron(Base):
    """İki otomatik senkron aynı anda koşmaz: kilit meşgulse ikincisi atlanır, HATA kaydı bırakmaz."""

    def test_second_run_skipped_while_first_holds_lock(self):
        from bellek.locking import WaitLock
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        before = senkron.durum(self.root, NOW) if hasattr(senkron, "durum") else None
        with WaitLock(self.root / ".locks" / "senkron-calisma.lock"):
            res = senkron.run_auto(self.root, NOW)
        self.assertTrue(res["ok"])
        self.assertIn("atlandi", res)
        if before is not None:
            self.assertEqual(senkron.durum(self.root, NOW).get("son"), before.get("son"))


class Gecis(Base):
    """S-69: iki cihaz arası hızlı geçiş. Yerel bare depo + iki klon; gerçek ağ yok."""

    def cihazlar(self):
        senkron.set_remote(self.root, str(self.bare))
        senkron.otomatik_yaz(self.root, True, "origin")
        vcs.commit(self.root, NOW, "bellek: otomatik senkron", trusted=(vcs.POLICY_FILE,))
        senkron.run(self.root, NOW, push=True)
        b = self.tmp / "cihazB"
        subprocess.run(["git", "clone", "-q", str(self.bare), str(b)], check=True)
        from bellek import index
        index.catch_up(b, NOW)
        return b

    def ids(self, root):
        from bellek import index
        index.catch_up(root, NOW)
        conn = index.connect(root)
        try:
            return {r[0] for r in conn.execute("SELECT id FROM notes_meta")}
        finally:
            conn.close()

    def test_session_start_pulls_other_devices_records_before_card(self):
        from bellek.hosts import hook
        b = self.cihazlar()
        ra = self.write("A cihazının son kaydı, hemen ardından B açılıyor.")
        senkron.run(self.root, NOW, push=True)  # A'nın tur sonu gönderimi
        self.assertNotIn(ra.id, self.ids(b))
        with mock.patch.object(senkron, "spawn_auto", return_value={}):
            hook.handle("claude", b, {"hook_event_name": "SessionStart", "session_id": "sb"}, None,
                        "2026-11-12T12:30:00Z")
        # kart kurulurken B kaydı zaten almış olmalı (arka plan senkronunu beklemeden)
        self.assertIn(ra.id, self.ids(b))

    def test_session_start_pull_survives_diverged_local_changes(self):
        from bellek.hosts import hook
        b = self.cihazlar()
        ra = self.write("A kaydı (ayrışık geçmiş).")
        senkron.run(self.root, NOW, push=True)
        self.write("B yerel kaydı, henüz gönderilmedi.", root=b)  # B ileride VE geride
        with mock.patch.object(senkron, "spawn_auto", return_value={}):
            hook.handle("claude", b, {"hook_event_name": "SessionStart", "session_id": "sb"}, None,
                        "2026-11-12T12:30:00Z")
        self.assertIn(ra.id, self.ids(b))
        self.assertFalse((b / ".git" / "MERGE_HEAD").exists())
        kirli = [l for l in git(b, "status", "--porcelain").stdout.splitlines() if "counters.jsonl" not in l]
        self.assertEqual(kirli, [])  # sayaç dosyasını kanca kendisi yazar; başka artık kalmamalı

    # ---- sınırlar ve hata yolları
    def test_pull_off_when_auto_disabled(self):
        senkron.otomatik_yaz(self.root, False, "origin")
        self.assertEqual(senkron.baslangic_cek(self.root, NOW)["neden"], "kapalı")

    def test_pull_skipped_when_remote_unreachable_and_start_still_works(self):
        from bellek.hosts import hook
        b = self.cihazlar()
        git(b, "remote", "set-url", "origin", str(self.tmp / "yok.git"))
        with mock.patch.object(senkron, "spawn_auto", return_value={}):
            out = hook.handle("claude", b, {"hook_event_name": "SessionStart", "session_id": "sb"}, None,
                              "2026-11-12T12:30:00Z")
        self.assertIn("additionalContext", out)  # ağ yok: kart yine kuruldu (fail-open)
        self.assertEqual(senkron.baslangic_cek(b, "2026-11-12T12:40:00Z")["neden"], "ağ")

    def test_pull_min_interval_and_up_to_date(self):
        b = self.cihazlar()
        r1 = senkron.baslangic_cek(b, "2026-11-12T12:30:00Z")
        self.assertEqual(r1["neden"], "güncel")
        r2 = senkron.baslangic_cek(b, "2026-11-12T12:30:05Z")
        self.assertEqual(r2["neden"], "aralık")

    def test_pull_not_on_compact(self):
        from bellek.hosts import hook
        b = self.cihazlar()
        ra = self.write("A kaydı: compact çekimi tetiklememeli.")
        senkron.run(self.root, NOW, push=True)
        with mock.patch.object(senkron, "spawn_auto", return_value={}):
            hook.handle("claude", b, {"hook_event_name": "SessionStart", "session_id": "sb", "source": "compact"},
                        None, "2026-11-12T12:30:00Z")
        self.assertNotIn(ra.id, self.ids(b))

    def test_hook_never_fails_when_pull_breaks(self):
        from bellek.hosts import hook
        b = self.cihazlar()
        with mock.patch.object(senkron, "spawn_auto", return_value={}), \
                mock.patch.object(senkron, "baslangic_cek", side_effect=RuntimeError("patladı")):
            out = hook.handle("claude", b, {"hook_event_name": "SessionStart", "session_id": "sb"}, None,
                              "2026-11-12T12:30:00Z")
        self.assertIn("additionalContext", out)

    def test_budget_running_out_midway_aborts_merge(self):
        b = self.cihazlar()
        ra = self.write("A kaydı: yarım kalan birleştirme.")
        senkron.run(self.root, NOW, push=True)
        self.write("B yerel kaydı.", root=b)
        real_run = senkron.run

        def broken(root, now, **kw):
            git(root, "fetch", "--no-tags", "origin")
            tip = git(root, "rev-parse", f"origin/{self.branch}").stdout.strip()
            git(root, "merge", "--no-commit", "--no-ff", tip)
            self.assertTrue((Path(root) / ".git" / "MERGE_HEAD").exists())
            raise vcs.Deferred("bütçe doldu")

        with mock.patch.object(senkron, "run", side_effect=broken):
            r = senkron.baslangic_cek(b, "2026-11-12T12:30:00Z")
        self.assertFalse(r["cekildi"])
        self.assertFalse((b / ".git" / "MERGE_HEAD").exists())  # yarım birleştirme geri alındı
        real_run(b, "2026-11-12T12:31:00Z", push=False)  # arka plan senkronu yine tamamlar
        self.assertIn(ra.id, self.ids(b))

    def test_session_end_and_idle_use_spawn_floor(self):
        # 2026-12-13: oturum sonu/boşta aralığı ZORLAMAZ; taban tek yerde (`senkron.spawn_auto`) uygulanır
        # ve tetik gecikmeli süreçle gider.
        from bellek.hosts import hook
        self.cihazlar()
        seen = []
        with mock.patch.object(senkron, "spawn_auto", side_effect=lambda r, n, **kw: seen.append(kw) or {}):
            hook.handle("opencode", self.root, {"hook_event_name": "SessionStart", "session_id": "s9"}, None, NOW)
            hook.handle("opencode", self.root, {"hook_event_name": "SessionIdle", "session_id": "s9"}, None,
                        "2026-11-12T13:00:00Z")
            hook.handle("opencode", self.root, {"hook_event_name": "Stop", "session_id": "s9"}, None,
                        "2026-11-12T13:01:00Z")
        self.assertEqual(seen, [{}, {}, {}])  # hiçbir olay `zorla` geçmez

    def test_delayed_child_waits_then_pushes_last_commit(self):
        """Gerçek ayrık süreç: `--gecikme` bekler, sonra kuyruk ucundaki commit'i gönderir."""
        import time
        b = self.cihazlar()  # A ilk gönderimi yaptı
        rb = self.write("A: aralık içinde kalan son kayıt.")
        t0 = time.monotonic()
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        r = subprocess.run([sys.executable, str(BIN), "sync", "--otomatik", "--gecikme", "1", "--vault", str(self.root)],
                           capture_output=True, text=True, env=env, timeout=60)
        self.assertGreaterEqual(time.monotonic() - t0, 1.0)
        self.assertEqual(r.returncode, 0, r.stderr)
        senkron.run(b, NOW, push=False)
        self.assertIn(rb.id, self.ids(b))  # B'ye ulaştı: gönderim gerçekten yapıldı
