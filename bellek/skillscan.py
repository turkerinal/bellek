"""OpenCode'un küresel skill listesinin bağlam denetimi: keşif, bulgu, (yalnız açık istekle) yasaklama.

Skill tanımları GÖVDESİ değil her tura bağlama yazılır; gövde yalnız çağrılınca gelir. Claude masaüstü
uygulamasının `~/.claude/skills/synced/` altına senkronladığı skill'leri OpenCode uyumluluk yolundan küresel
listeye alır (keşif altı katman derin; Claude Code bir katman derin olduğu için hiç görmez), oysa bu skill'lerin
dayandığı araçlar OpenCode'ta yoktur. Bu modül o kalabalığı bulur (`kesif` + `bulgular`) ve `bellek openchamber
--uygula` dediğinde yalnız yabancı-araçlı olanları `opencode.json` içindeki kural listesine `skill.use deny` olarak
ekler; dosyaya başka hiçbir anahtara dokunmadan, yedek alarak, atomik yazar. `skill.use deny` elle `@skill`
yüklemeyi de kilitler; OpenCode ayarı dosya izlediği için yeniden başlatma gerekmez. Standart kütüphane dışı
bağımlılık yoktur; yalnız okur, ağa çıkmaz.
"""

from __future__ import annotations

import json
import os
import shutil
import time
from pathlib import Path
from . import _io

# OpenCode belgesindeki küresel kaynaklar: ~/.claude/skills ve ~/.agents/skills uyumluluk yoludur,
# ~/.config/opencode/skills ise kullanıcının kendi bilinçli seçimidir (otomatik yasaklama önerilmez).
UYUMLULUK_KAYNAKLARI = ("claude", "agents")
# Tanımında bu izlerden biri varsa skill, bu hostta VAR OLMAYAN bir araca dayanır: mcp__ ile adlanan
# masaüstü araçları ya da kurulmadıkça çalışmayan bağlayıcılar (docs/Google connector).
YABANCI_ARAC_IZLERI = ("mcp__", "connector")
# Toplam tanım maliyeti bu karakteri aşarsa bilgi uyarısına dönüşür (tur başına ödenir).
ESIK_TOPLAM_KARAKTER = 5000
# Keşif kaynak kökünden altı dizin aşağıda durur (OpenCode belgesi).
EN_FAZLA_DERINLIK = 6
KORUNAN_ONEK = "bellek"


def config_dir(cfg: Path | None = None) -> Path:
    return cfg or Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _home(home: Path | None = None) -> Path:
    return home or Path.home()


