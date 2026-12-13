"""Gece LLM denetimi kurulumu (`bellek gece kur|durum|kaldir`) ve hata dikkat bildirimi.

Sahte HOME/XDG ve PATH üzerinde sahte `systemctl` ile çalışır; gerçek kullanıcı ayarlarına veya
gerçek systemd zamanlayıcısına asla dokunmaz.
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cli, inject, llm, night
from bellek.hosts import hook

from .helpers import CLEAN_ENV, NOW, VaultCase, assert_mode, draft, fake_cli


def _make_fake_systemctl(bindir: Path, log_file: Path, *, available: bool = True,
                         next_run: str = "Mon 2026-12-07 03:30:00 UTC") -> Path:
    code = f"""import sys
from pathlib import Path
args = sys.argv[1:]
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
if not {available!r}:
    sys.exit(1)
if "show-environment" in args:
    sys.exit(0)
if "show" in args and "NextElapseUSecRealtime" in " ".join(args):
    print({next_run!r})
    sys.exit(0)
if "is-active" in args:
    print("active")
    sys.exit(0)
sys.exit(0)
"""
    return fake_cli(bindir, "systemctl", "", code)

# Bu testler systemd yapıtlarını (birim dosyaları, EnvironmentFile, systemctl çağrıları) sınar; Windows Görev
# Zamanlayıcısı ve macOS launchd dalları tests/test_zamanlayici.py'de.
SYSTEMD_ONLY = unittest.skipUnless(sys.platform.startswith("linux"), "systemd zamanlayıcısı yalnız Linux'ta; "
                                   "Windows/macOS: test_zamanlayici")


class GeceCliTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.cfg = self.home / ".config"
        self.bindir = self.tmp / "fakebin"
        self.home.mkdir()
        self.cfg.mkdir()
        self.bindir.mkdir()
        self.ctl_log = self.tmp / "systemctl.log"
        # Vault kökü başlatıcısı (kurulumda `setup` yazar; burada küçük kabuk betiği).
        lp = self.root / "bellek"
        lp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
        lp.chmod(0o755)
        self.base_env = {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "PATH": (f"{self.bindir}{os.pathsep}{CLEAN_ENV['PATH']}" if sys.platform == "win32"
                     else f"{self.bindir}{os.pathsep}/usr/bin{os.pathsep}/bin"),
            "BELLEK_LLM_BASE": "",
            "BELLEK_LLM_KEY": "",
            "BELLEK_LLM_KEY_FILE": "",
            "BELLEK_LLM_PROVIDER": "",
            "BELLEK_LLM_MODEL": "",
            "BELLEK_LLM_CLI": "",
            "BELLEK_LLM_MAX_CALLS": "",
        }

    def run_cli(self, *args, extra_env: dict | None = None):
        env = {**self.base_env, **(extra_env or {})}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(args))
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    @SYSTEMD_ONLY
    def test_kur_key_env_writes_0600_and_installs_systemd_units(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        secret = "sk-ornek-gizli-deger-987654321"
        rc, out, err = self.run_cli(
            "gece", "kur",
            "--base", "https://llm.example.test/v1",
            "--model", "ornek-sohbet-modeli",
            "--key-env", "TEST_LLM_KEY",
            "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": secret},
        )
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, err)

        gece_env = self.cfg / "bellek" / "gece.env"
        gece_json = self.cfg / "bellek" / "gece.json"
        llm_key = self.cfg / "bellek" / "llm.key"
        for p in (gece_env, gece_json, llm_key):
            self.assertTrue(p.is_file(), f"eksik dosya: {p}")
            assert_mode(self, p, 0o600)

        self.assertEqual(llm_key.read_text(encoding="utf-8").strip(), secret)
        env_txt = gece_env.read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_BASE=https://llm.example.test/v1", env_txt)
        self.assertIn(f"BELLEK_LLM_KEY_FILE={llm_key}", env_txt)
        self.assertIn("BELLEK_LLM_MODEL=ornek-sohbet-modeli", env_txt)
        self.assertNotIn(secret, env_txt, "ham anahtar gece.env'e değil 0600 llm.key dosyasına yazılmalı")
        self.assertNotIn(secret, gece_json.read_text(encoding="utf-8"))

        # Anahtar vault içine ASLA yazılmamalı.
        for p in self.root.rglob("*"):
            if p.is_file():
                self.assertNotIn(secret, p.read_text(encoding="utf-8", errors="ignore"), f"anahtar vault'a sızdı: {p}")

        # systemd user service + timer.
        svc = self.cfg / "systemd" / "user" / "bellek-gece.service"
        tmr = self.cfg / "systemd" / "user" / "bellek-gece.timer"
        self.assertTrue(svc.is_file())
        self.assertTrue(tmr.is_file())
        svc_txt = svc.read_text(encoding="utf-8")
        tmr_txt = tmr.read_text(encoding="utf-8")
        self.assertIn(f"EnvironmentFile={gece_env}", svc_txt)
        self.assertIn(f"{self.root / 'bellek'} night --llm --vault {self.root}", svc_txt)
        self.assertNotIn(secret, svc_txt)
        self.assertIn("OnCalendar=*-*-* 03:30:00", tmr_txt)
        self.assertIn("Persistent=true", tmr_txt)

        calls = self.ctl_log.read_text(encoding="utf-8")
        self.assertIn("--user daemon-reload", calls)
        self.assertIn("--user enable --now bellek-gece.timer", calls)

    def test_kur_without_systemctl_prints_manual_and_exits_zero(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=False)
        rc, out, err = self.run_cli(
            "gece", "kur",
            "--base", "https://llm.example.test/v1",
            "--provider", "hesap-a",
            "--saat", "04:15",
            "--vault", str(self.root),
        )
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertIn("zamanlayici: yok", out)
        self.assertIn("night --llm --vault", out)
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.service").exists())
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_PROVIDER=hesap-a", env_txt)
        self.assertNotIn("BELLEK_LLM_MODEL", env_txt, "--model verilmediyse varsayılanlar korunur")

    def test_kur_key_file_rejects_inside_vault_and_validation(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        bad_key = self.root / "llm.key"
        bad_key.write_text("sk-vault-ici\n", encoding="utf-8", newline="")
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-file", str(bad_key), "--vault", str(self.root),
        )
        self.assertEqual(rc, 2)
        self.assertIn("vault", err.lower())

        # Geçersiz saat / şema / URL kimlik bilgisi / çoklu kaynak / boş env.
        ext_key = self.tmp / "ext.key"
        ext_key.write_text("sk-dis-anahtar\n", encoding="utf-8", newline="")
        ext_key.chmod(0o600)
        for bad_args in (
            ("gece", "kur", "--base", "https://llm.example.test/v1", "--key-file", str(ext_key), "--saat", "25:00"),
            ("gece", "kur", "--base", "ftp://llm.example.test/v1", "--key-file", str(ext_key)),
            ("gece", "kur", "--base", "https://user:pass@llm.example.test/v1", "--key-file", str(ext_key)),
            ("gece", "kur", "--base", "https://llm.example.test/v1", "--key-file", str(ext_key), "--provider", "p"),
            ("gece", "kur", "--base", "https://llm.example.test/v1", "--key-env", "YOK_BOYLE_ENV"),
        ):
            rc, _, _ = self.run_cli(*bad_args, "--vault", str(self.root))
            self.assertEqual(rc, 2, bad_args)

        # Dış key-file ile başarılı kurulum; kaldir kullanıcının kendi key-file'ını silmez.
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-file", str(ext_key), "--saat", "02:00", "--vault", str(self.root),
        )
        self.assertEqual(rc, 0, err)
        rc, _, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertTrue(ext_key.is_file(), "kullanıcının kendi --key-file dosyası silinmemeli")

    @SYSTEMD_ONLY
    def test_durum_and_kaldir_lifecycle(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True, next_run="Tue 2026-12-08 03:30:00 UTC")
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("kapalı", out.lower())

        secret = "sk-durum-asla-gorunmez-7777"
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://api.ornek.example/v1",
            "--key-env", "K_ENV", "--vault", str(self.root),
            extra_env={"K_ENV": secret},
        )
        self.assertEqual(rc, 0, err)

        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("AÇIK", out)
        self.assertIn("api.ornek.example", out)
        self.assertIn("Tue 2026-12-08 03:30:00 UTC", out)
        self.assertIn("henüz yok", out)
        self.assertNotIn(secret, out)

        rc, out_j, _ = self.run_cli("gece", "durum", "--vault", str(self.root), "--json")
        self.assertEqual(rc, 0)
        d = json.loads(out_j)
        self.assertTrue(d["enabled"])
        self.assertEqual(d["base_host"], "api.ornek.example")
        self.assertNotIn(secret, out_j)

        rc, out, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.cfg / "bellek" / "gece.env").exists())
        self.assertFalse((self.cfg / "bellek" / "gece.json").exists())
        self.assertFalse((self.cfg / "bellek" / "llm.key").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.service").exists())
        self.assertIn("--user disable --now bellek-gece.timer", self.ctl_log.read_text(encoding="utf-8"))

        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("kapalı", out.lower())

    def test_managed_key_cleanup_and_no_implicit_reuse(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=False)
        llm_key = self.cfg / "bellek" / "llm.key"
        user_key = self.home / "user.key"
        user_key.write_text("sk-user-key\n", encoding="utf-8", newline="")
        user_key.chmod(0o600)

        # 1) --key-env ile kur -> yönetilen llm.key oluşur
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": "sk-managed-1"},
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue(llm_key.is_file())

        # 2) --key-file <başka yol> ile yeniden kur -> eski yönetilen llm.key silinir
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-file", str(user_key), "--vault", str(self.root),
        )
        self.assertEqual(rc, 0, err)
        self.assertFalse(llm_key.exists(), "anahtar modu değişince eski yönetilen llm.key silinmeli")
        self.assertTrue(user_key.is_file())

        # 3) --key-env ile tekrar kur; aynı yola --key-file verilirse dosya korunur
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": "sk-managed-2"},
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue(llm_key.is_file())
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-file", str(llm_key), "--vault", str(self.root),
        )
        self.assertEqual(rc, 0, err)
        self.assertTrue(llm_key.is_file(), "aynı yol --key-file olarak verilince silinmemeli")

        # 4) Anahtar kaynağı verilmeden kurulum default_key_path()'ı örtük kullanmamalı
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1", "--vault", str(self.root),
        )
        self.assertNotEqual(rc, 0, "anahtar kaynağı olmadan default_key_path örtük kullanılmamalı")

        # 5) Yönetilen işaret varsa gece.json key_managed=False dese bile uninstall llm.key'i siler
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": "sk-managed-3"},
        )
        self.assertEqual(rc, 0, err)
        cfg_p = self.cfg / "bellek" / "gece.json"
        d = json.loads(cfg_p.read_text(encoding="utf-8"))
        d["key_managed"] = False
        cfg_p.write_text(json.dumps(d), encoding="utf-8", newline="")
        rc, _, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertFalse(llm_key.exists(), "yönetilen işaret varken uninstall llm.key'i silmeli")

    @SYSTEMD_ONLY
    def test_install_scheduler_enable_failure_cleans_up(self):
        wants = self.cfg / "systemd" / "user" / "timers.target.wants" / "bellek-gece.timer"
        fake_cli(self.bindir, "systemctl", "", f"""import sys
