"""yetim-paketler (2026-11-14 dersi): `pacman -Rns` -s ile bağımlılıkları da kaldırır; squashfuse yetimdi, onunla
fuse2 gitti ve AppImage'lar açılmaz oldu. Sarmalayıcı sahte pacman ile GERÇEKTEN çalıştırılır: korunan paket
elle kuruldu işaretlenir ve kaldırma planına girerse işlem RET olur; onay penceresi tam listeyi görür."""

import contextlib
import io
import os
import re
import subprocess
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, yetki

from .helpers import NOW, VaultCase
from .test_yetki import NEDEN

if __import__("sys").platform != "linux":  # yetki yalnız Linux'tadır (sudoers + bash/pacman sarmalayıcıları)
    raise unittest.SkipTest("bellek yetki yalnız Linux'ta çalışır")

SCRIPT = yetki.CATALOG["yetim-paketler"]["script"]

# Durum dosyaları: $DEPS (bağımlılık olarak kurulu paketler), $YETIM (-Qdtq), $PLAN (-Rnsp), $KAYIT (işlemler).
FAKE_PACMAN = r"""#!/bin/sh
case "$1" in
  -Qq)  shift; [ "$1" = "--" ] && shift; grep -qx -- "$1" "$KURULU"; exit $? ;;
  -Qdq) shift; [ "$1" = "--" ] && shift; grep -x -- "$1" "$DEPS"; exit $? ;;
  -Qdtq) printf '%s' "$YETIM"; exit 0 ;;
  -D)   shift 3; echo "asexplicit $1" >> "$KAYIT"; grep -vx -- "$1" "$DEPS" > "$DEPS.t"; mv "$DEPS.t" "$DEPS"; exit 0 ;;
  -Rnsp) printf '%s' "$PLAN"; exit 0 ;;
  -Rns) echo "$*" >> "$KAYIT"; exit 0 ;;
esac
exit 9
"""


