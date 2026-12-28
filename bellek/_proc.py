"""Çapraz platform alt süreç yardımcıları (ağsız, bağımlılıksız).

Windows'ta npm, CLI'leri `.cmd` sarmalayıcısı olarak kurar (claude.cmd, opencode.cmd). CreateProcess bir `.cmd`'yi
cmd.exe ile çalıştırır ve CPython argümanları cmd.exe için güvenli kaçırmaz (BatBadBut, CVE-2024-24576 sınıfı):
`"`, `&`, `|`, `<`, `>`, `^`, `%`, `!` ya da satır sonu taşıyan bir argüman (kayıt metni, LLM istemi) komut
çalıştırabilir. `safe_argv` npm sarmalayıcısını doğrudan `node <betik.js>` (ya da gömülü `.exe`) çağrısına çözer;
çözemezse yalnız düz belirteçlere izin verir, gerisini `UnsafeCmdArgs` ile reddeder. POSIX'te ve `.exe`'de argv
olduğu gibi kalır.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
from pathlib import Path, PureWindowsPath


class UnsafeCmdArgs(ValueError):
    """Argüman `.cmd`/`.bat` sarmalayıcısına güvenle geçirilemez."""


_SAFE_TOKEN = re.compile(r"^[A-Za-z0-9_.:/\\=@+,-]*\Z")
# Sarmalayıcının hedefi: %dp0% / %~dp0 ile başlayan tırnaklı .js/.mjs/.cjs/.exe yolu; ardından %* gelir.
_TARGET = re.compile(r'"%~?dp0%?\\?([^"%]+?\.(?:js|mjs|cjs|exe))"(?=[^\r\n]*%\*)', re.I)


def agy_girisli(env: dict) -> bool | None:
    """`agy login --status` bu ortamda ne diyor? Kota harcamaz, tarayıcı açmaz (~0,3 sn). None: ölçülemedi."""
    exe = shutil.which("agy", path=env.get("PATH"))
    if not exe:
        return None
    try:
        p = subprocess.run(safe_argv(exe, ["login", "--status"]), env=env, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=20)
    except (OSError, UnsafeCmdArgs, subprocess.SubprocessError):
        return None
    if p.returncode == 0:
        return True
    return False if "not signed in" in (p.stdout + p.stderr).lower() else None


def agy_ortami(env: dict) -> dict:
    """agy, SSH'de açılan girişi kendi dosyasında tutar ama o dosyaya yalnız SSH ortamı görünce bakar; cron'dan açılan iş
    masaüstü anahtarlığını arayıp "giriş yok" der. Masaüstü yokken ve o dosya varken ortam SSH gibi bildirilir.
    Dosyanın varlığı yetmez: anahtarlıkla girişli cihazda da durur, SSH bildirilince agy anahtarlığa hiç bakmaz (servis
    altında masaüstü değişkeni yoktur). Bu yüzden ortam olduğu gibi girişliyse dokunulmaz."""
    if os.name == "nt" or any(env.get(k) for k in ("DISPLAY", "WAYLAND_DISPLAY", "SSH_TTY", "SSH_CLIENT")):
        return env
    try:
        var = (Path(env.get("HOME") or Path.home()) / ".gemini/antigravity-cli/antigravity-oauth-token-unified").stat().st_size > 0
    except OSError:
        return env
    return {**env, "SSH_TTY": "bellek"} if var and not agy_girisli(env) else env


def _shim_target(shim: str) -> list[str] | None:
    """npm cmd-shim'ini [node, betik] ya da [exe] olarak çözer; çözülemezse None."""
    try:
        with open(shim, encoding="utf-8", errors="replace") as f:
            text = f.read(65536)
    except OSError:
        return None
    hits = _TARGET.findall(text)
    if not hits:
        return None
    base = os.path.dirname(shim)
    target = os.path.join(base, *PureWindowsPath(hits[-1]).parts)
    if not os.path.isfile(target):
        return None
    if target.lower().endswith(".exe"):
        return [target]
    node = os.path.join(base, "node.exe")
    if not os.path.isfile(node):
        node = shutil.which("node") or ""
    return [node, target] if node else None


def safe_argv(exe: str, args: list[str], *, nt: bool | None = None) -> list[str]:
    """`[exe, *args]`'ı Windows `.cmd`/`.bat` sarmalayıcısında cmd.exe'ye uğramadan çalışacak biçime getirir."""
    args = [str(a) for a in args]
    if not (os.name == "nt" if nt is None else nt) or not str(exe).lower().endswith((".cmd", ".bat")):
        return [exe, *args]
    resolved = _shim_target(str(exe))
    if resolved:
        return [*resolved, *args]
    bad = next((a for a in args if not _SAFE_TOKEN.match(a)), None)
    if bad is not None:
        raise UnsafeCmdArgs(f"{PureWindowsPath(exe).name} bir .cmd sarmalayıcısı ve çözülemedi: metin cmd.exe "
                            "üzerinden güvenle geçirilemez (CLI'nin yerel .exe sürümünü kurun ya da node'u PATH'e "
                            "ekleyin)")
    return [exe, *args]


