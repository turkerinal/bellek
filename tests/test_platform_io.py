"""Çapraz platform dosya ve akış G/Ç'si: satır sonu, UTF-8 ve URI/POSIX yolları.

Windows'ta:
- `os.open` O_BINARY olmadan metin kipinde açar ve `os.write` LF'yi CRLF'ye çevirir; metin kipli
  `write_text`/`open("w")`/`os.fdopen("w")` de `newline` verilmezse aynı şeyi yapar.
- Konsol/boru kodlaması `cp1252` olabilir: CLI ve kanca standart akışları UTF-8'e çevrilmezse Türkçe metin
  `UnicodeEncodeError` verir, alt süreç ve metin dosyası G/Ç'si `encoding=` olmadan ANSI kod sayfasını kullanır.
- `file:///C:/...` URI'sinde baştaki `/` kaldırılmazsa `Path("/C:/...").resolve()` Windows'ta WinError 123 verir.
"""

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from unittest import mock

from bellek import doctor
from bellek.hosts import hook, install

from .helpers import CLEAN_ENV, NOW, VaultCase, draft

REPO = Path(__file__).resolve().parents[1]
PKG = REPO / "bellek"
BIN = REPO / "bin" / "bellek"
_NON_FILE_OPEN = {"os", "tarfile", "gzip", "bz2", "lzma", "zipfile", "_OPENER"}


def _kw(call: ast.Call, name: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _is_truthy_kw(call: ast.Call, name: str) -> bool:
    v = _kw(call, name)
    if v is None:
        return False
    return not (isinstance(v, ast.Constant) and not v.value)


def _mode(call: ast.Call, pos: int) -> str | None:
    m = _kw(call, "mode")
    if m is None and len(call.args) > pos:
        m = call.args[pos]
    return m.value if isinstance(m, ast.Constant) and isinstance(m.value, str) else None


def _names(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)} | {
        n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}


def violations() -> list[str]:
    out = []
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        rel = p.relative_to(PKG.parent).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            where = f"{rel}:{node.lineno}"
            if name == "write_text" and _kw(node, "newline") is None:
                out.append(f"{where} write_text newline= yok")
            elif name in ("open", "fdopen") and isinstance(f, (ast.Attribute, ast.Name)):
                pos = 0 if (isinstance(f, ast.Attribute) and name == "open" and not (
                    isinstance(f.value, ast.Name) and f.value.id in ("os", "io"))) else 1
                mode = _mode(node, pos)
                if mode and any(c in mode for c in "wax") and "b" not in mode and _kw(node, "newline") is None:
                    out.append(f"{where} {name}({mode!r}) newline= yok")
            if name == "open" and isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "os":
                flags = node.args[1] if len(node.args) > 1 else _kw(node, "flags")
                if flags is not None and _names(flags) & {"O_WRONLY", "O_RDWR"} and "O_BINARY" not in _names(flags):
                    out.append(f"{where} os.open yazma bayrağında O_BINARY yok")
    return out


def subprocess_encoding_violations() -> list[str]:
    out = []
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        rel = p.relative_to(PKG.parent).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            is_sub = (
                (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
                 and f.value.id == "subprocess" and f.attr in ("run", "Popen", "check_output"))
                or (isinstance(f, ast.Name) and f.id in ("Popen", "check_output"))
                or (isinstance(f, ast.Name) and f.id == "run" and any(
                    _kw(node, k) is not None for k in ("capture_output", "stdout", "stdin")))
            )
            if not is_sub:
                continue
            if (_is_truthy_kw(node, "text") or _is_truthy_kw(node, "universal_newlines")) and _kw(node, "encoding") is None:
                label = ast.unparse(f)
                out.append(f"{rel}:{node.lineno} {label} text/universal_newlines encoding= yok")
    return out


def text_io_encoding_violations() -> list[str]:
    out = []
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        rel = p.relative_to(PKG.parent).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            where = f"{rel}:{node.lineno}"
            if name in ("read_text", "write_text"):
                if _kw(node, "encoding") is None:
                    out.append(f"{where} {name} encoding= yok")
            elif name in ("open", "fdopen") and isinstance(f, (ast.Attribute, ast.Name)):
                val_id = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else None
                if name == "open" and val_id in _NON_FILE_OPEN:
                    continue
                pos = 0 if (isinstance(f, ast.Attribute) and name == "open" and val_id != "io") else 1
                mode = _mode(node, pos)
                if (mode is None or "b" not in mode) and _kw(node, "encoding") is None:
                    out.append(f"{where} {name}({mode!r}) encoding= yok")
    return out


def relative_path_str_violations() -> list[str]:
    out = []
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        rel = p.relative_to(PKG.parent).as_posix()
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "str"
                    and len(node.args) == 1 and isinstance(node.args[0], ast.Call)
                    and isinstance(node.args[0].func, ast.Attribute) and node.args[0].func.attr == "relative_to"):
                out.append(f"{rel}:{node.lineno} str(*.relative_to(...)) yerine .as_posix() kullan")
            elif (isinstance(node, ast.FormattedValue) and isinstance(node.value, ast.Call)
                    and isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "relative_to"):
                out.append(f"{rel}:{node.lineno} f\"{{*.relative_to(...)}}\" yerine .as_posix() kullan")
    return out


def _is_bellek_launcher_expr(expr: ast.expr, launcher_vars: set[str]) -> bool:
    while (isinstance(expr, ast.Call) and len(expr.args) == 1
           and ((isinstance(expr.func, ast.Name) and expr.func.id in ("str", "Path"))
                or (isinstance(expr.func, ast.Attribute) and expr.func.attr == "fspath"))):
        expr = expr.args[0]
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        s = expr.value.replace("\\", "/")
        return s in ("bellek", "./bellek") or s.endswith("/bellek")
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Div):
        return _is_bellek_launcher_expr(expr.right, set())
    if isinstance(expr, ast.JoinedStr) and expr.values:
        last = expr.values[-1]
        if isinstance(last, ast.Constant) and isinstance(last.value, str):
            s = last.value.replace("\\", "/")
            return s.endswith("/bellek")
    if isinstance(expr, ast.Call):
        if isinstance(expr.func, ast.Attribute) and expr.func.attr == "with_name" and expr.args:
            return _is_bellek_launcher_expr(expr.args[0], set())
        if (isinstance(expr.func, ast.Attribute) and expr.func.attr == "join" and expr.args
                and _is_bellek_launcher_expr(expr.args[-1], set())):
            return True
    if isinstance(expr, ast.Name) and expr.id in launcher_vars:
        return True
    return False


