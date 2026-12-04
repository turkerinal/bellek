"""OpenChamber/OpenCode ayarlarının bellek'le uyumu: oku, öner, uygula (S-52, S-109).

OpenChamber, OpenCode sunucusunun arayüzüdür; kendi hafıza ve proje bilgisi araçları bellek'in yanında ikinci
bir depo açar. Bu modül o ayarları okur (`durum`), bellek'le çakışanı ya da pahalı olanı bulur (`bulgular`) ve
`bellek setup` (OpenChamber kuruluysa, `--no-openchamber` verilmedikçe) ya da `bellek openchamber --uygula`
çağrısında yalnız çakışan üç anahtarı düzeltir (`uygula`).
Standart kütüphane dışında bağımlılık yok; yerel ayar ucuna giden tek çağrı `edge/openchamber_api.py`'dedir; ayar dosyası yoksa ya da bozuksa her şey sessizce "ayar yok" sayılır.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path

# anahtar: (istenen değer, OpenChamber'ın varsayılanı, neden)
ONERILEN: dict[str, tuple[bool, bool, str]] = {
    "agentMemoryToolEnabled": (False, False, "OpenChamber'ın kendi hafızası bellek'in yanında ikinci bir hafıza açar"),
    "agentMemoryDreamingEnabled": (False, False, "OpenChamber hafızasının arka plan özetleme turu; bellek kullanılırken gereksiz model harcaması"),
    "agentKnowledgeToolEnabled": (False, True, "proje notları/yapılacaklar OpenChamber'ın kendi deposuna yazılır; iş ve not kaydı bellek'te tutulur"),
}


def config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# Sıcak tutma ve sıkıştırma ölçütleri (0.16.0, S-62). Kaynak: OpenChamber 2.7.0 `session-warming/runtime.js`,
# opencode 2.3.0 belgeleri (warming, compaction) ve kullanıcının 30 günlük opencode.db ölçümü.
# OpenChamber "Seçilen oturumlar" Claude aboneliğinde (önbellek 1 saat) pingi 54. dakikada atar: 60 dk seçimi tek
# pingle önbelleği ~1 sa 54 dk açık tutar. Daha uzun molada oturumu kapatıp bellek devriyle yeni oturum açmak hem
# ucuz (~20K kart, yeniden yazılan 100K+ bağlam değil) hem kalitelidir.
ONERILEN_SICAK_DK = 60
# opencode sıkıştırma varsayılanları (belgeden): boşluk %15, en az 16K; korunan son bağlam 15K.
VARSAYILAN_BOSLUK_ORANI = 0.15
VARSAYILAN_BOSLUK_ASGARI = 16_000
VARSAYILAN_KORUNAN = 15_000
# Sıkıştırmadan sonra korunanın yanında kalan sabit yük (sistem+araçlar ~9-20K, özet ~5-10K). PROVISIONAL.
SIKISTIRMA_SABIT_PAY = 25_000
# Bu eşiğin üstünde sıkıştırılan oturum her istekte bu kadar bağlamı yeniden okutur; 1M pencerede %50 boşluk 524K
# demektir. PROVISIONAL: ölçümde oturum token'ının çoğu 50-300K bağlamdaydı; 300K üstü kalite ve kota kaybı.
SIKISTIRMA_UST_ESIK = 300_000
BUYUK_PENCERE = 500_000


def _pencereler(oc: dict) -> list[int]:
    """opencode.json'da tanımlı modellerin bağlam pencereleri (yalnız opencode'un sıkıştırdığı sağlayıcılar;
    Claude Agent kendi bağlamını Claude Code içinde yönetir, burada görünmez)."""
    out: set[int] = set()
    for key in ("providers", "provider"):
        provs = oc.get(key) if isinstance(oc.get(key), dict) else {}
        for p in provs.values():
            models = p.get("models") if isinstance(p, dict) and isinstance(p.get("models"), dict) else {}
            for m in models.values():
                ctx = m.get("limit", {}).get("context") if isinstance(m, dict) and isinstance(m.get("limit"), dict) else None
                if isinstance(ctx, int) and ctx > 0:
                    out.add(ctx)
    return sorted(out)


def sikistirma_esigi(pencere: int, buffer) -> int:
    """opencode'un otomatik sıkıştırmaya başladığı bağlam boyu (belgedeki kural): yüzde ya da token sayısı kadar
    yer boş kalır; pencereye eşit/büyük sayı ve tanınmayan değer varsayılana (%15, en az 16K) döner."""
    bos = None
    if isinstance(buffer, str) and buffer.endswith("%"):
        try:
            oran = float(buffer[:-1]) / 100
        except ValueError:
            oran = None
        if oran is not None and 0 < oran < 1:
            bos = int(pencere * oran)
    elif isinstance(buffer, int) and not isinstance(buffer, bool) and 0 <= buffer < pencere:
        bos = buffer
    if bos is None:
        bos = max(int(pencere * VARSAYILAN_BOSLUK_ORANI), VARSAYILAN_BOSLUK_ASGARI)
    return pencere - bos


def durum(cfg: Path | None = None) -> dict:
    """Uyumla ilgili ayarların şimdiki hâli. `kurulu` yanlışsa OpenChamber ayar dosyası yoktur."""
    cfg = cfg or config_dir()
    oc = _load(cfg / "opencode" / "opencode.json")
    settings_path = cfg / "openchamber" / "settings.json"
    st = _load(settings_path)
    per = _load(cfg / "openchamber" / "session-warming.json")
    warming = oc.get("warming")
    comp = oc.get("compaction") if isinstance(oc.get("compaction"), dict) else {}
    keep = comp.get("keep") if isinstance(comp.get("keep"), dict) else {}
    dk = per.get("minutes")
    return {
        "kurulu": settings_path.is_file(),
        "warming": "all" if warming else ("session" if per.get("enabled") is True else "off"),
        "warming_interval": warming.get("interval") if isinstance(warming, dict) else None,
        # OpenChamber "Sıcak tutma süresi" (30/60/120/180); dosyada yoksa uygulamanın varsayılanı 60
        "warming_minutes": dk if isinstance(dk, int) and not isinstance(dk, bool) else ONERILEN_SICAK_DK,
        "compaction_auto": comp.get("auto") is not False,
        "compaction_buffer": comp.get("buffer"),
        "compaction_keep_tokens": keep.get("tokens"),
        "pencereler": _pencereler(oc),
        "araclar": {k: (st[k] if isinstance(st.get(k), bool) else varsayilan) for k, (_, varsayilan, _) in ONERILEN.items()},
        "port": st.get("desktopLocalPort") if isinstance(st.get("desktopLocalPort"), int) else None,
    }


def bulgular(d: dict) -> list[dict]:
    """Düzeltilmesi önerilenler. `uygulanir` doğruysa `uygula` bunu kendisi düzeltir."""
    out: list[dict] = []
    if d["kurulu"]:
        for key, (istenen, _, neden) in ONERILEN.items():
            if d["araclar"][key] is not istenen:
                out.append({"anahtar": key, "simdi": d["araclar"][key], "onerilen": istenen, "neden": neden, "uygulanir": True})
    if d["warming"] == "all" and d["warming_interval"] in (None, "auto"):
        out.append({"anahtar": "warming", "simdi": "all", "onerilen": "session", "uygulanir": False,
                    "neden": "genel sıcak tutma açık ve aralık 'auto' — önbellek süresi (cache.ttl) tanımsız modellerde boştaki HER "
                             "oturuma 4 dakikada bir tam bağlam pingi gider; OpenChamber'da 'Seçili oturumlar' kipini kullan ya da "
                             "`warming.interval` ver"})
    if d["warming"] == "session" and d.get("warming_minutes", ONERILEN_SICAK_DK) > ONERILEN_SICAK_DK:
        out.append({"anahtar": "sıcak tutma süresi", "simdi": f"{d['warming_minutes']} dk", "onerilen": "1 saat",
                    "uygulanir": False,
                    "neden": "Claude aboneliğinde 1 saatlik seçimin 54. dakikadaki tek pingi önbelleği ~1 sa 54 dk açık "
                             "tutar; her ek saat bir tam bağlam pingi daha demektir. Daha uzun molada oturumu bitirip "
                             "yeni oturumda bellek kartıyla devam etmek daha ucuz"})
    if not d["compaction_auto"]:
        out.append({"anahtar": "compaction.auto", "simdi": False, "onerilen": True, "uygulanir": False,
                    "neden": "otomatik sıkıştırma kapalı — bağlam sınırına gelen oturum hatayla durur"})
        return out
    pencereler = d.get("pencereler") or []
    buffer = d["compaction_buffer"]
    keep = d["compaction_keep_tokens"] if isinstance(d["compaction_keep_tokens"], int) else VARSAYILAN_KORUNAN
    buyuk = [w for w in pencereler if w >= BUYUK_PENCERE]
    if buyuk and sikistirma_esigi(max(buyuk), buffer) > SIKISTIRMA_UST_ESIK:
        out.append({"anahtar": "compaction.buffer", "simdi": buffer or "varsayılan (%15)", "onerilen": "75%",
                    "uygulanir": False,
                    "neden": f"{max(buyuk) // 1000}K pencerede sıkıştırma ancak {sikistirma_esigi(max(buyuk), buffer) // 1000}K'da "
                             "başlar; o boyda her istek bütün bağlamı yeniden okutur (kota) ve uzun girdide kalite düşer. "
                             "%75 boşlukla 1M modeller ~260K'da sıkışır (korunan son bağlamı 30K'yı geçmeyecek kadar tut)"})
    for w in pencereler:
        esik = sikistirma_esigi(w, buffer)
        if keep + SIKISTIRMA_SABIT_PAY >= esik:
            # Öneri sorunu gerçekten çözmeli: sabit yükle birlikte eşiğin altında kalmalı (küçük pencerede mümkün değilse
            # keep ile düzeltilemez, bu pencere için bulgu verilmez; S-74).
            oner = min(max(VARSAYILAN_KORUNAN, esik // 2), esik - SIKISTIRMA_SABIT_PAY - 1)
            if oner < 1000:
                continue
            out.append({"anahtar": "compaction.keep.tokens", "simdi": keep, "onerilen": oner,
                        "uygulanir": False,
                        "neden": f"{w // 1000}K pencereli modelde sıkıştırma {esik // 1000}K'da başlıyor; {keep // 1000}K "
                                 "korunan + sistem ve özet sıkıştırmadan hemen sonra eşiğe yeniden dayanır (sıkıştırma "
                                 "döngüsü). Korunanı düşür ya da boşluğu küçült"})
            break
    return out


def uygula(cfg: Path | None = None, put=None) -> dict:
    """Çakışan araç ayarlarını düzeltir. OpenChamber çalışıyorsa kendi ayar ucundan (dosyayı o yazar), çalışmıyorsa
    ayar dosyasından (yedek alınarak, atomik). Uygulama çalışırken uç yanıt vermezse dosyaya DOKUNULMAZ: OpenChamber
    kendi bellekteki ayarını üstüne yazardı."""
    cfg = cfg or config_dir()
    d = durum(cfg)
    if not d["kurulu"]:
        return {"ok": False, "neden": "OpenChamber ayar dosyası yok", "degisen": {}}
    degisen = {b["anahtar"]: b["onerilen"] for b in bulgular(d) if b["uygulanir"]}
    if not degisen:
        return {"ok": True, "yol": None, "degisen": {}}
    if d["port"]:
        if put is None:
            from .edge.openchamber_api import put_settings as put  # ağ yalnız kenarda (D2); yalnız 127.0.0.1
        sonuc = put(d["port"], degisen)
        if sonuc == "ok":
            return {"ok": True, "yol": "api", "degisen": degisen}
        if sonuc != "kapali":
            return {"ok": False, "neden": f"OpenChamber ayar ucu {sonuc} döndü; dosyaya dokunulmadı", "degisen": {}}
        # uygulama çalışmıyor: dosyaya yaz
    path = cfg / "openchamber" / "settings.json"
    st = _load(path)
    if not st:
        return {"ok": False, "neden": "ayar dosyası okunamadı; dosyaya dokunulmadı", "degisen": {}}
    bak = path.with_name(f"settings.json.bellek-yedek-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        shutil.copy2(path, bak)
        # Yedekler birikmesin: en yeni 3 kalır.
        for old in sorted(path.parent.glob("settings.json.bellek-yedek-*"))[:-3]:
            old.unlink(missing_ok=True)
    except OSError as e:
        return {"ok": False, "neden": f"yedek alınamadı ({type(e).__name__}); dosyaya dokunulmadı", "degisen": {}}
    st.update(degisen)
    tmp = path.with_name(f"settings.json.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        shutil.copymode(path, tmp)  # 0600 ayar dosyası 0644'e gevşemesin
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "yol": "dosya", "degisen": degisen, "yedek": str(bak)}