def _load(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _frontmatter(meta_metni: str) -> dict:
    """SKILL.md ön yüzü için tek amaçlı ayrıştırıcı: yalnız description, name, otomatik çağırma bayrağı.

    Skill dosyaları YAML kullanır; tam YAML ayrıştırıcı yerine gereken üç alan toplanır: düz ve blok
    (`|`, `>`, katlanmış) description, `disable-model-invocation` ve `metadata:` altındaki
    `opencode/autoinvoke`. Çökük/eksik ön yüz "tanım yok" sayılır (reklam zaten yapılmaz).
    """
    out = {"name": None, "description": None, "reklam": True}
    satirlar = meta_metni.split("\n")
    i, blok_anahtar, last_plain = 0, None, None
    while i < len(satirlar):
        satir = satirlar[i]
        girinti = len(satir) - len(satir.lstrip(" "))
        ciplak = satir.strip()
        if not ciplak or ciplak.startswith("#"):
            i += 1
            continue
        if blok_anahtar and girinti > 0:  # bloğun devam satırı
            out["description"] = ((out["description"] or "") + " " + ciplak).strip()
            i += 1
            continue
        blok_anahtar = None
        if girinti == 0 and ":" in ciplak and not ciplak.startswith("description"):
            last_plain = None
        if girinti > 0:  # üst düzey olmayan satır: iç içe anahtar (ör. `license:` altı) üst alanı ezmesin
            if out["description"] is not None and last_plain == "description" and ":" not in ciplak:
                out["description"] = (out["description"] + " " + ciplak).strip()  # düz çok satırlı değer
            i += 1
            continue
        if ":" not in ciplak:
            i += 1
            continue
        anahtar, _, deger = ciplak.partition(":")
        anahtar, deger = anahtar.strip(), deger.strip()
        if anahtar in ("description", "name"):
            if deger[:1] in ("|", ">"):  # blok değer: sonraki girintili satırlar
                blok_anahtar = anahtar
                parcalar = []
                i += 1
                while i < len(satirlar) and (satirlar[i].startswith(("  ", "\t")) or not satirlar[i].strip()):
                    parcalar.append(satirlar[i].strip())
                    i += 1
                out[anahtar] = " ".join(p for p in parcalar if p)
                continue
            if deger[:1] in ("\"", "'"):
                deger = deger.strip("\"'")
            out[anahtar] = deger or None
            last_plain = anahtar if deger and deger[:1] not in ("\"", "'") else None
            i += 1
            continue
        if anahtar == "disable-model-invocation":
            out["reklam"] = deger.lower() not in ("true", "yes")
            i += 1
            continue
        if anahtar == "metadata":  # altındaki opencode/autoinvoke'a bak
            i += 1
            while i < len(satirlar) and (satirlar[i].startswith(("  ", "\t")) or not satirlar[i].strip()):
                alt = satirlar[i].strip()
                if alt.startswith("opencode/autoinvoke"):
                    _, _, d2 = alt.partition(":")
                    out["reklam"] = d2.strip().lower() not in ("false", "no")
                i += 1
            continue
        i += 1
    return out


def _read_skill(dosya: Path) -> dict:
    try:
        metin = dosya.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"reklam": False, "description": None, "name": None}
    satirlar = metin.split("\n")
    if not satirlar or satirlar[0].strip() not in ("---", "\ufeff---"):
        return {"reklam": False, "description": None, "name": None}
    for i in range(1, len(satirlar)):
        if satirlar[i].strip() == "---":
            return _frontmatter("\n".join(satirlar[1:i]))
    return {"reklam": False, "description": None, "name": None}


def _yur(source: Path, etiket: str, disinda: list[dict]) -> None:
    """Bir kaynak kökünü OpenCode kurallarıyla tara: kökte düz *.md, altta en fazla EN_FAZLA_DERINLIK
    katman SKILL.md; gizli dizinler ve node_modules atlanır; SKILL.md gören dizine inilmez."""
    if not source.is_dir():
        return
    for md in sorted(source.glob("*.md")):
        if md.name.startswith("."):
            continue
        meta = _read_skill(md)
        disinda.append({"kimlik": md.stem, "yol": md, "kaynak": etiket,
                        "tanim": meta.get("description") or "", "reklam": bool(meta.get("description")) and meta.get("reklam", True)})
    yigin: list[tuple[Path, int]] = [(source, 0)]
    while yigin:
        dizin, derinlik = yigin.pop()
        if derinlik >= EN_FAZLA_DERINLIK:  # kaynak kökünden altı dizin aşağıda durur
            continue
        try:
            altlar = sorted(p for p in dizin.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "node_modules")
        except OSError:
            continue
        for alt in altlar:
            if (alt / "SKILL.md").is_file():
                meta = _read_skill(alt / "SKILL.md")
                disinda.append({"kimlik": alt.name, "yol": alt / "SKILL.md", "kaynak": etiket,
                                "tanim": meta.get("description") or "", "reklam": bool(meta.get("description")) and meta.get("reklam", True)})
            else:
                yigin.append((alt, derinlik + 1))


