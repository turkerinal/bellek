"""Windows: Microsoft Visual C++ 2015-2022 çalışma kitaplığı (vektör araması için).

onnxruntime `msvcp140.dll` ve `vcruntime140_1.dll` ister; temiz Windows 11'de bunlar YOK ve vektör sunucusu
"DLL load failed while importing onnxruntime_pybind11_state" ile düşer (win11-test, 2026-12-05 ölçümü). Çoğu
makinede oyun/Office ile zaten gelir. Eksikse kurulum ~450 MB indirmeden önce durur ve nedenini söyler.

Kurulum yalnız Microsoft'un resmi paketidir: önce `winget` (Microsoft.VCRedist.2015+.<mimari>), yoksa
`aka.ms/vs/17/release` adresinden indirip Authenticode imzası geçerli ve imzalayan Microsoft Corporation ise çalıştırır.
Yönetici onayı (UAC) ister. Bu modül ağ modülü içe aktarmaz: indirmeyi PowerShell yapar.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess

GEREKEN = ("msvcp140.dll", "vcruntime140.dll", "vcruntime140_1.dll")
# 3010: kuruldu, yeniden başlatma önerilir; 1638: daha yeni sürüm zaten kurulu
TAMAM_KODLARI = (0, 3010, 1638)
NEDEN = ("Microsoft Visual C++ çalışma kitaplığı eksik (vektör araması için gerekli); kurmak için: "
         "./bellek vektor kur --vcredist (yönetici onayı ister) ya da winget install Microsoft.VCRedist.2015+.x64")


def mimari() -> str:
    return "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"


def eksik(loader=None) -> bool:
    """Windows'ta gereken DLL'lerden biri yüklenemiyorsa True; Windows dışında her zaman False."""
    if os.name != "nt" and loader is None:
        return False
    if loader is None:
        import ctypes
        loader = ctypes.WinDLL
    for dll in GEREKEN:
        try:
            loader(dll)
        except OSError:
            return True
    return False


def _ps_betigi(arch: str) -> str:
    url = f"https://aka.ms/vs/17/release/vc_redist.{arch}.exe"
    return (
        "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; "
        f"$f = Join-Path $env:TEMP 'bellek-vc_redist.{arch}.exe'; "
        f"Invoke-WebRequest -UseBasicParsing '{url}' -OutFile $f; "
        "$s = Get-AuthenticodeSignature $f; "
        "if ($s.Status -ne 'Valid' -or $s.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') "
        "{ Remove-Item $f -Force; Write-Error 'imza geçersiz: Microsoft imzalı değil'; exit 97 }; "
        "$p = Start-Process -FilePath $f -ArgumentList '/install','/passive','/norestart' -Verb RunAs -Wait -PassThru; "
        "Remove-Item $f -Force -ErrorAction SilentlyContinue; exit $p.ExitCode"
    )


def kur(run=subprocess.run, which=shutil.which, denetle=eksik) -> dict:
    """Resmi paketi kurar. Dönüş: {"ok", "yol": "winget"|"indirme"|"gerekmez", "neden"}."""
    if not denetle():
        return {"ok": True, "yol": "gerekmez", "neden": ""}
    arch = mimari()
    son = ""
    if which("winget"):
        try:
            r = run(["winget", "install", "--id", f"Microsoft.VCRedist.2015+.{arch}", "-e", "--silent",
                     "--accept-package-agreements", "--accept-source-agreements"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
            if r.returncode in TAMAM_KODLARI and not denetle():
                return {"ok": True, "yol": "winget", "neden": ""}
            son = f"winget çıkış {r.returncode}"
        except (OSError, subprocess.SubprocessError) as e:
            son = f"winget: {type(e).__name__}"
    try:
        r = run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command",
                 _ps_betigi(arch)], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    except (OSError, subprocess.SubprocessError) as e:
        return {"ok": False, "yol": "indirme", "neden": f"{son + '; ' if son else ''}powershell: {type(e).__name__}"}
    if r.returncode in TAMAM_KODLARI and not denetle():
        return {"ok": True, "yol": "indirme", "neden": ""}
    hata = ((r.stderr or "").strip().splitlines() or [""])[-1][:160]
    return {"ok": False, "yol": "indirme",
            "neden": f"{son + '; ' if son else ''}çıkış {r.returncode}{': ' + hata if hata else ''}"}