def _direct_launcher_exec_in_tree(tree: ast.AST, rel: str) -> list[str]:
    out = []
    launcher_vars: set[str] = set()
    direct_cmd_vars: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if _is_bellek_launcher_expr(node.value, launcher_vars):
                launcher_vars.update(targets)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            if _is_bellek_launcher_expr(node.value, launcher_vars):
                launcher_vars.add(node.target.id)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if isinstance(node.value, (ast.List, ast.Tuple)) and node.value.elts:
                first = node.value.elts[0]
                if ((isinstance(first, ast.Starred) and isinstance(first.value, ast.Name)
                     and first.value.id in direct_cmd_vars)
                        or _is_bellek_launcher_expr(first, launcher_vars)):
                    direct_cmd_vars.update(targets)
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            if isinstance(node.value, (ast.List, ast.Tuple)) and node.value.elts:
                first = node.value.elts[0]
                if ((isinstance(first, ast.Starred) and isinstance(first.value, ast.Name)
                     and first.value.id in direct_cmd_vars)
                        or _is_bellek_launcher_expr(first, launcher_vars)):
                    direct_cmd_vars.add(node.target.id)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        is_sub = (
            (isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name)
             and f.value.id == "subprocess" and f.attr in ("run", "Popen", "check_output", "check_call", "call"))
            or (isinstance(f, ast.Name) and f.id in ("Popen", "check_output", "check_call"))
            or (isinstance(f, ast.Name) and f.id == "run" and any(
                _kw(node, k) is not None for k in ("capture_output", "stdout", "stdin")))
        )
        if not is_sub:
            continue
        cmd = node.args[0] if node.args else _kw(node, "args")
        if cmd is None:
            continue
        bad = False
        if isinstance(cmd, (ast.List, ast.Tuple)) and cmd.elts:
            first = cmd.elts[0]
            if isinstance(first, ast.Starred) and isinstance(first.value, ast.Name) and first.value.id in direct_cmd_vars:
                bad = True
            elif _is_bellek_launcher_expr(first, launcher_vars):
                bad = True
        elif isinstance(cmd, ast.Name) and (cmd.id in direct_cmd_vars or cmd.id in launcher_vars):
            bad = True
        elif _is_bellek_launcher_expr(cmd, launcher_vars):
            bad = True
        if bad:
            out.append(f"{rel}:{node.lineno} {ast.unparse(f)} uzantısız bellek başlatıcısını doğrudan çalıştırıyor")
    return out


def direct_launcher_exec_violations() -> list[str]:
    out = []
    for p in sorted(PKG.rglob("*.py")):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        rel = p.relative_to(PKG.parent).as_posix()
        out.extend(_direct_launcher_exec_in_tree(tree, rel))
    return out


class TextWritesAreBinarySafe(unittest.TestCase):
    def test_no_platform_newline_translation_in_writes(self):
        v = violations()
        self.assertEqual(v, [], "Windows'ta LF→CRLF çevirisi yapacak yazımlar:\n" + "\n".join(v))

    def test_subprocess_text_calls_specify_encoding(self):
        v = subprocess_encoding_violations()
        self.assertEqual(v, [], "encoding= olmadan metin kipli alt süreç çağrıları:\n" + "\n".join(v))

    def test_text_io_calls_specify_encoding(self):
        v = text_io_encoding_violations()
        self.assertEqual(v, [], "encoding= olmadan metin dosya G/Ç çağrıları:\n" + "\n".join(v))

    def test_relative_paths_use_as_posix(self):
        v = relative_path_str_violations()
        self.assertEqual(v, [], "Windows'ta ters eğik çizgi üretecek göreli yol biçimlemeleri:\n" + "\n".join(v))

    def test_no_direct_launcher_exec_in_product(self):
        v = direct_launcher_exec_violations()
        self.assertEqual(v, [], "Windows'ta WinError 193 verecek doğrudan başlatıcı çağrıları:\n" + "\n".join(v))
        bad_src = (
            'import subprocess, sys\n'
            'subprocess.run([str(vault / "bellek"), "card"])\n'
            'lp = motor / "bin" / "bellek"\n'
            'cmd = [str(lp), "hook"]\n'
            'subprocess.Popen(cmd)\n'
            'subprocess.run([sys.executable, str(lp), "card"])\n'
        )
        found = _direct_launcher_exec_in_tree(ast.parse(bad_src), "ornek.py")
        self.assertEqual(len(found), 2, found)


class CrlfIsTamper(VaultCase):
    def test_doctor_sees_crlf_rewrite_like_the_index(self):
        (r,) = self.w(draft("Kahve sabah içilir."))
        self.assertEqual(r.status, "written", r.reason)
        p = self.root / r.path
        p.write_bytes(p.read_bytes().replace(b"\n", b"\r\n"))
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["tampered"], [r.path], "CRLF'ye çevrilmiş not doctor'da da tahrifat sayılmalı")


class WindowsRemotePaths(unittest.TestCase):
    """Windows'ta yerel uzak depo yolu `C:\\...`, `C:/...`, `\\\\sunucu\\pay` ya da `.\\` biçimindedir; yalnız
    POSIX yolları kabul edildiği için otosenkron testlerinin çoğu Windows'ta `desteklenmeyen uzak adres` veriyordu."""

    def test_windows_local_paths_accepted_only_on_windows(self):
        from bellek import senkron
        for url in ("C:\\Users\\u\\yedek.git", "C:/Users/u/yedek.git", "\\\\nas\\pay\\yedek.git", ".\\yedek",
                    "..\\yedek"):
            self.assertTrue(senkron.url_ok(url, nt=True), url)
            self.assertFalse(senkron.url_ok(url, nt=False), url)
        for url in ("ext::sh -c pwn", "fd::3", "C:", "CC:\\x", "\\\\", "C:x"):
            self.assertFalse(senkron.url_ok(url, nt=True), url)
            self.assertFalse(senkron.url_ok(url, nt=False), url)
        for url in ("https://example.com/a.git", "/srv/a.git", "git@example.com:a/b.git", "./a"):
            self.assertTrue(senkron.url_ok(url, nt=False), url)
            self.assertTrue(senkron.url_ok(url, nt=True), url)


class WindowsRemoteIsLocal(unittest.TestCase):
    def test_windows_path_remote_is_local_only_on_windows(self):
        # `C:\\x` scp biçimine (host:yol) benzer; Windows'ta yerel yoldur ve gizlilik denetimi "yerel" demeli
        # (yoksa gönderim "private doğrulanamadı" diye engelleniyordu: 14 otosenkron/senkron testi).
        from bellek import senkron
        for url in ("C:\\Users\\u\\r.git", "C:/Users/u/r.git", "\\\\nas\\pay\\r.git"):
            self.assertFalse(senkron.is_network_url(url, nt=True), url)
        self.assertTrue(senkron.is_network_url("C:\\Users\\u\\r.git", nt=False), "POSIX'te git onu ssh sayar")
        self.assertTrue(senkron.is_network_url("git@example.com:a/b.git", nt=True))
        self.assertTrue(senkron.is_network_url("https://example.com/a.git", nt=True))


class FakeHomeAlsoOnWindows(unittest.TestCase):
    def test_fake_home_sets_userprofile(self):
        # Windows'ta Path.home()/expanduser HOME'a değil USERPROFILE'a bakar: yalnız HOME veren test orada GERÇEK
        # kullanıcı profiline yazar ya da "Could not determine home directory" ile düşer.
        bad = []
        for p in sorted(Path(__file__).parent.glob("test_*.py")):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if '"HOME": str(' in line and '"USERPROFILE"' not in line:
                    bad.append(f"{p.name}:{n}")
        self.assertEqual(bad, [])


