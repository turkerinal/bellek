"""Cihazların yetenek karşılaştırması (S-201): her cihaz kendi özetini imzalı kutusunda yayımlar, ana cihaz farkı SSH'siz
ve nedeniyle gösterir (`bellek cihaz fark`). Özet yalnız ad ve var/yok bilgisi taşır; adres, hesap, belirteç, ayar taşımaz."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from . import __version__, agy_kafes, isler, kutu

ARACLAR = ("git", "gh", "rg", "jq", "node", "npm", "ffmpeg", "docker", "cargo", "firefox")
GIRIS = {"claude": ("auth", "status"), "codex": ("login", "status"), "opencode": ("auth", "list"), "agy": ("login", "--status")}
KUR = "`bellek cihaz kur` yapar"
ARAC_NEDEN = {"docker": "kurmak yönetici yetkisi ister", "ffmpeg": "kurmak yönetici yetkisi ister", "firefox": "ekran ister",
              "cargo": "kurulmadı; derleme gerekirse rustup ile yönetici yetkisi olmadan kurulur"}
DONANIM = {"ekran": ("ekran", "donanım: açık ekran oturumu yok"), "nvidia": ("NVIDIA", "donanım: NVIDIA ekran kartı yok"),
           "sudo": ("onaylı sudo eylemleri", "kurmak o cihazda sizin parolanızı ister"),
           "gh_giris": ("gh hesabı", "GitHub hesap girişi kopyalanmaz; depolar kendi anahtarlarıyla açılır")}
PAKET_NEDEN = {"telegram-yonlendirici": "bot tek cihazda çalışır", "ses": "ekran kartı ve ses çıkışı ister", "tarayici": "ekran ister",
               "guvenlik": KUR}


def _calis(*a: str, env: dict | None = None) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                              stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.SubprocessError):
        return None


def _girisli(x: str) -> bool:
    exe = shutil.which(x)
    if not exe:
        return False
    if x == "agy":  # işin çalışacağı yalıtılmış ortamda ölçülür: bwrap yoksa ya da giriş yalnız anahtarlıktaysa yürümez
        bos = Path.home() / ".cache" / "bellek" / "yetenek-cwd"
        bos.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            kafes = agy_kafes.Kafes(bos, yaz=False)
        except agy_kafes.KafesMesgul:
            return True  # süren bir agy işi var: giriş yeniden ölçülemiyor, kurulu girişi yok sayma
        except agy_kafes.KafesHatasi:
            return False
        try:
            return any((r := _calis(*kafes.argv([exe, *GIRIS[x]]), env=agy_kafes.ortam(dict(os.environ), ssh=s)))
                       and r.returncode == 0 for s in (False, True))
        finally:
            kafes.bitir()
    r = _calis(x, *GIRIS[x])
    return bool(r and r.returncode == 0 and (x != "opencode" or "opencode" in r.stdout.lower()))


def _mcp() -> list[str]:
    from . import cihazyedek
    out = set()
    for h, (f, anahtar) in cihazyedek.mcp_dosyalari().items():
        v = kutu._json_oku(f).get(anahtar)
        v = v.get("servers", v) if isinstance(v, dict) else {}
        out |= {f"{h}:{ad}"[:80] for ad in v}
    return sorted(out)


def _skill() -> list[str]:
    ev, out = Path.home(), set()
    for k in (ev / ".claude/skills", ev / ".config/opencode/skills", ev / ".agents/skills"):
        try:
            out |= {p.name[:80] for p in k.iterdir() if (p / "SKILL.md").is_file()}
        except OSError:
            pass
    return sorted(out)


def _ekran() -> bool:
    uid = os.getuid() if hasattr(os, "getuid") else -1
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")) or any(Path(f"/run/user/{uid}").glob("wayland-*"))


def ozet(root: Path) -> dict:
    from . import cihazkur, uzakonay
    from .yetki import ROOT_STATE_PATH
    izin = kutu.izin_oku()
    gh = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "gh" / "hosts.yml"
    projeler = {(cihazkur._depo_adi(u) or f"/{ad}").split("/")[1] for ad, u in cihazkur.proje_uzaklari(root).items()}
    return {"motor": __version__, "arac": {x: bool(shutil.which(x)) for x in (*GIRIS, *ARACLAR)},
            "giris": {x: _girisli(x) for x in GIRIS}, "codex_eksik": cihazkur.codex_eksik(), "gh_giris": gh.is_file(), "mcp": _mcp(), "skill": _skill(),
            "paket": cihazkur.ek_paketler(root), "proje": sorted(projeler)[:200], "ajanlar": izin["ajanlar"],
            "tam": sorted(c for c, e in izin["esler"].items() if e.get("tam")), "is": isler.izin_oku()["seviye"],
            "onay": uzakonay._kanal_ayari() is not None, "sudo": os.path.exists(ROOT_STATE_PATH), "ekran": _ekran(),
            "nvidia": os.path.exists("/proc/driver/nvidia/version")}


def fark(ana: dict, uydu: dict, ana_id: str) -> list[dict]:
    """Ana cihazda olup uyduda olmayanlar: [{"ne", "neden"}]. Uyduda fazladan olan sayılmaz."""
    out: list[dict] = []

    def ekle(ne: str, neden: str) -> None:
        out.append({"ne": ne, "neden": neden})

    def eksik(b: str) -> list[str]:
        return sorted(set(ana.get(b) or []) - set(uydu.get(b) or []))
    arac, giris = uydu.get("arac") or {}, uydu.get("giris") or {}
    if uydu.get("motor") != ana["motor"]:
        ekle(f"bellek {ana['motor']}", f"orada {uydu.get('motor')}; eşitlemeyle kendiliğinden güncellenir")
    if ana_id not in (uydu.get("tam") or []):
        ekle("tam yetki", f"verilmemiş; {KUR}")
    for x in GIRIS:
        if ana["arac"].get(x) and not arac.get(x):
            ekle(f"{x} programı", f"kurulu değil; {KUR}")
        elif ana["giris"].get(x) and not giris.get(x):
            ekle(f"{x} hesabı", f"giriş yapılmamış; {KUR}")
        if x not in (uydu.get("ajanlar") or []):
            ekle(f"{x} ile iş", f"izin verilmemiş; {KUR}")
    eski = [x for x in ("codex-code-mode-host", "bwrap") if x in (uydu.get("codex_eksik") or [])]
    if arac.get("codex") and eski:
        ekle(f"güncel codex yardımcıları ({', '.join(eski)})", f"eksik ya da eski kalmış; {KUR}")
    for x in ARACLAR:
        if ana["arac"].get(x) and not arac.get(x):
            ekle(x, ARAC_NEDEN.get(x, f"kurulu değil; {KUR}"))
    for x, (ne, neden) in DONANIM.items():
        if ana.get(x) and not uydu.get(x):
            ekle(ne, neden)
    if ana.get("onay") and not uydu.get("onay"):
        ekle("Telegram'dan onay", f"kanal kurulmamış; {KUR}")
    sira = {s: i for i, s in enumerate(isler.SEVIYELER)}
    if sira.get(ana.get("is"), 0) > sira.get(uydu.get("is"), 0):
        ekle(f"doğrudan komut izni ({ana.get('is')})", f"orada {uydu.get('is')}; {KUR}")
    for x in eksik("mcp"):
        ekle(f"MCP {x}", "uzak adresse `bellek cihaz kur` taşır; yerel program ya da anahtar isteyen taşınmaz")
    for x in eksik("skill"):
        ekle(f"skill {x}", "ekran kartı ve ses çıkışı ister" if x == "seslendirme" else f"taşınmamış; {KUR}")
    for x in eksik("paket"):
        ekle(f"paket {x}", PAKET_NEDEN.get(x, "OpenChamber eklentisi; orada OpenChamber yok"))
    if eksik("proje"):
        ekle(f"{len(eksik('proje'))} proje", "uzak deposu kendi GitHub hesabınızda olmayan proje taşınmaz: " + ", ".join(eksik("proje")))
    return out
