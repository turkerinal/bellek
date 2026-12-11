"""Gece zamanlayıcısı Windows ve macOS için (Linux'ta systemd --user: `gece.py`).

- Windows: Görev Zamanlayıcısı'na XML ile kullanıcı görevi (`schtasks /Create /XML`). XML seçildi, çünkü `/TR` 261
  karakterle sınırlı ve kaçırılan çalışmayı sonra yapma (`StartWhenAvailable`, systemd `Persistent=true` karşılığı)
  yalnız XML'de verilebilir. `InteractiveToken` + `LeastPrivilege`: parola ve yönetici yetkisi istemez, kullanıcı
  oturumu açıkken çalışır. Yorumlayıcı `pythonw.exe` (gece 03:30'da konsol penceresi açılmaz).
- macOS: `~/Library/LaunchAgents/com.bellek.gece.plist` + `launchctl bootstrap gui/<uid>`. `StartCalendarInterval`
  uykuda kaçırılan çalışmayı uyanınca yapar.

Her iki zamanlayıcı da ortamı systemd `EnvironmentFile` yerine `night --env-file` ile aynı 0600 dosyadan yükler.
İşletim sistemi araçları mutlak yolla çağrılır (PATH'teki sahte `schtasks`/`launchctl` çalışmaz).
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

TASK_NAME = "bellek-gece"
LABEL = "com.bellek.gece"
LAUNCHCTL = "/bin/launchctl"


def _run(argv: list[str]) -> int:
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=60).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _uid() -> int:
    return os.getuid()


def motor_path(vault: Path) -> Path:
    return Path(vault) / ".bellek" / "motor" / "bin" / "bellek"


def next_local(saat: str, now: datetime) -> str:
    """Yerel saatle sonraki çalışma (`YYYY-MM-DD HH:MM`); systemd dışı zamanlayıcılar için hesaplanır."""
    hh, mm = (int(x) for x in saat.split(":"))
    t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return t.strftime("%Y-%m-%d %H:%M")


# --- Windows -------------------------------------------------------------------------------------------------------
def schtasks_exe() -> str:
    import ntpath
    return ntpath.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "schtasks.exe")


def win_python() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe" and exe.with_name("pythonw.exe").is_file():
        return str(exe.with_name("pythonw.exe"))
    return str(exe)


def win_arguments(vault: Path, env_file: Path) -> str:
    """Görevin komut satırı bağımsız değişkenleri. Yollar çift tırnaklıdır; tırnak içeren yol reddedilir."""
    from .gece import GeceError
    parts = (motor_path(vault), vault, env_file)
    if any('"' in str(p) for p in parts):
        raise GeceError('yol çift tırnak (") içeremez')
    m, v, e = (str(p) for p in parts)
    return f'"{m}" night --llm --vault "{v}" --env-file "{e}"'


def task_xml(vault: Path, env_file: Path, saat: str) -> bytes:
    vault = Path(vault).resolve()
    x = escape
    text = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>bellek gece LLM denetimi</Description></RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2026-01-01T{x(saat)}:00</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{x(win_python())}</Command>
      <Arguments>{x(win_arguments(vault, env_file))}</Arguments>
      <WorkingDirectory>{x(str(vault))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    return text.replace("\n", "\r\n").encode("utf-16")  # BOM'lu UTF-16 (schtasks /XML bunu ister)


def _elevated() -> bool:
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return False


def install_windows(vault: Path, env_file: Path, saat: str, warnings: list[str]) -> str:
    if _elevated():
        # Yükseltilmiş süreçte 0700 dizinler yalnız Administrators'a açık ACL alır; görev yükseltilmeden çalışır
        # ve ayar/vault dosyalarını okuyamaz (Win11'de ölçüldü).
        warnings.append("gece kur yönetici (yükseltilmiş) kabukta çalıştı: görev ayar dosyalarını okuyamayabilir; "
                        "`bellek gece kur`'u normal bir kabukta yeniden çalıştırın")
    data = task_xml(vault, env_file, saat)
    fd, tmp = tempfile.mkstemp(prefix="bellek-gece-", suffix=".xml", dir=str(Path(env_file).parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        rc = _run([schtasks_exe(), "/Create", "/TN", TASK_NAME, "/XML", tmp, "/F"])
    finally:
        Path(tmp).unlink(missing_ok=True)
    if rc == 0:
        return "schtasks"
    warnings.append("Windows Görev Zamanlayıcısı'na görev kaydedilemedi; elle zamanlayıcı kurun")
    return "yok"


def uninstall_windows() -> list[str]:
    rc = _run([schtasks_exe(), "/Delete", "/TN", TASK_NAME, "/F"])
    return [f"schtasks:{TASK_NAME}"] if rc == 0 else []


# --- macOS ---------------------------------------------------------------------------------------------------------
def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def plist_bytes(vault: Path, env_file: Path, saat: str) -> bytes:
    vault = Path(vault).resolve()
    hh, mm = (int(x) for x in saat.split(":"))
    log = str(Path.home() / "Library" / "Logs" / "bellek-gece.log")
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [sys.executable, str(motor_path(vault)), "night", "--llm", "--vault", str(vault),
                             "--env-file", str(env_file)],
        "StartCalendarInterval": {"Hour": hh, "Minute": mm},
        "WorkingDirectory": str(vault),
        "ProcessType": "Background",
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def install_mac(vault: Path, env_file: Path, saat: str, warnings: list[str]) -> str:
    from .gece import _write_private
    p = plist_path()
    domain = f"gui/{_uid()}"
    _run([LAUNCHCTL, "bootout", f"{domain}/{LABEL}"])  # yeniden kurulum: eski tanım bellekteyse önce çıkar
    (Path.home() / "Library" / "Logs").mkdir(parents=True, exist_ok=True)
    _write_private(p, plist_bytes(vault, env_file, saat).decode("utf-8"))
    if _run([LAUNCHCTL, "bootstrap", domain, str(p)]) == 0:
        return "launchd"
    p.unlink(missing_ok=True)
    warnings.append("launchd LaunchAgent yüklenemedi; elle zamanlayıcı kurun")
    return "yok"


def uninstall_mac() -> list[str]:
    _run([LAUNCHCTL, "bootout", f"gui/{_uid()}/{LABEL}"])
    p = plist_path()
    if p.exists():
        p.unlink()
        return [str(p)]
    return []
