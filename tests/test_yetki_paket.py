"""S-50 resmi-paket-kur: argüman alan tek root eylemi. Sınır root sahipli sarmalayıcıdır; burada gerçekten
çalıştırılır (sahte pacman/pacman-conf ile) ve her ret dalının kurulumu ENGELLEDİĞİ doğrulanır."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, yetki

from .helpers import NOW, VaultCase
from .test_yetki import NEDEN

if __import__("sys").platform != "linux":  # yetki yalnız Linux'tadır (sudoers + bash/pacman sarmalayıcıları)
    raise unittest.SkipTest("bellek yetki yalnız Linux'ta çalışır")

SCRIPT = yetki.CATALOG["resmi-paket-kur"]["script"]

FAKE_PACMAN = r"""#!/bin/sh
# -Si <ad>: YOK listesinde değilse 0. -Sp: $PLAN satırları. -S: kurulumu kaydeder.
case "$1" in
  -Si) shift; [ "$1" = "--" ] && shift
       for y in $YOK; do [ "$y" = "$1" ] && exit 1; done; exit 0 ;;
  -Sp) printf '%s' "$PLAN"; exit 0 ;;
  -S)  echo "$*" > "$KAYIT"; exit 0 ;;
esac
exit 9
"""
FAKE_CONF = r"""#!/bin/sh
case "$1" in
  SigLevel) printf '%s\n' $GENEL ;;
  --repo=*) r=${1#--repo=}; eval "v=\${SL_$(echo "$r" | tr '-' '_'):-}"; [ -n "$v" ] && printf '%s\n' $v; true ;;
esac
"""


class Sarmalayici(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-paket-"))
        b = self.tmp / "bin"
        b.mkdir()
        for name, body in (("pacman", FAKE_PACMAN), ("pacman-conf", FAKE_CONF)):
            (b / name).write_text(body, encoding="utf-8", newline="")
            os.chmod(b / name, 0o755)
        for tool in ("grep", "sed", "cut", "sort", "tr", "printf", "cat"):
            src = shutil.which(tool)
            if src:
                (b / tool).symlink_to(src)
        self.script = self.tmp / "resmi-paket-kur"
        # Yalnız PATH satırı sahte araçlara çevrilir; mantık birebir aynı betiktir.
        body = SCRIPT.replace("PATH=/usr/bin:/bin", f"PATH={b}")
        self.assertNotEqual(body, SCRIPT)
        self.script.write_text(body, encoding="utf-8", newline="")
        self.kayit = self.tmp / "kurulan"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_(self, *pkgs, plan="extra clamav\ncachyos-extra-v3 libmspack\n", genel="PackageRequired\nDatabaseOptional",
             yok="", **sl):
        env = {"PLAN": plan, "GENEL": genel, "YOK": yok, "KAYIT": str(self.kayit),
               **sl}
        return subprocess.run(["/bin/sh", str(self.script), *pkgs], capture_output=True, text=True, env=env)

    def installed(self):
        return self.kayit.read_text(encoding="utf-8").strip() if self.kayit.exists() else None

    def test_syntax(self):
        r = subprocess.run(["sh", "-n", str(self.script)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_official_installs_exact_names(self):
        r = self.run_("clamav", "rkhunter")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.installed(), "-S --needed --noconfirm -- clamav rkhunter")
        self.assertIn("kurulacak (2)", r.stdout)

    def test_refusals_never_install(self):
        cases = {
            "seçenek": (("-Syu",), {}),
            "uzun seçenek": (("--config=/tmp/x",), {}),
            "depo ön eki": (("extra/clamav",), {}),
            "yol": (("/tmp/kotu.pkg.tar.zst",), {}),
            "url": (("https://x/y.pkg.tar.zst",), {}),
            "büyük harf": (("ClamAV",), {}),
            "boş": ((), {}),
            "çok paket": (tuple(f"p{i}" for i in range(yetki.EN_COK_PAKET + 1)), {}),
            "grup/sanal": (("xorg",), {"yok": "xorg"}),
            "aur bağımlılığı": (("clamav",), {"plan": "extra clamav\naur kotu\n"}),
            "testing deposu": (("clamav",), {"plan": "extra-testing clamav\n"}),
            "chaotic": (("x",), {"plan": "chaotic-aur x\n"}),
            "imza isteğe bağlı": (("clamav",), {"genel": "PackageOptional"}),
            "imza hiç": (("clamav",), {"genel": "Never"}),
            "depo imzası gevşetilmiş": (("clamav",), {"SL_extra": "PackageNever"}),
            "güven hepsi": (("clamav",), {"SL_extra": "PackageRequired PackageTrustAll"}),
            "işlem büyük": (("x",), {"plan": "".join(f"extra p{i}\n" for i in range(yetki.EN_COK_ISLEM + 1))}),
        }
        for label, (pkgs, kw) in cases.items():
            with self.subTest(label):
                if self.kayit.exists():
                    self.kayit.unlink()
                r = self.run_(*pkgs, **kw)
                self.assertNotEqual(r.returncode, 0, label)
                self.assertIn("RET", r.stderr, label)
                self.assertIsNone(self.installed(), f"{label}: kurulum yapılmamalı")

    def test_repo_level_required_ok(self):
        r = self.run_("clamav", SL_extra="Required")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_already_installed_is_noop(self):
        r = self.run_("clamav", plan="")
        self.assertEqual(r.returncode, 0)
        self.assertIsNone(self.installed())
        self.assertIn("zaten kurulu", r.stdout)


class Katalog(unittest.TestCase):
    def test_sudoers_only_wrapper_takes_args(self):
        txt = yetki.sudoers_text(list(yetki.CATALOG), "kullanici")
        self.assertIn(f"{yetki.WRAP_DIR}/resmi-paket-kur,", txt)
        self.assertIn("/usr/bin/freshclam \"\"", txt)
        self.assertNotIn("/usr/bin/pacman", txt, "pacman doğrudan izinli değil")
        body = "\n".join(l for l in txt.splitlines() if not l.startswith("#"))
        self.assertNotIn("*", body)

    def test_args_action_must_be_wrapper(self):
        for argv, script in ((["/usr/bin/pacman"], "x"), ([f"{yetki.WRAP_DIR}/x", "-S"], "x"),
                             ([f"{yetki.WRAP_DIR}/x"], None)):
            e = {"argv": argv, "args": "paket", "aciklama": "-"}
            if script:
                e["script"] = script
            with mock.patch.dict(yetki.CATALOG, {"kotu": e}):
                with self.assertRaises(yetki.YetkiError, msg=argv):
                    yetki.sudoers_text(["kotu"], "kullanici")

    def test_visudo_accepts(self):
        visudo = shutil.which("visudo") or ("/usr/bin/visudo" if Path("/usr/bin/visudo").exists() else None)
        if not visudo:
            self.skipTest("visudo yok")
        with tempfile.NamedTemporaryFile("w", suffix=".sudoers", delete=False) as f:
            f.write(yetki.sudoers_text(list(yetki.CATALOG), "kullanici"))
        try:
            r = subprocess.run([visudo, "-cf", f.name], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        finally:
            os.unlink(f.name)

    def test_install_script_places_wrapper_root_owned(self):
        s = yetki.install_script(["resmi-paket-kur"], "kullanici")
        self.assertIn(f"chown root:root {yetki.WRAP_DIR}/resmi-paket-kur.tmp", s)
        self.assertIn("core extra multilib", s)
        self.assertNotIn("testing", s.split("RESMI=")[1].split("\n")[0])
        r = subprocess.run(["sh", "-n"], input=s, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_check_args(self):
        self.assertEqual(yetki.check_args("resmi-paket-kur", ["clamav", "rkhunter", "clamav"]), ["clamav", "rkhunter"])
        for bad in ([], ["-Syu"], ["extra/x"], ["a b"], ["x;y"], ["../x"], ["X"], [f"p{i}" for i in range(11)]):
            with self.assertRaises(yetki.YetkiError, msg=bad):
                yetki.check_args("resmi-paket-kur", bad)
        with self.assertRaises(yetki.YetkiError):
            yetki.check_args("paket-onbellek", ["x"])
        self.assertEqual(yetki.check_args("paket-onbellek", []), [])

    def test_plan_rejects_foreign_repo_before_root(self):
        def fake(cmd, **kw):
            out = "extra clamav 1\naur kotu 2\n" if "-Sp" in cmd else ""
            return subprocess.CompletedProcess(cmd, 0, out, "")
        with mock.patch.object(yetki.subprocess, "run", side_effect=fake):
            with self.assertRaisesRegex(yetki.YetkiError, "resmi olmayan.*aur/kotu"):
                yetki.paket_plani(["clamav"])

    def test_plan_rejects_group(self):
        with mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", "")):
            with self.assertRaisesRegex(yetki.YetkiError, "grup/sanal"):
                yetki.paket_plani(["xorg"])


class Calistir(VaultCase):
    def setUp(self):
        super().setUp()
        self.env = mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.tmp / "cfg")})
        self.env.start()
        self.onay = mock.patch.object(yetki, "onay_required", return_value=True)
        self.onay.start()
        yetki._save_enabled(["resmi-paket-kur", "clamav-imza"])

    def tearDown(self):
        self.onay.stop()
        self.env.stop()
        super().tearDown()

    def test_runs_wrapper_with_packages_and_shows_plan(self):
        seen = {}

        def ask(name, neden, **kw):
            seen.update(kw)
            return True
        plan = [("extra", "clamav", "1.5"), ("extra", "rkhunter", "1.4")]
        with mock.patch.object(yetki.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)) as run:
            rc = yetki.run("resmi-paket-kur", self.root, NOW, NEDEN, ask=ask, extra=["clamav", "rkhunter"],
                           planla=lambda p: plan)
        self.assertEqual(rc, 0)
        self.assertEqual(run.call_args.args[0], ["sudo", "-n", f"{yetki.WRAP_DIR}/resmi-paket-kur", "clamav", "rkhunter"])
        self.assertEqual(seen["plan"], plan)
        row = [r for r in audit.iter_log(self.root) if r.get("op") == "yetki"][-1]
        self.assertIn("clamav rkhunter", row["path"])

    def test_plan_error_stops_before_asking(self):
        asked = mock.Mock(return_value=True)

        def bad(_):
            raise yetki.YetkiError("resmi olmayan depodan paket gerekiyor")
        with mock.patch.object(yetki.subprocess, "run") as run:
            with self.assertRaisesRegex(yetki.YetkiError, "resmi olmayan"):
                yetki.run("resmi-paket-kur", self.root, NOW, NEDEN, ask=asked, extra=["x"], planla=bad)
        asked.assert_not_called()
        run.assert_not_called()

    def test_package_action_needs_installed_tool(self):
        with mock.patch.object(yetki, "available", return_value=False), \
                mock.patch.object(yetki.subprocess, "run") as run:
            with self.assertRaisesRegex(yetki.YetkiError, "resmi-paket-kur clamav"):
                yetki.run("clamav-imza", self.root, NOW, NEDEN, ask=lambda *a, **k: True)
        run.assert_not_called()

    def test_kur_accepts_not_yet_installed_package_actions(self):
        with mock.patch.object(yetki, "available", side_effect=lambda n: n == "resmi-paket-kur"):
            r = yetki.plan_install(["resmi-paket-kur", "clamav-imza", "rkhunter-tara"], "kullanici",
                                   self.tmp / "k.sh", NOW)
        self.assertEqual(r["eylemler"], ["resmi-paket-kur", "clamav-imza", "rkhunter-tara"])

    def test_direct_sudo_matches_but_approval_refuses(self):
        reason, _ = yetki.check(f"sudo {yetki.WRAP_DIR}/resmi-paket-kur clamav", ["resmi-paket-kur"], direct_ok=False)
        self.assertIn("approval layer", reason)
        reason, _ = yetki.check("sudo pacman -S clamav", ["resmi-paket-kur"])
        self.assertIn("not on the bellek yetki allow-list", reason)


if __name__ == "__main__":
    unittest.main()
