"""Dışarı gönderen MCP araçları (S-178): e-posta, mesaj, paylaşım, yorum, yayın ve yükleme kullanıcıya sorulur.

Kabukta dışarı gönderim PIN düzeyindedir (`duzey`): otonom mod bile sormadan geçirmez. MCP aracı kabuktan geçmez;
0.122'ye dek kapı MCP aracına yalnız korumalı vault yoluna yazıyor mu diye bakıyordu, gönderim hiç sorulmuyordu.
Ortak MCP (`ortak`) Gmail/Drive gibi uçları her CLI'ya eklediği için açık her hostta vardı.

Host başına yol (kullanıcının onayını yalnız insan verebilsin diye hostun kendi izin penceresi kullanılır):
- Claude Code: PreToolUse kancası `ask` döner; Claude kendi izin sorusunu açar.
- agy ve Codex: kancada sorma yok, RET; ajan işi kullanıcıya bırakır.
- OpenCode: eklenti kapısı yalnız RET verebilir. Onun yerine küresel `opencode.json`'un `permissions` listesine
  `ask` kuralları eklenir (V2 eylemi `<sunucu>_<araç>`, belge: opencode.ai/docs/permissions). Soru OpenChamber'da ve
  Telegram yönlendiricisinde de yanıtlanır. Ekleme `ortak.uygula` ile (setup, update, gece) yapılır; kullanıcının
  kuralları korunur, bizimkiler sona eklenir (son eşleşen kazanır).

Sezgi: aracın adı (sunucu adı değil) parçalara bölünür (`_`, `-`, camelCase); parçalardan biri `FIILLER`den biriyse
gönderim sayılır. `create_draft` gönderim değildir. RESIDUAL-RISK: adı gönderim fiili taşımayan gönderim aracı
(`messages_create` gibi) ve masaüstü denetimi (klavye/tıklama ile e-posta göndermek) yakalanmaz. OpenCode desenleri
parça bölemez: `*_post*` `db_postgres_query`'yi de sorar (yanlış pozitifin bedeli bir soru).
"""

from __future__ import annotations

import re

FIILLER = frozenset({"send", "post", "publish", "share", "reply", "forward", "tweet", "invite", "broadcast",
                     "comment", "upload"})
_PARCA = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")


def _parcalar(ad: str) -> list[str]:
    return [x.lower().rstrip("0123456789") for x in _PARCA.findall(ad)]


def mcp_gonderir(tool: str) -> bool:
    """`mcp__<sunucu>__<araç>` biçimli araç adının araç kısmı gönderim fiili taşıyor mu?"""
    if not tool.startswith("mcp__") or tool.count("__") < 2:
        return False
    arac = tool.split("__", 2)[2]
    return any(p in FIILLER for p in _parcalar(arac))


def opencode_kurallari() -> list[dict]:
    """OpenCode V2 `permissions` kuralları: `<sunucu>_<araç>` eylem adında `_fiil` ya da camelCase `Fiil` geçen araç
    sorulur. Yerleşik eylemler (`read`, `shell`, `edit`…) bu desenlere uymaz."""
    out = []
    for f in sorted(FIILLER):
        for desen in (f"*_{f}*", f"*-{f}*", f"*{f.capitalize()}*"):
            out.append({"action": desen, "resource": "*", "effect": "ask"})
    return out


def opencode_ekle(veri: dict) -> tuple[bool, str | None]:
    """OpenCode ayar nesnesine eksik sorma kurallarını ekler (yerinde). Döner: (değişti mi, hata).
    MCP sunucusu tanımlı değilse dokunulmaz; `permissions` liste değilse ezilmez."""
    m = veri.get("mcp")
    sunucular = m["servers"] if isinstance(m, dict) and isinstance(m.get("servers"), dict) else m
    if not isinstance(sunucular, dict) or not sunucular:
        return False, None
    var = veri.get("permissions")
    if var is not None and not isinstance(var, list):
        return False, "opencode.json `permissions` bir liste değil; MCP gönderim sorma kuralları eklenmedi"
    liste = list(var or [])
    eksik = [k for k in opencode_kurallari() if k not in liste]
    if not eksik:
        return False, None
    veri["permissions"] = liste + eksik
    return True, None
