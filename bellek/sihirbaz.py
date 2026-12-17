"""İlk kurulum sihirbazı: önce dil, sonra işletim sistemi tanıma, sonra tek tuşla varsayılanlar.

Yalnız etkileşimli terminalde ve kullanıcı hiçbir kurulum bayrağı vermediğinde (`bellek setup`) ya da
`--sihirbaz` ile açılır. Ajanların bayraklı, terminalsiz kurulumu (INSTALL.md) hiç değişmez.

Sihirbaz kendi metinlerini Türkçe ve İngilizce gösterir; "başka dil" seçilince İngilizce konuşur ama seçilen dili
kaydeder (yapılandırma `dil`, `dil_adi` ve `pinned/Core.md`): ajanlar kullanıcıyla o dilde konuşur. Dil kısıtı yoktur
(@sqii); yalnız CLI iletileri Türkçedir.
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from .textnorm import one_line

DILLER = (("tr", "Türkçe"), ("en", "English"))
AJAN_CLI = ("claude", "opencode", "codex", "agy", "kiro", "pi", "omp", "hermes")
DIL_ADI_EN_FAZLA = 40

METIN = {
    "tr": {
        "baslik": "bellek kurulumu",
        "dil_bilgi": "Seçilen dil ajanların sizinle konuşacağı dil olarak kaydedilir.",
        "dil_sor": "Seçiminiz [{v}]: ",
        "diger_sor": "Diliniz (ör. Deutsch, العربية, Español): ",
        "sistem": "2) İşletim sistemi",
        "python": "Python",
        "git_var": "git {s}",
        "git_yok": "git YOK — vault git ile izlenmeyecek (sonradan: ./bellek git init)",
        "ajanlar": "Ajan CLI'leri",
        "yok": "bulunamadı",
        "not_win_vcredist": "Windows: vektör araması Microsoft Visual C++ çalışma kitaplığını ister; bu makinede yok. "
                            "Vektör açıkken önce o kurulur (resmi Microsoft paketi, yönetici onayı istenir).",
        "not_win_bash": "Windows: Claude Code kancaları için Git Bash gerekir; bulunamadı.",
        "not_mac": "macOS: kod destekliyor ama gerçek Mac'te henüz sınanmadı.",
        "not_bilinmeyen": "Bu işletim sistemi sınanmadı; kurulum yine de denenecek.",
        "kur_baslik": "3) Kurulum",
        "vault": "Vault (hafıza)",
        "projeler": "Proje klasörü",
        "v_vektor": "Yerel vektör araması (CPU, ~0.44 GB indirme)",
        "v_gece": "Gece LLM denetimi (OpenCode/Claude Code girişinle, 03:30)",
        "v_openchamber": "OpenChamber çakışan araç ayarlarını kapat",
        "v_global": "Global köprü (tüm proje klasörlerinde bellek)",
        "v_git": "Vault'u git ile izle (yalnız yerel commit)",
        "acik": "açık",
        "kapali": "kapalı",
        "desteklenmiyor": "bu sistemde yok",
        "vc_ek": "açık (önce Visual C++ kitaplığı kurulur; yönetici onayı)",
        "secenek": "[Enter] Varsayılanlarla kur   [o] Özelleştir   [q] Vazgeç: ",
        "tus_ozel": ("o", "ö", "2"),
        "evet": ("e", "evet", "y", "yes"),
        "hayir": ("h", "hayır", "hayir", "n", "no"),
        "eh": "[E/h]",
        "he": "[e/H]",
        "yol_sor": "{ad} [{v}]: ",
        "onay": "Bu ayarlarla kurulsun mu? [E/h]: ",
        "iptal": "kurulum iptal edildi; hiçbir şey değişmedi",
        "basla": "kuruluyor…",
        "gecersiz": "geçersiz seçim",
    },
    "en": {
        "baslik": "bellek setup",
        "dil_bilgi": "The chosen language is saved as the language agents use with you.",
        "dil_sor": "Your choice [{v}]: ",
        "diger_sor": "Your language (e.g. Deutsch, العربية, Español): ",
        "sistem": "2) Operating system",
        "python": "Python",
        "git_var": "git {s}",
        "git_yok": "git MISSING — the vault will not be tracked (later: ./bellek git init)",
        "ajanlar": "Agent CLIs",
        "yok": "none found",
        "not_win_vcredist": "Windows: vector search needs the Microsoft Visual C++ runtime, which is missing here. "
                            "With vector search on it is installed first (official Microsoft package, admin approval).",
        "not_win_bash": "Windows: Claude Code hooks need Git Bash; it was not found.",
        "not_mac": "macOS: supported in code but not yet tested on a real Mac.",
        "not_bilinmeyen": "This operating system is untested; setup will still try.",
        "kur_baslik": "3) Install",
        "vault": "Vault (memory)",
        "projeler": "Projects folder",
        "v_vektor": "Local vector search (CPU, ~0.44 GB download)",
        "v_gece": "Nightly LLM review (your OpenCode/Claude Code login, 03:30)",
        "v_openchamber": "Turn off conflicting OpenChamber tools",
        "v_global": "Global bridge (bellek in every project folder)",
        "v_git": "Track the vault with git (local commits only)",
        "acik": "on",
        "kapali": "off",
        "desteklenmiyor": "not on this system",
        "vc_ek": "on (Visual C++ runtime installed first; admin approval)",
        "secenek": "[Enter] Install with defaults   [c] Customize   [q] Quit: ",
        "tus_ozel": ("c", "2"),
        "evet": ("y", "yes", "e", "evet"),
        "hayir": ("n", "no", "h", "hayır"),
        "eh": "[Y/n]",
        "he": "[y/N]",
        "yol_sor": "{ad} [{v}]: ",
        "onay": "Install with these settings? [Y/n]: ",
        "iptal": "setup cancelled; nothing changed",
        "basla": "installing…",
        "gecersiz": "invalid choice",
    },
}


class Iptal(Exception):
    """Kullanıcı vazgeçti (q, Ctrl-C ya da Ctrl-D)."""


def varsayilan_dil(env: dict | None = None) -> str:
    """Ortamın dilinden öneri: LANG/LC_ALL `tr` ile başlıyorsa Türkçe, değilse İngilizce."""
    env = os.environ if env is None else env
    for k in ("LC_ALL", "LC_MESSAGES", "LANG"):
        v = env.get(k) or ""
        if v:
            return "tr" if v.lower().startswith("tr") else "en"
    return "tr"  # kullanıcı kitlesi çoğunlukla Türkçe


def _git_surum(which=shutil.which, run=subprocess.run) -> str | None:
    if not which("git"):
        return None
    try:
        r = run(["git", "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        return (r.stdout or "").strip().removeprefix("git version ").strip() or "?"
    except (OSError, subprocess.SubprocessError):
        return "?"


def _probe_os(os_release: Path | None = None) -> dict:
    out = {"system": "unknown", "release": "unknown", "machine": "unknown", "distro": "unknown"}
    try:
        sys_name = platform.system()
        if sys_name:
            out["system"] = one_line(sys_name)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        rel = platform.release()
        if rel:
            out["release"] = one_line(rel)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    try:
        mach = platform.machine()
        if mach:
            out["machine"] = one_line(mach)
    except Exception:  # noqa: BLE001 — alan başına fail-open
        pass
    if out["system"] == "Linux":
        try:
            p = os_release or Path("/etc/os-release")
            if p.is_file():
                for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
                    if ln.startswith("PRETTY_NAME="):
                        val = ln.split("=", 1)[1].strip().strip('"').strip("'")
                        if val:
                            out["distro"] = one_line(val)
                        break
        except Exception:  # noqa: BLE001 — alan başına fail-open
            pass
    return out


def sistem_tani(which=shutil.which, run=subprocess.run, env: dict | None = None) -> dict:
    """İşletim sistemini ve kuruluma etki eden araçları tanır (salt okunur, fail-open)."""
    from . import vektor
    env = os.environ if env is None else env
    o = _probe_os()
    ad = {"Linux": "Linux", "Windows": "Windows", "Darwin": "macOS"}.get(o["system"], o["system"])
    surum = o["distro"] if o["distro"] != "unknown" else o["release"]
    if ad == "Windows":
        try:
            build = int(platform.version().split(".")[-1])
            surum = "11" if build >= 22000 else "10"
        except (ValueError, IndexError):
            pass
    elif ad == "macOS":
        surum = platform.mac_ver()[0] or surum
    try:
        from . import openchamber
        oc = bool(openchamber.durum()["kurulu"])
    except Exception:  # noqa: BLE001 — tanıma kurulumu düşürmez
        oc = False
    try:
        from . import vcredist
        vc = vcredist.eksik()
    except Exception:  # noqa: BLE001
        vc = False
    return {
        "os": ad,
        "surum": surum,
        "mimari": o["machine"],
        "python": platform.python_version(),
        "git": _git_surum(which, run),
        "git_bash": bool(env.get("MSYSTEM") or which("bash")) if ad == "Windows" else None,
        "ajanlar": [c for c in AJAN_CLI if which(c)],
        "vektor": vektor.supported(),
        "openchamber": oc,
        "vcredist_eksik": vc,
    }


def _notlar(t: dict, m: dict) -> list[str]:
    out = []
    if t["os"] == "Windows":
        if t.get("vcredist_eksik"):
            out.append(m["not_win_vcredist"])
        if not t["git_bash"]:
            out.append(m["not_win_bash"])
    elif t["os"] == "macOS":
        out.append(m["not_mac"])
    elif t["os"] != "Linux":
        out.append(m["not_bilinmeyen"])
    return out


def _sor(inp, prompt: str) -> str:
    try:
        return inp(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        raise Iptal from None


def _dil_sec(inp, out, env) -> tuple[str, str]:
    """1) Dil. Dönüş: (kod, görünen ad). Başka dilde kod, kullanıcının yazdığı addır."""
    oneri = varsayilan_dil(env)
    vsay = "1" if oneri == "tr" else "2"
    out("1) Dil / Language")
    out("   1  Türkçe")
    out("   2  English")
    out("   3  Başka dil / Other language")
    while True:
        c = _sor(inp, f"   Seçim / Choice [{vsay}]: ").lower() or vsay
        if c in ("1", "tr", "türkçe", "turkce"):
            return "tr", "Türkçe"
        if c in ("2", "en", "english", "ingilizce"):
            return "en", "English"
        if c in ("q", "quit", "çık", "cik"):
            raise Iptal
        if c in ("3", "diger", "diğer", "other"):
            ad = " ".join(_sor(inp, "   " + METIN["en"]["diger_sor"]).split())[:DIL_ADI_EN_FAZLA]
            if ad:
                for kod, isim in DILLER:  # "Türkçe"/"English" yazıldıysa yerleşik dile dön
                    if ad.lower() in (kod, isim.lower()):
                        return kod, isim
                return ad, ad
        out("   ? 1 / 2 / 3")


def _evet_hayir(inp, m: dict, soru: str, vsay: bool) -> bool:
    while True:
        c = _sor(inp, f"   {soru} {m['eh'] if vsay else m['he']}: ").lower()
        if not c:
            return vsay
        if c in m["evet"]:
            return True
        if c in m["hayir"]:
            return False
        if c == "q":
            raise Iptal


def _ozet(out, m: dict, s: dict, t: dict, vault: Path, projeler: Path | None) -> None:
    def d(k: str, var: bool = True) -> str:
        return m["desteklenmiyor"] if not var else (m["acik"] if s[k] else m["kapali"])
    out(f"   {m['vault']}: {vault}")
    if projeler is not None:
        out(f"   {m['projeler']}: {projeler}")
    vk = m["vc_ek"] if s["vektor"] and t.get("vcredist_eksik") else d("vektor", t["vektor"])
    out(f"   {m['v_vektor']}: {vk}")
    out(f"   {m['v_gece']}: {d('gece')}")
    if t["openchamber"]:
        out(f"   {m['v_openchamber']}: {d('openchamber')}")
    out(f"   {m['v_global']}: {d('global')}")
    out(f"   {m['v_git']}: {d('git', bool(t['git']))}")


def calistir(vault: Path, projeler: Path | None, *, inp=input, out=print, env: dict | None = None,
             tani: dict | None = None) -> dict:
    """Sihirbazı yürütür ve seçimleri döndürür; vazgeçilirse `Iptal` atar. Hiçbir şey yazmaz."""
    env = os.environ if env is None else env
    out("")
    out("== bellek ==")
    kod, ad = _dil_sec(inp, out, env)
    try:
        return _devam(vault, projeler, kod, ad, inp=inp, out=out, env=env, tani=tani)
    except Iptal:
        raise Iptal("tr" if kod == "tr" else "en") from None


def _devam(vault: Path, projeler: Path | None, kod: str, ad: str, *, inp, out, env, tani) -> dict:
    m = METIN.get(kod, METIN["en"])
    out(f"   ✓ {ad} — {m['dil_bilgi']}")
    out("")
    t = tani if tani is not None else sistem_tani(env=env)
    out(m["sistem"])
    out(f"   ✓ {t['os']} {t['surum']} · {t['mimari']} · {m['python']} {t['python']}")
    out(f"   {'✓ ' + m['git_var'].format(s=t['git']) if t['git'] else '! ' + m['git_yok']}")
    out(f"   {m['ajanlar']}: {', '.join(t['ajanlar']) or m['yok']}")
    for n in _notlar(t, m):
        out(f"   ! {n}")
    out("")
    s = {"vektor": t["vektor"] and env.get("BELLEK_VEKTOR") != "0", "gece": True, "openchamber": t["openchamber"], "global": True,
         "git": bool(t["git"])}
    s["vcredist"] = bool(s["vektor"] and t.get("vcredist_eksik"))
    out(m["kur_baslik"])
    _ozet(out, m, s, t, vault, projeler)
    c = _sor(inp, "   " + m["secenek"]).lower()
    if c in ("q", "quit", "çık", "cik", "3"):
        raise Iptal
    if c in m["tus_ozel"]:
        vault = Path(_sor(inp, "   " + m["yol_sor"].format(ad=m["vault"], v=vault)) or vault).expanduser()
        if projeler is not None:
            projeler = Path(_sor(inp, "   " + m["yol_sor"].format(ad=m["projeler"], v=projeler))
                            or projeler).expanduser()
        if t["vektor"]:
            s["vektor"] = _evet_hayir(inp, m, m["v_vektor"], True)
        s["gece"] = _evet_hayir(inp, m, m["v_gece"], True)
        if t["openchamber"]:
            s["openchamber"] = _evet_hayir(inp, m, m["v_openchamber"], True)
        s["global"] = _evet_hayir(inp, m, m["v_global"], True)
        if t["git"]:
            s["git"] = _evet_hayir(inp, m, m["v_git"], True)
        s["vcredist"] = bool(s["vektor"] and t.get("vcredist_eksik"))
        out("")
        _ozet(out, m, s, t, vault, projeler)
        if not _evet_hayir(inp, m, m["onay"].split(" [")[0], True):
            raise Iptal
    elif c:
        out(f"   {m['gecersiz']}")
        raise Iptal
    out(m["basla"])
    return {"dil": kod, "dil_adi": ad, "vault": vault, "projeler": projeler, **s, "tani": t}


def iptal_metni(hata: Iptal | None = None, env: dict | None = None) -> str:
    """İptal iletisi: dil seçildiyse o dilde (başka dil → İngilizce), seçilmeden önceyse ortamın dilinde."""
    kod = hata.args[0] if hata is not None and hata.args else varsayilan_dil(env)
    return METIN.get(kod, METIN["en"])["iptal"]


def gerekli(args, interaktif: bool) -> bool:
    """Sihirbaz açılsın mı: `--sihirbaz` ile her zaman; `--sorusuz` ile asla; yoksa yalnız etkileşimli insan
    terminalinde ve kullanıcı hiçbir kurulum bayrağı vermediyse (bayrak veren ne istediğini biliyordur)."""
    if getattr(args, "sihirbaz", False):
        return True
    if getattr(args, "sorusuz", False) or not interaktif:
        return False
    bayraklar = ("host", "python", "no_git", "projects", "no_projects", "no_vektor", "vektor", "global_bridge",
                 "no_global", "no_gece", "gece", "no_openchamber", "dil", "json", "vcredist")
    return not any(getattr(args, b, None) for b in bayraklar)


if __name__ == "__main__":  # elle deneme: python -m bellek.sihirbaz
    try:
        print(calistir(Path.home() / "bellek-vault", Path.home() / "bellek-projects"))
    except Iptal as e:
        print(iptal_metni(e), file=sys.stderr)