class Utf8SubprocessIo(VaultCase):
    TURKISH = "Şehirdeki yağmur ışığı dağıttı."

    def _cp1252_env(self) -> dict[str, str]:
        return {
            **CLEAN_ENV,
            "BELLEK_VAULT": str(self.root),
            "PYTHONIOENCODING": "cp1252",
            "PYTHONUTF8": "0",
            "PYTHONPATH": str(REPO),
        }

    def test_cli_outputs_utf8_under_cp1252(self):
        (r,) = self.w(draft(self.TURKISH))
        self.assertEqual(r.status, "written", r.reason)
        env = self._cp1252_env()
        for cmd in (
            [sys.executable, str(BIN), "show", r.id, "--vault", str(self.root)],
            [sys.executable, str(BIN), "recall", "yağmur ışığı", "--vault", str(self.root)],
        ):
            proc = subprocess.run(cmd, capture_output=True, env=env, stdin=subprocess.DEVNULL, timeout=60)
            self.assertEqual(proc.returncode, 0, f"{cmd[2]}: {proc.stderr.decode('utf-8', 'replace')}")
            text = proc.stdout.decode("utf-8")
            self.assertIn(self.TURKISH, text, cmd[2])

    def test_hook_handles_utf8_stdin_and_stdout_under_cp1252(self):
        (r,) = self.w(draft(self.TURKISH))
        self.assertEqual(r.status, "written", r.reason)
        env = self._cp1252_env()
        for i, cmd in enumerate((
            [sys.executable, str(BIN), "hook", "--host", "claude", "--vault", str(self.root)],
            [sys.executable, "-m", "bellek.hosts.hook", "--host", "claude", "--vault", str(self.root)],
        )):
            payload = json.dumps({
                "hook_event_name": "UserPromptSubmit",
                "session_id": f"utf8-cp1252-test-{i}",
                "prompt": "Şehirdeki yağmur ışığı nasıldı?",
                "cwd": str(self.root),
            }, ensure_ascii=False).encode("utf-8")
            proc = subprocess.run(cmd, input=payload, capture_output=True, env=env, timeout=60)
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
            self.assertEqual(proc.stderr, b"", proc.stderr.decode("utf-8", "replace"))
            out = json.loads(proc.stdout.decode("utf-8"))
            ctx = (out.get("hookSpecificOutput") or {}).get("additionalContext", "")
            self.assertIn(self.TURKISH, ctx, f"{cmd}: {out}")


class FileUriPaths(unittest.TestCase):
    def test_file_uri_windows_and_posix_paths(self):
        self.assertEqual(hook.edit_targets({"uri": "file:///C:/Users/x/a.md"}), ["C:/Users/x/a.md"])
        self.assertEqual(hook.edit_targets({"uri": "file:///c:/Users/x/a.md"}), ["c:/Users/x/a.md"])
        self.assertEqual(hook.edit_targets({"uri": "file:///home/x/a.md"}), ["/home/x/a.md"])
        self.assertEqual(hook.edit_targets({"paths": ["file:///C:/Users/x/a.md", "file:///home/x/b.md"]}),
                         ["C:/Users/x/a.md", "/home/x/b.md"])
        self.assertEqual(hook.edit_targets({"edits": [{"Path": "file:///D:/repo/a.md"}]}), ["D:/repo/a.md"])
        self.assertEqual(hook.edit_targets({"uri": "file://localhost/C:/Users/x/a.md"}), ["C:/Users/x/a.md"])
        self.assertEqual(hook.edit_targets({"uri": "file://localhost/home/x/a.md"}), ["/home/x/a.md"])
        self.assertEqual(hook.edit_targets({"uri": "file:///C%3A/Users/x/a%20b.md"}), ["C:/Users/x/a b.md"])
        self.assertEqual(hook.edit_targets({"path": "file://C:/Users/x/a.md"}), ["C:/Users/x/a.md"])
        self.assertEqual(hook.edit_targets({"path": "/home/x/a.md"}), ["/home/x/a.md"])


class VektorUnsupportedPlatform(unittest.TestCase):
    """Vektör sunucusu UNIX soketi ister; Windows CPython'da `socket.AF_UNIX` yok (Win11'de ölçüldü). Orada vektör
    araması kapsam dışıdır: kurulum ~700 MB indirmeye başlamadan net nedenle reddedilir, arama sözcüksel kalır."""

    def test_unsupported_platform_is_off_and_install_refuses(self):
        import tempfile
        from unittest import mock

        from bellek import vektor
        with mock.patch.object(vektor, "supported", return_value=False), \
                mock.patch.object(vektor, "load_config", return_value={"enabled": True, "python": "x"}), \
                mock.patch("subprocess.run") as run:
            self.assertFalse(vektor.enabled())
            res = vektor.install(Path(tempfile.gettempdir()), quiet=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["stage"], "platform")
        run.assert_not_called()

    def test_supported_follows_af_unix_or_windows_tcp(self):
        """POSIX'te UNIX soketi şart; Windows'ta (0.57.0) yerel TCP ile her zaman desteklenir."""
        import socket
        from unittest import mock

        from bellek import vektor
        with mock.patch.object(socket, "AF_UNIX", create=True):
            self.assertTrue(vektor.supported())
        with mock.patch.object(vektor, "socket") as s:
            del s.AF_UNIX
            self.assertEqual(vektor.supported(), os.name == "nt")
        with mock.patch.object(vektor.os, "name", "nt"):
            self.assertTrue(vektor.supported())
            self.assertTrue(vektor.tcp_mode())

    def test_temp_vault_check_handles_windows_separators(self):
        import ntpath
        import posixpath

        from bellek import vektor
        self.assertTrue(vektor._is_under("C:\\Users\\u\\AppData\\Local\\Temp\\x\\v", "C:\\Users\\u\\AppData\\Local\\Temp", ntpath))
        self.assertTrue(vektor._is_under("c:\\users\\U\\appdata\\local\\temp\\v", "C:\\Users\\u\\AppData\\Local\\Temp", ntpath))
        self.assertFalse(vektor._is_under("C:\\Users\\u\\TempX\\v", "C:\\Users\\u\\Temp", ntpath))
        self.assertTrue(vektor._is_under("/tmp/x", "/tmp", posixpath))
        self.assertFalse(vektor._is_under("/tmpx/a", "/tmp", posixpath))
        self.assertFalse(vektor._is_under("/home/u", "/", posixpath), "kök dizin geçici sayılmaz")


class WindowsChildEnvOsVars(unittest.TestCase):
    def test_hermetic_env_gets_only_os_vars(self):
        from tests import _with_os_vars
        src = {"SystemRoot": "C:\\Windows", "COMSPEC": "C:\\Windows\\system32\\cmd.exe", "PATH": "C:\\real",
               "USERPROFILE": "C:\\Users\\real"}
        out = _with_os_vars({"PATH": "C:\\fake", "HOME": "C:\\t"}, src)
        self.assertEqual(out["SystemRoot"], "C:\\Windows")
        self.assertEqual(out["PATH"], "C:\\fake", "PATH hermetik kalmalı")
        self.assertNotIn("USERPROFILE", out, "ev dizini sızmamalı")
        self.assertEqual(_with_os_vars({"SYSTEMROOT": "D:\\W"}, src)["SYSTEMROOT"], "D:\\W")
        self.assertNotIn("SystemRoot", _with_os_vars({"SYSTEMROOT": "D:\\W"}, src))
        self.assertIsNone(_with_os_vars(None, src), "env=None miras demektir, dokunulmaz")


