"""OpenChamber/OpenCode ayarlarının bellek'le uyumu: oku, öner, uygula (S-52, S-109).

OpenChamber, OpenCode sunucusunun arayüzüdür; kendi hafıza ve proje bilgisi araçları bellek'in yanında ikinci
bir depo açar. Bu modül o ayarları okur (`durum`), bellek'le çakışanı ya da pahalı olanı bulur (`bulgular`) ve
S-123'ten beri önerilen bütün ayarları kendiliğinden kurar (`oto_kur`): `bellek setup`, `bellek update`, oturum başı
kancası (ayrık, seyrek) ve `bellek openchamber --uygula`. `uygula` yalnız üç araç anahtarı için eski yol olarak kalır.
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
# S-170: büyük ve küçük pencere bir aradayken önerilen boşluk (opencode'da model başına boşluk yok). Ölçüm
# (2026-12-19, 451 olay): %75'te 256-272K modeller ~65K'da sıkışıyor, sıkıştırma sonrası bağlam ~31K, yani yalnız
# ~34K yer kalıyor; alt ajanlar 5-14 istekte bir sıkışıyordu. %60: 262K → ~105K (~74K yer), 1M → 400-419K.
# PROVISIONAL: sıkıştırma başına bilgi kaybı ve 400K bağlamda kalite ölçülmedi.
ONERILEN_BOSLUK = "60%"
# Bu eşiğin üstünde sıkıştırılan oturum her istekte bu kadar bağlamı yeniden okutur (1M pencerede %50 boşluk 524K).
# PROVISIONAL: ölçümde Claude Agent token'ının çoğu 150-300K bağlamdaydı; 420K, %60'lık 1M (419K) eşiğini kapsar.
SIKISTIRMA_UST_ESIK = 420_000
BUYUK_PENCERE = 500_000
# S-123: Claude Agent (Claude aboneliği) bağlam penceresi. PROVISIONAL: opencode bunu yayımlamıyor; ölçülen
# sıkıştırma noktası (~249K, %75 boşlukla) 1M pencereyle tutarlı.
CLAUDE_AGENT_PENCERE = 1_000_000
# Önerilen korunan son bağlam (S-62) ve bunun altında öneri verilmeyen taban (küçük pencere keep ile kurtarılamaz).
ONERILEN_KORUNAN = 30_000
ASGARI_KORUNAN = 8_000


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


def _claude_var() -> bool:
    return bool(shutil.which("claude"))


def _tum_pencereler(d: dict) -> list[int]:
    """opencode.json'daki pencereler + (varsa) Claude Agent penceresi (S-123)."""
    out = set(d.get("pencereler") or [])
    if d.get("claude_agent"):
        out.add(CLAUDE_AGENT_PENCERE)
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
        # S-170: opencode V2 anahtarı `compaction.background` (varsayılan açık); eski `experimental.background_compaction`
        # V2'de okunmuyor.
        "compaction_background": comp.get("background") is not False,
        "pencereler": _pencereler(oc),
        # S-123: Claude Agent sağlayıcısı (Claude aboneliği) opencode.json'da görünmez ama opencode sıkıştırması ona
        # da uygulanır (ölçüm 2026-12-05: 47 olay ~249K'da = 1M pencere, %75 boşluk). OpenChamber kurulu ve `claude`
        # CLI varsa bu pencere de hesaba girer.
        "claude_agent": settings_path.is_file() and _claude_var(),
        "araclar": {k: (st[k] if isinstance(st.get(k), bool) else varsayilan) for k, (_, varsayilan, _) in ONERILEN.items()},
        "port": st.get("desktopLocalPort") if isinstance(st.get("desktopLocalPort"), int) else None,
    }


