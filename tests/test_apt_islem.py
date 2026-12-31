"""S-215: Debian'da resmi depodan kurma ve yetim temizliği. Betikler sahte apt ile gerçekten çalıştırılır; gerçek Debian denemesi
belgededir (docs/DECISIONS.md)."""

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazaraci as ca
from bellek import cihazparola as cp
from bellek import duzey, otonom, yetki
from tests import test_cihazparola as tc

OZET = "a" * 64
PLAN = f"PLAN bubblewrap 0.11.0-2\nPLAN libcap2 1:2.75-10+b1\nOZET {OZET}\n"
SAHTE_APT = r'''#!/bin/sh
echo "$0 $*" >> "$KOK/cagri"
for y in "$KOK"/tmp/*; do stat -c '%a' "$y" >> "$KOK/izin"; umask >> "$KOK/umask"; done
case " $* " in *" update "*) exit 0 ;; *" -s "*) cat "$KOK/sim" ;; *) echo YAPILDI ;; esac
'''
SAHTE_CACHE = r'''#!/bin/sh
for p; do :; done
[ "$p" = yok ] || printf '%s:\n  Installed: (none)\n  Candidate: 1.0\n' "$p"
'''
SAHTE_DPKG = r'''#!/bin/sh
[ "$1" != --remove ] || { echo "dpkg -y $*" >> "$KOK/cagri"; exit 0; }
printf '/usr/bin/arac\n/usr/lib/x86_64-linux-gnu/libarac.so.1\n%s/usr/lib/arac/cekirdek\n%s/etc/kendi.service\n' "$KOK" "$KOK"
'''