from pathlib import Path
args = sys.argv[1:]
with open({str(self.ctl_log)!r}, "a", encoding="utf-8") as f:
    f.write(" ".join(args) + "\\n")
wants = Path({str(wants)!r})
if "enable" in args:
    wants.parent.mkdir(parents=True, exist_ok=True)
    if not wants.is_symlink():
        wants.symlink_to(Path({str(self.cfg / 'systemd' / 'user' / 'bellek-gece.timer')!r}))
    sys.exit(1)
if "disable" in args:
    wants.unlink(missing_ok=True)
    sys.exit(0)
sys.exit(0)
""")
        rc, _, err = self.run_cli(
            "gece", "kur", "--base", "https://llm.example.test/v1",
            "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": "sk-test-enable-fail"},
        )
        self.assertEqual(rc, 0, err)
        calls = self.ctl_log.read_text(encoding="utf-8").splitlines()
        self.assertIn("--user disable --now bellek-gece.timer", calls)
        self.assertTrue(any(c.startswith("--user reset-failed") for c in calls), calls)
        self.assertEqual(calls[-1], "--user daemon-reload", calls)
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.service").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        self.assertFalse(wants.is_symlink())

    @SYSTEMD_ONLY
    def test_uninstall_disables_timer_without_unit_files(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        # 1) cfg.scheduler == "systemd", birim dosyaları yok
        cfg_dir = self.cfg / "bellek"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        (cfg_dir / "gece.json").write_text(
            json.dumps({"enabled": True, "vault": str(self.root), "scheduler": "systemd"}), encoding="utf-8", newline=""
        )
        rc, _, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        calls = self.ctl_log.read_text(encoding="utf-8").splitlines() if self.ctl_log.exists() else []
        self.assertIn("--user disable --now bellek-gece.timer", calls)
        self.assertIn("--user daemon-reload", calls)

        # 2) gece.json yok, birim dosyası yok, yalnız kırık wants bağlantısı var
        self.ctl_log.unlink(missing_ok=True)
        wants = self.cfg / "systemd" / "user" / "timers.target.wants" / "bellek-gece.timer"
        wants.parent.mkdir(parents=True, exist_ok=True)
        wants.symlink_to(self.cfg / "systemd" / "user" / "bellek-gece.timer")
        rc, _, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        calls2 = self.ctl_log.read_text(encoding="utf-8").splitlines() if self.ctl_log.exists() else []
        self.assertIn("--user disable --now bellek-gece.timer", calls2)
        self.assertIn("--user daemon-reload", calls2)

    def test_llm_load_config_model_override_and_defaults(self):
        from bellek import constants as C
        base_env = {"BELLEK_LLM_BASE": "https://llm.example.test/v1", "BELLEK_LLM_KEY": "k",
                    "BELLEK_LLM_MODEL": "", "BELLEK_LLM_CONFIRM_MODEL": "", "BELLEK_LLM_CARD_MODEL": "",
                    "BELLEK_LLM_DECISION_MODEL": ""}
        with mock.patch.dict(os.environ, base_env):
            cfg = llm.load_config()
            self.assertEqual(cfg.decision_model, C.get("llm_decision_model"))
            self.assertEqual(cfg.confirm_model, C.get("llm_confirm_model"))
            self.assertEqual(cfg.card_model, C.get("llm_card_model"))
        with mock.patch.dict(os.environ, {**base_env, "BELLEK_LLM_MODEL": "ozel-sohbet"}):
            cfg = llm.load_config()
            self.assertEqual(cfg.decision_model, C.get("llm_decision_model"))
            self.assertEqual(cfg.confirm_model, "ozel-sohbet")
            self.assertEqual(cfg.card_model, "ozel-sohbet")

    def test_failed_nightly_llm_surfaces_in_attention_and_clears_on_success(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        # Benzer iki kayıt ki night --llm gerçekten LLM yapılandırmasını denesin.
        self.w(draft("Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."))
        self.w(draft("Sunucu yedeği her gece restic ile alınır.", source={"type": "tool", "ref": "baska"}),
               now="2026-11-12T13:00:00Z")

        # 1) Başarısız `night --llm` koşusu (anahtar/uç nokta eksik -> atlandı/başarısız).
        rc, _, _ = self.run_cli("night", "--llm", "--vault", str(self.root))
        self.assertEqual(rc, 1)

        # Sonraki SessionStart kartında Attention satırı görünmeli.
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("Attention:", card.text)
        self.assertIn("nightly LLM review failed (`./bellek gece durum`)", card.text)
        self.assertLessEqual(len(card.attention), 200)

        start = json.loads(hook.handle(
            "claude", self.root, {"hook_event_name": "SessionStart", "session_id": "g1", "source": "startup"}, None, NOW
        ))
        self.assertIn("nightly LLM review failed (`./bellek gece durum`)", start["hookSpecificOutput"]["additionalContext"])

        # Olağan deterministik `night.run` (SessionStart gece turu) bu hata bayrağını silmemeli.
        night.run(self.root, NOW)
        card2 = inject.build_card(self.root, "global", now=NOW)
        self.assertIn("nightly LLM review failed (`./bellek gece durum`)", card2.text)

        # `gece durum` son başarısız sonucu göstermeli.
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("HATA", out)

        # 2) Başarılı `night --llm` koşusu hata bayrağını temizler.
        def ok_run_llm(root, now, dry_run=False):
            return {"candidates": 1, "cached": 0, "asked": 1, "archived": [], "kept": ["a|b"], "held": [], "errors": [], "skipped": ""}

        def ok_run_card(root, now, dry_run=False):
            return {"omitted": 0, "asked": 0, "archived": [], "rescoped": [], "kept": [], "errors": [], "skipped": ""}

        with mock.patch("bellek.night.run_llm", side_effect=ok_run_llm), \
                mock.patch("bellek.kartbakim.run_card", side_effect=ok_run_card):
            rc, _, _ = self.run_cli("night", "--llm", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        card3 = inject.build_card(self.root, "global", now=NOW)
        self.assertNotIn("nightly LLM review failed", card3.text)

        # `gece durum` artık tamam göstermeli.
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("tamam", out)

        # `gece kaldir` açık kalmış gece_hata bayrağını da temizler.
        rc, _, _ = self.run_cli("night", "--llm", "--vault", str(self.root))
        self.assertEqual(rc, 1)
        self.assertIn("nightly LLM review failed", inject.build_card(self.root, "global", now=NOW).text)
        rc, _, _ = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertNotIn("nightly LLM review failed", inject.build_card(self.root, "global", now=NOW).text)


def _make_fake_opencode(bindir: Path, log_file: Path | None = None, *, auth_list_out: str = "",
                        auth_list_rc: int = 0, run_error: str = "") -> Path:
    code = f"""import json, os, sys