def _mutlak(girdi: str, mod=os.path) -> bool:
    """Mutlak ya da `~` ile başlayan yol mu (platformun kuralıyla)? Windows'ta `C:\\x`, `C:/x`, UNC ve `~\\x` de;
    `C:x` sürücüye göreli sayılır. URL ve göreli yol değildir."""
    if "://" in girdi:
        return False
    if girdi.startswith("~/") or (mod.sep == "\\" and girdi.startswith("~\\")):
        return True
    return mod.isabs(girdi) and (mod.sep != "\\" or bool(mod.splitdrive(girdi)[0]))


def kaynaklar(cfg: Path | None = None, home: Path | None = None) -> list[tuple[str, Path]]:
    """OpenCode belgesindeki küresel kaynaklar, düşükten yükseğe öncelik sırasıyla. Config'teki `skills`
    dizilerinden yalnız mutlak ve ~/ yolları alınır (göreli yollar etkin çalışma dizinine bağlıdır)."""
    cfg, home = config_dir(cfg), _home(home)
    out = [("claude", home / ".claude" / "skills")]
    out.append(("agents", home / ".agents" / "skills"))
    out.append(("opencode", cfg / "opencode" / "skills"))
    skills = _load(cfg / "opencode" / "opencode.json").get("skills")
    for girdi in (skills if isinstance(skills, list) else []):
        if isinstance(girdi, str) and _mutlak(girdi):
            out.append(("config", Path(girdi).expanduser()))
    return out


def kesif(cfg: Path | None = None, home: Path | None = None) -> list[dict]:
    """Küresel kaynaklardaki skill'ler; aynı kimlikte son kaynak kazanır (OpenCode önceliği)."""
    bulunan: list[dict] = []
    for etiket, yol in kaynaklar(cfg, home):
        _yur(yol, etiket, bulunan)
    sirali: dict[str, dict] = {}
    for kayit in bulunan:  # kaynaklar öncelik sıralı: son yazan kazanır
        sirali[kayit["kimlik"]] = kayit
    return list(sirali.values())


def yasakli_kimlikler(cfg: Path | None = None) -> set[str]:
    """opencode.json'daki skill yasakları; hem gözlenen `policies`/`skill.use` hem V2 `permissions`/`skill` biçimi."""
    out: set[str] = set()
    oc = _load(config_dir(cfg) / "opencode" / "opencode.json")
    for anahtar, eylem in (("policies", "skill.use"), ("permissions", "skill")):
        kurallar = oc.get(anahtar)
        for kural in (kurallar if isinstance(kurallar, list) else []):
            if isinstance(kural, dict) and kural.get("action") in (eylem, "skill.use", "skill") \
                    and kural.get("effect") == "deny" and isinstance(kural.get("resource"), str):
                out.add(kural["resource"])
    return out


def durum(cfg: Path | None = None, home: Path | None = None) -> dict:
    """Keşfin özeti: OpenCode'un gerçekten listesine aldığı (yasaklanmamış, reklamı yapılan) tanımların
    tur başına karakter maliyeti ve kaynak sayıları."""
    kapali = yasakli_kimlikler(cfg)  # bir kez oku: skill başına yeniden okunmasın
    kayitlar = [k for k in kesif(cfg, home) if k["kimlik"] not in kapali]
    reklam = [k for k in kayitlar if k["reklam"]]
    return {"skill_sayisi": len(kayitlar), "reklam_yapan": len(reklam),
            "tanim_karakter": sum(len(k["tanim"]) for k in reklam),
            "kaynaklar": sorted({k["kaynak"] for k in kayitlar})}