class YetimWrapperTest(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "bin").mkdir()
        pac = self.d / "bin" / "pacman"
        pac.write_text(FAKE_PACMAN, encoding="utf-8", newline="")
        pac.chmod(0o755)
        self.sh = self.d / "yetim.sh"
        # Sarmalayıcı PATH'i /usr/bin'e sabitler; testte sahte pacman'ı öne almak için yalnız o satır değişir.
        self.denetim = self.d / "denetim"
        self.denetim.write_text('#!/bin/sh\necho "denetim $*" >> "$KAYIT"\nexit ${DENETIM_RC:-0}\n', encoding="utf-8", newline="")
        self.denetim.chmod(0o755)
        self.sh.write_text(SCRIPT.replace("PATH=/usr/bin:/bin", f"PATH={self.d}/bin:/usr/bin:/bin")
                                 .replace(yetki.DENETIM_PATH, str(self.denetim)), encoding="utf-8", newline="")
        self.kayit = self.d / "kayit"
        self.kayit.write_text("", encoding="utf-8", newline="")

    def _run(self, kurulu, deps, yetim, plan, denetim_rc=0):
        (self.d / "kurulu").write_text("\n".join(kurulu) + "\n", encoding="utf-8", newline="")
        (self.d / "deps").write_text("\n".join(deps) + "\n", encoding="utf-8", newline="")
        env = {**os.environ, "KURULU": str(self.d / "kurulu"), "DEPS": str(self.d / "deps"),
               "YETIM": "\n".join(yetim), "PLAN": "\n".join(plan), "KAYIT": str(self.kayit),
               "DENETIM_RC": str(denetim_rc)}
        return subprocess.run(["sh", str(self.sh)], capture_output=True, text=True, env=env)

    def test_protected_dependency_marked_explicit_and_never_removed(self):
        r = self._run(kurulu=["fuse2", "squashfuse", "discount"], deps=["fuse2", "squashfuse", "discount"],
                      yetim=["discount"], plan=["discount"])
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.kayit.read_text(encoding="utf-8")
        self.assertIn("asexplicit fuse2", log)
        self.assertIn("asexplicit squashfuse", log)
        self.assertIn("-Rns --noconfirm discount", log)

    def test_removal_plan_with_protected_package_is_refused(self):
        r = self._run(kurulu=["fuse2", "x"], deps=["x"], yetim=["x"], plan=["x", "fuse2"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("korunan paket", r.stderr)
        self.assertNotIn("-Rns", self.kayit.read_text(encoding="utf-8"))

    def test_dependency_check_runs_on_full_plan_before_removal(self):
        r = self._run(kurulu=["a", "b"], deps=["a", "b"], yetim=["a"], plan=["a", "b"])
        self.assertEqual(r.returncode, 0, r.stderr)
        log = self.kayit.read_text(encoding="utf-8").splitlines()
        self.assertIn("denetim a b", log)
        self.assertLess(log.index("denetim a b"), next(i for i, l in enumerate(log) if l.startswith("-Rns")))

    def test_failed_dependency_check_removes_nothing(self):
        r = self._run(kurulu=["a"], deps=["a"], yetim=["a"], plan=["a"], denetim_rc=3)
        self.assertEqual(r.returncode, 2)
        self.assertIn("bağımlılık denetimi geçmedi", r.stderr)
        self.assertNotIn("-Rns", self.kayit.read_text(encoding="utf-8"))

    def test_missing_dependency_check_removes_nothing(self):
        self.denetim.unlink()
        r = self._run(kurulu=["a"], deps=["a"], yetim=["a"], plan=["a"])
        self.assertEqual(r.returncode, 2)
        self.assertIn("kurulu değil", r.stderr)
        self.assertNotIn("-Rns", self.kayit.read_text(encoding="utf-8"))

    def test_no_orphans(self):
        r = self._run(kurulu=[], deps=[], yetim=[], plan=[])
        self.assertEqual(r.returncode, 0)
        self.assertIn("yetim paket yok", r.stdout)


DENETIM_PACMAN = r"""#!/bin/sh
case "$1" in
  -Dk) exit 0 ;;
  -Qq) exit 0 ;;
  -Qi) shift; [ "$1" = "--" ] && shift; echo "Name : $1"; echo "Optional For : $(eval echo \$OPT_$1)"; exit 0 ;;
  -Qlq) shift; for p in "$@"; do eval "printf '%s\n' \$FILES_$p"; done | tr ' ' '\n'; exit 0 ;;
  -Qoq) exit 1 ;;
esac
exit 9
"""


class DenetimScriptTest(unittest.TestCase):
    """Root'ta kurulan bağımlılık denetimi betiği, sahte pacman ve sahte ev dizinleriyle gerçekten çalışır."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.d, True)
        (self.d / "bin").mkdir()
        pac = self.d / "bin" / "pacman"
        pac.write_text(DENETIM_PACMAN, encoding="utf-8", newline="")
        pac.chmod(0o755)
        self.home = self.d / "home" / "u"
        (self.home / ".local" / "bin").mkdir(parents=True)
        # Gerçek sistem dizinleri yerine sahte kök: tarama makineye bağlı kalmasın (süre ve sonuç).
        self.sys = self.d / "sys"
        for yol in ("opt", "usr/local", "etc/systemd/system", "var/spool/cron"):
            (self.sys / yol).mkdir(parents=True)
        betik = yetki._DENETIM
        for gercek, sahte in (("PATH=/usr/bin:/bin", f"PATH={self.d}/bin:/usr/bin:/bin"),
                              ("/home/* /root", f"{self.d}/home/*"),
                              ("/opt /usr/local", f"{self.sys}/opt {self.sys}/usr/local"),
                              ("/etc/systemd/system /var/spool/cron",
                               f"{self.sys}/etc/systemd/system {self.sys}/var/spool/cron")):
            self.assertIn(gercek, betik, f"denetim betiği değişti; testteki yönlendirme güncellenmeli: {gercek}")
            betik = betik.replace(gercek, sahte)
        kod = "\n".join(sat for sat in betik.splitlines() if not sat.lstrip().startswith("#"))
        kalan = re.findall(r"(?<![\w/.-])/(?:opt|usr/local|etc/systemd/system|var/spool/cron|root)\b", kod)
        self.assertEqual(kalan, [], "betikte taranan gerçek sistem yolu kaldı")
        self.sh = self.d / "denetim.sh"
        self.sh.write_text(betik, encoding="utf-8", newline="")

    def _run(self, pkgs, **env):
        e = {**os.environ, **{k: str(v) for k, v in env.items()}}
        return subprocess.run(["sh", str(self.sh), *pkgs], capture_output=True, text=True, env=e)

    def test_optional_dependency_blocks(self):
        r = self._run(["fuse2"], OPT_fuse2="shelly", FILES_fuse2="/usr/lib/libfuse.so.2")
        self.assertEqual(r.returncode, 3)
        self.assertIn("isteğe bağlı bağımlılığı: shelly", r.stderr)

    def test_appimage_needs_libfuse(self):
        (self.home / ".local" / "bin" / "Uygulama.AppImage").write_text("x", encoding="utf-8", newline="")
        r = self._run(["fuse2"], OPT_fuse2="None", FILES_fuse2="/usr/lib/libfuse.so.2")
        self.assertEqual(r.returncode, 3)
        self.assertIn("Uygulama.AppImage", r.stderr)

    def test_appimage_in_system_opt_needs_libfuse(self):
        (self.sys / "opt" / "Arac.AppImage").write_text("x", encoding="utf-8", newline="")
        r = self._run(["fuse2"], OPT_fuse2="None", FILES_fuse2="/usr/lib/libfuse.so.2")
        self.assertEqual(r.returncode, 3)
        self.assertIn(f"{self.sys}/opt/Arac.AppImage", r.stderr)

    def test_system_service_command_reference_blocks(self):
        (self.sys / "etc" / "systemd" / "system" / "yedek.service").write_text(
            "[Service]\nExecStart=/usr/bin/rsync -a /src /dst\n", encoding="utf-8", newline="")
        r = self._run(["rsync"], OPT_rsync="None", FILES_rsync="/usr/bin/rsync")
        self.assertEqual(r.returncode, 3)
        self.assertIn("rsync komutu kullanılıyor", r.stderr)
        self.assertIn(f"{self.sys}/etc/systemd/system", r.stderr)

    def test_system_cron_command_reference_blocks(self):
        (self.sys / "var" / "spool" / "cron" / "root").write_text("0 3 * * * restic backup /home\n",
                                                                   encoding="utf-8", newline="")
        r = self._run(["restic"], OPT_restic="None", FILES_restic="/usr/bin/restic")
        self.assertEqual(r.returncode, 3)
        self.assertIn("restic komutu kullanılıyor", r.stderr)

    def test_user_script_command_reference_blocks(self):
        sc = self.home / ".local" / "bin" / "gunluk"
        sc.write_text("#!/bin/sh\njq -r . x.json\n", encoding="utf-8", newline="")
        r = self._run(["jq"], OPT_jq="None", FILES_jq="/usr/bin/jq")
        self.assertEqual(r.returncode, 3)
        self.assertIn("jq komutu kullanılıyor", r.stderr)

    def test_desktop_entry_reference_blocks(self):
        app = self.home / ".local" / "share" / "applications"
        app.mkdir(parents=True)
        (app / "x.desktop").write_text("[Desktop Entry]\nExec=/usr/bin/xeyes --geometry 10\n", encoding="utf-8", newline="")
        r = self._run(["xeyes"], OPT_xeyes="None", FILES_xeyes="/usr/bin/xeyes")
        self.assertEqual(r.returncode, 3)

    def test_unused_package_is_clean(self):
        r = self._run(["discount"], OPT_discount="None", FILES_discount="/usr/bin/markdown /usr/lib/libmarkdown.so.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("temiz", r.stdout)

    def test_hook_mode_only_warns_outside_remove(self):
        # Kanca kipinde ebeveyn süreç `pacman -R…` değilse (güncellemedeki değiştirme) engellemez, uyarır.
        r = subprocess.run(["sh", str(self.sh), "--hook"], input="fuse2\n", capture_output=True, text=True,
                           env={**os.environ, "OPT_fuse2": "shelly", "FILES_fuse2": "/usr/lib/libfuse.so.2"})
        self.assertEqual(r.returncode, 0)
        self.assertIn("UYARI", r.stdout)


class HookInstallTest(unittest.TestCase):
    def test_install_script_installs_check_and_pacman_hook(self):
        txt = yetki.install_script(["yetim-paketler"], "kullanici")
        self.assertIn(yetki.DENETIM_PATH, txt)
        self.assertIn(yetki.HOOK_PATH, txt)
        self.assertIn("AbortOnFail", yetki._HOOK)
        self.assertIn("Operation = Remove", yetki._HOOK)
        self.assertIn(f"Exec = {yetki.DENETIM_PATH} --hook", yetki._HOOK)
        self.assertIn(yetki.HOOK_PATH, yetki.uninstall_script())


class YetimRunTest(VaultCase):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")})
        self.env.start()
        self.onay = mock.patch.object(yetki, "onay_required", return_value=True)
        self.onay.start()
        yetki._save_enabled(["yetim-paketler"])

    def tearDown(self):
        self.onay.stop()
        self.env.stop()
        super().tearDown()

    def test_dialog_shows_full_removal_list_and_log_keeps_it(self):
        seen = {}

        def ask(name, neden, **kw):
            seen.update(kw)
            return True
        with mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            rc = yetki.run("yetim-paketler", self.root, NOW, NEDEN, ask=ask, onizle=lambda: ["squashfuse", "fuse2"])
        self.assertEqual(rc, 0)
        self.assertEqual(seen["kaldirilacak"], ["squashfuse", "fuse2"])
        row = [r for r in audit.iter_log(self.root) if r.get("op") == "yetki"][-1]
        self.assertIn("fuse2", str(row))

    def test_nothing_to_remove_skips_sudo_and_dialog(self):
        ask = mock.Mock(return_value=True)
        with mock.patch.object(yetki.subprocess, "run") as run, contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(yetki.run("yetim-paketler", self.root, NOW, NEDEN, ask=ask, onizle=lambda: []), 0)
        self.assertIn("yetim paket yok", out.getvalue())
        ask.assert_not_called()
        run.assert_not_called()

    def test_preview_refusal_stops_before_asking(self):
        ask = mock.Mock(return_value=True)

        def bad():
            raise yetki.YetkiError("korunan paketi kaldıracaktı: fuse2")
        with mock.patch.object(yetki.subprocess, "run") as run:
            with self.assertRaisesRegex(yetki.YetkiError, "fuse2"):
                yetki.run("yetim-paketler", self.root, NOW, NEDEN, ask=ask, onizle=bad)
        ask.assert_not_called()
        run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