args = sys.argv[1:]
lp = {str(log_file) if log_file else None!r}
if lp:
    with open(lp, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"name": "opencode", "argv": args, "cwd": os.getcwd(), "kanca": os.environ.get("BELLEK_KANCA")}}) + "\\n")
if args[:2] == ["auth", "list"]:
    if {auth_list_out!r}:
        sys.stdout.write({auth_list_out!r})
    sys.exit({auth_list_rc!r})
if args[:1] == ["run"] and {run_error!r}:
    print(json.dumps({{"type": "error", "error": {{"message": {run_error!r}}}}}))
    sys.exit(1)
if args[:1] == ["run"]:
    print(json.dumps({{"type": "text", "sessionID": "s1", "part": {{"text": '{{"etiket": "farkli", "guven": 0.9}}'}}}}))
    sys.exit(0)
sys.exit(0)
"""
    return fake_cli(bindir, "opencode", "", code)


def _make_fake_claude(bindir: Path, log_file: Path | None = None, *, logged_in: bool = True) -> Path:
    code = f"""import json, os, sys
args = sys.argv[1:]
lp = {str(log_file) if log_file else None!r}
if lp:
    with open(lp, "a", encoding="utf-8") as f:
        f.write(json.dumps({{"name": "claude", "argv": args, "cwd": os.getcwd(), "kanca": os.environ.get("BELLEK_KANCA")}}) + "\\n")