class WindowsLauncher(VaultCase):
    """Windows'ta uzantısız `bellek` betiği çalıştırılamaz (WinError 193); yanına CRLF `bellek.cmd` yazılır."""

    def test_setup_writes_bellek_cmd_on_windows_portable_and_explicit_python(self):
        with mock.patch.object(sys, "platform", "win32"):
            done = install.setup(self.root, hosts=())
        cmd_lp = self.root / "bellek.cmd"
        self.assertTrue(cmd_lp.is_file(), "Windows'ta vault kökünde bellek.cmd üretilmeli")
        self.assertIn(str(cmd_lp), done)
        raw = cmd_lp.read_bytes()
        self.assertIn(b"\r\n", raw, "bellek.cmd CRLF satır sonu kullanmalı")
        self.assertEqual(raw.replace(b"\r\n", b"").count(b"\n"), 0, "çıplak LF olmamalı")
        text = raw.decode("utf-8")
        self.assertTrue(text.startswith("@echo off\r\n"), repr(text))
        self.assertIn('py -3 "%~dp0.bellek\\motor\\bin\\bellek" %*\r\n', text)
        self.assertEqual((self.root / "bellek").read_text(encoding="utf-8"), install.ROOT_LAUNCHER)

        custom_py = r"C:\Program Files\Python314\python.exe"
        with mock.patch.object(sys, "platform", "win32"):
            install.setup(self.root, hosts=(), python=custom_py)
        raw2 = cmd_lp.read_bytes()
        self.assertIn(b"\r\n", raw2)
        self.assertEqual(raw2.replace(b"\r\n", b"").count(b"\n"), 0)
        self.assertEqual(
            raw2.decode("utf-8"),
            f'@echo off\r\n"{custom_py}" "%~dp0.bellek\\motor\\bin\\bellek" %*\r\n',
        )

    def test_setup_does_not_write_bellek_cmd_on_posix(self):
        with mock.patch.object(sys, "platform", "linux"):
            done = install.setup(self.root, hosts=())
        self.assertFalse((self.root / "bellek.cmd").exists(), "Linux/macOS'ta bellek.cmd yazılmamalı")
        self.assertNotIn(str(self.root / "bellek.cmd"), done)
        self.assertEqual((self.root / "bellek").read_text(encoding="utf-8"), install.ROOT_LAUNCHER)

    def test_non_portable_launcher_quotes_sys_executable(self):
        with mock.patch.object(sys, "platform", "win32"):
            install.write_root_launcher(self.root, portable=False)
        raw = (self.root / "bellek.cmd").read_bytes()
        self.assertEqual(raw.replace(b"\r\n", b"").count(b"\n"), 0)
        self.assertEqual(
            raw.decode("utf-8"),
            f'@echo off\r\n"{sys.executable}" "%~dp0.bellek\\motor\\bin\\bellek" %*\r\n',
        )


