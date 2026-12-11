"""Kurulu skill'lerin sapma/kurcalama denetimi (`bellek skill denetle`): baseline + karşılaştırma.

Skill gövdesi ajana talimattır; yanındaki betikler ajanın çalıştırdığı koddur. Bu modül bellek'in bildiği
skill köklerindeki HER dosyanın (SKILL.md, betikler, `__pycache__`, gizli dosyalar) sha256 özetini, boyutunu,
mtime'ını ve kaynağını çıkarır; `baseline_yaz` bunu `.bellek/skill-baseline.json`'a (makine başına) yazar,
`denetle` bugünkü ağaçla karşılaştırıp yeni / değişen / silinen skill ve dosyaları raporlar.

Kökler: vault içi (`skills/` ve motorun skill dizinleri `vcs.ENGINE_SKILL_DIRS`), OpenCode'un küresel kaynakları
(`skillscan.kaynaklar`: `~/.claude/skills`, `~/.agents/skills`, `~/.config/opencode/skills`, opencode.json
`skills`) ve Gemini/agy kullanıcı skill dizinleri (`~/.gemini/skills`, `~/.gemini/antigravity-cli/skills`).
agy'nin kendi paketiyle gelen `builtin/skills` izlenmez: her agy güncellemesi gürültü olurdu.

Karşılaştırma içerik özetine bakar; yalnız mtime değişimi sapma değildir. Baseline makineye özgüdür (vault
senkronlanır, küresel skill'ler makineye göre değişir): her makine kendi girdisini yazar.

Baseline dosyası kapıda korumalıdır (`gate.DEFAULT_POLICY`) ve git'te korumalı yapılandırmadır
(`vcs.guard_class` → `skill_baseline`): ajan kendi değişikliğini baseline'a "kabul" ettiremez; yazımı yalnız
insan terminalinden `bellek skill denetle --baseline` yapar (cli.py). Bu modül YAPMAZ: ağa çıkmaz, skill
dosyalarına yazmaz, karar vermez; yalnız okur ve (istenirse) baseline yazar.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
from pathlib import Path

from . import __version__, _io, skillscan, vcs

BASELINE_REL = vcs.SKILL_BASELINE_FILE  # ".bellek/skill-baseline.json"; kapıda da korumalı
SURUM = 1
# Tek koşuda en çok bu kadar dosya özetlenir; aşılırsa rapor KISMİ'dir (silinen listesi güvenilmez).
EN_FAZLA_DOSYA = 20000
VAULT_KOKLERI = ("skills", *vcs.ENGINE_SKILL_DIRS)
_PARCA = 1 << 20


def _makine() -> str:
    return platform.node() or "bilinmeyen"


def kokler(root: Path, cfg: Path | None = None, home: Path | None = None) -> list[tuple[str, str, Path]]:
    """(kaynak etiketi, görünen kök, yol). Aynı dizine çözülen ikinci kök atlanır (ilk etiket kalır)."""
    home = home or Path.home()
    out: list[tuple[str, str, Path]] = [("vault", f"vault:{d}", Path(root) / d) for d in VAULT_KOKLERI]
    for etiket, yol in skillscan.kaynaklar(cfg, home):
        out.append((etiket, _gorunen(yol, home), yol))
    for etiket, yol in (("gemini", home / ".gemini" / "skills"), ("agy", home / ".gemini" / "antigravity-cli" / "skills")):
        out.append((etiket, _gorunen(yol, home), yol))
    gorulen: set[str] = set()
    tekil = []
    for etiket, gorunen, yol in out:
        try:
            anahtar = str(yol.resolve())
        except (OSError, RuntimeError):
            anahtar = str(yol)
        if anahtar in gorulen:
            continue
        gorulen.add(anahtar)
        tekil.append((etiket, gorunen, yol))
    return tekil


def _gorunen(yol: Path, home: Path) -> str:
    try:
        return "~/" + Path(yol).relative_to(home).as_posix()
    except ValueError:
        return Path(yol).as_posix()


def _skill_yerleri(kok: Path) -> list[tuple[str, Path]]:
    """Kökteki skill'ler: (köke göreli ad, yol). OpenCode keşif kuralı (skillscan._yur ile aynı): kökte düz
    `*.md`, altta en çok EN_FAZLA_DERINLIK katman `SKILL.md` taşıyan dizin; gizli dizin ve node_modules atlanır."""
    if not kok.is_dir():
        return []
    out = [(md.name, md) for md in sorted(kok.glob("*.md")) if not md.name.startswith(".") and md.is_file()]
    yigin: list[tuple[Path, int]] = [(kok, 0)]
    while yigin:
        dizin, derinlik = yigin.pop()
        if derinlik >= skillscan.EN_FAZLA_DERINLIK:
            continue
        try:
            altlar = sorted(p for p in dizin.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name != "node_modules")
        except OSError:
            continue
        for alt in altlar:
            if (alt / "SKILL.md").is_file():
                out.append((alt.relative_to(kok).as_posix(), alt))
            else:
                yigin.append((alt, derinlik + 1))
    return sorted(out)


def _ozet(yol: Path) -> dict:
    kayit: dict = {}
    try:
        if yol.is_symlink():
            kayit["link"] = os.readlink(yol)
        st = yol.stat()
        kayit["boyut"] = st.st_size
        kayit["mtime"] = round(st.st_mtime, 3)
        if not yol.is_file():
            kayit["sha256"] = None
            return kayit
        h = hashlib.sha256()
        with open(yol, "rb") as f:
            while True:
                parca = f.read(_PARCA)
                if not parca:
                    break
                h.update(parca)
        kayit["sha256"] = h.hexdigest()
    except OSError as e:
        kayit.setdefault("sha256", None)
        kayit["hata"] = type(e).__name__
    return kayit


def _skill_dosyalari(yol: Path) -> list[Path]:
    """Skill dizinindeki BÜTÜN dosyalar (gizli ve `__pycache__` dahil). İçerideki dizin bağlantılarına inilmez,
    bağlantının kendisi kaydedilir. Düz `*.md` skill'i tek dosyadır."""
    if not yol.is_dir():
        return [yol]
    out: list[Path] = []
    for dizin, altlar, dosyalar in os.walk(yol, followlinks=False):
        d = Path(dizin)
        out += [d / a for a in altlar if (d / a).is_symlink()]
        out += [d / f for f in dosyalar]
    return sorted(out)