if not {logged_in!r}:
    print(json.dumps({{"type": "result", "is_error": True, "result": "Not logged in"}}))
    sys.exit(1)
print(json.dumps({{"type": "result", "is_error": False, "result": "pong"}}))
sys.exit(0)
"""
    return fake_cli(bindir, "claude", "", code)


def _make_opencode_db(data_home: Path, rows: list[tuple[str, str, int]]) -> Path:
    import sqlite3
    d = data_home / "opencode"
    d.mkdir(parents=True, exist_ok=True)
    db = d / "opencode.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE credential (id text primary key, integration_id text, label text NOT NULL, "
                 "value text NOT NULL, connector_id text, method_id text, active integer, "
                 "time_created integer NOT NULL, time_updated integer NOT NULL)")
    for i, (iid, val, active) in enumerate(rows):
        conn.execute("INSERT INTO credential VALUES (?,?,?,?,?,?,?,?,?)", (f"c{i}", iid, "x", val, None, None, active, 1, 1))
    conn.commit()
    conn.close()
    return db


class GeceCliAutoDetectTest(VaultCase):
    """S-108: `bellek gece kur` otomatik algılama sırası, `--cli` zorlama, `durum` ve `setup --gece`."""

    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.cfg = self.home / ".config"
        self.data = self.home / ".local" / "share"
        self.cache = self.home / ".cache"
        self.bindir = self.tmp / "fakebin"
        for d in (self.home, self.cfg, self.data, self.cache, self.bindir):
            d.mkdir(parents=True, exist_ok=True)
        # Hermetik PATH: makinedeki gerçek claude/opencode/agy sızmaz.
        if sys.platform != "win32":
            import shutil as _shutil
            for tool in ("python3", "sh", "env", "git", "dirname"):
                target = _shutil.which(tool)
                if target and not (self.bindir / tool).exists():
                    (self.bindir / tool).symlink_to(target)
        self.ctl_log = self.tmp / "systemctl.log"
        self.cli_log = self.tmp / "cli.jsonl"
        lp = self.root / "bellek"
        lp.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8", newline="")
        lp.chmod(0o755)
        self.base_env = {
            "HOME": str(self.home), "USERPROFILE": str(self.home),
            "XDG_CONFIG_HOME": str(self.cfg),
            "XDG_DATA_HOME": str(self.data),
            "XDG_CACHE_HOME": str(self.cache),
            "PATH": (f"{self.bindir}{os.pathsep}{CLEAN_ENV['PATH']}" if sys.platform == "win32" else str(self.bindir)),
            "BELLEK_VEKTOR": "0",
            "BELLEK_GUNCELLEME": "0",
            "BELLEK_LLM_BASE": "",
            "BELLEK_LLM_KEY": "",
            "BELLEK_LLM_KEY_FILE": "",
            "BELLEK_LLM_PROVIDER": "",
            "BELLEK_LLM_MODEL": "",
            "BELLEK_LLM_CLI": "",
        }

    def run_cli(self, *args, extra_env: dict | None = None):
        env = {**self.base_env, **(extra_env or {})}
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env, clear=False), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                rc = cli.main(list(args))
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 2
        return rc, out.getvalue(), err.getvalue()

    @SYSTEMD_ONLY
    def test_autodetect_prefers_opencode_over_claude_and_never_prints_secrets(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log)
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)
        secret = "sk-opencode-asla-yazilmaz-5555"
        _make_opencode_db(self.data, [("prov-a", json.dumps({"type": "api", "key": secret}), 1)])

        rc, out, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, err)
        self.assertIn("opencode", out)
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        # S-122: ikisi de girişliyse bayraksız kurulum kendiliğinden yedek zinciri kurar (opencode önce, sonra claude):
        # tek CLI'nin kotası dolunca gece LLM'i durmasın.
        self.assertIn("BELLEK_LLM_ZINCIR=opencode,claude", env_txt)
        self.assertNotIn("BELLEK_LLM_BASE", env_txt)
        self.assertNotIn(secret, env_txt)
        self.assertTrue((self.cfg / "systemd" / "user" / "bellek-gece.timer").is_file())

        # `durum` CLI arka ucunu gösterir.
        rc, d_out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertEqual(rc, 0)
        self.assertIn("opencode", d_out)
        rc, d_json, _ = self.run_cli("gece", "durum", "--vault", str(self.root), "--json")
        d = json.loads(d_json)
        self.assertEqual((d["enabled"], d["backend"], d["cli"]), (True, "cli", "opencode"))

    def test_autodetect_probes_opencode_model_and_falls_back_to_claude(self):
        # Girişli opencode'un varsayılan modeli sağlayıcıda reddediliyorsa kurulum bunu her gece başarısız olacak
        # bir zamanlayıcıyla kurmamalı: tek deneme çağrısı yapar, sonra girişli claude'a geçer.
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, run_error="Every provider serving this model trains on request data")
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)
        _make_opencode_db(self.data, [("prov-a", json.dumps({"type": "api", "key": "k"}), 1)])
        rc, out, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_CLI=claude", env_txt)
        self.assertNotIn("BELLEK_LLM_ZINCIR", env_txt)  # kurulumda düşen halka zincire otomatik eklenmez
        self.assertIn("opencode", out + err)  # neden geçildiği söylenir
        calls = [json.loads(x) for x in self.cli_log.read_text(encoding="utf-8").splitlines()]
        self.assertTrue(any(c["name"] == "opencode" and c["argv"][:1] == ["run"] for c in calls))

    @SYSTEMD_ONLY
    def test_chain_install_probes_each_link_writes_list_and_status_shows_it(self):
        """Gece LLM'i mutlaka çalışsın: sağlayıcı/model sırası bir liste olarak kurulur; kurulumda her halka bir
        deneme çağrısıyla sınanır, düşen halka uyarılır, en az biri çalışıyorsa kurulur."""
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, run_error="quota exceeded")
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)
        rc, out, err = self.run_cli("gece", "kur", "--zincir", "opencode:turker/m, opencode:erdem/m, claude:sonnet",
                                    "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_ZINCIR=opencode:turker/m,opencode:erdem/m,claude:sonnet", env_txt)
        self.assertIn("quota exceeded", err)
        rc, d_out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertIn("1. opencode/turker/m", d_out)
        self.assertIn("3. claude/sonnet", d_out)

    @SYSTEMD_ONLY
    def test_chain_install_with_timeout_writes_env_and_rejects_invalid(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log)
        rc, out, err = self.run_cli("gece", "kur", "--zincir", "opencode:turker/m",
                                    "--timeout", "300", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_TIMEOUT=300", env_txt)
        cfg = json.loads((self.cfg / "bellek" / "gece.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg.get("timeout"), 300)
        rc_bad, out_bad, err_bad = self.run_cli("gece", "kur", "--zincir", "opencode:turker/m",
                                                "--timeout", "0", "--vault", str(self.root))
        self.assertNotEqual(rc_bad, 0)
        self.assertIn("--timeout", out_bad + err_bad)

    def test_chain_install_refuses_when_no_link_works(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, run_error="quota exceeded")
        rc, out, err = self.run_cli("gece", "kur", "--zincir", "opencode:turker/m", "--vault", str(self.root))
        self.assertNotEqual(rc, 0)
        self.assertIn("quota exceeded", out + err)
        self.assertFalse((self.cfg / "bellek" / "gece.env").exists())
        rc, out, err = self.run_cli("gece", "kur", "--zincir", "agy:x", "--vault", str(self.root))
        self.assertNotEqual(rc, 0)

    def test_forced_opencode_with_failing_model_refuses_and_hints_model(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, run_error="model not allowed")
        _make_opencode_db(self.data, [("prov-a", json.dumps({"type": "api", "key": "k"}), 1)])
        rc, out, err = self.run_cli("gece", "kur", "--cli", "opencode", "--vault", str(self.root))
        self.assertNotEqual(rc, 0)
        self.assertIn("--model", out + err)
        self.assertIn("model not allowed", out + err)
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        self.assertFalse((self.cfg / "bellek" / "gece.env").exists())

    @SYSTEMD_ONLY
    def test_env_file_pins_path_of_chosen_cli_for_systemd(self):
        # systemd --user PATH'i ~/.local/bin gibi dizinleri içermeyebilir: seçilen CLI'nin dizini env dosyasına yazılır.
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log)
        _make_opencode_db(self.data, [("prov-a", json.dumps({"type": "api", "key": "k"}), 1)])
        rc, out, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        path_line = [ln for ln in env_txt.splitlines() if ln.startswith("PATH=")]
        self.assertEqual(len(path_line), 1, env_txt)
        self.assertEqual(path_line[0].split("=", 1)[1].split(":")[0], str(self.bindir))

    def test_autodetect_falls_back_to_claude_when_opencode_unauthenticated(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_opencode_db(self.data, [("prov-kapali", json.dumps({"type": "api", "key": "k"}), 0),
                                      ("prov-bos", json.dumps({"type": "oauth"}), 1)])
        _make_fake_opencode(self.bindir, self.cli_log, auth_list_out="Credentials\n0 credentials\n")
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)

        rc, out, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertIn("claude", out)
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_CLI=claude", env_txt)
        # Claude ping kontrolü --restricted --strict-mcp-config ve BELLEK_KANCA=0 kullanmalı, --bare değil.
        calls = [json.loads(x) for x in self.cli_log.read_text(encoding="utf-8").splitlines()]
        cl_calls = [c for c in calls if c["name"] == "claude"]
        self.assertEqual(len(cl_calls), 1)
        self.assertIn("--restricted", cl_calls[0]["argv"])
        self.assertIn("--strict-mcp-config", cl_calls[0]["argv"])
        self.assertNotIn("--bare", cl_calls[0]["argv"])
        self.assertEqual(cl_calls[0]["kanca"], "0")

    def test_autodetect_opencode_via_auth_json_without_printing_secret(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log)
        secret = "tok-auth-json-secret-9999"
        aj = self.data / "opencode" / "auth.json"
        aj.parent.mkdir(parents=True, exist_ok=True)
        aj.write_text(json.dumps({"openai": {"type": "oauth", "access": secret}}), encoding="utf-8", newline="")
        rc, out, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertIn("opencode", out)
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, err)

    def test_force_cli_and_model_and_reject_agy_or_mixed_flags(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, auth_list_out="openai  api\n")
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)

        rc, out, err = self.run_cli("gece", "kur", "--cli", "claude", "--model", "haiku", "--vault", str(self.root))
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        env_txt = (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8")
        self.assertIn("BELLEK_LLM_CLI=claude", env_txt)
        self.assertIn("BELLEK_LLM_MODEL=haiku", env_txt)

        # agy ve karışık bayraklar reddedilir.
        for bad in (
            ("gece", "kur", "--cli", "agy", "--vault", str(self.root)),
            ("gece", "kur", "--cli", "claude", "--base", "https://llm.example/v1", "--vault", str(self.root)),
            ("gece", "kur", "--key-env", "FOO", "--vault", str(self.root)),
        ):
            rc, _, _ = self.run_cli(*bad)
            self.assertEqual(rc, 2, bad)

    def test_autodetect_none_or_only_agy_fails_cleanly(self):
        fake_cli(self.bindir, "agy", "echo SHOULD_NOT_RUN >&2\nexit 0\n")
        rc, _, err = self.run_cli("gece", "kur", "--vault", str(self.root))
        self.assertEqual(rc, 2)
        self.assertIn("OpenCode", err)
        self.assertIn("Claude", err)
        self.assertNotIn("SHOULD_NOT_RUN", err)

    @SYSTEMD_ONLY
    def test_setup_without_flags_runs_gece_and_without_cli_prints_hint(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        # 1) CLI yokken bayraksız setup: çıkış 0, zamanlayıcı yok, tek satır ipucu.
        v1 = self.tmp / "v-nocli"
        rc, out, err = self.run_cli("setup", str(v1), "--no-git", "--no-projects", "--host", "claude")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertFalse((self.cfg / "bellek" / "gece.json").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        glines = [ln for ln in out.splitlines() if "gece" in ln.lower()]
        self.assertEqual(len(glines), 1, out)
        self.assertIn("gece kur", glines[0])

        # 2) Sahte girişli opencode varken bayraksız setup: timer + 0600 dosyalar kurulur.
        _make_fake_opencode(self.bindir, self.cli_log, auth_list_out="openai  api\n")
        v2 = self.tmp / "v-opencode"
        rc, out, err = self.run_cli("setup", str(v2), "--no-git", "--no-projects", "--host", "claude")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertTrue((self.cfg / "bellek" / "gece.env").is_file())
        self.assertTrue((self.cfg / "bellek" / "gece.json").is_file())
        self.assertTrue((self.cfg / "systemd" / "user" / "bellek-gece.timer").is_file())
        self.assertIn("BELLEK_LLM_CLI=opencode", (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8"))
        self.assertIn("gece kaldir", out)
        self.assertIn("--user enable --now bellek-gece.timer", self.ctl_log.read_text(encoding="utf-8"))

        # 3) Eski --gece bayrağı geriye dönük uyumluluk için no-op olarak kabul edilir.
        rc_compat, out_compat, err_compat = self.run_cli(
            "setup", str(v2), "--no-git", "--no-projects", "--host", "claude", "--gece",
        )
        self.assertEqual(rc_compat, 0, f"out={out_compat}\nerr={err_compat}")
        self.assertIn("zaten kurulu", out_compat)

    def test_setup_falls_back_to_claude_when_opencode_model_rejected(self):
        # Girişli opencode'un varsayılan modeli reddediliyorsa setup da `gece kur` gibi girişli claude'a geçmeli.
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, auth_list_out="openai  api\n", run_error="model not allowed")
        _make_fake_claude(self.bindir, self.cli_log, logged_in=True)
        v = self.tmp / "v-fallback"
        rc, out, err = self.run_cli("setup", str(v), "--no-git", "--no-projects", "--host", "claude")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertIn("BELLEK_LLM_CLI=claude", (self.cfg / "bellek" / "gece.env").read_text(encoding="utf-8"))
        self.assertIn("model not allowed", out)

    def test_setup_no_gece_skips_even_with_fake_opencode(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        _make_fake_opencode(self.bindir, self.cli_log, auth_list_out="openai  api\n")
        v = self.tmp / "v-nogece"
        rc, out, err = self.run_cli("setup", str(v), "--no-git", "--no-projects", "--host", "claude", "--no-gece")
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        self.assertFalse((self.cfg / "bellek" / "gece.json").exists())
        self.assertFalse((self.cfg / "bellek" / "gece.env").exists())
        self.assertFalse((self.cfg / "systemd" / "user" / "bellek-gece.timer").exists())
        self.assertFalse(self.cli_log.exists(), "--no-gece CLI çağırmamalı")
        self.assertFalse(self.ctl_log.exists(), "--no-gece systemctl çağırmamalı")
        self.assertNotIn("gece LLM:", out)

    @SYSTEMD_ONLY
    def test_onfailure_added_when_hata_bildir_unit_exists(self):
        from bellek import gece
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        sd = self.cfg / "systemd" / "user"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "hata-bildir@.service").write_text("[Unit]\nDescription=hata\n", encoding="utf-8", newline="")
        rc, out, err = self.run_cli(
            "gece", "kur",
            "--base", "https://llm.example.test/v1",
            "--model", "ornek-model",
            "--key-env", "TEST_LLM_KEY",
            "--vault", str(self.root),
            extra_env={"TEST_LLM_KEY": "sk-ornek-gizli-deger-123456789"},
        )
        self.assertEqual(rc, 0, f"out={out}\nerr={err}")
        svc = (sd / "bellek-gece.service").read_text(encoding="utf-8")
        self.assertIn("OnFailure=hata-bildir@%n.service", svc)
        # `%` içeren yolda systemd belirteç kaçışı yapılır.
        escaped = gece.service_text(Path("/tmp/v%1"), Path("/tmp/e%2.env"), hata_bildir=True)
        self.assertIn("EnvironmentFile=/tmp/e%%2.env", escaped)
        self.assertIn("OnFailure=hata-bildir@%n.service", escaped)


class BakimTuru(GeceCliTest):
    """S-125: gün içi ikinci bakım turu (yalnız kart + doktor bakımı), ölçüm zamanlı kalan uyarılar."""

    def kur(self):
        return self.run_cli("gece", "kur", "--base", "https://llm.example.test/v1", "--model", "m",
                            "--key-env", "TEST_LLM_KEY", "--vault", str(self.root),
                            extra_env={"TEST_LLM_KEY": "sk-ornek-bakim-123456789"})

    @SYSTEMD_ONLY
    def test_kur_installs_bakim_timer_with_onfailure(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        sd = self.cfg / "systemd" / "user"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / "hata-bildir@.service").write_text("[Unit]\nDescription=hata\n", encoding="utf-8", newline="")
        rc, out, err = self.kur()
        self.assertEqual(rc, 0, err)
        svc = (sd / "bellek-bakim.service").read_text(encoding="utf-8")
        self.assertIn(f"night --llm --bakim --vault {self.root}", svc)
        self.assertIn("OnFailure=hata-bildir@%n.service", svc)
        self.assertIn("OnCalendar=*-*-* 15:30:00", (sd / "bellek-bakim.timer").read_text(encoding="utf-8"))
        self.assertIn("--user enable --now bellek-bakim.timer", self.ctl_log.read_text(encoding="utf-8"))
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertIn("gün içi bakım turu (kart + doktor): systemd (15:30)", out)
        rc, _, err = self.run_cli("gece", "kaldir", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertFalse((sd / "bellek-bakim.timer").exists())
        self.assertFalse((sd / "bellek-bakim.service").exists())
        self.assertIn("--user disable --now bellek-bakim.timer", self.ctl_log.read_text(encoding="utf-8"))

    @SYSTEMD_ONLY
    def test_gece_bakim_op_installs_and_removes_only_bakim(self):
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        rc, _, err = self.kur()
        self.assertEqual(rc, 0, err)
        sd = self.cfg / "systemd" / "user"
        rc, _, err = self.run_cli("gece", "bakim", "--kapat", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertFalse((sd / "bellek-bakim.timer").exists())
        self.assertTrue((sd / "bellek-gece.timer").exists(), "gece turu yerinde kalır")
        rc, out, err = self.run_cli("gece", "bakim", "--saat", "14:00", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertIn("OnCalendar=*-*-* 14:00:00", (sd / "bellek-bakim.timer").read_text(encoding="utf-8"))

    def test_bakim_run_skips_dedup_and_writes_own_status(self):
        from bellek import doktorbakim, kartbakim
        kart = {"asked": 1, "archived": [], "rescoped": [], "topics": [], "kept": [], "errors": [], "skipped": ""}
        dok = {"kaynak": {"asked": 0, "moved": [], "reanchored": [], "archived": [], "kept": [], "errors": []},
               "pinned": {"asked": 0, "updated": [], "kept": [], "errors": []}, "tarih_onarimi": [], "skipped": ""}
        with mock.patch.object(night, "run_llm", side_effect=AssertionError("bakım turunda yinelenme denetimi yok")), \
                mock.patch.object(kartbakim, "run_card", return_value=kart), \
                mock.patch.object(doktorbakim, "run", return_value=dok), \
                mock.patch.object(doktorbakim, "remaining_warnings", return_value=["kart taşıyor: X +1"]):
            rc, out, err = self.run_cli("night", "--llm", "--bakim", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        st = json.loads((self.root / ".index" / "bakim-durum.json").read_text(encoding="utf-8"))
        self.assertTrue(st["ok"])
        self.assertEqual(st["doktor_kalan"], ["kart taşıyor: X +1"])
        self.assertTrue(st["doktor_kalan_ts"])
        self.assertFalse((self.root / ".index" / "gece-durum.json").exists(), "gece turunun durumu ezilmez")
        _make_fake_systemctl(self.bindir, self.ctl_log, available=True)
        self.kur()
        rc, out, _ = self.run_cli("gece", "durum", "--vault", str(self.root))
        self.assertIn("son bakım turu:", out)
        self.assertIn("kalan uyarılar (ölçüm: ", out)
        self.assertIn("--tazele", out)
        with mock.patch.object(doktorbakim, "remaining_warnings", return_value=[]):
            rc, out, _ = self.run_cli("gece", "durum", "--tazele", "--vault", str(self.root))
        self.assertIn("şimdi ölçüldü", out)
        self.assertIn("kalan uyarılar (ölçüm: ", out)
        self.assertNotIn("elle kalan uyarı: kart taşıyor", out)

    def test_doktor_share_reserved_during_card_and_released_for_doktor(self):
        from bellek import constants as C, doktorbakim, kartbakim
        seen = {}
        kart = {"asked": 0, "archived": [], "rescoped": [], "topics": [], "kept": [], "errors": [], "skipped": ""}
        dok = {"kaynak": {"asked": 0, "moved": [], "reanchored": [], "archived": [], "kept": [], "errors": []},
               "pinned": {"asked": 0, "updated": [], "kept": [], "errors": []}, "tarih_onarimi": [], "skipped": ""}

        def card(*a, **k):
            seen["kart"] = llm._ACTIVE_BUDGETS[-1].reserved
            return kart

        def doktor(*a, **k):
            seen["doktor"] = llm._ACTIVE_BUDGETS[-1].reserved
            return dok
        res = {"asked": 0, "archived": [], "errors": [], "skipped": ""}
        with mock.patch.object(night, "run_llm", return_value=res), \
                mock.patch.object(kartbakim, "run_card", side_effect=card), \
                mock.patch.object(doktorbakim, "run", side_effect=doktor), \
                mock.patch.object(doktorbakim, "remaining_warnings", return_value=[]):
            rc, _, err = self.run_cli("night", "--llm", "--vault", str(self.root))
        self.assertEqual(rc, 0, err)
        self.assertEqual(seen, {"kart": C.get("doktor_cagri_payi"), "doktor": 0})

    def test_successful_bakim_does_not_hide_night_failure(self):
        from bellek import gece
        gece.record_run(self.root, NOW, ok=False, error="zincir düştü")
        gece.record_run(self.root, NOW, ok=True, bakim=True)
        d = json.loads((self.root / ".index" / "dikkat.json").read_text(encoding="utf-8"))
        self.assertTrue(d.get("gece_hata"))
        gece.record_run(self.root, NOW, ok=True)
        d = json.loads((self.root / ".index" / "dikkat.json").read_text(encoding="utf-8"))
        self.assertFalse(d.get("gece_hata"))

    def test_bakim_saat_is_12h_after(self):
        from bellek import gece
        self.assertEqual(gece.bakim_saat("03:30"), "15:30")
        self.assertEqual(gece.bakim_saat("18:05"), "06:05")


if __name__ == "__main__":
    unittest.main()
