"""Zamanlanmış görev (S-165): OpenChamber olmadan, işletim sisteminin kendi zamanlayıcısıyla ajan istemi.

`bellek zamanla ekle <ad> --istem "..." (--saat HH:MM | --her DK) [--ajan claude|opencode|agy] [--yaz]` bu cihazda
bir iş kaydeder ve zamanlayıcıya bağlar: Linux'ta systemd --user timer, Windows'ta Görev Zamanlayıcısı, macOS'ta
launchd. Zamanı gelince `bellek zamanla calistir <ad>` ajan CLI'sini kasada başsız çalıştırır (`devret` ile aynı yol:
`hosts.devir.run`), sonucu bir episode kaydı olarak yazar. Varsayılan mod salt okunurdur; dosya değiştiren iş (`--yaz`)
ajan oturumundan eklenirken kullanıcı onayı ister.

İşler cihaza özeldir: `~/.config/bellek/zamanla.json` (kasaya girmez). Çıktının tamamı kayda girmez, özet girer.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

AD_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
SAAT_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
HER_EN_AZ, HER_EN_COK = 15, 1440
AJANLAR = ("claude", "opencode", "agy")
ZAMAN_ASIMI = 1800


class ZamanlaError(ValueError):
    pass


def config_path() -> Path:
    from .. import gece
    return gece.config_dir() / "zamanla.json"


def yukle() -> dict:
    try:
        d = json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return d.get("isler", {}) if isinstance(d, dict) and isinstance(d.get("isler"), dict) else {}


def _kaydet(isler: dict) -> None:
    from .. import gece
    gece._write_private(config_path(), json.dumps({"isler": isler}, ensure_ascii=False, indent=2, sort_keys=True) + "\n")


def _dogrula(ad: str, istem: str, ajan: str, saat: str | None, her_dk: int | None) -> None:
    if not AD_RE.match(ad or ""):
        raise ZamanlaError("ad: küçük harf, rakam ve '-' (en çok 40 karakter)")
    if not (istem or "").strip():
        raise ZamanlaError("--istem boş")
    if ajan not in AJANLAR:
        raise ZamanlaError(f"--ajan: {', '.join(AJANLAR)}")
    if (saat is None) == (her_dk is None):
        raise ZamanlaError("--saat HH:MM ya da --her DK (yalnız biri)")
    if saat is not None and not SAAT_RE.match(saat):
        raise ZamanlaError("--saat HH:MM biçiminde olmalı (ör. 09:00)")
    if her_dk is not None and not (HER_EN_AZ <= her_dk <= HER_EN_COK):
        raise ZamanlaError(f"--her {HER_EN_AZ}-{HER_EN_COK} dakika olmalı")


def varsayilan_ajan() -> str | None:
    import shutil
    return next((a for a in AJANLAR if shutil.which(a)), None)


# ---------------------------------------------------------------- zamanlayıcı metinleri (saf, sınanabilir)


def _birim(ad: str) -> str:
    return f"bellek-zamanla-{ad}"


def calistir_args(vault: Path, ad: str) -> list[str]:
    from ..zamanlayici import motor_path
    vault = Path(vault).resolve()
    return [str(motor_path(vault)), "zamanla", "calistir", ad, "--vault", str(vault)]


def service_text(vault: Path, ad: str) -> str:
    from ..gece import _systemd_unit_arg
    cmd = " ".join(_systemd_unit_arg(a) for a in [sys.executable, *calistir_args(vault, ad)])
    return (f"[Unit]\nDescription=bellek zamanlanmis gorev: {ad}\n\n[Service]\nType=oneshot\n"
            f"TimeoutStartSec={ZAMAN_ASIMI + 120}\nWorkingDirectory={_systemd_unit_arg(str(Path(vault).resolve()))}\n"
            f"ExecStart={cmd}\n")


def timer_text(ad: str, is_: dict) -> str:
    zaman = (f"OnCalendar=*-*-* {is_['saat']}:00\nPersistent=true\n" if is_.get("saat")
             else f"OnBootSec=5min\nOnUnitActiveSec={int(is_['her_dk'])}min\n")
    return (f"[Unit]\nDescription=bellek zamanlanmis gorev zamanlayicisi: {ad}\n\n[Timer]\n{zaman}\n"
            "[Install]\nWantedBy=timers.target\n")


def task_xml(vault: Path, ad: str, is_: dict) -> bytes:
    from ..zamanlayici import _win_q, win_python
    vault = Path(vault).resolve()
    args = calistir_args(vault, ad)
    if any('"' in a for a in args):
        raise ZamanlaError('yol çift tırnak (") içeremez')
    m, *rest = args
    argstr = _win_q(m) + " " + " ".join(_win_q(a) if a == str(vault) else a for a in rest)
    if is_.get("saat"):
        trig = (f"<CalendarTrigger><StartBoundary>2026-01-01T{is_['saat']}:00</StartBoundary><Enabled>true</Enabled>"
                "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>")
    else:
        trig = ("<TimeTrigger><StartBoundary>2026-01-01T00:00:00</StartBoundary><Enabled>true</Enabled>"
                f"<Repetition><Interval>PT{int(is_['her_dk'])}M</Interval><StopAtDurationEnd>false</StopAtDurationEnd>"
                "</Repetition></TimeTrigger>")
    x = escape
    text = f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>bellek zamanlanmis gorev: {x(ad)}</Description></RegistrationInfo>
  <Triggers>{trig}</Triggers>
  <Principals>
    <Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{x(win_python())}</Command>
      <Arguments>{x(argstr)}</Arguments>
      <WorkingDirectory>{x(str(vault))}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""
    return text.replace("\n", "\r\n").encode("utf-16")


def plist_path(ad: str) -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"com.bellek.zamanla.{ad}.plist"


def plist_bytes(vault: Path, ad: str, is_: dict) -> bytes:
    vault = Path(vault).resolve()
    d = {"Label": f"com.bellek.zamanla.{ad}", "ProgramArguments": [sys.executable, *calistir_args(vault, ad)],
         "WorkingDirectory": str(vault), "ProcessType": "Background"}
    if is_.get("saat"):
        hh, mm = (int(v) for v in is_["saat"].split(":"))
        d["StartCalendarInterval"] = {"Hour": hh, "Minute": mm}
    else:
        d["StartInterval"] = int(is_["her_dk"]) * 60
    return plistlib.dumps(d)


# ---------------------------------------------------------------- zamanlayıcıya bağlama


def _kur(vault: Path, ad: str, is_: dict) -> tuple[str, list[str]]:
    from .. import gece, zamanlayici as z
    plat = gece._PLATFORM
    if plat == "win32":
        cfg = gece.config_dir()
        gece.bakim.mkdir_private(cfg)
        fd, tmp = tempfile.mkstemp(prefix="bellek-zamanla-", suffix=".xml", dir=str(cfg))
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(task_xml(vault, ad, is_))
            ok = z._run([z.schtasks_exe(), "/Create", "/TN", _birim(ad), "/XML", tmp, "/F"]) == 0
        finally:
            Path(tmp).unlink(missing_ok=True)
        return ("schtasks", []) if ok else ("yok", ["Görev Zamanlayıcısı'na kaydedilemedi"])
    if plat == "darwin":
        p, domain = plist_path(ad), f"gui/{z._uid()}"
        z._run([z.LAUNCHCTL, "bootout", f"{domain}/com.bellek.zamanla.{ad}"])
        gece._write_private(p, plist_bytes(vault, ad, is_).decode("utf-8"))
        if z._run([z.LAUNCHCTL, "bootstrap", domain, str(p)]) == 0:
            return "launchd", []
        p.unlink(missing_ok=True)
        return "yok", ["launchd LaunchAgent yüklenemedi"]
    ctl = gece.systemd_available()
    if not ctl:
        return "yok", ["systemd --user yok; iş kaydedildi, elle: bellek zamanla calistir " + ad]
    d = gece.systemd_user_dir()
    gece._write_private(d / f"{_birim(ad)}.service", service_text(vault, ad))
    gece._write_private(d / f"{_birim(ad)}.timer", timer_text(ad, is_))
    if z._run([ctl, "--user", "daemon-reload"]) == 0 and z._run([ctl, "--user", "enable", "--now", f"{_birim(ad)}.timer"]) == 0:
        return "systemd", []
    _kaldir(ad)
    return "yok", ["systemd --user zamanlayıcısı etkinleştirilemedi"]


def _kaldir(ad: str) -> list[str]:
    import shutil
    from .. import gece, zamanlayici as z
    plat = gece._PLATFORM
    removed: list[str] = []
    if plat == "win32":
        if z._run([z.schtasks_exe(), "/Delete", "/TN", _birim(ad), "/F"]) == 0:
            removed.append(f"schtasks:{_birim(ad)}")
        return removed
    if plat == "darwin":
        z._run([z.LAUNCHCTL, "bootout", f"gui/{z._uid()}/com.bellek.zamanla.{ad}"])
        p = plist_path(ad)
        if p.exists():
            p.unlink()
            removed.append(str(p))
        return removed
    d = gece.systemd_user_dir()
    units = [d / f"{_birim(ad)}.timer", d / f"{_birim(ad)}.service"]
    ctl = shutil.which("systemctl") if plat.startswith("linux") else None
    if ctl and any(u.exists() for u in units):
        z._run([ctl, "--user", "disable", "--now", f"{_birim(ad)}.timer"])
    for u in units:
        if u.exists():
            u.unlink()
            removed.append(str(u))
    if ctl and removed:
        z._run([ctl, "--user", "daemon-reload"])
    return removed


# ---------------------------------------------------------------- işlemler


def ekle(vault: Path, ad: str, istem: str, *, ajan: str | None = None, saat: str | None = None,
         her_dk: int | None = None, yaz: bool = False) -> dict:
    ajan = ajan or varsayilan_ajan() or ""
    _dogrula(ad, istem, ajan, saat, her_dk)
    is_ = {"istem": istem.strip(), "ajan": ajan, "mod": "yaz" if yaz else "oku", "vault": str(Path(vault).resolve())}
    is_.update({"saat": saat} if saat else {"her_dk": int(her_dk)})
    isler = yukle()
    isler[ad] = is_
    _kaydet(isler)
    kind, uyarilar = _kur(vault, ad, is_)
    return {"ad": ad, **is_, "zamanlayici": kind, "uyarilar": uyarilar}


def sil(ad: str) -> dict:
    isler = yukle()
    vardi = isler.pop(ad, None) is not None
    if vardi:
        _kaydet(isler)
    return {"ad": ad, "silindi": vardi, "kaldirilan": _kaldir(ad)}


def calistir(vault: Path, ad: str, now: str) -> dict:
    """İşi şimdi çalıştırır (zamanlayıcının çağırdığı yol) ve sonucu episode olarak yazar."""
    from .. import audit, vault as V
    from . import devir
    is_ = yukle().get(ad)
    if not is_:
        raise ZamanlaError(f"iş yok: {ad} (`bellek zamanla liste`)")
    try:
        res = devir.run(is_["ajan"], is_["istem"], cwd=Path(vault), mode=is_.get("mod", "oku"), prompt=is_["istem"],
                        timeout=ZAMAN_ASIMI)
        ok, metin, sure = res.ok, res.text, res.seconds
    except devir.DevirError as e:
        ok, metin, sure = False, str(e), 0.0
    ozet = " ".join(metin.split())[:300]
    durum = "tamam" if ok else "BAŞARISIZ"
    govde = metin if len(metin) <= 6000 else metin[:6000] + "\n\n[…çıktı kesildi]"
    dr = V.Draft(kind="episode", text=f"Zamanlanmış görev {ad} ({is_['ajan']}, {durum}): {ozet}"[:500],
                 body=f"## İstem\n{is_['istem']}\n\n## Sonuç ({sure:.0f} sn)\n{govde}\n", scope="global",
                 authored_by="hook", source={"type": "tool", "ref": f"bellek-zamanla:{ad}:{now}"},
                 extra={"tags": ["zamanla", "zamanlanmis-gorev", ad]})
    V.write(Path(vault), [dr], now=now, turn_id=f"zamanla-{ad}-{now}", session="")
    audit.count(Path(vault), now, "zamanla_calisti", ad=ad, ok=ok)
    return {"ad": ad, "ok": ok, "ozet": ozet}