def bulgular(cfg: Path | None = None, home: Path | None = None) -> list[dict]:
    """Yasaklamayı bellek'in önerebildiği skill'ler: uyumluluk yolunda, reklamı yapılan, kendi skill'imiz
    olmayan, henüz yasaklanmamış ve tanımı bu hostta olmayan araca işaret edenler. Bilgi olarak ayrıca
    toplam tanım maliyeti eşiği aşılırsa ayrı bir bulgu verilmez; doctor onu info'dan gösterir."""
    reklam = [k for k in kesif(cfg, home) if k["reklam"]]
    kapali = yasakli_kimlikler(cfg)
    out: list[dict] = []
    for k in reklam:
        if k["kaynak"] not in UYUMLULUK_KAYNAKLARI or k["kimlik"].startswith(KORUNAN_ONEK) or k["kimlik"] in kapali:
            continue
        izler = [iz for iz in YABANCI_ARAC_IZLERI if iz in k["tanim"].lower()]
        if not izler:
            continue
        out.append({"kimlik": k["kimlik"], "izler": izler, "karakter": len(k["tanim"]),
                    "neden": f"tanımı bu hostta olmayan araca işaret ediyor ({', '.join(izler)}); kaynağı "
                             f"{k['kaynak']} uyumluluk yolu — OpenCode'un her turuna {len(k['tanim'])} karakter tanım yazılır",
                    "uygulanir": True})
    return out


def uygula(cfg: Path | None = None, home: Path | None = None) -> dict:
    """Bulgu skill'lerini opencode.json kural listesine deny olarak ekler. Mevcut `policies` listesi varsa
    ona `skill.use` ile eklenir (bu kurulumlarda canlı doğrulanmış biçim); yoksa V2 `permissions`/`skill`
    oluşturulur. Yedek alınır, atomik yazılır; bozuk JSON'da dosyaya dokunulmaz."""
    bulunacak = [b["kimlik"] for b in bulgular(cfg, home)]
    if not bulunacak:
        return {"ok": True, "degisen": [], "neden": None}
    path = config_dir(cfg) / "opencode" / "opencode.json"
    oc: dict = {}
    if path.is_file():
        ham = path.read_text(encoding="utf-8", errors="replace")
        try:
            okunan = json.loads(ham) if ham.strip() else {}
        except ValueError:
            return {"ok": False, "degisen": [], "neden": "opencode.json okunamadı/bozuk; dosyaya dokunulmadı"}
        if not isinstance(okunan, dict):
            return {"ok": False, "degisen": [], "neden": "opencode.json bir nesne değil; dosyaya dokunulmadı"}
        oc = okunan
    var = yasakli_kimlikler(cfg)
    eklenecek = [k for k in bulunacak if k not in var]
    if not eklenecek:
        return {"ok": True, "degisen": [], "neden": None}
    if isinstance(oc.get("policies"), list):  # bu kurulumlarda canlı doğrulanmış biçim: varsa onu kullan
        anahtar, eylem = "policies", "skill.use"
    else:  # taze ya da V2 kullanan config: belgedeki yetkiler biçimi
        anahtar, eylem = "permissions", "skill"
    if anahtar in oc and not isinstance(oc[anahtar], list):
        # Var olan liste olmayan değer (ör. `permissions` nesnesi) ezilmez: kullanıcının ayarı kaybolurdu.
        return {"ok": False, "degisen": [], "neden": f"opencode.json `{anahtar}` bir liste değil; dosyaya dokunulmadı"}
    kural_listesi = oc.get(anahtar) or []
    for kimlik in eklenecek:
        kural_listesi.append({"action": eylem, "resource": kimlik, "effect": "deny"})
    oc[anahtar] = kural_listesi
    target = path.resolve() if path.is_symlink() else path
    if target.is_file():
        shutil.copy2(target, target.with_name(f"{target.name}.bellek-yedek-{time.strftime('%Y%m%d-%H%M%S')}"))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(oc, ensure_ascii=False, indent=2) + "\n")
        if target.is_file():  # özgün dosyanın izni korunur (API anahtarı taşıyabilir: 0600 gevşemesin)
            os.chmod(tmp, target.stat().st_mode & 0o777)
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return {"ok": True, "degisen": eklenecek, "neden": None}