class FakeCliHelper(VaultCase):
    def test_fake_cli_windows_is_npm_shaped_and_runnable(self):
        from bellek import _proc

        from . import helpers
        from .helpers import fake_cli
        bindir = self.tmp / "fb"
        touch = lambda b: (b / "node.exe").write_bytes(b"")  # noqa: E731 (gerçek başlatıcı yalnız Windows'ta)
        with mock.patch.object(sys, "platform", "win32"), mock.patch.object(helpers, "_win_fake_node", touch):
            cmd = fake_cli(bindir, "ornek", "echo uyari >&2\nexit 7\n")
            cmd2 = fake_cli(bindir, "claude", "", "import os, sys\nprint(os.path.basename(sys.argv[0]), sys.argv[1:])\n")
        self.assertEqual(cmd, bindir / "ornek.cmd")
        raw = cmd.read_bytes()
        self.assertEqual(raw.replace(b"\r\n", b"").count(b"\n"), 0, "CRLF")
        self.assertIn(b"%*", raw)
        # Ürün çözücüsü sahte sarmalayıcıyı gerçek npm CLI gibi `node.exe cli.js`'e çözer (cmd.exe'ye uğramaz).
        js = bindir / "node_modules" / "ornek" / "cli.js"
        self.assertEqual(_proc.safe_argv(str(cmd), ['" & x'], nt=True), [str(bindir / "node.exe"), str(js), '" & x'])
        r = subprocess.run([sys.executable, str(js)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((r.returncode, r.stderr.strip()), (7, "uyari"))
        r2 = subprocess.run([sys.executable, str(bindir / "node_modules" / "claude" / "cli.js"), "-p", "merhaba"],
                            capture_output=True, text=True, encoding="utf-8")
        self.assertEqual((r2.returncode, r2.stdout.strip()), (0, "claude ['-p', 'merhaba']"), "argv[0] tabanı CLI adı")

    def test_fake_cli_posix_writes_executable_sh_script(self):
        from .helpers import fake_cli
        bindir = self.tmp / "fb-posix"
        with mock.patch.object(sys, "platform", "linux"):
            p = fake_cli(bindir, "ornek", "exit 0\n")
        self.assertEqual(p, bindir / "ornek")
        self.assertEqual(p.read_bytes(), b"#!/bin/sh\nexit 0\n")
        if os.name != "nt":
            self.assertTrue(os.access(p, os.X_OK))


_NPM_SHIM = (
    "@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\nCALL :find_dp0\r\n\r\n"
    "IF EXIST \"%dp0%\\node.exe\" (\r\n  SET \"_prog=%dp0%\\node.exe\"\r\n) ELSE (\r\n  SET \"_prog=node\"\r\n"
    "  SET PATHEXT=%PATHEXT:;.JS;=;%\r\n)\r\n\r\nendLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "
    "\"%_prog%\"  \"%dp0%\\node_modules\\@scope\\cli\\cli.js\" %*\r\n")
_EXE_SHIM = "@ECHO off\r\n\"%~dp0\\node_modules\\x\\bin\\x.exe\"   %*\r\n"
_EVIL = '" & calc.exe & "'


class BatBadBut(unittest.TestCase):
    """Windows'ta `.cmd` sarmalayıcısı cmd.exe ile çalışır ve CPython argümanları cmd.exe için güvenli kaçırmaz
    (BatBadBut, CVE-2024-24576 sınıfı): kayıt/LLM metni `"&|<>%^!` ile komut çalıştırabilir. `safe_argv` npm
    sarmalayıcısını `node cli.js`'e (ya da gömülü .exe'ye) çözer; çözemezse güvensiz argümanı reddeder."""

    def setUp(self):
        import tempfile
        self.d = Path(tempfile.mkdtemp(prefix="bbb-"))
        self.addCleanup(__import__("shutil").rmtree, self.d, True)

    def _w(self, rel, text=""):
        p = self.d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
        return p

    def test_npm_shim_resolves_to_node_and_js(self):
        from bellek import _proc
        shim = self._w("claude.cmd", _NPM_SHIM)
        js = self._w("node_modules/@scope/cli/cli.js")
        node = self._w("node.exe")
        got = _proc.safe_argv(str(shim), ["-p", _EVIL], nt=True)
        self.assertEqual([Path(x) for x in got[:2]], [node, js])
        self.assertEqual(got[2:], ["-p", _EVIL])

    def test_npm_shim_without_local_node_uses_node_on_path(self):
        from bellek import _proc
        shim = self._w("claude.cmd", _NPM_SHIM)
        self._w("node_modules/@scope/cli/cli.js")
        with mock.patch("shutil.which", return_value="/x/node.exe"):
            got = _proc.safe_argv(str(shim), [_EVIL], nt=True)
        self.assertEqual(got[0], "/x/node.exe")

    def test_exe_shim(self):
        from bellek import _proc
        shim = self._w("x.CMD", _EXE_SHIM)
        exe = self._w("node_modules/x/bin/x.exe")
        got = _proc.safe_argv(str(shim), [_EVIL], nt=True)
        self.assertEqual((Path(got[0]), got[1:]), (exe, [_EVIL]))

    def test_unresolvable_cmd_refuses_unsafe_and_allows_plain_tokens(self):
        from bellek import _proc
        shim = self._w("tool.bat", "@echo off\r\nsomething %*\r\n")
        with self.assertRaises(_proc.UnsafeCmdArgs):
            _proc.safe_argv(str(shim), ["-p", _EVIL], nt=True)
        with self.assertRaises(_proc.UnsafeCmdArgs):
            _proc.safe_argv(str(shim), ["iki kelime"], nt=True)
        self.assertEqual(_proc.safe_argv(str(shim), ["session", "export", "ses_ABC-12"], nt=True),
                         [str(shim), "session", "export", "ses_ABC-12"])
        with self.assertRaises(_proc.UnsafeCmdArgs):  # js hedefi yoksa da çözülmüş sayılmaz
            _proc.safe_argv(str(self._w("c.cmd", _NPM_SHIM)), [_EVIL], nt=True)

    def test_posix_and_exe_passthrough(self):
        from bellek import _proc
        self.assertEqual(_proc.safe_argv("/usr/bin/claude", ["-p", _EVIL], nt=False), ["/usr/bin/claude", "-p", _EVIL])
        self.assertEqual(_proc.safe_argv("C:/x/claude.exe", ["-p", _EVIL], nt=True), ["C:/x/claude.exe", "-p", _EVIL])
        shim = self._w("claude.cmd", "@echo off\r\nx %*\r\n")
        self.assertEqual(_proc.safe_argv(str(shim), [_EVIL], nt=False), [str(shim), _EVIL], "POSIX'te dokunulmaz")

    def test_cli_command_builders_go_through_safe_argv(self):
        # Kayıt/görev/LLM metnini dış CLI'ye argv olarak geçen her kurucu, Windows'ta npm sarmalayıcısını çözer.
        from bellek import _proc, llm
        from bellek.hosts import devir
        shim = self._w("claude.cmd", _NPM_SHIM)
        js = self._w("node_modules/@scope/cli/cli.js")
        node = self._w("node.exe")
        real = _proc.safe_argv
        with mock.patch("shutil.which", return_value=str(shim)), \
                mock.patch.object(_proc, "safe_argv", side_effect=lambda e, a: real(e, a, nt=True)):
            for cmd in (llm._cli_command("claude", _EVIL),
                        devir.command("claude", _EVIL, model=None, mode="oku", resume=None)):
                self.assertEqual([Path(x) for x in cmd[:2]], [node, js], cmd)
                self.assertIn(_EVIL, cmd)


class ShellgateWindowsPaths(unittest.TestCase):
    """Claude Code Windows'ta Bash aracını Git Bash'te koşturur: bash anlamı doğrudur (tırnaksız `C:\\x` gerçekten
    `C:x` olur), ama Windows'ta `Path("/c/Users/x")` mutlak değildir ve cwd'ye eklenir; Git Bash'in `/c/...` biçimiyle
    vault'a yazım kapıdan görünmüyordu (fail-open)."""

    def test_win_word_maps_git_bash_forms(self):
        from bellek import shellgate as sg
        cwd = "C:\\Users\\u\\proj"
        self.assertEqual(sg._win_word("/c/Users/u/v/notes", cwd), "C:\\Users\\u\\v\\notes")
        self.assertEqual(sg._win_word("/D/x", cwd), "D:\\x")
        self.assertEqual(sg._win_word("/c", cwd), "C:\\")
        self.assertEqual(sg._win_word("C:/Users/u/v", cwd), "C:\\Users\\u\\v")
        self.assertEqual(sg._win_word("C:\\Users\\u\\v", cwd), "C:\\Users\\u\\v")
        self.assertEqual(sg._win_word("notes/a.md", cwd), "C:\\Users\\u\\proj\\notes\\a.md")
        self.assertEqual(sg._win_word("C:notes", cwd), "C:\\Users\\u\\proj\\notes", "sürücüye göreli, aynı sürücü")
        self.assertIsNone(sg._win_word("D:notes", cwd), "başka sürücünün cwd'si bilinmez")
        self.assertIsNone(sg._win_word("/tmp/x", cwd), "Git kurulumunun altı: vault olamaz")
        self.assertIsNone(sg._win_word("/usr/bin", cwd))
        self.assertIsNone(sg._win_word("notes/a", None), "cwd bilinmiyorsa göreli yol çözülmez")
        self.assertEqual(sg._win_word("//nas/pay/v", cwd), "\\\\nas\\pay\\v")

    def test_resolve_uses_windows_mapping_only_on_windows(self):
        from bellek import shellgate as sg
        if os.name != "nt":
            self.assertEqual(sg._resolve("/c/x", sg._Ctx(Path("/srv/p"))), Path("/c/x"), "POSIX'te dokunulmaz")
        with mock.patch.object(sg.os, "name", "nt"), mock.patch.object(sg, "Path", side_effect=lambda s: s):
            self.assertEqual(sg._resolve("/c/x", sg._Ctx("C:\\p")), "C:\\x")
            self.assertIsNone(sg._resolve("/tmp/x", sg._Ctx("C:\\p")))


class WindowsTestReadsUtf8(unittest.TestCase):
    def test_text_mode_without_encoding_gets_utf8(self):
        from tests import _utf8_text
        self.assertEqual(_utf8_text({"text": True})["encoding"], "utf-8")
        self.assertEqual(_utf8_text({"universal_newlines": True, "encoding": "cp1254"})["encoding"], "cp1254")
        self.assertNotIn("encoding", _utf8_text({"capture_output": True}), "bayt kipine dokunulmaz")


class TestsUseExplicitEncoding(unittest.TestCase):
    """Windows'ta kodlamasız `Path.write_text/read_text` ANSI kod sayfası (cp1252) kullanır: Türkçe karakter
    `UnicodeEncodeError` verir, `\\n` CRLF olur. Testler de ürün gibi UTF-8 ve LF yazmalı (Linux'ta fark yok)."""

    def test_no_text_io_without_encoding(self):
        import ast
        bad = []
        for p in sorted(Path(__file__).parent.glob("*.py")):
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                        and n.func.attr in ("write_text", "read_text")):
                    continue
                kws = {k.arg for k in n.keywords}
                if None in kws or n.func.attr == "read_text" and n.args or len(n.args) >= 2:
                    continue
                need = {"encoding", "newline"} if n.func.attr == "write_text" else {"encoding"}
                if not need <= kws:
                    bad.append(f"{p.name}:{n.lineno} {n.func.attr}")
        self.assertEqual(bad, [])


class HookCommandQuotesInterpreter(unittest.TestCase):
    """Kanca komutu yorumlayıcı yolunu tırnaklar: Windows'ta `C:\\Program Files\\Python314\\python.exe` (varsayılan
    kurulum) tırnaksız kalınca kabuk `C:\\Program` diye böler ve kanca hiç çalışmaz (Win11'de ölçüldü)."""

    def test_interpreter_with_spaces_is_quoted(self):
        from bellek.hosts import install
        for py in ("C:\\Program Files\\Python314\\python.exe", "/opt/my python/bin/python3"):
            for host, portable, gb in (("agy", False, True), ("claude", False, False), ("codex", False, True)):
                c = install._cmd(host, Path("/v"), portable, py, global_bridge=gb)
                self.assertTrue(c.startswith(f'"{py}" '), c)

    def test_plain_interpreter_unchanged(self):
        from bellek.hosts import install
        self.assertTrue(install._cmd("agy", Path("/v"), False, "/usr/bin/python3").startswith('/usr/bin/python3 "'))
        self.assertTrue(install._cmd("agy", Path("/v"), True, "py -3").startswith('py -3 -c "'), "çok sözcüklü önek")


class SessionPruneOnWindows(VaultCase):
    """Windows açık dosyayı silmez: kilit tutulurken `.lock` silinemiyor ve oturum hiç temizlenmiyordu (Win11'de
    ölçüldü: dosyalar birikir). Durum dosyası kilit altında silinir, kilit dosyası kilit bırakılınca."""

    def test_prune_removes_lock_after_release_when_open_files_cannot_be_deleted(self):
        import contextlib

        from bellek import session
        from bellek.hosts import hook

        from .helpers import NOW
        hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "eski",
                                          "prompt": "x y z"}, None, NOW)
        key = session.session_key("eski")
        d = self.root / ".index" / "sessions"
        held, real_locked, real_unlink = set(), session.locked, Path.unlink

        @contextlib.contextmanager
        def spy(*a, **kw):
            with real_locked(*a, **kw) as lk:
                held.add(str(lk.path))
                try:
                    yield lk
                finally:
                    held.discard(str(lk.path))

        def unlink(self, missing_ok=False):
            if str(self) in held:
                raise PermissionError(13, "The process cannot access the file because it is being used")
            return real_unlink(self, missing_ok=missing_ok)

        with mock.patch.object(session, "locked", spy), mock.patch.object(Path, "unlink", unlink), \
                mock.patch.object(session, "_OPEN_FILES_UNDELETABLE", True):
            gone = session.prune(self.root, cutoff=4102444800.0)  # 2100: hepsi eski
        self.assertEqual(gone, [key])
        self.assertEqual(sorted(p.name for p in d.iterdir()), [])