_NT = os.name == "nt"


def kill_tree(proc: subprocess.Popen) -> None:
    """Sürecin bütün ağacını öldürür. POSIX: süreç grubu (`start_new_session=True` ile açılmış olmalı). Windows:
    `taskkill /F /T` (System32'deki mutlak yol: PATH'teki sahte `taskkill` çağrılmaz); olmazsa doğrudan çocuk."""
    try:
        if _NT:
            tk = os.path.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "taskkill.exe")
            r = subprocess.run([tk, "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            if r.returncode != 0:
                proc.kill()
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            pass


def run_group(cmd, cwd, env, timeout, on_start=None):
    """subprocess.run gibi, ama çocuk kendi süreç grubunda/ağacında: zaman aşımında bütün ağaç (araç/MCP torunları)
    öldürülür. Öldürmeden sonraki okuma da sınırlıdır: ağaçtan kaçan bir torun boruyu tutsa da süresiz beklenmez.
    `on_start(pid)`: süreç başlayınca çağrılır (devir iş kaydı durdurulabilsin diye; POSIX'te pid = süreç grubu)."""
    kw = {} if _NT else {"start_new_session": True}
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **kw)
    if on_start is not None:
        try:
            on_start(proc.pid)
        except Exception:  # noqa: BLE001 — durum kaydı devri bozmaz; kayıt yazılamazsa devir yine çalışır
            pass
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired as e:
        kill_tree(proc)
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err) from e
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


class FirstOutputTimeout(subprocess.TimeoutExpired):
    """İlk yanıt süresi içinde yanıtın başladığını gösteren bir stdout satırı gelmedi."""


def run_group_until_response(cmd, cwd, env, first_timeout, total_timeout, started=None):
    """`run_group` gibi, ama iki süreyle: `first_timeout` saniye içinde yanıt başlamazsa (stdout'ta `started(satır)`
    doğru dönen ilk satır; verilmezse boş olmayan herhangi bir satır) bütün ağaç öldürülür ve `FirstOutputTimeout`
    yükselir. Yanıt başladıysa süreç bitene kadar beklenir; yalnız `total_timeout` (çağrının başından itibaren güvenlik
    tavanı) aşılırsa öldürülür ve `subprocess.TimeoutExpired` yükselir. Süreç yanıt sinyali vermeden kendiliğinden
    biterse sonuç olduğu gibi döner (ayrıştırıcı karar verir)."""
    import threading
    import time

    kw = {} if _NT else {"start_new_session": True}
    proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **kw)
    t0 = time.monotonic()
    out_lines: list[str] = []
    err_parts: list[str] = []
    begun = threading.Event()

    def _read_out():
        try:
            for ln in proc.stdout:
                out_lines.append(ln)
                if not begun.is_set():
                    try:
                        ok = started(ln) if started is not None else bool(ln.strip())
                    except Exception:  # noqa: BLE001 — bozuk satır yanıt sinyali sayılmaz
                        ok = False
                    if ok:
                        begun.set()
        except (OSError, ValueError):
            pass

    def _read_err():
        try:
            err_parts.append(proc.stderr.read())
        except (OSError, ValueError):
            pass

    readers = [threading.Thread(target=_read_out, daemon=True), threading.Thread(target=_read_err, daemon=True)]
    for t in readers:
        t.start()

    def _finish(kill: bool):
        if kill:
            kill_tree(proc)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        for t in readers:
            t.join(timeout=10)
        for f in (proc.stdout, proc.stderr):
            try:
                f.close()
            except (OSError, ValueError):
                pass
        return "".join(out_lines), "".join(err_parts)

    first = max(0.0, float(first_timeout))
    total = max(first, float(total_timeout))
    while proc.poll() is None and not begun.is_set():
        left = first - (time.monotonic() - t0)
        if left <= 0:
            out, err = _finish(kill=True)
            raise FirstOutputTimeout(cmd, first, output=out, stderr=err)
        begun.wait(timeout=min(left, 0.5))
    if proc.poll() is None:
        try:
            proc.wait(timeout=max(0.0, total - (time.monotonic() - t0)))
        except subprocess.TimeoutExpired:
            out, err = _finish(kill=True)
            raise subprocess.TimeoutExpired(cmd, total, output=out, stderr=err) from None
    out, err = _finish(kill=False)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
