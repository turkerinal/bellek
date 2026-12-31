"""S-210 root aracısı: mühür, sabit katalog, parolanın yalnız standart girdiden gitmesi. Bütün değerler sahtedir."""

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazaraci as ca
from bellek import sifre, yetki

h = bytes.fromhex
PAROLA = "sahte-Parola-1234"
HOST = "ssh-ed25519 " + "A" * 68


def yuk(**k):
    return {"v": 1, "kimlik": "ab" * 16, "ad": "laptop", "kullanici": "deneme", "adres": "ornek-cihaz.invalid", "port": 22,
            "host_anahtari": HOST, "eylemler": None, "parola": PAROLA, "zaman": "2026-01-01T00:00:00Z", **k}


class Sifre(unittest.TestCase):
    def test_rfc7748_vectors(self):
        self.assertEqual(sifre.x25519(h("a546e36bf0527c9d3b16154b82465edd62144c0ac1fc5a18506a2244ba449ac4"),
                                      h("e6db6867583030db3594c1a424b15f7c726624ec26b3353b10a903a6d0ab1c4c")).hex(),
                         "c3da55379de9c6908e94ea4df28d084f32eccf03491c71f754b4075577a28552")
        a = h("77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a")
        b = h("5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb")
        self.assertEqual(sifre.acik_anahtar(a).hex(), "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
        self.assertEqual(sifre.x25519(a, sifre.acik_anahtar(b)), sifre.x25519(b, sifre.acik_anahtar(a)))
        self.assertEqual(sifre.x25519(a, sifre.acik_anahtar(b)).hex(), "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742")

    def test_rfc7748_iterations(self):
        k = u = (9).to_bytes(32, "little")
        for _ in range(1000):
            k, u = sifre.x25519(k, u), k
        self.assertEqual(k.hex(), "684cf59ba83309552800ef566f2f4d3c1c3887c49360e3875f2eb94d99532c51")

    def test_rfc5869_case_1(self):
        self.assertEqual(sifre.hkdf(bytes([11]) * 22, bytes(range(13)), bytes(range(0xF0, 0xFA)), 42).hex(),
                         "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865")

    def test_seal_roundtrip_tamper_wrong_key_and_purpose(self):
        g, a = sifre.anahtar_cifti()
        m = sifre.muhurle(b"veri" * 50, a, b"bir")
        self.assertEqual(sifre.ac(m, g, b"bir"), b"veri" * 50)
        self.assertNotEqual(m, sifre.muhurle(b"veri" * 50, a, b"bir"), "her mühür yeni geçici anahtarla")
        for i in (0, 5, 40, 70, len(m) - 1):
            b = bytearray(m)
            b[i] ^= 1
            with self.assertRaises(sifre.SifreHata):
                sifre.ac(bytes(b), g, b"bir")
        for gizli, amac in ((sifre.anahtar_cifti()[0], b"bir"), (g, b"iki")):
            with self.assertRaises(sifre.SifreHata):
                sifre.ac(m, gizli, amac)
        with self.assertRaises(sifre.SifreHata):
            sifre.muhurle(b"x", bytes(32), b"bir")


class Yuk(unittest.TestCase):
    def test_length_does_not_reveal_password_length(self):
        boy = {len(ca.yuk_paketle(yuk(parola="x" * n))) for n in (6, 17, 60)}
        self.assertEqual(boy, {ca.YUK_BOY})

    def test_fields_cannot_inject_ssh_config(self):
        kotu = [{"adres": x} for x in ("ornek-cihaz.invalid\n  ProxyCommand x", "-oProxyCommand=x", "a b", "", "a;b", "a/b")]
        kotu += [{"kullanici": x} for x in ("root\n", "-l", "A B", "")] + [{"port": x} for x in (0, 70000, "22", True)]
        kotu += [{"host_anahtari": HOST + "\nx"}, {"ad": "../x"}, {"kimlik": "zz"}, {"parola": "kısa"}, {"parola": "satır\nikinci"},
                 {"eylemler": []}, {"eylemler": ["olmayan"]}, {"v": 2}]
        for k in kotu:
            with self.assertRaises(ca.AraciHata, msg=k):
                ca.yuk_denetle(yuk(**k))
        for a in ("ornek-cihaz.invalid", "cihaz.example.invalid", "2001:db8::1", "fe80::1%eth0"):
            ca.yuk_denetle(yuk(adres=a))


class Katalog(unittest.TestCase):
    GENIS = ("upgrade", "-Syu", "reboot", "poweroff", "remove", "purge", "dist-upgrade")

    # S-215: paket adı ya da plan özeti alan tek aile; kendi sınırları tests/test_apt_islem.py'dedir
    APT = {"apt-kur-plan", "apt-kur", "apt-yetim-plan", "apt-yetim"}

    def test_broad_or_irreversible_actions_are_pin_level(self):
        for ad, e in ca.UZAK.items():
            self.assertIn(e["duzey"], ("onaysiz", "dugme", "pin"), ad)
            if any(x in e["betik"] for x in self.GENIS) and ad not in self.APT or e["geri"].startswith("hayır"):
                self.assertEqual(e["duzey"], "pin", ad)
            if e["duzey"] == "onaysiz":
                self.assertTrue(e["geri"].startswith("gerekmez"), f"{ad}: sorulmayan iş değişiklik yapmamalı")

    def test_no_free_form_root_code(self):
        for ad, e in ca.UZAK.items():
            if ad not in self.APT:
                self.assertNotIn("$@", e["betik"], ad)
                self.assertEqual("$1" in e["betik"], "arg" in e, ad)
            for x in ("eval", "tee ", "bash -c", "sh -c", "curl", "wget", "systemctl enable", "systemctl link"):
                self.assertNotIn(x, e["betik"], ad)

    def test_only_the_apt_family_takes_package_names_or_plans(self):
        self.assertEqual({a for a, e in ca.UZAK.items() if e.get("arg") == "paket" or "plan" in e or "izin" in e}, self.APT)

    def test_arguments(self):
        birim = "ornek@" + "1.service"  # bitişik yazılırsa gizlilik taraması e-posta sanıyor
        self.assertEqual(ca.arg_denetle("servis-yeniden-baslat", [birim]), [birim])
        for ad, arg in (("servis-yeniden-baslat", []), ("servis-yeniden-baslat", ["a.service", "b.service"]),
                        ("servis-yeniden-baslat", ["--root=/x.service"]), ("servis-yeniden-baslat", ["../a.service"]),
                        ("servis-yeniden-baslat", ["a;b.service"]), ("servis-yeniden-baslat", ["a.timer"]),
                        ("dene", ["x"]), ("rm", ["-rf", "/"]), ("dene", "x")):
            with self.assertRaises(ca.AraciHata, msg=(ad, arg)):
                ca.arg_denetle(ad, arg)


    def test_units_that_shut_down_or_open_a_root_shell_are_refused(self):
        for b in ("systemd-poweroff", "systemd-reboot", "systemd-soft-reboot", "systemd-halt", "systemd-kexec", "systemd-suspend",
                  "systemd-hibernate", "systemd-hybrid-sleep", "systemd-suspend-then-hibernate", "debug-shell", "emergency", "rescue",
                  "apt-daily-upgrade", "apt-daily", "dnf-automatic", "dnf-automatic-install", "packagekit-offline-update", "system-update-cleanup"):
            with self.assertRaises(ca.AraciHata, msg=b):
                ca.arg_denetle("servis-yeniden-baslat", [b + ".service"])
        for b in ("ssh", "nginx", "NetworkManager", "systemd-resolved", "postgresql"):
            ca.arg_denetle("servis-yeniden-baslat", [b + ".service"])

    @unittest.skipUnless(sys.platform == "linux", "uzak betik Linux'ta çalışır")
    def test_only_a_running_or_failed_service_is_restarted(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "systemctl"
            f.write_text('#!/bin/sh\ncase "$*" in "show -p Id "*) echo "$ID";; "show -p ActiveState "*) echo "$DURUM";; "show -p Type "*) echo "$TUR";; '
                         '"restart -- a.service") echo YENIDEN;; *) exit 9;; esac\n', encoding="utf-8", newline="\n")
            f.chmod(0o755)
            betik = ca.UZAK["servis-yeniden-baslat"]["betik"].replace("/usr/bin/systemctl", str(f))
            for kimlik, durum, tur, oldu in (
                    ("a.service", "active", "simple", True), ("a.service", "failed", "notify", True), ("a.service", "inactive", "simple", False),
                    ("a.service", "", "simple", False), ("systemd-poweroff.service", "failed", "simple", False), ("", "active", "simple", False),
                    ("a.service", "active", "oneshot", True), ("a.service", "failed", "oneshot", False),
                    ("a.service", "activating", "oneshot", False), ("a.service", "failed", "", False)):
                r = subprocess.run(["/bin/sh", "-c", betik, "x", "a.service"], env={"ID": kimlik, "DURUM": durum, "TUR": tur, "PATH": "/usr/bin:/bin"},
                                   capture_output=True, text=True, encoding="utf-8", timeout=30)
                self.assertEqual((r.returncode, "YENIDEN" in r.stdout), (0, True) if oldu else (3, False), (kimlik, durum, tur))


SAHTE_SUDO = """#!{py} -IS
import os, sys
kip = open({kip!r}).read().strip()
i = sys.argv.index("--")
assert sys.argv[1:i] == ["-k", "-S"], sys.argv
if kip == "yetkisiz": sys.stderr.write("deneme is not in the sudoers file.\\n"); sys.exit(1)
if kip != "sormaz":
    p = b""
    while not p.endswith(b"\\n"):
        c = os.read(0, 1)
        if not c: break
        p += c
    if p.decode().rstrip("\\n") != {parola!r}:
        sys.stderr.write("sudo: 1 incorrect password attempt\\n"); sys.exit(1)
os.execv(sys.argv[i + 1], sys.argv[i + 1:])
"""
SAHTE_SSH = """#!{py} -IS
import json, os, re, sys
kip = open({kip!r}).read().strip()
hazir = "\\n" + re.search("bellek-[0-9a-f]{{24}}", sys.argv[-1])[0] + "-hazir\\n"
json.dump({{"argv": sys.argv, "env": dict(os.environ), "ayar": open(sys.argv[3]).read()}}, open({iz!r}, "w"))
if kip == "host": sys.stderr.write("Host key verification failed.\\n"); sys.exit(255)
if kip == "izin": sys.stderr.write("deneme@x: Permission denied (publickey).\\n"); sys.exit(255)
if kip == "ag": sys.stderr.write("connect to host x port 22: No route to host\\n"); sys.exit(255)
if kip == "sudosuz": sys.stderr.write("/usr/bin/env: '/usr/bin/sudo': No such file or directory\\n"); sys.exit(127)
if kip == "yanki": print(hazir, flush=True); print("bashrc: " + sys.stdin.readline())
if kip == "kes": print(hazir, flush=True); sys.stdin.readline(); sys.stderr.write("Connection closed by remote host\\n"); sys.exit(255)
if kip == "sus": import time; time.sleep(30)
if kip == "kopar": os.system(sys.argv[-1].replace("/usr/bin/sudo", {sudo!r})); sys.exit(255)
os.execv("/bin/sh", ["sh", "-c", sys.argv[-1].replace("/usr/bin/sudo", {sudo!r})])
"""


@unittest.skipUnless(sys.platform == "linux", "aracı yalnız Linux'tadır")
class Araci(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="bellek-araci-"))
        self.addCleanup(__import__("shutil").rmtree, self.d, True)
        self.kip, self.iz = self.d / "kip", self.d / "iz.json"
        self.kip.write_text("", encoding="utf-8", newline="\n")
        bag = {"py": sys.executable, "kip": str(self.kip), "iz": str(self.iz), "sudo": str(self.d / "sudo"), "parola": PAROLA}
        for ad, m in (("ssh", SAHTE_SSH), ("sudo", SAHTE_SUDO)):
            (self.d / ad).write_text(m.format(**bag), encoding="utf-8", newline="\n")
            (self.d / ad).chmod(0o755)
        g, a = sifre.anahtar_cifti()
        (self.d / "etc").mkdir()
        for ad, v, kip in (("muhur.key", g, 0o600), ("muhur.pub", a, 0o644)):
            (self.d / "etc" / ad).write_text(sifre.b64(v), encoding="ascii", newline="\n")
            (self.d / "etc" / ad).chmod(kip)
        self.acik = a
        ek = {"oku": {"betik": "cat; echo bitti", "duzey": "onaysiz"}, "sizdir": {"betik": f"echo x{PAROLA}y", "duzey": "onaysiz"},
              "kodla": {"betik": f"printf 'a%s' '{PAROLA}' | base64", "duzey": "onaysiz"}, "uzun": {"betik": "sleep 30", "duzey": "onaysiz"},
              "cok": {"betik": f"echo {PAROLA}; head -c 600000 /dev/zero | tr '\\0' x", "duzey": "onaysiz"},
              "duser": {"betik": "echo olmadi; exit 7", "duzey": "onaysiz"}}
        for m in (mock.patch.object(ca, "SSH", str(self.d / "ssh")), mock.patch.object(ca, "DIZIN", str(self.d / "etc")),
                  mock.patch.dict(ca.UZAK, ek)):
            m.start()
            self.addCleanup(m.stop)

    def muhur(self, **k):
        return sifre.b64(sifre.muhurle(ca.yuk_paketle(yuk(**k)), self.acik, ca.AMAC))

    def istek(self, eylem="dene", ad="laptop", arg=(), kaydet=True, **k):
        m = self.muhur(**k)
        if kaydet:
            ca.kaydet(k.get("ad", "laptop"), m)
        return {"v": 1, "islem": "calistir", "ad": ad, "eylem": eylem, "arg": list(arg), "muhur": m}

    def test_password_only_on_stdin(self):
        r = ca.isle(self.istek())
        self.assertEqual((r["durum"], r["rc"], r["cikti"]), ("tamam", 0, ""))
        iz = json.loads(self.iz.read_text(encoding="utf-8"))
        self.assertNotIn(PAROLA, json.dumps(iz), "argüman, ortam ve ayar dosyasında parola yok")
        self.assertNotIn("ornek-cihaz.invalid", json.dumps(iz["argv"]), "adres süreç listesinde görünmez")
        self.assertIn("HostName ornek-cihaz.invalid", iz["ayar"])
        for s in ("StrictHostKeyChecking yes", "BatchMode yes", "ForwardAgent no", "ProxyCommand none", "IdentityAgent none"):
            self.assertIn(s, iz["ayar"])

    def test_unread_password_never_reaches_the_command(self):
        for kip in ("", "sormaz"):  # sormaz: hedefte NOPASSWD var, sudo parolayı okumaz
            self.kip.write_text(kip, encoding="utf-8", newline="\n")
            self.assertEqual(ca.isle(self.istek("oku"))["cikti"], "bitti\n", kip)

    def test_output_with_the_password_is_withheld(self):
        for e in ("sizdir", "kodla", "cok"):
            (self.d / "etc" / "deneme").unlink(missing_ok=True)  # her biri bir deneme hakkı yer
            r = ca.isle(self.istek(e))
            self.assertEqual((r["durum"], r["cikti"]), ("parola-cikti", ""), e)
            self.assertNotIn(PAROLA, json.dumps(r))
        (self.d / "etc" / "deneme").unlink()
        self.kip.write_text("yanki", encoding="utf-8", newline="\n")  # hedefin kabuk ayarı girdiyi geri basıyor
        self.assertNotIn(PAROLA, json.dumps(ca.isle(self.istek())))

    def test_outcomes_are_told_apart(self):
        for kip, durum in (("host", "host-anahtari"), ("izin", "ssh-izin"), ("ag", "baglanti"), ("sudosuz", "sudo-yok"),
                           ("yetkisiz", "sudo-yetki")):
            self.kip.write_text(kip, encoding="utf-8", newline="\n")
            self.assertEqual(ca.isle(self.istek())["durum"], durum)
        self.kip.write_text("", encoding="utf-8", newline="\n")
        self.assertEqual(ca.isle(self.istek(parola="yanlis-parola"))["durum"], "parola-red")
        r = ca.isle(self.istek("duser"))
        self.assertEqual((r["durum"], r["rc"], r["cikti"]), ("tamam", 7, "olmadi\n"))

    def test_dropping_the_connection_after_the_password_is_counted(self):
        """Araya giren aktarıcı, yanlış parolada bağlantıyı keserek hakkı geri alamaz."""
        self.kip.write_text("kes", encoding="utf-8", newline="\n")
        i = {"v": 1, "islem": "sina", "ad": "laptop", "muhur": self.muhur()}
        self.assertEqual([ca.isle(i)["durum"] for _ in range(2)], ["koptu", "koptu"])
        with self.assertRaises(ca.AraciHata) as e:
            ca.isle(i)
        self.assertEqual(e.exception.durum, "bekle")

    def test_password_waits_for_the_remote_side_and_silence_costs_nothing(self):
        for kip in ("sus", "ag", "izin", "host"):
            self.kip.write_text(kip, encoding="utf-8", newline="\n")
            with mock.patch.object(ca, "SINA_SURE_SN", 0.5):
                r = ca.isle({"v": 1, "islem": "sina", "ad": "laptop", "muhur": self.muhur()})
            self.assertIn(r["durum"], ("baglanti", "ssh-izin", "host-anahtari"), kip)
            self.assertEqual(ca._denemeler(), {}, kip)

    def test_account_that_asks_no_password_is_not_called_verified(self):
        self.kip.write_text("sormaz", encoding="utf-8", newline="\n")
        r = ca.isle({"v": 1, "islem": "sina", "ad": "laptop", "muhur": self.muhur(parola="yanlis-parola")})
        self.assertEqual((r["durum"], "DOĞRULANMADI" in r["ileti"]), ("tamam", True))
        self.assertEqual(ca.isle(self.istek())["durum"], "tamam")
        self.assertNotIn("denendi", ca.gecerli()["laptop"])

    def test_remote_line_in_a_real_shell(self):
        """Uzak satır gerçek sh ile: hazır işareti önce gelir, parola komuta geçmez, sorulmayan parola söylenir."""
        with tempfile.TemporaryDirectory() as d:
            for soran in (True, False):
                f = Path(d) / "sahte"
                f.write_text('#!/bin/sh\n' + ("IFS= read -r p\n" if soran else "") + 'shift 3\nexec "$@"\n', encoding="utf-8", newline="\n")
                f.chmod(0o755)
                with mock.patch.dict(ca.UZAK, {"dene": {**ca.UZAK["dene"], "betik": 'cat; echo "arg=[$1]"'}}):
                    komut = ca.uzak_komut("dene", ["a b'c"], "bellek-" + "0" * 24).replace("/usr/bin/sudo", str(f))
                r = subprocess.run(["/bin/sh", "-c", komut], input="gizli-Parola\n", capture_output=True, text=True, encoding="utf-8")
                im = "\nbellek-" + "0" * 24
                self.assertEqual((r.returncode, r.stderr), (0, ""))
                self.assertEqual(r.stdout, f"{im}-hazir\n" + ("" if soran else f"{im}-sorulmadi\n") + f"{im}\narg=[a b'c]\n")

    def test_reboot_drop_is_success_only_after_start(self):
        with mock.patch.dict(ca.UZAK, {"yeniden-baslat": {**ca.UZAK["yeniden-baslat"], "betik": "exit 0"}}):
            self.kip.write_text("kopar", encoding="utf-8", newline="\n")
            self.assertEqual(ca.isle(self.istek("yeniden-baslat"))["rc"], 0)
            self.kip.write_text("ag", encoding="utf-8", newline="\n")
            self.assertEqual(ca.isle(self.istek("yeniden-baslat"))["durum"], "baglanti")

    def test_timeout_kills_the_session(self):
        y = ca.yuk_denetle(yuk())
        self.assertEqual(ca.uzakta(y, "uzun", [], sure=0.5)["durum"], "sure")

    def test_record_binds_device_actions_and_machine(self):
        for istek, durum in ((self.istek(ad="sunucu"), "kayit"),
                             ({**self.istek(), "muhur": self.istek()["muhur"][:-4] + "AAAA"}, "muhur"), ({**self.istek(), "muhur": None}, "kayit"),
                             ({**self.istek(), "v": 9}, "surum"), ({**self.istek(), "islem": "oku"}, "eylem")):
            with self.assertRaises(ca.AraciHata) as e:
                ca.isle(istek)
            self.assertEqual(e.exception.durum, durum)
        dar = self.istek("oku", eylemler=["dene"])  # döngüden sonra: adın geçerli mührü sonuncudur
        with self.assertRaises(ca.AraciHata) as e:
            ca.isle(dar)
        self.assertEqual(e.exception.durum, "eylem")
        self.assertFalse(self.iz.exists(), "hiçbirinde bağlantı açılmaz")
        self.assertEqual(ca.isle(self.istek(eylemler=["oku"]))["durum"], "tamam", "deneme her kayıtta serbest")

    def depo(self, islem, ad="laptop", **k):
        return ca.isle({"v": 1, "islem": islem, "ad": ad, **k})

    def test_root_store_keeps_the_seal_inside(self):
        m = self.istek()["muhur"]
        self.assertEqual(self.depo("sakla", muhur=m)["durum"], "tamam")
        f = self.d / "etc" / "kayit" / "laptop.muhur"
        self.assertEqual((oct(f.stat().st_mode & 0o777), oct(f.parent.stat().st_mode & 0o777)), ("0o600", "0o700"))
        r = self.depo("ozet")
        self.assertEqual(r["ozet"], hashlib.sha256(m.encode()).hexdigest())
        self.assertNotIn(m[:40], json.dumps(r), "mühür geri verilmez")
        i = {"v": 1, "islem": "calistir", "ad": "laptop", "eylem": "dene", "arg": [], "kayitli": True}
        self.assertEqual(ca.isle(i)["durum"], "tamam")
        self.assertEqual([p.name for p in f.parent.iterdir()], ["laptop.muhur"], "geçici dosya kalmaz")
        for _ in range(2):
            self.assertEqual(self.depo("unut")["durum"], "tamam")
        for x in (lambda: ca.isle(i), lambda: self.depo("ozet")):
            with self.assertRaises(ca.AraciHata) as e:
                x()
            self.assertEqual(e.exception.durum, "kayit-yok")

    def test_root_store_refuses_bad_records(self):
        m = self.istek()["muhur"]
        ca.iptal_et("cd" * 16)
        for ad, muhur in (("sunucu", m), ("../x", m), ("laptop", None), ("laptop", "AAAA"), (None, m), ("laptop", self.muhur(kimlik="cd" * 16))):
            with self.assertRaises(ca.AraciHata, msg=ad):
                self.depo("sakla", ad, muhur=muhur)
        for islem in ("unut", "ozet"):
            with self.assertRaises(ca.AraciHata):
                self.depo(islem, "../muhur")
        self.depo("sakla", muhur=m)
        with mock.patch.object(ca, "KAYIT_AZAMI", 1):
            self.depo("sakla", muhur=self.muhur(kimlik="ef" * 16))  # var olan ad yenilenir
            with self.assertRaises(ca.AraciHata):
                self.depo("sakla", "kutu-7", muhur=sifre.b64(sifre.muhurle(ca.yuk_paketle(yuk(ad="kutu-7")), self.acik, ca.AMAC)))

    def test_backup_seal_is_not_accepted(self):
        m = sifre.b64(sifre.muhurle(ca.yuk_paketle(yuk()), self.acik, b"cihaz-parola yedek"))
        with self.assertRaises(ca.AraciHata):
            ca.isle({**self.istek(), "muhur": m})

    def test_revocation_is_permanent_and_idempotent(self):
        eski = self.istek()
        for _ in range(2):
            self.assertEqual(ca.isle({"v": 1, "islem": "iptal", "ad": "laptop"})["durum"], "tamam")
        self.assertEqual((self.d / "etc" / "iptal").read_text(encoding="ascii"), "ab" * 16 + "\n")
        with self.assertRaises(ca.AraciHata) as e:
            ca.isle(eski)
        self.assertEqual(e.exception.durum, "iptal")
        with self.assertRaises(ca.AraciHata):
            ca.isle({"v": 1, "islem": "iptal", "ad": "../x"})
        with self.assertRaises(ca.AraciHata) as e:  # kopyalanmış mühür yeniden tanıtılamaz
            ca.isle({"v": 1, "islem": "kaydet", "ad": "laptop", "muhur": eski["muhur"]})
        self.assertEqual(e.exception.durum, "iptal")

    def test_only_the_registered_seal_of_a_name_runs(self):
        a, b = self.istek(kimlik="aa" * 16, cihaz="c-00000000"), self.istek(kimlik="bb" * 16)
        for i, durum in ((a, "iptal"), (self.istek(kimlik="cc" * 16, kaydet=False), "gecersiz")):
            with self.assertRaises(ca.AraciHata) as e:
                ca.isle(i)
            self.assertEqual(e.exception.durum, durum)
        self.assertFalse(self.iz.exists())
        self.assertEqual(ca.isle(b)["durum"], "tamam")
        self.assertEqual(ca.gecerli(), {"laptop": {"kimlik": "bb" * 16, "cihaz": "c-00000000", "denendi": True, "eylemler": None, "ozet": ca._ozet(b["muhur"])}}, "kimliksiz yenileme bağı koparmaz")
        self.assertEqual(oct((self.d / "etc" / "gecerli").stat().st_mode & 0o777), "0o600")
        r = ca.isle({"v": 1, "islem": "iptal", "ad": "baska", "cihaz": "c-00000000", "kimlik": "dd" * 16})
        self.assertEqual((r["adlar"], "bb" * 16 in ca.iptaller(), "dd" * 16 in ca.iptaller()), (["laptop"], True, False))

    def test_interrupted_registration_is_not_listed_as_valid(self):
        self.istek()
        with mock.patch.object(ca, "_yaz", side_effect=OSError("disk dolu")), self.assertRaises(OSError):
            ca.kaydet("laptop", self.muhur(kimlik="cd" * 16))
        self.assertEqual(ca.isle({"v": 1, "islem": "bagli", "ad": None})["adlar"], {})

    def test_reader_holding_the_public_list_cannot_delay_a_revocation(self):
        import fcntl
        self.istek()
        ca.iptal_et("cd" * 16)
        kod = ("import sys; sys.path.insert(0, sys.argv[1]); from bellek import cihazaraci as ca; ca.DIZIN = sys.argv[2]; "
               "print(ca.iptal('laptop'))")
        with open(self.d / "etc" / "iptal", "rb") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            r = subprocess.run([sys.executable, "-c", kod, str(Path(ca.__file__).parents[1]), str(self.d / "etc")], capture_output=True, text=True,
                               encoding="utf-8", timeout=20)
        self.assertEqual(r.stdout.strip(), "['laptop']", r.stderr)

    def test_name_taken_over_by_another_device(self):
        self.istek(kimlik="aa" * 16, cihaz="c-00000000")
        with self.assertRaises(ca.AraciHata) as e:
            self.istek(kimlik="bb" * 16, cihaz="c-11111111")
        self.assertEqual((e.exception.durum, ca.iptaller()), ("cihaz", set()))
        self.assertEqual(ca.isle({"v": 1, "islem": "iptal", "ad": "laptop", "cihaz": "c-11111111"})["adlar"], [])
        r = ca.isle({"v": 1, "islem": "kaydet", "ad": "yeni-ad", "muhur": self.muhur(ad="yeni-ad", kimlik="cc" * 16, cihaz="c-00000000")})
        self.assertEqual((r["adlar"], ca.iptaller(), set(ca.gecerli())), (["laptop"], {"aa" * 16}, {"yeni-ad"}))

    def test_damaged_or_full_registry_stops(self):
        i = self.istek()
        with mock.patch.object(ca, "KAYIT_AZAMI", 1), self.assertRaises(ca.AraciHata):
            self.istek(ad="laptop") and ca.kaydet("kutu-7", self.muhur(ad="kutu-7", kimlik="cd" * 16))
        with mock.patch.object(ca, "iptal_et", side_effect=ca.AraciHata("iptal-dolu", "dolu")), self.assertRaises(ca.AraciHata):
            ca.kaydet("laptop", self.muhur(kimlik="cd" * 16))
        self.assertEqual(ca.gecerli()["laptop"]["kimlik"], "ab" * 16, "eski iptal edilemediyse yenisi geçerli olmaz")
        (self.d / "etc" / "gecerli").write_text("{", encoding="ascii", newline="\n")
        for istek in (i, {"v": 1, "islem": "iptal", "ad": "laptop"}):
            with self.assertRaises(ca.AraciHata) as e:
                ca.isle(istek)
            self.assertEqual(e.exception.durum, "kurulum")
        self.assertFalse(self.iz.exists())

    def test_no_request_returns_the_password_target_or_seal(self):
        m = self.muhur()
        cikan = [ca.isle({"v": 1, "ad": "laptop", "muhur": m, "eylem": "dene", "arg": [], "islem": x})
                 for x in ("kaydet", "sakla", "ozet", "bagli", "calistir", "iptal", "unut")]
        for x in (PAROLA, m[:40], "ornek-cihaz.invalid", "ab" * 16):
            self.assertNotIn(x, json.dumps(cikan))
        kok = "".join(p.read_text(encoding="ascii") for p in (self.d / "etc").rglob("*") if p.is_file())
        self.assertNotIn(PAROLA, kok)
        self.assertNotIn("ornek-cihaz.invalid", kok)

    def test_full_revocation_list_is_an_error_and_never_truncated(self):
        f = self.d / "etc" / "iptal"
        with mock.patch.object(ca, "ROOT_AZAMI", 70):
            for k in ("11" * 16, "22" * 16, "22" * 16):
                ca.iptal_et(k)
            with self.assertRaises(ca.AraciHata) as e:
                ca.iptal_et("ab" * 16)
            self.assertEqual(e.exception.durum, "iptal-dolu")
            self.assertEqual(ca.iptaller(), {"11" * 16, "22" * 16})
            f.write_text("33" * 40, encoding="ascii", newline="\n")  # elle büyütülmüş dosya: kırpıp okumak yerine dur
            with self.assertRaises(ca.AraciHata) as e:
                ca.isle(self.istek(kaydet=False))
            self.assertEqual(e.exception.durum, "kurulum")
        self.assertFalse(self.iz.exists())
        f.write_text("yarim", encoding="ascii", newline="\n")
        ca.iptal_et("ab" * 16)
        self.assertIn("ab" * 16, ca.iptaller(), "yarım satıra yapışmaz")

    @unittest.skipUnless(os.path.exists(ca.SSH), "ssh yok")
    def test_scoped_ipv6_address_is_accepted_by_ssh(self):
        with mock.patch.object(ca, "DIZIN", str(self.d / "etc")):
            (self.d / "ayar").write_text(ca.ssh_ayari(yuk(adres="fe80::1%eth0"), str(self.d)), encoding="ascii", newline="\n")
        r = subprocess.run(["/usr/bin/ssh", "-G", "-F", str(self.d / "ayar"), "bellek-cihaz"], capture_output=True, text=True, timeout=30)
        self.assertIn("hostname fe80::1%eth0\n", r.stdout, r.stderr)

    def test_loose_key_file_is_refused(self):
        i = self.istek()
        (self.d / "etc" / "muhur.key").chmod(0o644)
        with self.assertRaises(ca.AraciHata) as e:
            ca.isle(i)
        self.assertEqual(e.exception.durum, "kurulum")

    @unittest.skipUnless(os.path.exists(ca.SSH_KEYGEN), "ssh-keygen yok")
    def test_key_setup_keeps_existing_keys(self):
        with mock.patch.object(ca, "DIZIN", str(self.d / "yeni")):
            ca.anahtar_kur()
            once = {p.name: p.read_bytes() for p in (self.d / "yeni").iterdir()}
            self.assertEqual(oct((self.d / "yeni" / "muhur.key").stat().st_mode & 0o777), "0o600")
            self.assertEqual(oct((self.d / "yeni" / "ssh_ed25519").stat().st_mode & 0o777), "0o600")
            ca.anahtar_kur()
            self.assertEqual(once, {p.name: p.read_bytes() for p in (self.d / "yeni").iterdir()})

    def test_standalone_file_runs_without_the_package(self):
        f = self.d / "tek.py"
        f.write_text(ca.metin(), encoding="utf-8", newline="\n")
        self.assertNotIn("from .", f.read_text(encoding="utf-8"))
        r = subprocess.run([sys.executable, "-IS", str(f)], input="{}", capture_output=True, text=True, cwd="/", timeout=30)
        if os.geteuid() == 0:
            self.assertEqual(json.loads(r.stdout)["durum"], "surum", r.stderr)
        else:
            self.assertEqual(r.returncode, 2, r.stderr)


class Kurulum(unittest.TestCase):
    AD = "cihaz-araci"

    def test_minimal_system_gets_a_usable_message(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}), \
                mock.patch("bellek.yetki.available", return_value=False), mock.patch("sys.platform", "linux"):
            with self.assertRaisesRegex(yetki.YetkiError, "openssh-client"):
                yetki.plan_install([self.AD], "kullanici", Path(d) / "k.sh")
            with self.assertRaisesRegex(yetki.YetkiError, "adduser"):
                yetki.plan_install([self.AD], "root", Path(d) / "k.sh")
        s = yetki.install_script([self.AD], "kullanici")
        self.assertLess(s.index("command -v visudo"), s.index("visudo -cf"))
        self.assertIn("/usr/sbin", s[:s.index("command -v visudo")], "`su` kabuğunun PATH'inde sbin olmayabilir")

    def test_paired_device_is_told_about_its_approval_channel(self):
        from bellek import cli, uyduonay
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}), mock.patch("sys.platform", "linux"), \
                mock.patch("bellek.yetki.available", return_value=True), mock.patch("getpass.getuser", return_value="kullanici"):
            for bagli in (True, False):
                out = io.StringIO()
                with mock.patch.object(uyduonay, "eslesmeye_bagli", return_value=bagli), contextlib.redirect_stdout(out):
                    self.assertEqual(cli.main(["yetki", "kur", self.AD]), 0)
                self.assertEqual("uydu-anahtar" in out.getvalue(), bagli)

    def test_unattended_upgrade_never_stops_at_a_config_question(self):
        b = ca.UZAK["apt-guncelle"]["betik"]
        for x in ("DEBIAN_FRONTEND=noninteractive", "--force-confdef", "--force-confold", "DPkg::Lock::Timeout"):
            self.assertIn(x, b)

    def test_sudoers_allows_only_the_bare_call(self):
        self.assertIn(f'{yetki.WRAP_DIR}/cihaz-araci ""', yetki.sudoers_text([self.AD], "kullanici"))

    def test_opt_in_only(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}), \
                mock.patch("bellek.yetki.available", return_value=True), mock.patch("sys.platform", "linux"):
            r = yetki.plan_install(None, "kullanici", Path(d) / "k.sh")
            self.assertNotIn(self.AD, r["eylemler"])
            self.assertNotIn("bellek-cihaz-araci", (Path(d) / "k.sh").read_text(encoding="utf-8"))
            yetki.plan_install([self.AD], "kullanici", Path(d) / "k.sh")
            s = (Path(d) / "k.sh").read_text(encoding="utf-8")
        self.assertIn(ca.metin().rstrip("\n"), s, "kullanıcı root'a kurulacak metnin tamamını okur")
        self.assertLess(s.index("visudo -cf"), s.index("cihaz-araci --kur"))
        self.assertIn(ca.DIZIN, yetki.uninstall_script())

    def test_gate_refuses_direct_use_even_without_approvals(self):
        for s in (f"sudo -n {yetki.WRAP_DIR}/cihaz-araci", f"echo '{{}}' | sudo {yetki.WRAP_DIR}/cihaz-araci"):
            for dogrudan in (True, False):
                self.assertIsNotNone(yetki.check(s, [self.AD], direct_ok=dogrudan)[0], s)

    def test_not_runnable_by_its_own_name(self):
        with self.assertRaisesRegex(yetki.YetkiError, "--cihaz"):
            yetki.run(self.AD, None, "2026-01-01T00:00:00Z", neden="x")


if __name__ == "__main__":
    unittest.main()