@unittest.skipUnless(sys.platform == "linux" and shutil.which("sha256sum"), "Linux ve sha256sum gerekir")
class Betik(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.k = Path(t.name)
        for d in ("home/biri/.local/bin", "root", "opt", "etc/alternatives", "bin", "tmp", "local", "usr/lib/arac", "dis"):
            (self.k / d).mkdir(parents=True)
        for ad, m in (("apt-get", SAHTE_APT), ("apt-mark", SAHTE_APT), ("apt-cache", SAHTE_CACHE), ("dpkg", SAHTE_DPKG),
                      ("dpkg-query", "#!/bin/sh\necho 'ii '\n")):
            (self.k / "bin" / ad).write_text(m, encoding="utf-8", newline="\n")
            (self.k / "bin" / ad).chmod(0o755)
        self.surum("debian", "trixie")
        (self.k / "usr/lib/arac/cekirdek").touch()
        for ad in ("anahtar", "durum"):
            (self.k / ad).touch()
        self.sim("Inst bubblewrap (0.11 Debian:13/stable [amd64])", "Conf bubblewrap (0.11 Debian:13/stable [amd64])")

    def surum(self, kimlik, ad):
        (self.k / "etc/os-release").write_text(f"ID={kimlik}\nVERSION_CODENAME={ad}\n", encoding="utf-8", newline="\n")

    def sim(self, *satir):
        (self.k / "sim").write_text("\n".join(satir) + "\n", encoding="utf-8", newline="\n")

    def calis(self, eylem, arg=""):
        k, b = str(self.k), ca.UZAK[eylem]["betik"]
        for eski, yeni in (("/usr/share/keyrings/debian-archive-keyring.gpg", f"{k}/anahtar"), ("/var/lib/apt/extended_states", f"{k}/durum"),
                           ("/etc/os-release", f"{k}/etc/os-release"), ("/var/tmp/", f"{k}/tmp/"), ("/usr/bin/apt-", f"{k}/bin/apt-"),
                           ("PATH=/usr/sbin", f"PATH={k}/bin:/usr/sbin"), ("find -H /home", f"find -H {k}/home"), ("find /home", f"find {k}/home"), ("getent passwd", "true"),
                           ("/etc/alternatives", f"{k}/etc/alternatives"), ("echo /root", f"echo {k}/root"),
                           ("echo /opt; echo /usr/local;", f"echo {k}/opt;"), ("/etc/systemd/system /var/spool/cron", f"{k}/etc"),
                           ("/etc/crontab /etc/cron.d /etc/cron.hourly /etc/cron.daily /etc/cron.weekly /etc/cron.monthly /etc/rc.local", ""),
                           ("/usr/local/bin /usr/local/sbin", f"{k}/local"), ("bul /opt", f"bul {k}/opt")):
            if "yetim" in eylem and "keyrings" not in eski and eski != "find /home":
                self.assertIn(eski, b, "sahte kök gerçek dosyalara bakmasın")
            b = b.replace(eski, yeni)
        r = subprocess.run(["/bin/sh", "-c", b, "x", arg], capture_output=True, text=True, encoding="utf-8", stdin=subprocess.DEVNULL,
                           env={"KOK": k, "PATH": "/usr/bin:/bin"}, timeout=60)
        self.assertEqual(list((self.k / "tmp").iterdir()), [], "geçici dizin kalmamalı")
        return r.returncode, r.stdout + r.stderr

    def yapildi(self):
        return "YAPILDI" if any(" -y " in s for s in (self.k / "cagri").read_text(encoding="utf-8").splitlines()) else ""

    def ozet(self, eylem, arg=""):
        rc, c = self.calis(eylem, arg)
        self.assertEqual(rc, 0, c)
        return c.split("OZET ")[1].strip()

    def test_install_needs_the_approved_plan(self):
        o = self.ozet("apt-kur-plan", "bubblewrap")
        self.assertEqual(o, hashlib.sha256(b"kur bubblewrap\nbubblewrap 0.11\n").hexdigest())
        self.assertEqual(self.yapildi(), "", "plan hiçbir şey kurmaz")
        self.assertIn("plan onaydan sonra değişti", self.calis("apt-kur", f"{OZET} bubblewrap")[1])
        self.sim("Inst bubblewrap (0.12 Debian:13/stable [amd64])")
        self.assertEqual(self.calis("apt-kur", f"{o} bubblewrap")[0], 3)
        self.assertEqual(self.yapildi(), "")
        self.sim("Inst bubblewrap (0.11 Debian:13/stable [amd64])")
        rc, c = self.calis("apt-kur", f"{o} bubblewrap")
        self.assertEqual((rc, self.yapildi()), (0, "YAPILDI"), c)

    def test_install_ignores_the_devices_own_sources(self):
        self.calis("apt-kur-plan", "bubblewrap")
        for s in (self.k / "cagri").read_text(encoding="utf-8").splitlines():
            for o in ("Dir::Etc::SourceParts=/dev/null", "Dir::Etc::SourceList=", "AllowUnauthenticated=false", "AllowInsecureRepositories=false"):
                self.assertIn(o, s)
        b = ca.UZAK["apt-kur"]["betik"]
        self.assertEqual(set(__import__("re").findall(r"https?://[^/$ ]+", b)), {"http://deb.debian.org"})
        self.assertIn("signed-by=$A", b)

    def test_install_refusals(self):
        for satir, neden in (("Inst libc6 [2.40] (2.41 Debian:13/stable [amd64])", "yükseltirdi.*libc6"), ("Remv eski [1.0]", "kaldırırdı: eski")):
            self.sim("Inst bubblewrap (0.11 Debian:13/stable [amd64])", satir)
            rc, c = self.calis("apt-kur-plan", "bubblewrap")
            self.assertEqual(rc, 3)
            self.assertRegex(c, neden)
        self.sim(*(f"Inst p{i} (1 Debian:13/stable [amd64])" for i in range(ca.APT_KUR_AZAMI + 1)))
        self.assertIn("çok büyük", self.calis("apt-kur-plan", "bubblewrap")[1])
        self.assertIn("tam bu adla paket yok", self.calis("apt-kur-plan", "yok")[1])
        for k, s in (("ubuntu", "noble"), ("debian", "sid")):
            self.surum(k, s)
            self.assertEqual(self.calis("apt-kur-plan", "bubblewrap")[0], 3, k)

    def test_orphans_used_outside_packages_block_the_cleanup(self):
        self.sim("Remv arac [1.0]")
        o = self.ozet("apt-yetim-plan")
        ev = self.k / "home/biri/.local/bin/betik"
        for yol, icerik, neden in ((ev, "#!/bin/sh\narac --calis\n", "arac komutu kullanılıyor: .*betik"),
                                   (self.k / "etc/is.service", "[Service]\nExecStart=/usr/bin/arac\n", "arac komutu kullanılıyor"),
                                   (self.k / "opt/program", "\x7fELF\0libarac.so.1\0", "opt/program: kaldırılacak bir kütüphaneyi")):
            yol.write_text(icerik, encoding="utf-8", newline="\n")
            yol.chmod(0o755)
            for eylem, arg in (("apt-yetim-plan", ""), ("apt-yetim", o)):
                rc, c = self.calis(eylem, arg)
                self.assertEqual(rc, 3, f"{yol} {eylem}: {c}")
                self.assertRegex(c, neden)
            yol.unlink()
        ev.write_text("#!/bin/sh\narac2 baska-arac\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.calis("apt-yetim-plan")[0], 0, "başka komutun adının parçası engel değildir")
        self.assertEqual(self.yapildi(), "")
        self.assertEqual((self.calis("apt-yetim", o)[0], self.yapildi()), (0, "YAPILDI"))

    def test_audit_sees_indirect_use(self):
        self.sim("Remv arac [1.0]")
        def yaz(yol, icerik):
            (self.k / yol).write_text(icerik, encoding="utf-8", newline="\n")
            (self.k / yol).chmod(0o755)
        def bag(yol, hedef):
            (self.k / yol).symlink_to(hedef)
        k = self.k
        durumlar = {
            "shebang": lambda: yaz("local/rapor", "#!/usr/bin/arac -f\n"),
            "alternatives": lambda: (bag("etc/alternatives/takma", k / "usr/lib/arac/cekirdek"), yaz("etc/a.service", "ExecStart=/usr/bin/takma -x\n")),
            "tam yol": lambda: yaz("etc/a.service", f"ExecStart={k}/usr/lib/arac/cekirdek\n"),
            "bağ olan klasör": lambda: (yaz("dis/b", "#!/bin/sh\narac\n"), bag("home/biri/bin", k / "dis")),
            "opt altında bağ": lambda: (yaz("dis/p", "\x7fELF\0libarac.so.1\0"), bag("opt/uyg", k / "dis")),
            "komuta bağ": lambda: bag("local/kisa", "/usr/bin/arac"),
            "opt betiği": lambda: yaz("opt/calis", "#!/bin/sh\nexec arac\n"),
        }
        for ad, kur in durumlar.items():
            with self.subTest(ad):
                kur()
                rc, c = self.calis("apt-yetim-plan")
                self.assertEqual((rc, "bağımlılık denetimi geçmedi" in c), (3, True), c)
            for y in ("etc/alternatives/takma", "etc/a.service", "home/biri/bin", "dis/b", "dis/p", "opt/uyg", "local/rapor", "local/kisa", "opt/calis"):
                (k / y).unlink(missing_ok=True)
        yaz("etc/kendi.service", "ExecStart=/usr/bin/arac\n")
        yaz("local/yorum", "#!/bin/sh\n# arac eskiden kullanılırdı\n")
        self.assertEqual(self.calis("apt-yetim-plan")[0], 0, "kaldırılacak paketin kendi dosyası ve yorum satırı engel değildir")

    @unittest.skipIf(os.geteuid() == 0, "root her dosyayı okur")
    def test_unreadable_file_is_not_treated_as_clean(self):
        self.sim("Remv arac [1.0]")
        y = self.k / "local/gizli"
        y.touch()
        y.chmod(0)
        rc, c = self.calis("apt-yetim-plan")
        self.assertEqual((rc, "okunamadı" in c), (3, True), c)

    def test_audit_copies_are_private_and_packages_get_a_normal_umask(self):
        self.sim("Remv arac [1.0]")
        self.calis("apt-yetim", self.ozet("apt-yetim-plan"))
        self.assertEqual(set((self.k / "izin").read_text(encoding="utf-8").split()), {"700"})
        self.assertEqual(set((self.k / "umask").read_text(encoding="utf-8").split()[:1]), {"0077"})
        for a in ("apt-kur", "apt-yetim"):
            b = ca.UZAK[a]["betik"]
            self.assertLess(b.index("umask 077"), b.index("mktemp"))
            son = "--force-confold install" if a == "apt-kur" else "dpkg --remove"
            self.assertIn("umask 022", b[b.index("mktemp"):b.index(son)], "paket betikleri 077 ile çalışmamalı")

    def test_only_the_approved_packages_are_removed(self):
        self.sim("Remv arac [1.0]", "Remv baska [2.0]")
        self.assertEqual(self.calis("apt-yetim", self.ozet("apt-yetim-plan"))[0], 0)
        self.assertIn("dpkg -y --remove -- arac baska\n", (self.k / "cagri").read_text(encoding="utf-8"))
        self.assertIn("DPkg::Lock::Timeout=0", ca.UZAK["apt-kur"]["betik"], "kurarken kilit beklenmez: beklerken plan eskir")

    def test_cleanup_only_on_supported_releases(self):
        self.sim("Remv arac [1.0]")
        self.surum("debian", "bullseye")
        self.assertIn("desteklenmeyen", self.calis("apt-yetim-plan")[1])

    def test_scripts_survive_a_fish_login_shell(self):
        for a, e in ca.UZAK.items():
            self.assertNotIn("\\\\", e["betik"], f"{a}: fish tek tırnak içinde çift ters bölüyü teke indirir")

    def test_broken_audit_stops_the_cleanup(self):
        self.sim("Remv arac [1.0]")
        (self.k / "bin/sed").write_text('#!/bin/sh\ncase "$*" in *games*) exit 1 ;; esac\nexec /usr/bin/sed "$@"\n', encoding="utf-8", newline="\n")
        (self.k / "bin/sed").chmod(0o755)
        rc, c = self.calis("apt-yetim-plan")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("OZET", c)

    def test_failed_search_stops_the_cleanup(self):
        self.sim("Remv arac [1.0]")
        (self.k / "etc/a.service").write_text("ExecStart=/usr/bin/arac\n", encoding="utf-8", newline="\n")
        for secenek in ("-anE", "-anF"):
            with self.subTest(secenek):
                (self.k / "bin/grep").write_text(f'#!/bin/sh\n[ "$1" != {secenek} ] || exit 2\nexec /usr/bin/grep "$@"\n', encoding="utf-8", newline="\n")
                (self.k / "bin/grep").chmod(0o755)
                if secenek == "-anF":
                    (self.k / "etc/a.service").unlink()
                rc, c = self.calis("apt-yetim-plan")
                self.assertNotEqual(rc, 0, c)
                self.assertNotIn("OZET", c)

    @unittest.skipIf(os.geteuid() == 0, "root her klasöre girer")
    def test_unreachable_home_is_not_treated_as_clean(self):
        self.sim("Remv arac [1.0]")
        ev = self.k / "home/biri"
        ev.chmod(0)
        self.addCleanup(ev.chmod, 0o755)
        rc, c = self.calis("apt-yetim-plan")
        self.assertEqual((rc, "okunamadı" in c), (3, True), c)

    def test_apt_hooks_of_the_device_run_with_the_normal_umask(self):
        self.calis("apt-kur-plan", "bubblewrap")
        self.assertEqual(set((self.k / "umask").read_text(encoding="utf-8").split()), {"0022"})

    def test_merged_usr_path_and_similar_names(self):
        self.sim("Remv arac [1.0]")
        (self.k / "bin/dpkg").write_text("#!/bin/sh\nprintf '/usr/bin/python3.1\\n/usr/bin/env\\n'\n", encoding="utf-8", newline="\n")
        y = self.k / "etc/a.service"
        y.write_text("ExecStart=/usr/bin/python3x1\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.calis("apt-yetim-plan")[0], 0)
        y.write_text("ExecStart=/usr/bin/python3.1\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.calis("apt-yetim-plan")[0], 3)
        self.assertIn("s#^/usr/#/#", ca.UZAK["apt-yetim"]["betik"], "/lib/x yazan birim /usr/lib/x paketini kullanır")

    def test_changed_orphan_plan_removes_nothing(self):
        self.sim("Remv arac [1.0]")
        o = self.ozet("apt-yetim-plan")
        for satir in (["Remv arac [1.1]"], ["Remv arac [1.0]", "Remv yeni [1]"]):
            self.sim(*satir)
            rc, c = self.calis("apt-yetim", o)
            self.assertEqual((rc, "plan onaydan sonra değişti" in c), (3, True), c)
        self.assertEqual(self.yapildi(), "")

    def test_protected_packages_are_marked_and_kept(self):
        self.sim("Remv arac [1.0]", "Remv fuse3 [3]")
        (self.k / "sim2").write_text("Remv arac [1.0]\n", encoding="utf-8", newline="\n")
        (self.k / "bin/apt-mark").write_text('#!/bin/sh\necho "apt-mark $*" >> "$KOK/cagri"\ncp "$KOK/sim2" "$KOK/sim"\n', encoding="utf-8", newline="\n")
        (self.k / "bin/apt-mark").chmod(0o755)
        rc, c = self.calis("apt-yetim-plan")
        self.assertEqual((rc, c.splitlines()[:2]), (0, ["KORUNAN fuse3", "PLAN arac 1.0"]), c)
        self.sim("Remv arac [1.0]", "Remv fuse3 [3]")
        rc, son = self.calis("apt-yetim", c.split("OZET ")[1].strip())
        self.assertEqual(rc, 0, son)
        cagri = (self.k / "cagri").read_text(encoding="utf-8")
        self.assertIn("apt-mark manual fuse3\n", cagri)
        self.assertIn("dpkg -y --remove -- arac\n", cagri)
        self.assertIn("Korunacak: fuse3", cp.onay_metni("laptop", "apt-yetim", [], "x", cp._plan_coz(c)))

    def test_protected_packages_are_never_removed(self):
        self.sim("Remv arac [1.0]", "Remv libfuse2t64 [2.9]")  # sahte apt korumayı uygulamaz: betik yine de durmalı
        rc, c = self.calis("apt-yetim-plan")
        self.assertEqual(rc, 3)
        self.assertIn("korunan paket kaldırılacaktı: libfuse2t64", c)
        self.sim("Remv arac [1.0]", "Inst yeni (1 Debian:13/stable [amd64])")
        self.assertEqual(self.calis("apt-yetim-plan")[0], 3)
        self.sim("")
        self.assertEqual(self.calis("apt-yetim-plan"), (0, "yetim paket yok\n"))


class Arguman(unittest.TestCase):
    def test_package_names(self):
        for a in (["jq"], ["g++", "libstdc++6"], ["python3.13"]):
            self.assertEqual(ca.arg_denetle("apt-kur-plan", a), a)
            self.assertEqual(ca.arg_denetle("apt-kur", [OZET, *a]), [OZET, *a])
        for a in ([], ["jq-"], ["-y"], ["jq=1"], ["jq/sid"], ["./a.deb"], ["a b"], ["a;b"], ["$(x)"], ["JQ"], ["a*"], ["a\n"], ["x"] * 11, [1]):
            for eylem, onek in (("apt-kur-plan", []), ("apt-kur", [OZET])):
                with self.assertRaises(ca.AraciHata, msg=str(a)):
                    ca.arg_denetle(eylem, [*onek, *a])
        for eylem, a in (("apt-kur", ["jq"]), ("apt-yetim", []), ("apt-yetim", ["x"]), ("apt-yetim", [OZET, "jq"]), ("apt-yetim-plan", ["jq"])):
            with self.assertRaises(ca.AraciHata):
                ca.arg_denetle(eylem, a)

    def test_levels_match_the_pacman_actions(self):
        for apt, pac in (("apt-kur", "resmi-paket-kur"), ("apt-yetim", "yetim-paketler")):
            self.assertEqual(ca.UZAK[apt]["duzey"], duzey.baglam_duzeyi({"tur": "yetki", "eylem": pac}))
            self.assertEqual(ca.UZAK[ca.UZAK[apt]["plan"]]["izin"], apt)


class Akis(tc.Taban):
    NEDEN = "agy işleri dosya yalıtımı için bubblewrap ister; cihazda kurulu değil"

    def setUp(self):
        super().setUp()
        self.sorulan = []

    def calis(self, eylem, arg=(), onay=True, plan=PLAN, islem=None, **sonuc):
        self.ekle(eylemler=islem)
        ilk = ca.uzakta

        def uzakta(y, e, a, sure=0):
            r = ilk(y, e, a, sure)
            return {**r, "cikti": plan, **sonuc} if e.endswith("-plan") else r

        def sor(baslik, metin, **kw):
            self.sorulan.append((metin, kw["baglam"]))
            return onay
        with mock.patch.object(ca, "uzakta", uzakta):
            return cp.calistir(self.root, tc.NOW, "laptop", eylem, list(arg), self.NEDEN, ask=sor)

    def test_approval_shows_the_plan_and_binds_to_it(self):
        self.assertEqual(self.calis("apt-kur", ["bubblewrap"])["durum"], "tamam")
        metin, baglam = self.sorulan[0]
        for s in ("Kurulacak 2 paket: bubblewrap 0.11.0-2, libcap2 1:2.75-10+b1", OZET[:16], "deb.debian.org"):
            self.assertIn(s, metin)
        self.assertNotIn("mktemp", metin, "betiğin tamamı onay metnine yazılmaz")
        self.assertEqual(baglam["duzey"], "dugme")
        self.assertEqual([g[2:] for g in self.gonderilen], [("apt-kur-plan", ["bubblewrap"]), ("apt-kur", [OZET, "bubblewrap"])])

    def test_refusal_or_empty_plan_runs_nothing(self):
        with self.assertRaisesRegex(cp.ParolaHata, "onaylamadı"):
            self.calis("apt-yetim", onay=False)
        self.assertEqual(self.sorulan[0][1]["duzey"], "pin")
        self.assertEqual(self.calis("apt-yetim", plan="yetim paket yok\n")["cikti"], "yetim paket yok\n")
        self.assertEqual(self.calis("apt-kur", ["jq"], plan="RET: x\n", rc=3)["rc"], 3)
        for bozuk in ("PLAN a 1\n", f"PLAN a;b 1\nOZET {OZET}\n", f"OZET {OZET}\n", "PLAN a 1\nOZET kısa\n"):
            with self.assertRaisesRegex(cp.ParolaHata, "okunamadı"):
                self.calis("apt-kur", ["jq"], plan=bozuk)
        self.assertEqual(len(self.sorulan), 1)
        self.assertEqual({g[2] for g in self.gonderilen}, {"apt-yetim-plan", "apt-kur-plan"})

    def test_permission_covers_only_its_own_plan(self):
        self.assertEqual(self.calis("apt-kur", ["jq"], islem=["apt-kur"])["durum"], "tamam")
        self.gonderilen.clear()
        for eylem, arg, islem in (("apt-yetim", [], ["apt-kur"]), ("apt-kur", ["jq"], ["dene", "apt-temizle"]), ("apt-kur", ["jq"], ["apt-kur-plan"])):
            r = self.calis(eylem, arg, islem=islem)
            self.assertEqual(r["durum"], "eylem", eylem)
        self.assertEqual([g[2] for g in self.gonderilen], ["apt-kur-plan"])

    def test_autonomous_mode_installs_but_never_removes_unasked(self):
        self.ekle()
        otonom.yaz(self.root, "dugme")
        self.sonuc["cikti"] = PLAN
        with mock.patch("bellek.yetki._human_tty", return_value=False), mock.patch("bellek.uzakonay.etkin", return_value=False), \
                mock.patch("bellek.ekrankod.ortam_hostu", return_value=(None, "")), mock.patch("sys.stderr", open(os.devnull, "w")):
            self.assertEqual(cp.calistir(self.root, tc.NOW, "laptop", "apt-kur", ["jq"], self.NEDEN)["durum"], "tamam")
            with self.assertRaises(yetki.YetkiError):
                cp.calistir(self.root, tc.NOW, "laptop", "apt-yetim", [], self.NEDEN)
        self.assertEqual([g[2] for g in self.gonderilen], ["apt-kur-plan", "apt-kur", "apt-yetim-plan"])

    def test_chat_code_channel_shows_the_whole_plan(self):
        adlar = [f"paket-{i} 1.0" for i in range(120)]
        metin = cp.onay_metni("laptop", "apt-kur", ["jq"], self.NEDEN, {"ozet": OZET, "paketler": adlar, "korunan": []})
        with mock.patch("bellek.ekrankod.genel_ac", return_value="123456"), mock.patch("bellek.uzakonay.etkin", return_value=False), \
                mock.patch("bellek.ekrankod.dogrula_anahtar", return_value="yok"):
            with self.assertRaises(yetki.EkranKoduGerekli) as h:
                yetki._ekran_kodu(self.root, "başlık", metin, "dugme", "claude", "o")
        self.assertIn(adlar[-1], str(h.exception))


if __name__ == "__main__":
    unittest.main()
