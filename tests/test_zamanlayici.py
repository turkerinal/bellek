"""Gece zamanlayıcısı Windows (Görev Zamanlayıcısı, XML) ve macOS (launchd LaunchAgent) için.

Platform `gece._PLATFORM` ile, işletim sistemi çağrıları `zamanlayici._run` ile taklit edilir: gerçek görev
ya da LaunchAgent kurulmaz. Windows'ta gerçek uçtan uca sınama `windows-vm` koşusunda ayrıca yapılır.
"""

import contextlib
import io
import os
import plistlib
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

from bellek import cli, gece, zamanlayici

from .helpers import VaultCase, assert_mode

NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}


class _Base(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        (self.home / ".config").mkdir(parents=True)
        self.calls: list[list[str]] = []
        self.captured: dict[str, bytes] = {}
        self.rc = 0
        env = {"HOME": str(self.home), "USERPROFILE": str(self.home), "XDG_CONFIG_HOME": str(self.home / ".config"),
               "BELLEK_TEST_KEY": "sk-test", "SystemRoot": "C:\\Windows", "BELLEK_GECE_ZAMANLAYICI": ""}
        for k in ("BELLEK_LLM_BASE", "BELLEK_LLM_KEY", "BELLEK_LLM_KEY_FILE", "BELLEK_LLM_PROVIDER",
                  "BELLEK_LLM_MODEL", "BELLEK_LLM_CLI"):
            env[k] = ""
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def fake_run(self, argv):
        argv = [str(a) for a in argv]
        self.calls.append(argv)
        if "/XML" in argv:
            self.captured["xml"] = Path(argv[argv.index("/XML") + 1]).read_bytes()
        return self.rc

    def install(self, platform):
        with mock.patch.object(gece, "_PLATFORM", platform), mock.patch.object(zamanlayici, "_run", self.fake_run), \
                mock.patch.object(zamanlayici, "_uid", return_value=501):
            return gece.install(self.root, base="https://llm.example/v1", key_env="BELLEK_TEST_KEY", saat="04:15",
                                now="2026-12-04T00:00:00Z")

    def uninstall(self, platform):
        with mock.patch.object(gece, "_PLATFORM", platform), mock.patch.object(zamanlayici, "_run", self.fake_run), \
                mock.patch.object(zamanlayici, "_uid", return_value=501):
            return gece.uninstall(self.root)


class WindowsTaskScheduler(_Base):
    def test_install_registers_task_from_xml(self):
        res = self.install("win32")
        self.assertEqual(res["scheduler"], "schtasks", res["warnings"])
        create = self.calls[0]
        self.assertEqual(create[0].lower(), "c:\\windows\\system32\\schtasks.exe")
        self.assertEqual(create[1:4], ["/Create", "/TN", "bellek-gece"])
        self.assertIn("/F", create)
        self.assertFalse(Path(create[create.index("/XML") + 1]).exists(), "geçici XML silinir")
        raw = self.captured["xml"]
        self.assertTrue(raw.startswith(b"\xff\xfe"), "Görev Zamanlayıcısı XML'i UTF-16 ister")
        t = ET.fromstring(raw.decode("utf-16"))
        self.assertTrue(t.find("t:Triggers/t:CalendarTrigger/t:StartBoundary", NS).text.endswith("T04:15:00"))
        self.assertEqual(t.find("t:Triggers/t:CalendarTrigger/t:ScheduleByDay/t:DaysInterval", NS).text, "1")
        self.assertEqual(t.find("t:Settings/t:StartWhenAvailable", NS).text, "true")  # systemd Persistent=true
        self.assertEqual(t.find("t:Principals/t:Principal/t:LogonType", NS).text, "InteractiveToken")
        self.assertEqual(t.find("t:Principals/t:Principal/t:RunLevel", NS).text, "LeastPrivilege")
        cmd = t.find("t:Actions/t:Exec/t:Command", NS).text
        args = t.find("t:Actions/t:Exec/t:Arguments", NS).text
        self.assertTrue(Path(cmd).name.lower().startswith("python"), cmd)
        root = str(self.root.resolve())
        self.assertIn(f'night --llm --vault "{root}" --env-file "{gece.env_path()}"', args)
        self.assertIn(str(Path(root) / ".bellek" / "motor" / "bin" / "bellek"), args)
        self.assertEqual(t.find("t:Actions/t:Exec/t:WorkingDirectory", NS).text, root)

    def test_elevated_install_warns(self):
        """Yükseltilmiş (yönetici) kabukta kurulumda ayar dizini yalnız Administrators'a açık ACL ile oluşur; görev
        yükseltilmemiş çalıştığından onu okuyamaz (Win11'de ölçüldü: pythonw çıkış 1). Kurulum bunu söyler."""
        with mock.patch.object(zamanlayici, "_elevated", return_value=True):
            res = self.install("win32")
        self.assertTrue(any("yönetici" in w for w in res["warnings"]), res["warnings"])
        with mock.patch.object(zamanlayici, "_elevated", return_value=False):
            self.assertFalse(any("yönetici" in w for w in self.install("win32")["warnings"]))

    def test_install_failure_falls_back_to_manual(self):
        self.rc = 1
        res = self.install("win32")
        self.assertEqual(res["scheduler"], "yok")
        self.assertTrue(any("Görev Zamanlayıcısı" in w for w in res["warnings"]), res["warnings"])

    def test_uninstall_deletes_task(self):
        self.install("win32")
        self.calls.clear()
        self.uninstall("win32")
        self.assertEqual(self.calls[0][1:], ["/Delete", "/TN", "bellek-gece", "/F"])
        self.assertFalse(gece.config_path().exists())

    def test_quote_in_path_is_rejected(self):
        with self.assertRaises(gece.GeceError):
            zamanlayici.win_arguments(Path('C:/a"b'), Path("C:/e"))


class MacLaunchAgent(_Base):
    def plist_path(self):
        return self.home / "Library" / "LaunchAgents" / "com.bellek.gece.plist"

    def test_install_writes_plist_and_bootstraps(self):
        res = self.install("darwin")
        self.assertEqual(res["scheduler"], "launchd", res["warnings"])
        d = plistlib.loads(self.plist_path().read_bytes())
        self.assertEqual(d["Label"], "com.bellek.gece")
        self.assertEqual(d["StartCalendarInterval"], {"Hour": 4, "Minute": 15})
        root = str(self.root.resolve())
        self.assertEqual(d["ProgramArguments"][0], sys.executable)
        self.assertEqual(d["ProgramArguments"][1:], [str(Path(root) / ".bellek" / "motor" / "bin" / "bellek"),
                                                     "night", "--llm", "--vault", root,
                                                     "--env-file", str(gece.env_path())])
        self.assertEqual(d["WorkingDirectory"], root)
        self.assertIn("StandardErrorPath", d)
        self.assertEqual(self.calls[-1], ["/bin/launchctl", "bootstrap", "gui/501", str(self.plist_path())])
        assert_mode(self, self.plist_path(), 0o600)

    def test_reinstall_boots_out_first(self):
        self.install("darwin")
        self.calls.clear()
        self.install("darwin")
        self.assertEqual(self.calls[0], ["/bin/launchctl", "bootout", "gui/501/com.bellek.gece"])

    def test_bootstrap_failure_removes_plist(self):
        self.rc = 5
        res = self.install("darwin")
        self.assertEqual(res["scheduler"], "yok")
        self.assertFalse(self.plist_path().exists())

    def test_uninstall_boots_out_and_removes(self):
        self.install("darwin")
        self.calls.clear()
        self.uninstall("darwin")
        self.assertEqual(self.calls[0], ["/bin/launchctl", "bootout", "gui/501/com.bellek.gece"])
        self.assertFalse(self.plist_path().exists())


class SchedulerSwitch(_Base):
    def test_switch_off_skips_os_scheduler(self):
        """`BELLEK_GECE_ZAMANLAYICI=0`: Windows/macOS'ta işletim sistemi zamanlayıcısına dokunulmaz (testler gerçek
        görev kaydetmesin; kullanıcı da kapatabilir). Ayar ve ortam dosyası yine yazılır."""
        for plat in ("win32", "darwin"):
            self.calls.clear()
            with mock.patch.dict(os.environ, {"BELLEK_GECE_ZAMANLAYICI": "0"}):
                res = self.install(plat)
            self.assertEqual(res["scheduler"], "yok", plat)
            self.assertEqual(self.calls, [], plat)
            self.assertTrue(any("BELLEK_GECE_ZAMANLAYICI=0" in w for w in res["warnings"]), res["warnings"])
            self.assertTrue(gece.env_path().exists())


class NextRun(_Base):
    def test_next_run_from_saat_for_non_systemd(self):
        from datetime import datetime
        cfg = {"scheduler": "launchd", "saat": "04:15"}
        self.assertEqual(zamanlayici.next_local(cfg["saat"], datetime(2026, 12, 4, 3, 0)), "2026-12-04 04:15")
        self.assertEqual(zamanlayici.next_local(cfg["saat"], datetime(2026, 12, 4, 5, 0)), "2026-12-05 04:15")


class EnvFile(_Base):
    def test_roundtrip_with_quoting(self):
        p = self.tmp / "gece.env"
        vals = {"BELLEK_LLM_CLI": "opencode", "PATH": 'C:\\Program Files\\x;/a b', "BELLEK_LLM_MODEL": 'm"q#1'}
        p.write_text("".join(f"{k}={gece._env_val(v)}\n" for k, v in vals.items()), encoding="utf-8", newline="")
        self.assertEqual(gece.load_env_file(p), vals)

    def test_bad_lines_rejected(self):
        p = self.tmp / "gece.env"
        p.write_text("1BAD=x\n", encoding="utf-8", newline="")
        with self.assertRaises(gece.GeceError):
            gece.load_env_file(p)

    def test_night_env_file_sets_environment(self):
        p = self.tmp / "gece.env"
        p.write_text("BELLEK_LLM_CLI=claude\nBELLEK_LLM_MODEL=\"a b\"\n", encoding="utf-8", newline="")
        seen = {}

        def fake_run_llm(root, now, dry_run=False):
            seen["cli"], seen["model"] = os.environ.get("BELLEK_LLM_CLI"), os.environ.get("BELLEK_LLM_MODEL")
            return {"archived": [], "skipped": "test"}

        out = io.StringIO()
        with mock.patch("bellek.night.run_llm", fake_run_llm), \
                mock.patch("bellek.kartbakim.run_card", return_value={"archived": [], "rescoped": []}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["night", "--llm", "--dry-run", "--vault", str(self.root), "--env-file", str(p)])
        self.assertEqual(seen, {"cli": "claude", "model": "a b"})