class SkillscanWindowsAbsolutePaths(unittest.TestCase):
    """OpenCode `skills` dizisindeki mutlak Windows yolu (`C:\\Users\\u\\skills`) okunmalı; önceden yalnız `/` ile
    başlayan yollar mutlak sayılıyordu (Win11'de ölçüldü)."""

    def test_absolute_detection_per_platform(self):
        import ntpath
        import posixpath

        from bellek import skillscan
        for g in ("C:\\Users\\u\\skills", "C:/Users/u/skills", "\\\\nas\\pay\\skills", "~/x", "~\\x"):
            self.assertTrue(skillscan._mutlak(g, ntpath), g)
        for g in ("./goreli", "goreli", "https://ornek/x/", "C:goreli"):
            self.assertFalse(skillscan._mutlak(g, ntpath), g)
        for g in ("/abs", "~/x"):
            self.assertTrue(skillscan._mutlak(g, posixpath), g)
        for g in ("./goreli", "C:\\Users\\a", "~\\x", "https://ornek/x/"):
            self.assertFalse(skillscan._mutlak(g, posixpath), g)


class VektorRequestUnsupportedPlatform(VaultCase):
    """Windows'ta `socket.AF_UNIX` yok: `vektor durum`/`kapat` `request` içinde AttributeError ile çöküyordu
    (Win11'de ölçüldü, H-kaydı). Desteklenmeyen platformda istek atılmaz; durum bunu söyler."""

    def test_request_returns_none_and_durum_explains(self):
        import contextlib
        import io
        import types

        from bellek import cli, vektor
        nosock = types.SimpleNamespace(SOCK_STREAM=1, socket=lambda *a, **k: (_ for _ in ()).throw(AssertionError))
        with mock.patch.object(vektor, "socket", nosock), mock.patch.object(vektor, "supported", return_value=False), \
                mock.patch.object(vektor, "load_config", return_value={"enabled": True, "python": "/x"}):
            self.assertIsNone(vektor.request(self.root, {"op": "stat"}, 0.5))
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = cli.main(["vektor", "durum", "--vault", str(self.root)])
        self.assertEqual(rc, 0)
        self.assertIn("bu platformda desteklenmiyor", buf.getvalue())

    def test_socket_path_without_getuid(self):
        """Windows'ta `os.getuid` yok: `socket_path` (ve onu yazdıran `vektor durum`) AttributeError ile çöküyordu."""
        import contextlib
        import io

        from bellek import cli, vektor
        saved = getattr(os, "getuid", None)  # Windows'ta zaten yok
        if saved is not None:
            del os.getuid
        try:
            with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": ""}), \
                    mock.patch.object(vektor, "supported", return_value=False), \
                    mock.patch.object(vektor, "load_config", return_value={"enabled": True, "python": "/x"}):
                sp = vektor.socket_path(self.root)
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    rc = cli.main(["vektor", "durum", "--vault", str(self.root)])
        finally:
            if saved is not None:
                os.getuid = saved
        self.assertEqual(sp.parent, Path(tempfile.gettempdir()) / "bellek")
        self.assertEqual(rc, 0)


class ProcessTreeKill(unittest.TestCase):
    """Zaman aşımında bütün süreç ağacı öldürülür. Windows'ta `proc.kill()` yalnız doğrudan çocuğu öldürüyordu:
    torunlar (node, MCP sunucuları) boruları açık tutar ve ardından gelen `communicate()` süresiz bekler."""

    def test_windows_timeout_kills_tree_with_absolute_taskkill(self):
        import time

        from bellek import _proc
        seen = []
        real_run = subprocess.run

        def fake_run(argv, *a, **kw):
            if argv and str(argv[0]).lower().endswith("taskkill.exe"):
                seen.append(list(argv))
                os.kill(int(argv[-1]), 9)  # Linux'ta ağaç öldürmeyi taklit et
                return subprocess.CompletedProcess(argv, 0)
            return real_run(argv, *a, **kw)

        with mock.patch.object(_proc, "_NT", True), mock.patch.object(_proc.subprocess, "run", fake_run), \
                mock.patch.dict(os.environ, {"SystemRoot": "C:\\Windows"}):
            t0 = time.monotonic()
            with self.assertRaises(subprocess.TimeoutExpired):
                _proc.run_group([sys.executable, "-c", "import time; time.sleep(30)"], Path.cwd(), None, 0.5)
        self.assertLess(time.monotonic() - t0, 10)
        self.assertEqual(len(seen), 1)
        self.assertEqual(seen[0][1:4], ["/F", "/T", "/PID"])
        self.assertEqual(str(PureWindowsPath(seen[0][0])).lower(), "c:\\windows\\system32\\taskkill.exe")

    def test_posix_timeout_kills_group_including_grandchild(self):
        if os.name == "nt":
            self.skipTest("POSIX süreç grubu")
        import time

        from bellek import _proc
        t0 = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            _proc.run_group(["sh", "-c", "sleep 30 & sleep 30"], Path.cwd(), None, 0.5)
        self.assertLess(time.monotonic() - t0, 10, "torun boruyu tutmamalı")

    def test_callers_share_run_group(self):
        from bellek import _proc, llm
        from bellek.hosts import devir
        self.assertIs(devir._run_group, _proc.run_group)
        self.assertIs(llm._run_cli_proc, _proc.run_group)


