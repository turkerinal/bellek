"""0.106 ve öncesinin kullanıcı ayarlarına yazdığı genel köprü dosyaları (S-165'te kaldırıldı).

Çekirdek modül: doktor kalıntıyı buradan görür (çekirdek `hosts`'u import etmez); temizliği `hosts.install` yapar.
"""

from __future__ import annotations

from pathlib import Path

KANCA_IZI = " hook --host "  # hosts.install.MARK ile aynı: bellek kanca komutunun ayırt edici parçası
OPENCODE_BASLIK = "// bellek OpenCode eklentisi"


def dosyalar(home: Path | None = None) -> dict[str, Path]:
    h = Path(home) if home is not None else Path.home()
    return {"claude": h / ".claude" / "settings.json", "codex": h / ".codex" / "hooks.json",
            "opencode": h / ".config" / "opencode" / "plugins" / "bellek.js",
            "agy": h / ".gemini" / "config" / "hooks.json"}


def bellek_girdisi_var(host: str, metin: str) -> bool:
    if host == "opencode":
        return metin.startswith(OPENCODE_BASLIK)
    if host == "agy":
        return '"bellek"' in metin
    return KANCA_IZI in metin


def kalanlar(home: Path | None = None) -> list[str]:
    """İçinde hâlâ bellek girdisi duran köprü dosyalarının host adları."""
    out = []
    for host, p in dosyalar(home).items():
        try:
            metin = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        except OSError:
            continue
        if bellek_girdisi_var(host, metin):
            out.append(host)
    return out
