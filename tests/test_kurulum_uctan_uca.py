"""Temiz HOME üzerinde uçtan uca kurulum testi (INSTALL.md akışı, S-107, S-108, S-109).

Yerel depodan (ağsız) `git clone`, `bin/bellek setup`, sürüm/doctor/recall/git/host dosyaları ve
`$HOME` yürüyüşü, kurulu Claude Code kancası üzerinden gerçekçi bir oturum turu (`SessionStart` →
`UserPromptSubmit` → `./bellek write` → `Stop` → ikinci `SessionStart`, varsayılan kısa kimlikler),
ikinci `setup` ile eşgüçlülük (idempotency), ayrıca bayraksız varsayılanlarla (çevrimdışı vektör
fail-open, sahte `opencode`/`claude`/`systemctl` ile gece LLM, geçici OpenChamber `settings.json`
+ yedek), `setup --global` ve `--no-vektor`/`--no-gece`/`--no-openchamber` dışlama doğrulaması.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from bellek import audit, vcs, vektor
from bellek.hosts import install

from .helpers import CLEAN_ENV, fake_cli, claude_hook_shell

REPO = Path(__file__).resolve().parents[1]
GIT = shutil.which("git")


def _hermetic_bin(bindir: Path, *, with_claude: bool = False, with_opencode: bool = False,
                  with_systemctl: bool = False, claude_logged_in: bool = False) -> Path:
    """Yalnız temel araçları (ve istenirse sahte CLI/`systemctl`) taşıyan yalıtılmış PATH dizini.
    Geliştirici makinesindeki `/usr/bin/claude` veya `/usr/bin/opencode` sızmasın diye kullanılır."""
    bindir.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        tools = {"git": GIT, "python3": sys.executable, "sh": shutil.which("sh"), "env": shutil.which("env"),
                 "dirname": shutil.which("dirname")}
        for name, target in tools.items():
            if target and not (bindir / name).exists():
                (bindir / name).symlink_to(target)
    if with_claude:
        if claude_logged_in:
            fake_cli(
                bindir, "claude", "",
                'import json, sys\n'
                'print(json.dumps({"type": "result", "is_error": False, "result": "pong"}))\n',
            )
        else:
            fake_cli(bindir, "claude", "exit 0\n")
    if with_opencode:
        fake_cli(
            bindir, "opencode", "",
            'import json, sys\n'
            'args = sys.argv[1:]\n'
            'if args[:2] == ["auth", "list"]:\n'
            '    print("openai  api")\n'
            '    sys.exit(0)\n'
            'print(json.dumps({"type": "text", "sessionID": "s1", "part": {"text": \'{"etiket": "farkli", "guven": 0.9}\'}}))\n',
        )
    if with_systemctl:
        fake_cli(
            bindir, "systemctl", "",
            'import sys\n'
            'args = sys.argv[1:]\n'
            'if "show" in args and "NextElapseUSecRealtime" in " ".join(args):\n'
            '    print("Mon 2026-12-07 03:30:00 UTC")\n'
            'sys.exit(0)\n',
        )
    return bindir


def _clean_env(home: Path, bindir: Path | None = None) -> dict[str, str]:
    """Temiz kurulum ortamı: geçici HOME, yalıtılmış PATH, BELLEK_GUNCELLEME=0, üst ortamdan BELLEK_* yok."""
    if bindir is not None:
        path_val = f"{bindir}{os.pathsep}{CLEAN_ENV['PATH']}" if sys.platform == "win32" else str(bindir)
    else:
        path_parts = [p for p in CLEAN_ENV["PATH"].split(os.pathsep) if p]
        for exe in (GIT, sys.executable):
            if exe:
                d = str(Path(exe).parent)
                if d not in path_parts:
                    path_parts.append(d)
        path_val = os.pathsep.join(path_parts)
    # Yalıtılmış HOME: global köprü burada gerçek varsayılanla (açık) sınanır (S-122), CLEAN_ENV'deki kapatma kalkar.
    return {
        **{k: v for k, v in CLEAN_ENV.items() if k != "BELLEK_GLOBAL"},
        "PATH": path_val,
        "HOME": str(home), "USERPROFILE": str(home),
    }


def _files_outside(home: Path, *excluded_dirs: Path) -> list[str]:
    excl = {d.resolve() for d in excluded_dirs}
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(home):
        cur = Path(dirpath).resolve()
        if cur in excl:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if (cur / d).resolve() not in excl]
        for fn in filenames:
            found.append((Path(dirpath) / fn).relative_to(home).as_posix())
    return sorted(found)


def _tree_hashes(root: Path, subdir: str) -> dict[str, str]:
    base = root / subdir
    if not base.is_dir():
        return {}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(base.rglob("*.md"))
    }


@unittest.skipUnless(GIT, "git kurulu değil")
class KurulumUctanUca(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-e2e-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        # Hermetik PATH: makinedeki gerçek opencode/claude/systemctl testlere sızmaz.
        self.barebin = _hermetic_bin(self.tmp / "barebin")
        self.env = _clean_env(self.home, bindir=self.barebin)
        self.projects = self.home / "bellek-projects"
        self.src = self.projects / "bellek"
        self.vault = self.home / "bellek-vault"  # S-129: yeni kurulumların varsayılanı (eski ~/bellek kendiliğinden taşınır, S-130/S-131)

    def _run(self, cmd, *, cwd: Path, env: dict[str, str] | None = None,
             stdin: str | None = None, shell: bool = False) -> subprocess.CompletedProcess:
        if sys.platform == "win32" and not shell and isinstance(cmd, (list, tuple)) and cmd:
            exe = Path(cmd[0])
            if exe.name == "bellek" and exe.is_file():
                cmd_wrapper = exe.with_suffix(".cmd")
                cmd = [str(cmd_wrapper), *cmd[1:]] if cmd_wrapper.is_file() else [sys.executable, str(exe), *cmd[1:]]
        return subprocess.run(
            cmd,
            cwd=str(cwd),
            env=self.env if env is None else env,
            input=stdin,
            shell=shell,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )

    def _git_out(self, *args: str, env: dict[str, str] | None = None) -> str:
        r = self._run(["git", "-C", str(self.vault), *args], cwd=self.home, env=env)
        self.assertEqual(r.returncode, 0, f"git {args}: {r.stderr[-600:]}")
        return r.stdout.strip()

    def test_temiz_home_kurulum_claude_turu_ve_idempotency(self):
        # Ortam yalıtımı: üst ortamdan hiçbir BELLEK_* sızmaz, BELLEK_GUNCELLEME=0 ve BELLEK_SISTEM=0;
        # BELLEK_GECE_ZAMANLAYICI=0: Windows/macOS'ta gerçek Görev Zamanlayıcısı/launchd kaydı yapılmaz.
        self.assertEqual({k for k in self.env if k.startswith("BELLEK_")},
                         {"BELLEK_GUNCELLEME", "BELLEK_SISTEM", "BELLEK_VEKTOR", "BELLEK_GECE_ZAMANLAYICI"})
        self.assertEqual(self.env["BELLEK_GUNCELLEME"], "0")
        self.assertEqual(self.env["HOME"], str(self.home))

        # 1) Yerel depodan ağsız git clone -> $HOME/bellek-projects/bellek
        clone = self._run(["git", "clone", "--quiet", str(REPO), str(self.src)], cwd=self.home)
        self.assertEqual(clone.returncode, 0, clone.stderr[-800:])
        self.assertTrue((self.src / "bin" / "bellek").is_file())

        # 2) Çıplak setup (bayraksız, BELLEK_VEKTOR=0, CLI/OpenChamber yok):
        #    gece ipucu basılır, vektör BELLEK_VEKTOR=0 ile atlanır, vault/projeler dışına yalnız config.json yazılır.
        setup1 = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault), "--projects", str(self.projects)],
            cwd=self.home,
        )
        self.assertEqual(setup1.returncode, 0, f"setup stderr: {setup1.stderr[-800:]}\nstdout: {setup1.stdout[-800:]}")
        self.assertIn("gece LLM:", setup1.stdout)
        self.assertNotIn("vektör:", setup1.stdout)
        self.assertNotIn("OpenChamber", setup1.stdout)
        self.assertIn("otonom mod: AÇIK", setup1.stdout)  # S-158: yeni kasanın varsayılanı
        self.assertIn('"otonom": "dugme"', (self.vault / "policy.json").read_text(encoding="utf-8"))

        # 3) Kurulum doğrulamaları
        ver = self._run([str(self.vault / "bellek"), "--version"], cwd=self.vault)
        self.assertEqual(ver.returncode, 0, ver.stderr[-400:])
        self.assertEqual(ver.stdout.splitlines()[0].strip(), f"bellek {install.read_version(self.src)}")

        doc = self._run([str(self.vault / "bellek"), "doctor"], cwd=self.vault)
        self.assertEqual(doc.returncode, 0, f"doctor stdout:\n{doc.stdout}\nstderr:\n{doc.stderr}")
        self.assertTrue(doc.stdout.startswith("TAMAM"), doc.stdout)

        rec = self._run([str(self.vault / "bellek"), "recall", "deneme"], cwd=self.vault)
        self.assertEqual(rec.returncode, 0, rec.stderr[-400:])

        self.assertTrue((self.vault / ".git").exists(), "vault git deposu olmalı")
        initial_commits = int(self._git_out("rev-list", "--count", "HEAD"))
        self.assertGreaterEqual(initial_commits, 1)

        # install.HOSTS içindeki her host için kanca/eklenti dosyaları vault içinde var olmalı
        self.assertEqual(set(install.HOSTS), set(vcs.HOST_FILES))
        for host in install.HOSTS:
            for rel in vcs.HOST_FILES[host]:
                self.assertTrue((self.vault / rel).is_file(), f"{host} dosyası eksik: {rel}")
        self.assertEqual(set(install.installed_hosts(self.vault)), set(install.HOSTS))

        # Vault ve projeler klasörü dışına yazılan TEK dosya ~/.config/bellek/config.json olmalı
        self.assertEqual(
            _files_outside(self.home, self.vault, self.projects),
            [".config/bellek/config.json"],
        )
        cfg = json.loads((self.home / ".config" / "bellek" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg, {"vault": str(self.vault.resolve()), "projects": str(self.projects.resolve())})

        # 4) Kurulu Claude Code kancası üzerinden gerçekçi bir tur simülasyonu
        settings = json.loads((self.vault / ".claude" / "settings.json").read_text(encoding="utf-8"))
        hook_env = {**self.env, "CLAUDE_PROJECT_DIR": str(self.vault)}

        def run_claude_hook(event: str, payload: dict) -> dict:
            hook_cmd = settings["hooks"][event][0]["hooks"][0]["command"]
            self.assertIn("hook --host claude", hook_cmd)
            args, use_shell = claude_hook_shell(f"{hook_cmd} --event {event}")
            r = self._run(args, cwd=self.vault, env=hook_env, stdin=json.dumps(payload), shell=use_shell)
            self.assertEqual(r.returncode, 0, f"{event} stderr: {r.stderr[-600:]}")
            return json.loads(r.stdout)

        sid1 = "claude-e2e-session-001"
        start1 = run_claude_hook(
            "SessionStart",
            {"hook_event_name": "SessionStart", "session_id": sid1, "source": "startup", "cwd": str(self.vault)},
        )
        ctx1 = start1["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(start1["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertIn("bellek memory card:", ctx1)
        m_sid = re.search(r"Session id: ([0-9a-f]+)\.", ctx1)
        self.assertIsNotNone(m_sid, ctx1[-300:])
        session_key = m_sid.group(1)

        prompt_text = "From now on, please always keep your answers brief and direct."
        up = run_claude_hook(
            "UserPromptSubmit",
            {"hook_event_name": "UserPromptSubmit", "session_id": sid1, "cwd": str(self.vault), "prompt": prompt_text},
        )
        self.assertIsInstance(up, dict)

        commits_before_write = int(self._git_out("rev-list", "--count", "HEAD"))
        pref_text = "Always keep answers brief and direct."
        wr = self._run(
            [
                str(self.vault / "bellek"), "write",
                "--kind", "preference",
                "--text", pref_text,
                "--source-type", "user",
                "--ref", f"session:{session_key}",
                "--quote", "always keep your answers brief and direct",
                "--authored-by", "user",
                "--session", session_key,
            ],
            cwd=self.vault,
        )
        self.assertEqual(wr.returncode, 0, f"write stderr: {wr.stderr}\nstdout: {wr.stdout}")
        self.assertIn("written:", wr.stdout)
        commits_after_write = int(self._git_out("rev-list", "--count", "HEAD"))
        self.assertGreater(commits_after_write, commits_before_write, "bellek write yeni git commit oluşturmalı")

        stop = run_claude_hook(
            "Stop",
            {"hook_event_name": "Stop", "session_id": sid1, "cwd": str(self.vault), "stop_hook_active": False},
        )
        self.assertNotEqual(stop.get("decision"), "block", stop)

        # İkinci oturumun SessionStart kartı yeni tercihi kısa kimlikle (`[@xxxx]`) taşımalı
        sid2 = "claude-e2e-session-002"
        start2 = run_claude_hook(
            "SessionStart",
            {"hook_event_name": "SessionStart", "session_id": sid2,
             "source": "startup", "cwd": str(self.vault)},
        )
        ctx2 = start2["hookSpecificOutput"]["additionalContext"]
        self.assertIn(pref_text, ctx2)
        self.assertRegex(ctx2, r"(?m)^- \[@[a-z2-7]{4,}\] " + re.escape(pref_text), "kısa kimlik varsayılan açık olmalı")
        run_claude_hook(
            "Stop",
            {"hook_event_name": "Stop", "session_id": sid2, "cwd": str(self.vault), "stop_hook_active": False},
        )

        # 5) İkinci `setup` çağrısı: eşgüçlü (veri değişmez, HEAD değişmez, doctor hâlâ TAMAM)
        self.assertEqual(self._git_out("status", "--porcelain"), "", "setup2 öncesi depo temiz olmalı")
        notes_before = _tree_hashes(self.vault, "notes")
        pinned_before = _tree_hashes(self.vault, "pinned")
        head_before = self._git_out("rev-parse", "HEAD")

        setup2 = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault), "--projects", str(self.projects)],
            cwd=self.home,
        )
        self.assertEqual(setup2.returncode, 0, f"setup2 stderr: {setup2.stderr[-800:]}")
        self.assertEqual(_tree_hashes(self.vault, "notes"), notes_before, "ikinci setup notes/ verisini değiştirmemeli")
        self.assertEqual(_tree_hashes(self.vault, "pinned"), pinned_before, "ikinci setup pinned/ verisini değiştirmemeli")
        self.assertEqual(self._git_out("rev-parse", "HEAD"), head_before, "ikinci setup gereksiz commit atmamalı")
        self.assertEqual(self._git_out("status", "--porcelain"), "", "ikinci setup kirli dosya bırakmamalı")

        doc2 = self._run([str(self.vault / "bellek"), "doctor"], cwd=self.vault)
        self.assertEqual(doc2.returncode, 0, f"doctor2 stdout:\n{doc2.stdout}\nstderr:\n{doc2.stderr}")
        self.assertTrue(doc2.stdout.startswith("TAMAM"), doc2.stdout)
        self.assertEqual(
            _files_outside(self.home, self.vault, self.projects),
            [".config/bellek/config.json"],
        )

    def test_setup_global_fake_claude_and_offline_vektor(self):
        """INSTALL.md varsayılan kurulum komutu (`setup ... --global`, bayraksız vektör/gece) ağsız ve yalıtılmış ortamda:
        - Sahte `claude` ikilisiyle yalnız `.claude/settings.json` (+ `.bak.1` yedeği) yazılır.
        - Çevrimdışı pip ile varsayılan vektör yine 0 döner, yeniden deneme satırını basar, yarım venv bırakmaz,
          sözcüksel recall ve doctor TAMAM çalışır."""
        bindir = _hermetic_bin(self.tmp / "fakebin", with_claude=True)
        offline_env = {
            **_clean_env(self.home, bindir=bindir),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "PIP_NO_INDEX": "1",
            "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
            "PIP_RETRIES": "0",
            "PIP_TIMEOUT": "1",
            "PIP_FIND_LINKS": str(self.tmp / "bos-tekerlek"),
        }
        setup_env = {k: v for k, v in offline_env.items() if k != "BELLEK_VEKTOR"}
        orig_settings = '{"existingUserSetting": true}\n'
        cset = self.home / ".claude" / "settings.json"
        cset.parent.mkdir(parents=True)
        cset.write_text(orig_settings, encoding="utf-8", newline="")

        clone = self._run(["git", "clone", "--quiet", str(REPO), str(self.src)], cwd=self.home, env=offline_env)
        self.assertEqual(clone.returncode, 0, clone.stderr[-800:])

        setup_r = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault),
             "--projects", str(self.projects), "--global"],
            cwd=self.home, env=setup_env,
        )
        self.assertEqual(setup_r.returncode, 0, f"out:\n{setup_r.stdout}\nerr:\n{setup_r.stderr}")
        self.assertIn("global köprü: claude", setup_r.stdout)
        self.assertIn("bellek install --host claude --global --uninstall", setup_r.stdout)
        self.assertNotIn("OpenChamber", setup_r.stdout)
        vlines = [ln for ln in setup_r.stdout.splitlines() if "vektör:" in ln]
        self.assertEqual(len(vlines), 1, setup_r.stdout)
        # Windows'ta vektör kapsam dışı: kurulum önermek yerine desteklenmediğini söyler.
        self.assertIn("bellek vektor kur" if vektor.supported() else "bu platformda desteklenmiyor", vlines[0])

        # Vault ve projeler dışındaki dosyalar TAM OLARAK config.json + claude settings + .bak.1 olmalı.
        self.assertEqual(
            _files_outside(self.home, self.vault, self.projects),
            [".claude/settings.json", ".claude/settings.json.bak.1", ".config/bellek/config.json"],
        )
        self.assertEqual((self.home / ".claude" / "settings.json.bak.1").read_text(encoding="utf-8"), orig_settings)
        merged = json.loads(cset.read_text(encoding="utf-8"))
        self.assertIs(merged.get("existingUserSetting"), True)
        self.assertIn("hooks", merged)
        self.assertFalse((self.home / ".local" / "share" / "bellek" / "vektor" / "venv").exists())
        self.assertFalse((self.home / ".config" / "bellek" / "vektor.json").exists())

        counters = audit.read_counters(self.vault)
        self.assertTrue(
            not vektor.supported() or  # desteklenmeyen platformda kurulum denenmez, fail-open da olmaz
            any(c["name"] == "failopen_total" and c["labels"].get("where") == "setup:vektor" for c in counters),
            counters,
        )

        # Sözcüksel recall ve doctor TAMAM.
        rec = self._run([str(self.vault / "bellek"), "recall", "deneme"], cwd=self.vault, env=offline_env)
        self.assertEqual(rec.returncode, 0, rec.stderr[-400:])
        doc = self._run([str(self.vault / "bellek"), "doctor"], cwd=self.vault, env=offline_env)
        self.assertEqual(doc.returncode, 0, f"doctor stdout:\n{doc.stdout}\nstderr:\n{doc.stderr}")
        self.assertTrue(doc.stdout.startswith("TAMAM"), doc.stdout)

        # İkinci `setup --global --no-vektor`: eşgüçlü (ek `.bak.2` oluşmaz).
        setup2 = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault),
             "--projects", str(self.projects), "--global", "--no-vektor"],
            cwd=self.home, env=setup_env,
        )
        self.assertEqual(setup2.returncode, 0, setup2.stderr[-600:])
        self.assertNotIn("vektör:", setup2.stdout)
        self.assertEqual(
            _files_outside(self.home, self.vault, self.projects),
            [".claude/settings.json", ".claude/settings.json.bak.1", ".config/bellek/config.json"],
        )

    def test_setup_gece_with_fake_opencode_and_claude_e2e(self):
        """INSTALL.md tam komutu (`setup ... --global`, bayraksız vektör/gece/OpenChamber) sahte `opencode` + `claude` + `systemctl` + OpenChamber ile:
        - Çevrimdışı vektör fail-open yeniden deneme satırını basar.
        - `opencode` öncelikli seçilir, 0600 `gece.env`/`gece.json` ve systemd timer kurulur.
        - OpenChamber çakışan araç ayarları yedekle kapatılır, tek satır özet basılır.
        - Vault ve projeler dışında yalnız beklenen dosyalar bulunur.
        - İkinci `setup --global --no-vektor` eşgüçlüdür."""
        bindir = _hermetic_bin(
            self.tmp / "fakebin-gece",
            with_claude=True,
            with_opencode=True,
            with_systemctl=True,
            claude_logged_in=True,
        )
        offline_env = {
            **_clean_env(self.home, bindir=bindir),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "PIP_NO_INDEX": "1",
            "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
            "PIP_RETRIES": "0",
            "PIP_TIMEOUT": "1",
            "PIP_FIND_LINKS": str(self.tmp / "bos-tekerlek"),
        }
        setup_env = {k: v for k, v in offline_env.items() if k != "BELLEK_VEKTOR"}
        oc_path = self.home / ".config" / "openchamber" / "settings.json"
        oc_path.parent.mkdir(parents=True)
        orig_oc = '{"locale": "tr", "agentMemoryToolEnabled": true, "agentNotifyToolEnabled": true}\n'
        oc_path.write_text(orig_oc, encoding="utf-8", newline="")

        clone = self._run(["git", "clone", "--quiet", str(REPO), str(self.src)], cwd=self.home, env=offline_env)
        self.assertEqual(clone.returncode, 0, clone.stderr[-800:])

        setup_r = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault),
             "--projects", str(self.projects), "--global"],
            cwd=self.home, env=setup_env,
        )
        self.assertEqual(setup_r.returncode, 0, f"out:\n{setup_r.stdout}\nerr:\n{setup_r.stderr}")
        vlines = [ln for ln in setup_r.stdout.splitlines() if "vektör:" in ln]
        self.assertEqual(len(vlines), 1, setup_r.stdout)
        # Windows'ta vektör kapsam dışı: kurulum önermek yerine desteklenmediğini söyler.
        self.assertIn("bellek vektor kur" if vektor.supported() else "bu platformda desteklenmiyor", vlines[0])
        self.assertIn("opencode", setup_r.stdout)
        self.assertIn("bellek gece kaldir", setup_r.stdout)
        self.assertTrue((self.home / ".config" / "bellek" / "gece.env").is_file())
        self.assertTrue((self.home / ".config" / "bellek" / "gece.json").is_file())
        if sys.platform.startswith("linux"):  # zamanlayıcı yalnız Linux'ta (systemd)
            self.assertTrue((self.home / ".config" / "systemd" / "user" / "bellek-gece.timer").is_file())
        # S-122: iki girişli CLI → bayraksız kurulum yedek zincirini kendiliğinden kurar.
        self.assertIn("BELLEK_LLM_ZINCIR=opencode,claude", (self.home / ".config" / "bellek" / "gece.env").read_text(encoding="utf-8"))

        # OpenChamber ayarları uygulanmış ve yedek bırakılmış olmalı.
        oc_baks = sorted(oc_path.parent.glob("settings.json.bellek-yedek-*"))
        self.assertEqual(len(oc_baks), 1, oc_baks)
        self.assertEqual(oc_baks[0].read_text(encoding="utf-8"), orig_oc)
        oc_after = json.loads(oc_path.read_text(encoding="utf-8"))
        self.assertEqual(
            oc_after,
            {"locale": "tr", "agentMemoryToolEnabled": False, "agentNotifyToolEnabled": True,
             "agentKnowledgeToolEnabled": False},
        )
        oc_lines = [ln for ln in setup_r.stdout.splitlines() if "OpenChamber:" in ln]
        self.assertEqual(len(oc_lines), 1, setup_r.stdout)
        self.assertIn("agentMemoryToolEnabled=False", oc_lines[0])
        self.assertIn("agentKnowledgeToolEnabled=False", oc_lines[0])
        self.assertIn("warming.mode=session", oc_lines[0])
        self.assertIn(oc_baks[0].name, oc_lines[0])
        self.assertIn("./bellek openchamber", oc_lines[0])
        # S-123: sıcak tutma ve sıkıştırma da kendiliğinden kurulur (sahte `claude` → Claude Agent 1M penceresi → %75).
        self.assertTrue(json.loads((self.home / ".config" / "openchamber" / "session-warming.json").read_text(encoding="utf-8"))["enabled"])
        self.assertEqual(json.loads((self.home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))["compaction"],
                         {"buffer": "75%", "keep": {"tokens": 30000}})

        want_outside = sorted([
            ".claude/settings.json",
            ".config/bellek/config.json",
            ".config/bellek/gece.env",
            ".config/bellek/gece.json",
            ".config/bellek/openchamber.json",
            ".config/openchamber/session-warming.json",
            ".config/openchamber/settings.json",
            f".config/openchamber/{oc_baks[0].name}",
            ".config/opencode/opencode.json",
            ".config/opencode/plugins/bellek.js",
        ] + ([".config/systemd/user/bellek-bakim.service", ".config/systemd/user/bellek-bakim.timer",  # S-125
              ".config/systemd/user/bellek-gece.service", ".config/systemd/user/bellek-gece.timer"]
             if sys.platform.startswith("linux") else []))  # zamanlayıcı yalnız Linux'ta (systemd)
        self.assertEqual(_files_outside(self.home, self.vault, self.projects), want_outside)

        durum = self._run([str(self.vault / "bellek"), "gece", "durum", "--json"], cwd=self.vault, env=offline_env)
        self.assertEqual(durum.returncode, 0, durum.stderr)
        d = json.loads(durum.stdout)
        self.assertEqual((d["enabled"], d["backend"], d["cli"]), (True, "cli", "opencode"))

        # Benzer iki kayıt yazıp gece.env ile `night --llm` koş: global köprü kurulu olsa da kanca tetiklenmez.
        for i, txt in enumerate((
            "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır.",
            "Sunucu yedeği her gece restic ile alınır.",
        )):
            wr = self._run(
                [str(self.vault / "bellek"), "write", "--kind", "fact", "--text", txt,
                 "--source-type", "tool", "--ref", f"e2e:{i}"],
                cwd=self.vault, env=offline_env,
            )
            self.assertEqual(wr.returncode, 0, wr.stderr)
        sessions_before = sorted((self.vault / ".index" / "sessions").glob("*.json")) if (self.vault / ".index" / "sessions").is_dir() else []
        nres = self._run(
            [str(self.vault / "bellek"), "night", "--llm", "--json"],
            cwd=self.vault, env={**offline_env, "BELLEK_LLM_CLI": "opencode"},
        )
        self.assertEqual(nres.returncode, 0, f"out={nres.stdout}\nerr={nres.stderr}")
        njson = json.loads(nres.stdout)
        self.assertEqual(njson["asked"], 1)
        self.assertEqual(njson["errors"], [])
        sessions_after = sorted((self.vault / ".index" / "sessions").glob("*.json")) if (self.vault / ".index" / "sessions").is_dir() else []
        self.assertEqual(sessions_after, sessions_before, "gece CLI koşusu yeni kanca oturumu açmamalı")

        doc = self._run([str(self.vault / "bellek"), "doctor"], cwd=self.vault, env=offline_env)
        self.assertEqual(doc.returncode, 0, doc.stdout + doc.stderr)
        self.assertTrue(doc.stdout.startswith("TAMAM"), doc.stdout)

        outside1 = _files_outside(self.home, self.vault, self.projects)
        setup2 = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault),
             "--projects", str(self.projects), "--global", "--no-vektor"],
            cwd=self.home, env=setup_env,
        )
        self.assertEqual(setup2.returncode, 0, setup2.stderr[-600:])
        self.assertIn("zaten kurulu", setup2.stdout)
        self.assertIn("ayarlar zaten önerilen değerlerde", setup2.stdout)
        self.assertEqual(_files_outside(self.home, self.vault, self.projects), outside1)

    def test_setup_opt_outs_skip_vektor_gece_and_openchamber(self):
        """`--no-vektor --no-gece --no-openchamber --no-global` dört varsayılanı da atlar, hiçbir ayar dosyasına dokunmaz."""
        bindir = _hermetic_bin(
            self.tmp / "fakebin-optout",
            with_opencode=True,
            with_systemctl=True,
        )
        offline_env = {
            **_clean_env(self.home, bindir=bindir),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CACHE_HOME": str(self.home / ".cache"),
            "PIP_NO_INDEX": "1",
            "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
            "PIP_RETRIES": "0",
            "PIP_TIMEOUT": "1",
            "PIP_FIND_LINKS": str(self.tmp / "bos-tekerlek"),
        }
        setup_env = {k: v for k, v in offline_env.items() if k != "BELLEK_VEKTOR"}
        oc_path = self.home / ".config" / "openchamber" / "settings.json"
        oc_path.parent.mkdir(parents=True)
        orig_oc = '{"locale": "tr", "agentMemoryToolEnabled": true}\n'
        oc_path.write_text(orig_oc, encoding="utf-8", newline="")

        clone = self._run(["git", "clone", "--quiet", str(REPO), str(self.src)], cwd=self.home, env=offline_env)
        self.assertEqual(clone.returncode, 0, clone.stderr[-800:])

        setup_r = self._run(
            [str(self.src / "bin" / "bellek"), "setup", str(self.vault),
             "--projects", str(self.projects), "--no-vektor", "--no-gece", "--no-openchamber", "--no-global"],
            cwd=self.home, env=setup_env,
        )
        self.assertEqual(setup_r.returncode, 0, f"out:\n{setup_r.stdout}\nerr:\n{setup_r.stderr}")
        self.assertNotIn("vektör:", setup_r.stdout)
        self.assertNotIn("gece LLM:", setup_r.stdout)
        self.assertNotIn("OpenChamber", setup_r.stdout)
        self.assertEqual(oc_path.read_text(encoding="utf-8"), orig_oc)
        self.assertEqual(
            _files_outside(self.home, self.vault, self.projects),
            [".config/bellek/config.json", ".config/openchamber/settings.json"],
        )


if __name__ == "__main__":
    unittest.main()