class WindowsAppendIsSerialized(VaultCase):
    """Windows CRT'de `O_APPEND` atomik değildir (önce sona git, sonra yaz): eşzamanlı iki ekleme birbirinin
    üzerine yazar; Win11'de 8 paralel yazmada bir `lock_conflict` sayacı kayboldu. Windows'ta ekleme kısa bir
    bekleyen kilit altında yapılır; Linux'ta `O_APPEND` atomiktir, kilit alınmaz."""

    def _spy(self, nt):
        from bellek import audit, locking
        events = []
        real_write = os.write

        class Spy:
            def __init__(self, path, timeout=None):
                self.path = Path(path)
                events.append(("init", self.path.relative_to(self.root).as_posix(), timeout))

            def __enter__(self):
                events.append(("enter",))
                return self

            def __exit__(self, *a):
                events.append(("exit",))

        Spy.root = self.root

        def w(fd, data):
            events.append(("write",))
            return real_write(fd, data)

        with mock.patch.object(audit, "_NT", nt), mock.patch.object(locking, "WaitLock", Spy), \
                mock.patch.object(audit.os, "write", w):
            audit.count(self.root, "2026-12-04T00:00:00Z", "lock_conflict")
        return events

    def test_windows_append_under_lock(self):
        ev = self._spy(True)
        self.assertEqual(ev, [("init", ".locks/append.lock", 5.0), ("enter",), ("write",), ("exit",)])

    def test_posix_append_without_lock(self):
        self.assertEqual(self._spy(False), [("write",)])


class WindowsAppDataConfigGate(VaultCase):
    """Karar kapısı Windows'ta uygulama ayarlarını `%APPDATA%` (Roaming) ve `%LOCALAPPDATA%` altında da tanır;
    önbellek/geçici klasörler ve uzantısız ikili dosyalar sayılmaz. Linux'ta ~/AppData kuralı uygulanmaz."""

    def _is(self, rel, nt=True):
        from bellek import karar
        home = self.tmp / "home"
        p = home.joinpath(*rel.split("/"))
        with mock.patch.object(karar, "_NT", nt), mock.patch.dict(os.environ, {"HOME": str(home), "USERPROFILE": str(home)}):
            return karar.is_config(self.root, str(p))

    def test_appdata_settings_are_config(self):
        self.assertTrue(self._is("AppData/Roaming/Code/User/settings.json"))
        self.assertTrue(self._is("AppData/Local/nvim/init.lua"))
        self.assertTrue(self._is("appdata/roaming/opencode/opencode.jsonc"))  # NTFS harf duyarsız
        self.assertTrue(self._is("AppData/Local/Packages/Microsoft.WindowsTerminal_8wekyb3d8bbwe/LocalState/settings.json"))

    def test_appdata_noise_is_not_config(self):
        self.assertFalse(self._is("AppData/Roaming/Code/Cache/data_0"))
        self.assertFalse(self._is("AppData/Local/Temp/x/settings.json"))
        self.assertFalse(self._is("AppData/Roaming/Code/CachedData/x/state.json"))
        self.assertFalse(self._is("AppData/Local/Google/Chrome/User Data/Default/Preferences"))
        self.assertFalse(self._is("Documents/settings.json"))

    def test_linux_ignores_appdata(self):
        self.assertFalse(self._is("AppData/Roaming/Code/User/settings.json", nt=False))


class RmtreeReadOnlyOnWindows(unittest.TestCase):
    """Windows'ta salt okunur dosya silinemez; git nesne dosyaları (`.git/objects/..`) salt okunurdur. `shutil.rmtree`
    bunları bırakıyordu (kanarya açımı, test geçici kökü Win11'de ölçüldü). `_io.rmtree` Windows'ta salt okunur
    bitini kaldırıp yeniden dener; Linux'ta davranış aynıdır."""

    def test_handler_clears_readonly_and_retries_on_windows(self):
        import stat

        from bellek import _io
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        f = d / "obj"
        f.write_bytes(b"x")
        f.chmod(stat.S_IREAD)
        calls = []

        def flaky_unlink(p):
            calls.append(p)
            if os.stat(p).st_mode & stat.S_IWRITE == 0:
                raise PermissionError(13, "Access is denied", str(p))
            os.unlink(p)

        with mock.patch.object(_io, "_NT", True):
            _io._rm_readonly(flaky_unlink, str(f), PermissionError(13, "x"))
        self.assertFalse(f.exists())
        with mock.patch.object(_io, "_NT", False), self.assertRaises(PermissionError):
            _io._rm_readonly(flaky_unlink, str(d / "yok"), PermissionError(13, "x"))

    def test_rmtree_removes_tree_and_honours_ignore_errors(self):
        from bellek import _io
        d = Path(tempfile.mkdtemp())
        (d / "a" / "b").mkdir(parents=True)
        (d / "a" / "b" / "c").write_bytes(b"x")
        _io.rmtree(d)
        self.assertFalse(d.exists())
        _io.rmtree(d, ignore_errors=True)
        with self.assertRaises(FileNotFoundError):
            _io.rmtree(d)

    def test_product_uses_io_rmtree(self):
        bad = []
        for p in sorted((REPO / "bellek").rglob("*.py")):
            if p.name == "_io.py":
                continue
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if "shutil.rmtree(" in line:
                    bad.append(f"{p.relative_to(REPO).as_posix()}:{n}")
        self.assertEqual(bad, [], "ürün kodu _io.rmtree kullanır (Windows'ta salt okunur git nesneleri)")


class ShellgateExeSuffix(VaultCase):
    """Git Bash'te `rm.exe`, `/usr/bin/RM.EXE`, `bash.exe -c` aynı komutlardır (NTFS harf duyarsız, `.exe` örtük).
    Kapı komut adını `Path(x).name` ile karşılaştırıyordu: Windows'ta `rm.exe -rf notes` vault yazması sayılmıyordu."""

    def t(self, cmd, nt=True):
        from bellek import shellgate
        with mock.patch.object(shellgate, "_NT", nt):
            return shellgate.write_targets(cmd, str(self.root), self.root)

    def test_exe_suffix_and_case_on_windows(self):
        for cmd, rel in (("rm.exe -rf notes", "notes"), ("RM.EXE notes/a.md", "notes/a.md"),
                         ("/usr/bin/rm.exe -f notes/a.md", "notes/a.md"), ("bash.exe -c 'rm notes/a.md'", "notes/a.md"),
                         ("sed.exe -i s/a/b/ notes/a.md", "notes/a.md"), ("env.exe rm notes/a.md", "notes/a.md"),
                         ("cp.exe x notes/a.md", "notes/a.md")):
            self.assertIn(str(self.root / rel), self.t(cmd), cmd)

    def test_linux_names_unchanged(self):
        """Linux'ta `RM` ve `rm.exe` başka programlardır: kapının ad eşlemesi değişmez."""
        self.assertIn(str(self.root / "notes/a.md"), self.t("rm notes/a.md", nt=False))
        from bellek import shellgate
        with mock.patch.object(shellgate, "_NT", False):
            self.assertEqual(shellgate._cmd("/usr/bin/RM.EXE"), "RM.EXE")
            self.assertEqual(shellgate._cmd("rm.exe"), "rm.exe")