def bulgular(d: dict) -> list[dict]:
    """Düzeltilmesi önerilenler. S-123'ten beri hepsini `oto_kur` kendisi düzeltir (`uygulanir` hep doğru)."""
    out: list[dict] = []
    if d["kurulu"]:
        for key, (istenen, _, neden) in ONERILEN.items():
            if d["araclar"][key] is not istenen:
                out.append({"anahtar": key, "simdi": d["araclar"][key], "onerilen": istenen, "neden": neden, "uygulanir": True})
    if d["warming"] == "all" and d["warming_interval"] in (None, "auto"):
        out.append({"anahtar": "warming", "simdi": "all", "onerilen": "session", "uygulanir": True,
                    "neden": "genel sıcak tutma açık ve aralık 'auto' — önbellek süresi (cache.ttl) tanımsız modellerde boştaki HER "
                             "oturuma 4 dakikada bir tam bağlam pingi gider; OpenChamber'da 'Seçili oturumlar' kipini kullan ya da "
                             "`warming.interval` ver"})
    if d["warming"] == "session" and d.get("warming_minutes", ONERILEN_SICAK_DK) > ONERILEN_SICAK_DK:
        out.append({"anahtar": "sıcak tutma süresi", "simdi": f"{d['warming_minutes']} dk", "onerilen": "1 saat",
                    "uygulanir": True,
                    "neden": "Claude aboneliğinde 1 saatlik seçimin 54. dakikadaki tek pingi önbelleği ~1 sa 54 dk açık "
                             "tutar; her ek saat bir tam bağlam pingi daha demektir. Daha uzun molada oturumu bitirip "
                             "yeni oturumda bellek kartıyla devam etmek daha ucuz"})
    if not d["compaction_auto"]:
        out.append({"anahtar": "compaction.auto", "simdi": False, "onerilen": True, "uygulanir": True,
                    "neden": "otomatik sıkıştırma kapalı — bağlam sınırına gelen oturum hatayla durur"})
        return out
    pencereler = _tum_pencereler(d)
    buffer = d["compaction_buffer"]
    keep = d["compaction_keep_tokens"] if isinstance(d["compaction_keep_tokens"], int) else VARSAYILAN_KORUNAN
    buyuk = [w for w in pencereler if w >= BUYUK_PENCERE]
    kucuk = min((w for w in pencereler if w < BUYUK_PENCERE), default=None)
    if buyuk and sikistirma_esigi(max(buyuk), buffer) > SIKISTIRMA_UST_ESIK:
        out.append({"anahtar": "compaction.buffer", "simdi": buffer or "varsayılan (%15)", "onerilen": ONERILEN_BOSLUK,
                    "uygulanir": True,
                    "neden": f"{max(buyuk) // 1000}K pencerede sıkıştırma ancak {sikistirma_esigi(max(buyuk), buffer) // 1000}K'da "
                             "başlar; o boyda her istek bütün bağlamı yeniden okutur (kota) ve uzun girdide kalite düşer. "
                             f"%{ONERILEN_BOSLUK[:-1]} boşlukla 1M modeller ~400K'da, 256K modeller ~105K'da sıkışır"})
    elif buyuk and kucuk and sikistirma_esigi(kucuk, buffer) < sikistirma_esigi(kucuk, ONERILEN_BOSLUK):
        # S-170: boşluk fazla büyük; küçük pencereli model (çoğu alt ajan) çok erken ve sık sıkışır, her sıkıştırma kayıplı.
        out.append({"anahtar": "compaction.buffer", "simdi": buffer, "onerilen": ONERILEN_BOSLUK, "uygulanir": True,
                    "neden": f"{kucuk // 1000}K pencereli model {sikistirma_esigi(kucuk, buffer) // 1000}K'da sıkışıyor; "
                             "sıkıştırmadan sonra ~30K bağlamla başladığı için birkaç istekte bir yeniden sıkışır ve her "
                             f"sıkıştırma bilgi kaybettirir. %{ONERILEN_BOSLUK[:-1]} boşlukla "
                             f"{sikistirma_esigi(kucuk, ONERILEN_BOSLUK) // 1000}K'da sıkışır"})
    for w in pencereler:
        esik = sikistirma_esigi(w, buffer)
        if keep + SIKISTIRMA_SABIT_PAY >= esik:
            # Öneri sorunu gerçekten çözmeli: sabit yükle birlikte eşiğin altında kalmalı (küçük pencerede mümkün değilse
            # keep ile düzeltilemez, bu pencere için bulgu verilmez; S-74).
            oner = min(max(VARSAYILAN_KORUNAN, esik // 2), esik - SIKISTIRMA_SABIT_PAY - 1)
            if oner < 1000:
                continue
            out.append({"anahtar": "compaction.keep.tokens", "simdi": keep, "onerilen": oner,
                        "uygulanir": True,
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
    degisen = {b["anahtar"]: b["onerilen"] for b in bulgular(d) if b["anahtar"] in ONERILEN}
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



# ---------------------------------------------------------------------------------------------------------------
# S-123: otomatik kurulum. OpenChamber/OpenCode kullanıldığı fark edilince (ayar dosyaları var) önerilen bütün
# ayarlar elle girmeye gerek kalmadan yazılır: üç araç anahtarı, sıkıştırma (auto/boşluk/korunan/arka plan) ve
# sıcak tutma (Seçilen oturumlar, 60 dk). Kullanıcının sonradan kendi değiştirdiği değere dokunulmaz: bellek yazdığı
# değeri cihaz düzeyindeki durum dosyasında tutar; dosyadaki değer artık o değilse karar kullanıcınındır.
# Tetikleyiciler: `bellek setup`, `bellek update`, oturum başı kancası (ayrık, seyrek) ve `bellek openchamber --uygula`
# (bu sonuncusu kullanıcının değiştirdiklerini de önerilene çeker).
AYAR_SURUMU = 2  # S-170: %60 boşluk ve V2 arka plan anahtarı; oturum başı kancası yeni sürümü hemen uygular
TAZELEME_S = 6 * 3600  # oturum başı kancası en sık bu aralıkla bakar
BEKLEYEN_TAZELEME_S = 20 * 60  # uygulama açık ve parola korumalıyken bekleyen ayar için yeniden deneme aralığı

UYGULAMA_ANAHTARLARI = ("warming.mode", "warming.minutes", *ONERILEN)  # OpenChamber'ın bellekte tuttuğu ayarlar


def durum_yolu(cfg: Path | None = None) -> Path:
    return (cfg or config_dir()) / "bellek" / "openchamber.json"


def oto_durum(cfg: Path | None = None) -> dict:
    return _load(durum_yolu(cfg))


def _oto_yaz(st: dict, cfg: Path | None = None) -> None:
    p = durum_yolu(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(st, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def var_mi(cfg: Path | None = None) -> bool:
    """OpenChamber ya da OpenCode bu kullanıcıda kullanılmış mı (ayar dosyalarından biri var mı)."""
    cfg = cfg or config_dir()
    return (cfg / "openchamber" / "settings.json").is_file() or (cfg / "opencode" / "opencode.json").is_file()


def korunan_onerisi(pencereler: list[int], buffer) -> int | None:
    """Her pencerede sıkıştırma döngüsüne girmeyen en büyük korunan bağlam (en çok 30K, 1000'e yuvarlı).
    Hiçbir pencere bilinmiyorsa 30K; yalnız çok küçük pencereler varsa None (keep ile çözülemez, öneri yok)."""
    if not pencereler:
        return ONERILEN_KORUNAN
    guvenli = [sikistirma_esigi(w, buffer) - SIKISTIRMA_SABIT_PAY - 1 for w in pencereler]
    guvenli = [g for g in guvenli if g >= ASGARI_KORUNAN]
    if not guvenli:
        return None
    return min(ONERILEN_KORUNAN, min(guvenli)) // 1000 * 1000


def oneriler(d: dict) -> dict:
    """Anahtar → önerilen değer. Yalnız görüş bildirilen anahtarlar döner."""
    out: dict = {k: istenen for k, (istenen, _, _) in ONERILEN.items()} if d["kurulu"] else {}
    pencereler = _tum_pencereler(d)
    buyuk = any(w >= BUYUK_PENCERE for w in pencereler)
    out["compaction.auto"] = True
    if buyuk:
        out["compaction.buffer"] = ONERILEN_BOSLUK
    keep = korunan_onerisi(pencereler, out.get("compaction.buffer", d["compaction_buffer"]))
    if keep is not None:
        out["compaction.keep.tokens"] = keep
    # S-170: arka plan özeti açık kalır (V2 varsayılanı). Özet eşikten önce yazılır, ondan sonraki konuşma olduğu
    # gibi korunur (ölçüm: Claude Agent sıkıştırma sonrası ~61K, keep 30K'nın üstünde): kayıp azalır, bekleme olmaz.
    out["compaction.background"] = True
    if d["kurulu"]:
        out["warming.mode"] = "session"
        out["warming.minutes"] = ONERILEN_SICAK_DK
    return out


def mevcut(d: dict) -> dict:
    out = {k: v for k, v in d["araclar"].items()} if d["kurulu"] else {}
    out.update({
        "compaction.auto": d["compaction_auto"],
        "compaction.buffer": d["compaction_buffer"],
        "compaction.keep.tokens": d["compaction_keep_tokens"],
        "compaction.background": d.get("compaction_background", True),
        "warming.mode": d["warming"],
        "warming.minutes": d["warming_minutes"],
    })
    return out


def _yedekle(path: Path) -> str | None:
    if not path.is_file():
        return None
    bak = path.with_name(f"{path.name}.bellek-yedek-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(path, bak)
    for old in sorted(path.parent.glob(f"{path.name}.bellek-yedek-*"))[:-3]:
        old.unlink(missing_ok=True)
    return str(bak)


def _json_yaz(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        if path.is_file():
            shutil.copymode(path, tmp)  # 0600 dosya gevşemesin
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _opencode_yaz(cfg: Path, yaz: dict, sicak_session: bool) -> str | None:
    """Sıkıştırma anahtarlarını opencode.json'a yazar (OpenChamber bunu bellekte tutmaz, her seferinde dosyadan
    okur; uygulama açıkken de güvenli). Döner: yedek yolu. Dosya okunamıyorsa (JSONC/bozuk) OSError."""
    path = cfg / "opencode" / "opencode.json"
    if path.is_file():
        try:
            oc = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as e:
            raise OSError("opencode.json okunamadı (yorumlu ya da bozuk); dokunulmadı") from e
        if not isinstance(oc, dict):
            raise OSError("opencode.json beklenen biçimde değil; dokunulmadı")
    else:
        oc = {"$schema": "https://opencode.ai/config.json"}
    comp = dict(oc["compaction"]) if isinstance(oc.get("compaction"), dict) else {}
    if "compaction.auto" in yaz:
        comp["auto"] = yaz["compaction.auto"]
    if "compaction.buffer" in yaz:
        comp["buffer"] = yaz["compaction.buffer"]
    if "compaction.keep.tokens" in yaz:
        keep = dict(comp["keep"]) if isinstance(comp.get("keep"), dict) else {}
        keep["tokens"] = yaz["compaction.keep.tokens"]
        comp["keep"] = keep
    if "compaction.background" in yaz:
        if yaz["compaction.background"] is True:
            comp.pop("background", None)  # varsayılan açık: anahtar yazılmaz
        else:
            comp["background"] = yaz["compaction.background"]
    if comp:
        oc["compaction"] = comp
    exp = oc.get("experimental")
    if isinstance(exp, dict) and "background_compaction" in exp:
        # S-170: eski sürümlerin yazdığı V1 anahtarı V2'de etkisiz; kaldırılır.
        exp = {k: v for k, v in exp.items() if k != "background_compaction"}
        if exp:
            oc["experimental"] = exp
        else:
            oc.pop("experimental", None)
    if sicak_session:
        oc.pop("warming", None)  # genel sıcak tutma kapanır, "Seçilen oturumlar" devralır
    bak = _yedekle(path)
    _json_yaz(path, oc)
    return bak


def _uygulama_dosya(cfg: Path, yaz: dict) -> list[str]:
    """Uygulama kapalıyken settings.json ve session-warming.json'a yazar. Döner: yedek yolları."""
    yedekler = []
    araclar = {k: v for k, v in yaz.items() if k in ONERILEN}
    if araclar:
        path = cfg / "openchamber" / "settings.json"
        st = _load(path)
        if not st:
            raise OSError("OpenChamber settings.json okunamadı; dokunulmadı")
        if (b := _yedekle(path)):
            yedekler.append(b)
        st.update(araclar)
        _json_yaz(path, st)
    if "warming.mode" in yaz or "warming.minutes" in yaz:
        path = cfg / "openchamber" / "session-warming.json"
        per = _load(path)
        if "warming.mode" in yaz:
            per["enabled"] = yaz["warming.mode"] == "session"
        if "warming.minutes" in yaz:
            per["minutes"] = yaz["warming.minutes"]
        per.setdefault("sessions", {})
        if (b := _yedekle(path)):
            yedekler.append(b)
        _json_yaz(path, per)
    return yedekler


def _uygulama_api(port: int, yaz: dict, put) -> str:
    """Uygulama açıkken kendi uçlarından yazdırır. "ok" | "kapali" | hata özeti (ilk hatada durur)."""
    araclar = {k: v for k, v in yaz.items() if k in ONERILEN}
    adimlar = []
    if araclar:
        adimlar.append(("/api/config/settings", araclar))
    if "warming.mode" in yaz:
        adimlar.append(("/api/session-warming/mode", {"mode": yaz["warming.mode"]}))
    if "warming.minutes" in yaz:
        adimlar.append(("/api/session-warming/duration", {"scope": "session", "minutes": yaz["warming.minutes"]}))
    for yol, govde in adimlar:
        r = put(port, yol, govde)
        if r != "ok":
            return r
    return "ok"


def oto_kur(cfg: Path | None = None, now: str = "", zorla: bool = False, put=None) -> dict:
    """Önerilen ayarları kurar (S-123). `zorla`: kullanıcının sonradan değiştirdiği değerleri de önerilene çeker.
    Döner: {"ok", "yazilan": {anahtar: değer}, "bekleyen": [...], "kullanici": [...], "yedekler": [...], "neden"?}.
    Hiçbir arıza istisna olarak dışarı sızmaz; uygulama açık ama ucu parola istiyorsa ayar bekletilir ve uygulama
    kapalıyken (sonraki oturum başı, gece işi ya da güncelleme) yazılır."""
    cfg = cfg or config_dir()
    if os.environ.get("BELLEK_OPENCHAMBER", "").strip() == "0":
        return {"ok": True, "kapali": True, "yazilan": {}, "bekleyen": [], "kullanici": [], "yedekler": []}
    if not var_mi(cfg):
        return {"ok": True, "yok": True, "yazilan": {}, "bekleyen": [], "kullanici": [], "yedekler": []}
    d = durum(cfg)
    st = oto_durum(cfg)
    sahip = dict(st.get("yazilan") or {})
    cur = mevcut(d)
    yaz, kullanici = {}, []
    for k, rec in oneriler(d).items():
        c = cur.get(k)
        if c == rec:
            sahip[k] = rec
        elif not zorla and k in sahip and sahip[k] != c:
            kullanici.append(k)  # bellek yazmıştı, kullanıcı değiştirdi: karar onun
        else:
            yaz[k] = rec
    res = {"ok": True, "yazilan": {}, "bekleyen": [], "kullanici": kullanici, "yedekler": []}
    oc_yaz = {k: v for k, v in yaz.items() if k.startswith("compaction.")}
    app_yaz = {k: v for k, v in yaz.items() if k in UYGULAMA_ANAHTARLARI}
    hatalar = []
    if app_yaz:
        sonuc = "kapali"
        if d["port"]:
            if put is None:
                from .edge.openchamber_api import put  # ağ yalnız kenarda (D2); yalnız 127.0.0.1
            try:
                sonuc = _uygulama_api(d["port"], app_yaz, put)
            except Exception as e:  # noqa: BLE001
                sonuc = f"hata ({type(e).__name__})"
        if sonuc == "ok":
            res["yazilan"].update(app_yaz)
            res["yol"] = "api"
        elif sonuc == "kapali":
            try:
                res["yedekler"] += _uygulama_dosya(cfg, app_yaz)
                res["yazilan"].update(app_yaz)
                res["yol"] = "dosya"
            except OSError as e:
                hatalar.append(str(e))
        else:
            # Uygulama açık ama yazdırılamadı (parola korumalı: 401). Dosyaya yazılmaz: uygulama bellekteki değeri
            # üstüne yazardı. Ayar bekler; uygulama kapalıyken yeniden denenir.
            res["bekleyen"] = sorted(app_yaz)
            res["bekleme_nedeni"] = sonuc
    sicak_session = res["yazilan"].get("warming.mode") == "session" and res.get("yol") == "dosya"
    if oc_yaz or (sicak_session and d["warming"] == "all"):
        try:
            if (b := _opencode_yaz(cfg, oc_yaz, sicak_session)):
                res["yedekler"].append(b)
            res["yazilan"].update(oc_yaz)
        except OSError as e:
            hatalar.append(str(e))
    sahip.update(res["yazilan"])
    if hatalar:
        res["ok"] = False
        res["neden"] = "; ".join(hatalar)
    try:
        yeni = {"surum": AYAR_SURUMU, "yazilan": sahip, "bekleyen": res["bekleyen"], "kullanici": kullanici,
                "son": now or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _oto_yaz(yeni, cfg)
    except OSError as e:
        res["ok"] = False
        res["neden"] = (res.get("neden", "") + f"; durum yazılamadı ({type(e).__name__})").lstrip("; ")
    return res


def oto_gerekli(now: str, cfg: Path | None = None) -> bool:
    """Oturum başı kancası için ucuz karar: ayar dosyası var ve (yeni ayar sürümü | bekleyen | 6 saat geçti)."""
    if os.environ.get("BELLEK_OPENCHAMBER", "").strip() == "0" or not var_mi(cfg):
        return False
    from .guncelleme import _age_s
    st = oto_durum(cfg)
    yas = _age_s(now, st.get("son"))
    if st.get("surum") != AYAR_SURUMU:
        return True
    if st.get("bekleyen"):
        return yas >= BEKLEYEN_TAZELEME_S
    return yas >= TAZELEME_S


def oto_metin(res: dict) -> str:
    """Kurulum/güncelleme çıktısına tek satır."""
    if res.get("kapali"):
        return "OpenChamber: otomatik ayar kapalı (BELLEK_OPENCHAMBER=0)"
    if res.get("yok"):
        return "OpenChamber: kurulu değil (sonradan kurulursa ayarlar oturum başında kendiliğinden yazılır)"
    parca = []
    if res["yazilan"]:
        parca.append("kuruldu: " + ", ".join(f"{k}={v}" for k, v in sorted(res["yazilan"].items())))
    if res["bekleyen"]:
        parca.append(f"bekliyor ({res.get('bekleme_nedeni')}; uygulama kapalıyken yazılır): " + ", ".join(res["bekleyen"]))
    if res["kullanici"]:
        parca.append("sizin değiştirdiğiniz, dokunulmadı: " + ", ".join(res["kullanici"]))
    if not res["ok"]:
        parca.append(f"uygulanamadı: {res.get('neden')}")
    if not parca:
        parca.append("ayarlar zaten önerilen değerlerde")
    return "OpenChamber: " + " · ".join(parca) + " — ayrıntı/geri alma: ./bellek openchamber"