def tara(root: Path, cfg: Path | None = None, home: Path | None = None) -> dict:
    """{"dosyalar": {anahtar: kayıt}, "kokler": [...], "kismi": bool}. Anahtar `<görünen kök>/<köke göreli yol>`."""
    dosyalar: dict[str, dict] = {}
    kok_listesi, kismi = [], False
    for etiket, gorunen, kok in kokler(root, cfg, home):
        if not kok.is_dir():
            continue
        kok_listesi.append(gorunen)
        for ad, yer in _skill_yerleri(kok):
            for dosya in _skill_dosyalari(yer):
                if len(dosyalar) >= EN_FAZLA_DOSYA:
                    kismi = True
                    break
                try:
                    goreli = dosya.relative_to(kok).as_posix() if yer.is_dir() else ad
                except ValueError:
                    continue
                kayit = _ozet(dosya)
                kayit.update(kaynak=etiket, kok=gorunen, skill=ad)
                dosyalar[f"{gorunen}/{goreli}"] = kayit
    return {"dosyalar": dosyalar, "kokler": kok_listesi, "kismi": kismi}


def _oku(root: Path) -> tuple[dict | None, str | None]:
    p = Path(root) / BASELINE_REL
    if not p.exists():
        return None, None
    try:
        veri = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"okunamadı ({type(e).__name__})"
    if not isinstance(veri, dict) or not isinstance(veri.get("makineler"), dict):
        return None, "şema bozuk"
    if veri.get("surum") != SURUM:
        return None, f"bilinmeyen sürüm {veri.get('surum')!r}"
    return veri, None