class WindowsLauncherEncoding(unittest.TestCase):
    """`bellek.cmd` cmd.exe'nin okuduğu toplu iş dosyasıdır: `%` değişken açılımıdır (`%%` yazılmalı) ve baytlar
    konsolun OEM kod sayfasıyla (Türkçe Windows: 857) çözülür. `--python` yolunda `%` ya da `ü` varsa
    başlatıcı yanlış yolu çağırıyordu (UTF-8 yazılıyordu)."""

    def test_default_unchanged(self):
        from bellek.hosts import install
        self.assertEqual(install._windows_launcher_bytes(),
                         b'@echo off\r\npy -3 "%~dp0.bellek\\motor\\bin\\bellek" %*\r\n')

    def test_percent_is_doubled(self):
        from bellek.hosts import install
        b = install._windows_launcher_bytes(python="C:\\yuzde%100\\python.exe")
        self.assertIn(b'"C:\\yuzde%%100\\python.exe" "%~dp0', b)

    def test_non_ascii_uses_oem_codepage(self):
        from bellek.hosts import install
        with mock.patch.object(install, "_oem_codepage", return_value="cp857"):
            b = install._windows_launcher_bytes(python="C:\\Users\\Kullanıcı\\py\\python.exe")
        self.assertIn("Kullanıcı".encode("cp857"), b)
        self.assertNotIn("Kullanıcı".encode("utf-8"), b)

    def test_unencodable_path_fails_clearly(self):
        from bellek.hosts import install
        with mock.patch.object(install, "_oem_codepage", return_value="cp857"), \
                self.assertRaisesRegex(ValueError, "kod sayfası"):
            install._windows_launcher_bytes(python="C:\\用户\\python.exe")


class SocketPathLimit(unittest.TestCase):
    """UNIX soket yolu sınırı: Linux 108, macOS 104 bayt (NUL dahil). Uzun bir XDG_RUNTIME_DIR'de `bind` 'AF_UNIX path
    too long' ile düşüyordu; sınırı aşan yol kısa `/tmp/bellek-<uid>` dizinine iner."""

    def _sp(self, run_dir, platform):
        from bellek import vektor
        with mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(run_dir)}), mock.patch.object(vektor.sys, "platform", platform):
            return vektor.socket_path(Path("/v"))

    def test_long_runtime_dir_falls_back(self):
        if not hasattr(os, "getuid"):
            self.skipTest("POSIX")
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        mid = d / ("x" * max(1, 70 - len(str(d))))  # yol ≈ 70 + 1 + 37 = 108 bayt: macOS'ta aşar, Linux'ta sığar mı bakılır
        mid.mkdir(mode=0o700)  # gerçek XDG_RUNTIME_DIR 0700; başkasına açık dizin soket için kullanılmaz
        mac = self._sp(mid, "darwin")
        self.assertLessEqual(len(os.fsencode(str(mac))), 103)
        self.assertEqual(mac.parent, Path("/tmp") / f"bellek-{os.getuid()}")
        short = self._sp(d, "darwin")
        self.assertEqual(short.parent, d)
        lin = self._sp(mid, "linux")
        if len(os.fsencode(str(mid / "bellek-vektor-0123456789abcdef.sock"))) <= 107:
            self.assertEqual(lin.parent, mid)


class OpenCodePluginPythonOnWindows(unittest.TestCase):
    """Taşınabilir OpenCode eklentisi yorumlayıcıyı `"python3"` sabitine düşürüyordu: Windows'ta python.org kurulumu
    `python3.exe` vermez (yoksa Microsoft Store yer tutucusu açılır), kancalar hiç çalışmazdı. Varsayılan, kanca komutuyla
    aynı `DEFAULT_PY` seçimidir (Windows: `py`)."""

    def test_portable_plugin_uses_default_py(self):
        from bellek.hosts import install
        with mock.patch.object(install, "DEFAULT_PY", "py -3"):
            src = install._opencode_plugin(None, True)
        self.assertIn('const PYTHON = process.env.BELLEK_PYTHON || "py"', src)
        with mock.patch.object(install, "DEFAULT_PY", "python3"):
            self.assertIn('process.env.BELLEK_PYTHON || "python3"', install._opencode_plugin(None, True))


class RootLauncherOnGitBash(unittest.TestCase):
    """Vault kökü `./bellek` sh betiği `exec python3` yapıyordu: Windows Git Bash'te (Claude Code'un kabuğu) `python3`
    yoktur, ajan `./bellek write` ile hiç kayıt yazamazdı. MINGW/MSYS/CYGWIN'de `py -3`, başka yerde `python3`."""

    def _run(self, uname):
        if os.name == "nt":
            self.skipTest("sh betiği POSIX'te taklitle sınanır")
        from bellek.hosts import install
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        b = d / "bin"
        b.mkdir()
        for name, body in (("uname", f'echo {uname}'), ("py", 'echo "py $*"'), ("python3", 'echo "python3 $*"')):
            (b / name).write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8", newline="")
            (b / name).chmod(0o755)
        v = d / "v"
        v.mkdir()
        lp = v / "bellek"
        lp.write_text(install.ROOT_LAUNCHER, encoding="utf-8", newline="")
        lp.chmod(0o755)
        r = subprocess.run(["/bin/sh", str(lp), "write", "x y"], capture_output=True, text=True,
                           env={**CLEAN_ENV, "PATH": f"{b}:/usr/bin:/bin"})
        return r.stdout.strip()

    def test_git_bash_uses_py_launcher(self):
        out = self._run("MINGW64_NT-10.0-26100")
        self.assertTrue(out.startswith("py -3 "), out)
        self.assertTrue(out.endswith("/.bellek/motor/bin/bellek write x y"), out)
        self.assertTrue(self._run("MSYS_NT-10.0").startswith("py -3 "))

    def test_posix_uses_python3(self):
        out = self._run("Linux")
        self.assertTrue(out.startswith("python3 ") and out.endswith("bellek write x y"), out)
        self.assertTrue(self._run("Darwin").startswith("python3 "))


class RefreshRewritesRootLauncher(unittest.TestCase):
    """`bellek update` host dosyalarını tazeliyor ama vault kökü `./bellek`'i bırakıyordu: 0.55.0'ın Git Bash düzeltmesi
    güncellenen (Linux'tan senkronlanan) vault'lara hiç ulaşmazdı. Tazeleme bizim başlatıcımızı yeniler; kullanıcının
    kendi `bellek` dosyasına ve olmayan başlatıcıya dokunmaz."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_old_launcher_refreshed(self):
        from bellek.hosts import install
        old = '#!/bin/sh\n# bellek kısayolu: vault kökünden `./bellek <komut>` (gömülü motoru çağırır)\nexec python3 x\n'
        (self.root / "bellek").write_text(old, encoding="utf-8", newline="")
        done = install.refresh_hosts(self.root, [])
        self.assertEqual((self.root / "bellek").read_text(encoding="utf-8"), install.ROOT_LAUNCHER)
        self.assertIn(str((self.root / "bellek").resolve()), done)
        self.assertEqual(install.refresh_hosts(self.root, []), [], "değişmeyen başlatıcı raporlanmaz")

    def test_foreign_or_missing_launcher_untouched(self):
        from bellek.hosts import install
        install.refresh_hosts(self.root, [])
        self.assertFalse((self.root / "bellek").exists())
        (self.root / "bellek").write_text("#!/bin/sh\necho benim\n", encoding="utf-8", newline="")
        install.refresh_hosts(self.root, [])
        self.assertEqual((self.root / "bellek").read_text(encoding="utf-8"), "#!/bin/sh\necho benim\n")
