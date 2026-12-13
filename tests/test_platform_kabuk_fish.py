"""Platforma özgü kabuk varsayımları: sudo kapısı fish ve `busybox sh`a borulanan kodu da görür; Windows görev
komut satırı ters eğik çizgiyle biten yolu (sürücü kökü) bozmadan tırnaklar."""
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

from bellek import shellgate, yetki, zamanlayici

S = "su" + "do"
IZIN = ["paket-onbellek"]


class FishBoruTest(unittest.TestCase):
    def test_fish_ve_busybox_borusu_ret(self):
        for s in (f"echo '{S} rm x' | fish", f"echo '{S} rm x' | /usr/bin/fish", f"echo '{S} rm x' | busybox sh",
                  f"ls ; echo '{S} -S true' | fish", f"cat <<EOF | fish\n{S} rm x\nEOF"):
            self.assertIsNotNone(yetki.check(s, IZIN)[0], s)

    def test_duz_metin_gecer(self):
        for s in (f"git commit -m '{S} fish docs'", f"echo '{S} x' | fishy", f"echo '{S} x' | fish-lint"):
            self.assertIsNone(yetki.check(s, IZIN)[0], s)


class BusyboxAppletTest(unittest.TestCase):
    def test_applet_yazma_hedefi(self):
        with tempfile.TemporaryDirectory() as d:
            v = Path(d)
            for s in ("busybox rm policy.json", "busybox ash -c 'rm policy.json'", "sudo busybox mv policy.json x",
                      "echo 'rm policy.json' | busybox sh"):
                self.assertIn(str(v / "policy.json"), shellgate.write_targets(s, str(v), v), s)
            self.assertEqual(shellgate.write_targets("busybox cat policy.json", str(v), v), [])


def argv_w(cmd: str) -> list[str]:
    """CommandLineToArgvW kuralları (tırnak içi/dışı, 2n ters eğik çizgi + tırnak); yalnız sınama için."""
    out, cur, inq, i, has = [], [], False, 0, False
    while i < len(cmd):
        c = cmd[i]
        if c == "\\":
            n = 0
            while i < len(cmd) and cmd[i] == "\\":
                n += 1
                i += 1
            if i < len(cmd) and cmd[i] == '"':
                cur.append("\\" * (n // 2))
                if n % 2:
                    cur.append('"')
                    i += 1
            else:
                cur.append("\\" * n)
            has = True
            continue
        if c == '"':
            inq, has = not inq, True
        elif c in " \t" and not inq:
            if has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(c)
            has = True
        i += 1
    if has:
        out.append("".join(cur))
    return out


class WindowsTirnakTest(unittest.TestCase):
    def test_win_q_tek_tek(self):
        for s in ("C:\\Users\\a b\\vault", "D:\\", "C:\\x\\\\", "C:\\Program Files\\çalışma", "plain"):
            self.assertEqual(argv_w(zamanlayici._win_q(s)), [s], s)

    def test_gece_gorevi_surucu_koku(self):
        vault, env = PureWindowsPath("D:\\"), PureWindowsPath("C:\\Users\\u\\AppData\\bellek\\gece.env")
        motor = PureWindowsPath("D:\\.bellek\\motor\\bin\\bellek")
        with mock.patch.object(zamanlayici, "motor_path", return_value=motor):
            argv = argv_w(zamanlayici.win_arguments(vault, env))
        self.assertEqual(argv, [str(motor), "night", "--llm", "--vault", "D:\\", "--env-file", str(env)])

    def test_senkron_gorevi_bosluklu_yol(self):
        xml = zamanlayici.sync_task_xml(__import__("pathlib").Path("/tmp/a b"), 10).decode("utf-16")
        args = xml.split("<Arguments>")[1].split("</Arguments>")[0].replace("&amp;", "&")
        argv = argv_w(args)
        self.assertEqual(argv[1:5], ["sync", "--otomatik", "--zamanli", "--vault"])
        self.assertTrue(argv[5].endswith("a b"))


if __name__ == "__main__":
    unittest.main()
