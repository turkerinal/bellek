"""Gece zamanlayıcısı Windows ve macOS için (Linux'ta systemd --user: `gece.py`); dallı modda yöneticinin 10 dakikalık
senkron zamanlayıcısı üç platformda (dosyanın sonu).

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
import re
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


def _win_q(s: str) -> str:
    """Windows komut satırı (CommandLineToArgvW / MSVC CRT) için çift tırnaklı bağımsız değişken. Tırnaktan önceki
    ters eğik çizgiler ikilenir: `"D:\\"` kapanış tırnağını kaçırıp sonraki bağımsız değişkenleri yutardı (sürücü
    kökündeki vault `D:\\`). Tırnak içeren değer çağıranda reddedilir."""
    return '"' + s + "\\" * (len(s) - len(s.rstrip("\\"))) + '"'


def win_arguments(vault: Path, env_file: Path) -> str:
    """Görevin komut satırı bağımsız değişkenleri. Yollar çift tırnaklıdır; tırnak içeren yol reddedilir."""
    from .gece import GeceError
    parts = (motor_path(vault), vault, env_file)
    if any('"' in str(p) for p in parts):
        raise GeceError('yol çift tırnak (") içeremez')
    m, v, e = (_win_q(str(p)) for p in parts)
    return f'{m} night --llm --vault {v} --env-file {e}'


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


# --- yönetici birleştirme zamanlayıcısı (S-128, dallı mod) ------------------------------------------------------------
# Dallı modda uyduların yazısı ana dala yönetici birleştirince girer. Yöneticide oturum açık olmasa da birleşme
# gecikmesin diye her `SYNC_ARALIK_DK` dakikada bir `sync --otomatik --zamanli` çalışır. `--zamanli` çalıştığı
# cihaz yönetici değilse ya da mod tek dal ise hiçbir şey yapmadan çıkar: yanlış cihazda kalan görev zararsızdır.
# Gönderim kuralları değişmez: onay `policy.json`da, her gönderimden önce private doğrulaması.
SYNC_TASK_NAME = "bellek-senkron"
SYNC_LABEL = "com.bellek.senkron"
SYNC_SERVICE = "bellek-senkron.service"
SYNC_TIMER = "bellek-senkron.timer"
SYNC_ARALIK_DK = 10
# `--aralik` ile seçilir (S-136). Alt sınır 5 dakika: zamanlayıcı yedektir, sık eşitlemeyi kanca ve kutu servisi yapar (60 sn, S-201).
SYNC_ARALIK_EN_AZ, SYNC_ARALIK_EN_COK = 5, 60


def aralik_dogrula(dk) -> int:
    """Zamanlayıcı aralığı (dakika, tam sayı) 5..60 arasında olmalı; yoksa GeceError."""
    from .gece import GeceError
    if dk is None:
        return SYNC_ARALIK_DK
    if isinstance(dk, bool) or not isinstance(dk, int) or not (SYNC_ARALIK_EN_AZ <= dk <= SYNC_ARALIK_EN_COK):
        raise GeceError(f"senkron aralığı {SYNC_ARALIK_EN_AZ}-{SYNC_ARALIK_EN_COK} dakika arasında bir tam sayı olmalı: {dk!r}")
    return dk


def _platform() -> str:
    from . import gece
    return gece._PLATFORM


def sync_args(vault: Path) -> list[str]:
    vault = Path(vault).resolve()
    return [str(motor_path(vault)), "sync", "--otomatik", "--zamanli", "--vault", str(vault)]


def sync_task_xml(vault: Path, dk: int = SYNC_ARALIK_DK) -> bytes:
    vault = Path(vault).resolve()
    dk = aralik_dogrula(dk)
    if any('"' in a for a in sync_args(vault)):
        from .gece import GeceError
        raise GeceError('yol çift tırnak (") içeremez')
    m, *rest = sync_args(vault)
    args = _win_q(m) + " " + " ".join(_win_q(a) if a == str(vault) else a for a in rest)
    x = escape
    text = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>bellek yönetici senkronu (cihaz dallarını birleştirir)</Description></RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>2026-01-01T00:00:00</StartBoundary>
      <Enabled>true</Enabled>
      <Repetition><Interval>PT{dk}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd></Repetition>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT30M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{x(win_python())}</Command>
      <Arguments>{x(args)}</Arguments>
      <WorkingDirectory>{x(str(vault))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    return text.replace("\n", "\r\n").encode("utf-16")


def sync_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{SYNC_LABEL}.plist"


def sync_plist_bytes(vault: Path, dk: int = SYNC_ARALIK_DK) -> bytes:
    vault = Path(vault).resolve()
    dk = aralik_dogrula(dk)
    log = str(Path.home() / "Library" / "Logs" / "bellek-senkron.log")
    return plistlib.dumps({
        "Label": SYNC_LABEL,
        "ProgramArguments": [sys.executable, *sync_args(vault)],
        "StartInterval": dk * 60,
        "WorkingDirectory": str(vault),
        "ProcessType": "Background",
        "StandardOutPath": log,
        "StandardErrorPath": log,
    })


def sync_unit_dir() -> Path:
    from . import gece
    return gece.systemd_user_dir()


def sync_service_text(vault: Path) -> str:
    from .gece import _systemd_unit_arg
    vault = Path(vault).resolve()
    m, *rest = sync_args(vault)
    cmd = " ".join([_systemd_unit_arg(sys.executable), *(_systemd_unit_arg(a.replace("$", "$$")) for a in [m, *rest])])
    return ("[Unit]\nDescription=bellek yonetici senkronu (cihaz dallarini birlestirir)\n\n"
            "[Service]\nType=oneshot\nTimeoutStartSec=1800\n"
            f"WorkingDirectory={str(vault).replace('%', '%%')}\nExecStart={cmd}\n")


def sync_timer_text(dk: int = SYNC_ARALIK_DK) -> str:
    dk = aralik_dogrula(dk)
    return ("[Unit]\nDescription=bellek yonetici senkronu zamanlayicisi\n\n"
            f"[Timer]\nOnBootSec=2min\nOnUnitActiveSec={dk}min\n\n"
            "[Install]\nWantedBy=timers.target\n")


def install_sync(vault: Path, aralik_dk: int | None = None) -> dict:
    """Yönetici birleştirme zamanlayıcısını kurar (`aralik_dk` dakikada bir; verilmezse 10). Kurulu olanın üstüne
    yazar: aralığı değiştirmek için yeniden kurmak yeter. Dönüş: {"zamanlayici": systemd|schtasks|launchd|yok,
    "aralik_dk", "uyarilar"}."""
    from . import gece
    vault = Path(vault).resolve()
    dk = aralik_dogrula(aralik_dk)
    warnings: list[str] = []
    plat = _platform()
    kind = "yok"
    if plat == "win32":
        data = sync_task_xml(vault, dk)
        cfg = gece.config_dir()
        gece.bakim.mkdir_private(cfg)
        fd, tmp = tempfile.mkstemp(prefix="bellek-senkron-", suffix=".xml", dir=str(cfg))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if _run([schtasks_exe(), "/Create", "/TN", SYNC_TASK_NAME, "/XML", tmp, "/F"]) == 0:
                kind = "schtasks"
        finally:
            Path(tmp).unlink(missing_ok=True)
        if kind == "yok":
            warnings.append("Windows Görev Zamanlayıcısı'na senkron görevi kaydedilemedi")
    elif plat == "darwin":
        p = sync_plist_path()
        domain = f"gui/{_uid()}"
        _run([LAUNCHCTL, "bootout", f"{domain}/{SYNC_LABEL}"])
        (Path.home() / "Library" / "Logs").mkdir(parents=True, exist_ok=True)
        gece._write_private(p, sync_plist_bytes(vault, dk).decode("utf-8"))
        if _run([LAUNCHCTL, "bootstrap", domain, str(p)]) == 0:
            kind = "launchd"
        else:
            p.unlink(missing_ok=True)
            warnings.append("launchd LaunchAgent yüklenemedi")
    else:
        ctl = gece.systemd_available()
        if ctl:
            d = sync_unit_dir()
            gece._write_private(d / SYNC_SERVICE, sync_service_text(vault))
            gece._write_private(d / SYNC_TIMER, sync_timer_text(dk))
            if _run([ctl, "--user", "daemon-reload"]) == 0 and \
                    _run([ctl, "--user", "enable", "--now", SYNC_TIMER]) == 0:
                kind = "systemd"
            else:
                uninstall_sync()
                warnings.append("systemd --user zamanlayıcısı etkinleştirilemedi")
        else:
            warnings.append("systemd --user yok; yönetici senkronu yalnız oturum kancalarıyla çalışır")
    return {"zamanlayici": kind, "aralik_dk": dk, "uyarilar": warnings}


def uninstall_sync() -> list[str]:
    """Kurulu yönetici senkron zamanlayıcısını kaldırır; kaldırılanları döndürür."""
    from . import gece
    plat = _platform()
    removed: list[str] = []
    if plat == "win32":
        if _run([schtasks_exe(), "/Delete", "/TN", SYNC_TASK_NAME, "/F"]) == 0:
            removed.append(f"schtasks:{SYNC_TASK_NAME}")
    elif plat == "darwin":
        _run([LAUNCHCTL, "bootout", f"gui/{_uid()}/{SYNC_LABEL}"])
        p = sync_plist_path()
        if p.exists():
            p.unlink()
            removed.append(str(p))
    else:
        d = sync_unit_dir()
        units = [d / SYNC_TIMER, d / SYNC_SERVICE]
        import shutil
        ctl = shutil.which("systemctl") if plat.startswith("linux") else None
        if ctl and any(u.exists() for u in units):
            _run([ctl, "--user", "disable", "--now", SYNC_TIMER])
        for u in units:
            if u.exists():
                u.unlink()
                removed.append(str(u))
        if ctl and removed:
            _run([ctl, "--user", "daemon-reload"])
    return removed


def _sync_task_sorgu() -> tuple[bool, int | None]:
    """Windows: `schtasks /Query /TN bellek-senkron /XML` → (kurulu mu, aralık dakika ya da None).
    Görev dosyası yoktur; Görev Zamanlayıcısı'nın kendisine sorulur (kullanıcı görevi elle silmiş olabilir)."""
    try:
        r = subprocess.run([schtasks_exe(), "/Query", "/TN", SYNC_TASK_NAME, "/XML"], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False, None
    if r.returncode != 0:
        return False, None
    ham = r.stdout or b""
    metin = ""
    for kod in (("utf-16",) if ham[:2] in (b"\xff\xfe", b"\xfe\xff") else ()) + ("utf-8", "latin-1"):
        try:
            metin = ham.decode(kod)
            break
        except UnicodeDecodeError:
            continue
    m = re.search(r"<Interval>PT(\d+)M</Interval>", metin.replace("\x00", ""))
    return True, (int(m.group(1)) if m else None)


def sync_installed() -> bool:
    """Bu makinede yönetici senkron zamanlayıcısı kurulu mu (Windows'ta Görev Zamanlayıcısı'na sorulur)?"""
    plat = _platform()
    if plat == "darwin":
        return sync_plist_path().exists()
    if plat == "win32":
        return _sync_task_sorgu()[0]
    return (sync_unit_dir() / SYNC_TIMER).exists()


def sync_aralik_kurulu() -> int | None:
    """Kurulu zamanlayıcının aralığı (dakika); kurulu değilse ya da okunamıyorsa None."""
    plat = _platform()
    try:
        if plat == "darwin":
            p = sync_plist_path()
            return int(plistlib.loads(p.read_bytes())["StartInterval"]) // 60 if p.exists() else None
        if plat == "win32":
            return _sync_task_sorgu()[1]
        p = sync_unit_dir() / SYNC_TIMER
        if not p.exists():
            return None
        m = re.search(r"^OnUnitActiveSec=(\d+)min$", p.read_text(encoding="utf-8"), re.M)
        return int(m.group(1)) if m else None
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException):
        return None