def baseline_yaz(root: Path, now: str, cfg: Path | None = None, home: Path | None = None) -> dict:
    """Bugünkü ağacı bu makinenin baseline'ı olarak yazar (diğer makinelerin girdisi korunur; bozuk dosya
    baştan yazılır). Atomik. Çağıranın insan olduğunu cli.py denetler."""
    t = tara(root, cfg, home)
    veri, _ = _oku(root)
    veri = veri or {"surum": SURUM, "makineler": {}}
    makine = _makine()
    veri["makineler"][makine] = {"olusturma": now, "motor": __version__, "kismi": t["kismi"],
                                 "kokler": t["kokler"], "dosyalar": t["dosyalar"]}
    p = Path(root) / BASELINE_REL
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o644)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(veri, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
        os.replace(tmp, p)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    skiller = {(k["kok"], k["skill"]) for k in t["dosyalar"].values()}
    return {"yol": BASELINE_REL, "makine": makine, "dosya_sayisi": len(t["dosyalar"]), "skill_sayisi": len(skiller),
            "kismi": t["kismi"], "kokler": t["kokler"]}


def _skill_anahtari(kayit: dict) -> str:
    return f"{kayit['kok']}/{kayit['skill']}"


def _imza(kayit: dict) -> tuple:
    return (kayit.get("sha256"), kayit.get("link"))


def denetle(root: Path, cfg: Path | None = None, home: Path | None = None) -> dict:
    """Salt okunur karşılaştırma. `sapma`: yeni/değişen/silinen dosya var ya da baseline bozuk."""
    rep: dict = {"baseline": False, "bozuk": False, "neden": None, "makine": _makine(), "baseline_tarih": None,
                 "yeni_dosya": [], "degisen_dosya": [], "silinen_dosya": [],
                 "yeni_skill": [], "degisen_skill": [], "silinen_skill": [],
                 "kismi": False, "sapma": False, "yol": BASELINE_REL, "diger_makineler": []}
    veri, hata = _oku(root)
    if hata:
        rep.update(bozuk=True, neden=hata, sapma=True)
        return rep
    if veri is None:
        return rep
    eski = veri["makineler"].get(rep["makine"])
    if not isinstance(eski, dict) or not isinstance(eski.get("dosyalar"), dict):
        rep["diger_makineler"] = sorted(veri["makineler"])
        return rep
    rep.update(baseline=True, baseline_tarih=eski.get("olusturma"))
    onceki: dict = {k: v for k, v in eski["dosyalar"].items() if isinstance(v, dict) and "kok" in v and "skill" in v}
    simdi = tara(root, cfg, home)
    rep["kismi"] = bool(simdi["kismi"] or eski.get("kismi"))
    yeni = simdi["dosyalar"]
    rep["yeni_dosya"] = sorted(k for k in yeni if k not in onceki)
    rep["silinen_dosya"] = sorted(k for k in onceki if k not in yeni)
    rep["degisen_dosya"] = sorted(k for k in yeni if k in onceki and _imza(yeni[k]) != _imza(onceki[k]))
    onceki_sk = {_skill_anahtari(v) for v in onceki.values()}
    simdi_sk = {_skill_anahtari(v) for v in yeni.values()}
    rep["yeni_skill"] = sorted(simdi_sk - onceki_sk)
    rep["silinen_skill"] = sorted(onceki_sk - simdi_sk)
    dokunulan = {_skill_anahtari(yeni[k]) for k in rep["yeni_dosya"] + rep["degisen_dosya"]}
    dokunulan |= {_skill_anahtari(onceki[k]) for k in rep["silinen_dosya"]}
    rep["degisen_skill"] = sorted(dokunulan & onceki_sk & simdi_sk)
    rep["sapma"] = bool(rep["yeni_dosya"] or rep["silinen_dosya"] or rep["degisen_dosya"])
    return rep


def ozet(rep: dict) -> dict:
    return {k: len(rep[k]) for k in ("yeni_skill", "degisen_skill", "silinen_skill",
                                     "yeni_dosya", "degisen_dosya", "silinen_dosya")}


def render(rep: dict, en_fazla: int = 30) -> str:
    if rep["bozuk"]:
        return (f"SAPMA: skill baseline'ı {rep['neden']} ({rep['yol']}); güvenli tarafta sapma sayıldı. "
                "Kendin değiştirmediysen kurcalama olabilir; terminalden `bellek skill denetle --baseline` yeniden yazar")
    if not rep["baseline"]:
        ek = f" (başka makinelerin baseline'ı var: {', '.join(rep['diger_makineler'])})" if rep["diger_makineler"] else ""
        return (f"skill baseline'ı yok: bu makine ({rep['makine']}) için {rep['yol']} girdisi bulunamadı{ek}. "
                "Kurulu skill'leri inceledikten sonra terminalden: bellek skill denetle --baseline")
    satirlar = []
    basliklar = (("yeni_skill", "yeni skill"), ("silinen_skill", "silinen skill"), ("degisen_skill", "değişen skill"),
                 ("yeni_dosya", "yeni dosya"), ("degisen_dosya", "değişen dosya"), ("silinen_dosya", "silinen dosya"))
    for anahtar, ad in basliklar:
        liste = rep[anahtar]
        satirlar += [f"  {ad}: {x}" for x in liste[:en_fazla]]
        if len(liste) > en_fazla:
            satirlar.append(f"  {ad}: … +{len(liste) - en_fazla} (tamamı: --json)")
    kismi = "\nKISMİ: dosya tavanı aşıldı; silinen listesi eksik olabilir" if rep["kismi"] else ""
    if not rep["sapma"]:
        return f"TAMAM: skill'ler baseline ile aynı (baseline {rep['baseline_tarih']}){kismi}"
    s = ozet(rep)
    return (f"SAPMA: {s['yeni_skill']} yeni, {s['degisen_skill']} değişen, {s['silinen_skill']} silinen skill · "
            f"{s['yeni_dosya']} yeni, {s['degisen_dosya']} değişen, {s['silinen_dosya']} silinen dosya "
            f"(baseline {rep['baseline_tarih']})\n" + "\n".join(satirlar) + kismi +
            "\nKendin kurduysan/güncellediysen incele ve terminalden kabul et: bellek skill denetle --baseline")
