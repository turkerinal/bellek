"""Cihaz kimliği ve rol çekirdeği (çok cihazlı bellek, P1).

Her cihazın rastgele, kalıcı bir kimliği (`c-` + 8 onaltılık) ve kullanıcının verdiği bir adı olur. Kimlik
cihaz düzeyindedir: `~/.config/bellek/cihaz.json` (XDG_CONFIG_HOME), `vektor.json` gibi kasaya GİRMEZ; kasa
klasörü başka makineye kopyalanırsa kimlik kopyalanmaz. Kasada her cihazın yalnız kendisinin yazdığı bir kayıt
dosyası durur: `cihazlar/<id>.json` (ad, işletim sistemi ailesi, yetenekler, motor sürümü, özel kayıt bayrağı,
en çok günde bir tazelenen durum tarihi). Makine adı hiçbir yere yazılmaz; yalnız geçmişle bağ için eski damganın
özeti (`cihaz-` + sha256 öneki) saklanır.

Geçici ortamlar (her seferinde yeni makinede açılan web oturumları) yerel dosya saklayamaz: `BELLEK_CIHAZ`
etiketiyle tek bir MİSAFİR cihaz sayılırlar (ör. `BELLEK_CIHAZ=duet-web`). Misafir yönetici olamaz ve özel
kayıt tutmaz (kullanıcı `policy.json`da açıkça izin vermedikçe).

Roller: tek bir YÖNETİCİ (ana dalın ve tek elden yapılması gereken işlerin sahibi) ve UYDU'lar. Yönetici ve
mod `policy.json`daki `cihazlar` anahtarındadır (korumalı dosya: ajan Edit/Write ile değiştiremez; motor
komutu yalnız insan onayıyla yazar):

    "cihazlar": {"mod": "tek-dal" | "dalli", "yonetici": "<id>", "ozel": {"<id>": true|false}}

Varsayılan `mod=tek-dal`, yönetici seçilmemiş: bugünkü davranış, her cihaz her işi yapar (`rol` = yönetici).
Okunamayan politika da bugünkü davranıştır (tek-dal); rol ise politika okunamazsa yönetici sayılmaz.

Öbür paketlerin kullandığı arayüz (P2 senkron, P3 tekil işler, P4 kart ve gizlilik):

    kimlik()            -> dict   bu cihazın kimliği (dosya yazmaz)
    rol(root)           -> "yonetici" | "uydu"
    yonetici_mi(root)   -> bool
    mod(root)           -> "tek-dal" | "dalli"
    ozel_izinli(root)   -> bool   bu cihaz private/kişisel kayıt indeksleyip gösterebilir mi

Bu modül YAPMAZ: dal oluşturmaz, birleştirmez, göndermez (P2); işleri durdurmaz (P3); kayıt süzmez (P4);
commit atmaz (çağıran CLI motor commit'i atar).
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import secrets
from pathlib import Path

KIMLIK_DOSYA = "cihaz.json"
KAYIT_DIR = "cihazlar"
AYAR = "cihazlar"  # policy.json anahtarı
MODLAR = ("tek-dal", "dalli")
VARSAYILAN_MOD = "tek-dal"
YONETICI, UYDU = "yonetici", "uydu"
ROLLER = (YONETICI, UYDU)
ETKIN, CIKARILDI = "etkin", "cikarildi"

ID_RE = re.compile(r"^c-[0-9a-f]{8}$")
AD_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}$")
ESKI_RE = re.compile(r"^cihaz-[0-9a-f]{10}$")
MISAFIR_RE = re.compile(r"^[0-9A-Za-z_-][0-9A-Za-z._-]{0,31}$")
_ETIKET_TEMIZ = re.compile(r"[^0-9A-Za-z._-]")


class CihazError(RuntimeError):
    """Kimlik/kayıt/politika işlemi yapılamadı (ileti kullanıcıya gösterilir)."""


# ---------------------------------------------------------------- kimlik (yerel)


def _config_dir() -> Path:
    x = os.environ.get("XDG_CONFIG_HOME")
    base = Path(x) if x and Path(x).is_absolute() else Path.home() / ".config"
    return base / "bellek"


def kimlik_yolu() -> Path:
    return _config_dir() / KIMLIK_DOSYA


# Bulut oturumu (S-135): her seferinde yeni makinede açılan web oturumu (Claude Code / Claude Duet web) `BELLEK_CIHAZ`
# verilmese de MİSAFİR sayılır. Yoksa makine adı her bulut makinesinde aynı ("vm") olduğundan eski damgasıyla
# tanıtılmamış ama misafir OLMAYAN bir cihaz sayılıyordu: özel kayıt varsayılanı açık kalıyordu.
BULUT_ETIKETI = "duet-web"


def bulut_mu() -> bool:
    """Claude Code'un bulut ortamında mıyız? `BELLEK_BULUT=0` algılamayı kapatır (testler), `=1` zorlar."""
    z = os.environ.get("BELLEK_BULUT", "").strip()
    if z in ("0", "1"):
        return z == "1"
    return (os.environ.get("CLAUDE_CODE_REMOTE", "").strip().lower() == "true"
            and os.environ.get("CLAUDE_CODE_REMOTE_ENVIRONMENT_TYPE", "").strip().lower().startswith("cloud"))


def misafir_etiketi() -> str | None:
    """`BELLEK_CIHAZ` etiketi (temizlenmiş, en çok 32 karakter); yoksa bulut oturumunda `BULUT_ETIKETI`; yoksa None."""
    label = os.environ.get("BELLEK_CIHAZ", "").strip()[:32]
    if not label:
        return BULUT_ETIKETI if bulut_mu() else None
    return _ETIKET_TEMIZ.sub("-", label) or "cihaz"


def eski_ozet(node: str | None = None) -> str:
    """0.77 ve öncesinin damgası: makine adının sha256 öneki. Makine adının kendisi saklanmaz."""
    node = platform.node() if node is None else node
    return "cihaz-" + hashlib.sha256((node or "bilinmeyen").encode("utf-8")).hexdigest()[:10]


def _yerel_oku() -> dict | None:
    """Geçerli yerel kimlik dosyası; yoksa ya da bozuksa None (bozuk dosya kimlik sayılmaz, üstüne yazılmaz)."""
    try:
        v = json.loads(kimlik_yolu().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(v, dict) or not isinstance(v.get("id"), str) or not ID_RE.match(v["id"]):
        return None
    return v


def _yerel_yaz(d: dict) -> None:
    p = kimlik_yolu()
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, p)


def kimlik() -> dict:
    """Bu cihazın kimliği. Hiçbir dosya yazmaz.

    {"id": str, "ad": str | None, "misafir": bool, "tanitildi": bool, "eski": "cihaz-…", "olusturma": str | None}

    Öncelik: `BELLEK_CIHAZ` etiketi (misafir; id = etiket) > yerel kimlik dosyası (`c-xxxxxxxx`) > eski damga
    (`cihaz-` + makine adı özeti; tanıtılmamış cihaz). `tanitildi`: kasada kayıt açmaya hazır kimlik var mı
    (misafirde etiketin kendisi, ötekinde yerel dosya)."""
    etiket = misafir_etiketi()
    if etiket:
        # Kendiliğinden algılanan bulut misafiri eski damgasını (bulut makinesinin adı) taşır: o damgayla atılmış
        # eski commit'ler bu cihaza eşlensin. Açık `BELLEK_CIHAZ` etiketinde bugünkü gibi eski damga yoktur.
        eski = eski_ozet() if not os.environ.get("BELLEK_CIHAZ", "").strip() else None
        return {"id": etiket, "ad": etiket, "misafir": True, "tanitildi": True, "eski": eski, "olusturma": None}
    y = _yerel_oku()
    if y:
        ad = y.get("ad") if isinstance(y.get("ad"), str) and AD_RE.match(y["ad"]) else None
        eski = y.get("eski") if isinstance(y.get("eski"), str) and ESKI_RE.match(y["eski"]) else None
        return {"id": y["id"], "ad": ad, "misafir": False, "tanitildi": True, "eski": eski,
                "olusturma": y.get("olusturma") if isinstance(y.get("olusturma"), str) else None}
    eski = eski_ozet()
    return {"id": eski, "ad": None, "misafir": False, "tanitildi": False, "eski": eski, "olusturma": None}


def yeni_id() -> str:
    return "c-" + secrets.token_hex(4)


def ad_gecerli(ad) -> bool:
    return isinstance(ad, str) and bool(AD_RE.match(ad)) and not ID_RE.match(ad)


def gecici_ad(cid: str) -> str:
    """Makine adı içermeyen geçici ad: işletim sistemi ailesi + kimliğin son 4 karakteri."""
    return f"{os_ailesi()}-{cid[-4:]}"


def os_ailesi() -> str:
    s = platform.system().lower()
    return {"darwin": "macos"}.get(s, s) or "bilinmeyen"


def yerel_olustur(now: str, ad: str | None = None) -> tuple[dict, bool]:
    """Yerel kimliği yoksa üretir (misafirde dosya yazılmaz). (kimlik, yeni_mi) döner."""
    k = kimlik()
    if k["misafir"] or k["tanitildi"]:
        return k, False
    if ad is not None and not ad_gecerli(ad):
        raise CihazError(f"geçersiz cihaz adı: {ad!r} (harf/rakam ile başlar; harf, rakam, . _ - ; en çok 32)")
    cid = yeni_id()
    _yerel_yaz({"id": cid, "ad": ad or gecici_ad(cid), "olusturma": now, "eski": eski_ozet(), "surum": 1})
    _vcs_sifirla()
    return kimlik(), True


def _vcs_sifirla() -> None:
    """Commit damgası önbelleği: kimlik değişince bu süreçteki sonraki commit'ler yeni kimliği taşısın."""
    from . import vcs
    vcs._DEVICE = None


# ---------------------------------------------------------------- kasadaki kayıt


def kayit_yolu(root: Path, cid: str) -> Path:
    if not isinstance(cid, str) or not (ID_RE.match(cid) or ESKI_RE.match(cid) or MISAFIR_RE.match(cid)):
        raise CihazError(f"geçersiz cihaz kimliği: {cid!r}")
    return Path(root) / KAYIT_DIR / f"{cid}.json"


def kayit_oku(root: Path, cid: str) -> dict | None:
    try:
        v = json.loads(kayit_yolu(root, cid).read_text(encoding="utf-8"))
    except (OSError, ValueError, CihazError):
        return None
    return v if isinstance(v, dict) and v.get("id") == cid else None


def kayitlar(root: Path) -> list[dict]:
    """Kasadaki geçerli cihaz kayıtları (dosya adı ile içindeki kimlik eşleşmeli), ada göre sıralı."""
    d = Path(root) / KAYIT_DIR
    out = []
    for p in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            v = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(v, dict) and v.get("id") == p.stem:
            out.append(v)
    return sorted(out, key=lambda r: (str(r.get("ad") or ""), r["id"]))


def _kayit_yaz(root: Path, rec: dict) -> Path:
    p = kayit_yolu(root, rec["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")
    os.replace(tmp, p)
    return p


def yetenekler(surekli_acik: bool | None = None, onceki: dict | None = None) -> dict:
    """Ucuz ve yerel yetenek yoklaması (ağ yok, süreç açılmaz). Bilinmeyen alan önceki kayıttan kalır.
    `vektor`/`ses` modülleri İÇE AKTARILMAZ: bu modül yazma yolunda (vcs.device_id) ve ağ modüllerine uğramaz;
    yalnız onların cihaz ayar dosyası (`vektor.json`, `ses.json`) var mı diye bakılır."""
    y = dict(onceki or {})
    for ad in ("vektor", "ses"):
        try:
            y[ad] = (_config_dir() / f"{ad}.json").is_file()
        except OSError:
            y.setdefault(ad, False)
    y.setdefault("gece_llm", False)
    y.setdefault("telegram", False)
    if surekli_acik is not None:
        y["surekli_acik"] = bool(surekli_acik)
    y.setdefault("surekli_acik", False)
    return {k: bool(v) for k, v in sorted(y.items())}


def _motor_surumu() -> str:
    from . import __version__
    return __version__


def kayit_tazele(root: Path, now: str, *, ad: str | None = None, surekli_acik: bool | None = None,
                 zorla: bool = False) -> dict:
    """Bu cihazın kasadaki kaydını yazar ya da tazeler. Değişiklik yoksa (aynı gün, aynı motor, aynı ad)
    dosyaya dokunmaz: her senkron fazladan commit üretmesin. Tanıtılmamış cihazda kayıt açılmaz.

    {"yazildi": bool, "yol": "cihazlar/<id>.json" | None, "kayit": dict | None, "neden": str}"""
    k = kimlik()
    if not k["tanitildi"]:
        return {"yazildi": False, "yol": None, "kayit": None, "neden": "tanitilmadi"}
    old = kayit_oku(root, k["id"]) or {}
    if old.get("durum") == CIKARILDI and not zorla:
        return {"yazildi": False, "yol": None, "kayit": old, "neden": "cikarildi"}
    gun = now[:10]
    eskiler = [x for x in old.get("eski") or [] if isinstance(x, str) and ESKI_RE.match(x)]
    if k["eski"] and k["eski"] not in eskiler:
        eskiler.append(k["eski"])
    rec = {
        "id": k["id"],
        "ad": ad or k["ad"] or old.get("ad") or gecici_ad(k["id"]),
        "os": os_ailesi(),
        "misafir": k["misafir"],
        "motor": _motor_surumu(),
        "yetenekler": yetenekler(surekli_acik, old.get("yetenekler") if isinstance(old.get("yetenekler"), dict) else None),
        "ozel_kayit": ozel_izinli(root, k),
        "eski": sorted(eskiler),
        "durum": ETKIN,
        "olusturma": old.get("olusturma") or k["olusturma"] or now,
        "guncelleme": gun,
    }
    if not zorla and old == rec:
        return {"yazildi": False, "yol": f"{KAYIT_DIR}/{k['id']}.json", "kayit": old, "neden": "degismedi"}
    _kayit_yaz(root, rec)
    return {"yazildi": True, "yol": f"{KAYIT_DIR}/{k['id']}.json", "kayit": rec, "neden": "yazildi"}


def tanit(root: Path, now: str, ad: str | None = None, surekli_acik: bool | None = None) -> dict:
    """Kimliği yoksa üretir, kaydı yazar. İnsan onayı gerekmez (yalnız bu cihazın kendi dosyaları).
    Misafirde yerel dosya yazılmaz; kayıt etiketle açılır."""
    if ad is not None and not ad_gecerli(ad):
        raise CihazError(f"geçersiz cihaz adı: {ad!r} (harf/rakam ile başlar; harf, rakam, . _ - ; en çok 32)")
    k, yeni = yerel_olustur(now, ad)
    if ad and not k["misafir"] and k["ad"] != ad:
        ad_degistir(root, now, ad)
        k = kimlik()
    res = kayit_tazele(root, now, ad=ad, surekli_acik=surekli_acik, zorla=True)
    return {"kimlik": kimlik(), "yeni": yeni, **res}


def ad_degistir(root: Path, now: str, ad: str) -> dict:
    """Yalnız adı değiştirir (kimlik sabit). Misafirin adı etikettir, değiştirilemez."""
    if not ad_gecerli(ad):
        raise CihazError(f"geçersiz cihaz adı: {ad!r} (harf/rakam ile başlar; harf, rakam, . _ - ; en çok 32)")
    k = kimlik()
    if k["misafir"]:
        raise CihazError("misafir cihazın adı BELLEK_CIHAZ etiketidir; değiştirilemez")
    if not k["tanitildi"]:
        raise CihazError("bu cihaz tanıtılmamış: önce `bellek cihaz tanit --ad <ad>`")
    cakisan = [r for r in kayitlar(root) if r.get("ad") == ad and r["id"] != k["id"] and r.get("durum") != CIKARILDI]
    if cakisan:
        raise CihazError(f"{ad!r} adı başka bir cihazda ({cakisan[0]['id']})")
    y = _yerel_oku() or {}
    onceki = y.get("ad")
    y["ad"] = ad
    _yerel_yaz(y)
    res = kayit_tazele(root, now, ad=ad, zorla=True) if (Path(root) / KAYIT_DIR / f"{k['id']}.json").exists() \
        else {"yazildi": False, "yol": None}
    return {"onceki": onceki, "yeni": ad, **res}


def bul(root: Path, ad_ya_da_id: str) -> dict | None:
    """Kayıtlarda kimlik, ad ya da eski damgayla arar (çıkarılmışlar dahil). Önce tam kimlik, sonra etkin kayıtta
    ad ya da eski damga, en son çıkarılmış kayıt: aynı adı taşıyan eski bir kayıt (ör. elle yazılmış ilk duet-web
    kaydı) bugünkü cihazın önüne geçmesin (S-135)."""
    rs = kayitlar(root)
    for r in rs:
        if r["id"] == ad_ya_da_id:
            return r
    eslesen = [r for r in rs if ad_ya_da_id == r.get("ad") or ad_ya_da_id in (r.get("eski") or [])]
    etkin = [r for r in eslesen if r.get("durum") != CIKARILDI]
    for grup in (etkin, eslesen):
        for r in grup:
            if r.get("ad") == ad_ya_da_id:
                return r
        if grup:
            return grup[0]
    return None


def cikar(root: Path, now: str, ad_ya_da_id: str) -> dict:
    """Kaydı "çıkarıldı" yapar (dosya silinmez: geçmiş izi kalır). Çağıran insan onayını ALMIŞ olmalı.
    Seçili yönetici çıkarılamaz (önce başka cihazda `yonetici-ol`). Dalı arşivlemek senkronun işidir (P2)."""
    r = bul(root, ad_ya_da_id)
    if r is None:
        raise CihazError(f"cihaz bulunamadı: {ad_ya_da_id!r}")
    if r.get("durum") == CIKARILDI:
        return {"zaten": True, "kayit": r, "yol": f"{KAYIT_DIR}/{r['id']}.json"}
    if ayar(root).get("yonetici") == r["id"]:
        raise CihazError(f"{r.get('ad') or r['id']} seçili yönetici; önce başka bir cihazda `bellek cihaz yonetici-ol`")
    r = {**r, "durum": CIKARILDI, "cikarilma": now}
    _kayit_yaz(root, r)
    return {"zaten": False, "kayit": r, "yol": f"{KAYIT_DIR}/{r['id']}.json"}


# ---------------------------------------------------------------- politika (policy.json "cihazlar")


def _policy_file(root: Path) -> dict | None:
    from . import gate
    return gate.load_policy_file(root)


def ayar(root: Path) -> dict:
    """`policy.json` → {"mod": ..., "yonetici": id | None, "ozel": {id: bool}, "hata"?: str}.
    Okunamayan politika: mod tek-dal (bugünkü davranış), yönetici yok, `hata` dolu."""
    try:
        pol = _policy_file(root) or {}
    except (OSError, ValueError):
        return {"mod": VARSAYILAN_MOD, "yonetici": None, "ozel": {}, "hata": "policy.json okunamadı"}
    v = pol.get(AYAR)
    if not isinstance(v, dict):
        return {"mod": VARSAYILAN_MOD, "yonetici": None, "ozel": {}}
    m = v.get("mod") if v.get("mod") in MODLAR else VARSAYILAN_MOD
    y = v.get("yonetici") if isinstance(v.get("yonetici"), str) and v.get("yonetici") else None
    oz = v.get("ozel") if isinstance(v.get("ozel"), dict) else {}
    return {"mod": m, "yonetici": y, "ozel": {k: b for k, b in oz.items() if isinstance(k, str) and isinstance(b, bool)}}


def _ayar_yaz(root: Path, **degis) -> dict:
    """`policy.json`daki `cihazlar` anahtarını atomik yazar; öteki anahtarlar ve kuralları olduğu gibi kalır.
    Çağıran, gevşeten değişiklik için insan onayını almış ve commit'i motor komutu olarak atmalı."""
    root = Path(root)
    try:
        pol = _policy_file(root)
    except (OSError, ValueError) as e:
        raise CihazError(f"policy.json okunamadı ({type(e).__name__}); düzelt: `bellek doctor`") from e
    if pol is None:
        raise CihazError("policy.json yok (`bellek init` ya da `bellek setup`)")
    old = pol.get(AYAR) if isinstance(pol.get(AYAR), dict) else {}
    new = {**old, **degis}
    new = {k: v for k, v in new.items() if v is not None and v != {}}
    pol[AYAR] = new
    from . import bakim
    p = root / "policy.json"
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    fd = bakim.open_private(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(json.dumps(pol, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return {"onceki": old, "yeni": new}


def yonetici_yaz(root: Path, now: str) -> dict:
    """Bu cihazı yönetici yapar. Çağıran insan onayını ALMIŞ olmalı (ajan kendini yönetici yapamaz: CLI
    etkileşimli terminal ve kullanıcı onayı ister). Misafir ve tanıtılmamış cihaz yönetici olamaz."""
    k = kimlik()
    if k["misafir"]:
        raise CihazError("misafir cihaz (BELLEK_CIHAZ) yönetici olamaz: her oturum yeni makinede açılır")
    if not k["tanitildi"]:
        raise CihazError("bu cihaz tanıtılmamış: önce `bellek cihaz tanit --ad <ad>`")
    r = kayit_oku(root, k["id"])
    if r and r.get("durum") == CIKARILDI:
        raise CihazError("bu cihazın kaydı çıkarılmış; önce `bellek cihaz tanit` ile yeniden tanıt")
    res = _ayar_yaz(root, yonetici=k["id"], mod=ayar(root)["mod"])
    kayit_tazele(root, now, zorla=not r)
    return {**res, "yonetici": k["id"], "ad": k["ad"]}


def mod_yaz(root: Path, yeni: str) -> dict:
    """Senkron modunu yazar. Çağıran insan onayını ALMIŞ olmalı. Dallı mod seçili bir yönetici ister."""
    if yeni not in MODLAR:
        raise CihazError(f"bilinmeyen mod: {yeni!r} ({', '.join(MODLAR)})")
    a = ayar(root)
    if a.get("hata"):
        raise CihazError(a["hata"])
    if yeni == "dalli" and not a["yonetici"]:
        raise CihazError("dallı mod için önce bir yönetici seç: yönetici olacak cihazda `bellek cihaz yonetici-ol`")
    return _ayar_yaz(root, mod=yeni)


def ozel_yaz(root: Path, izin: bool, cid: str | None = None) -> dict:
    """Bu (ya da verilen) cihazın özel kayıt iznini `policy.json`a yazar. KAPATMAK onaysızdır (güvenli);
    AÇMAK için çağıran insan onayını almış olmalı."""
    cid = cid or kimlik()["id"]
    oz = dict(ayar(root)["ozel"])
    oz[cid] = bool(izin)
    return _ayar_yaz(root, ozel=oz)


# ---------------------------------------------------------------- arayüz (P2/P3/P4)


def mod(root: Path) -> str:
    """"tek-dal" (varsayılan, bugünkü senkron) ya da "dalli" (cihaz dalları). Okunamayan politika tek-dal'dır."""
    return ayar(root)["mod"]


def rol(root: Path, k: dict | None = None) -> str:
    """Bu cihazın rolü. Yönetici seçilmemişse her cihaz yöneticidir (bugünkü eşit cihazlar). Seçilmişse yalnız
    o kimlik yöneticidir. Politika okunamazsa uydu (tekil işler fail-closed durur; senkron tek-dal kalır)."""
    a = ayar(root)
    if a.get("hata"):
        return UYDU
    if not a["yonetici"]:
        return YONETICI
    k = k or kimlik()
    return YONETICI if a["yonetici"] == k["id"] and not k["misafir"] else UYDU


def yonetici_mi(root: Path) -> bool:
    return rol(root) == YONETICI


def ozel_izinli(root: Path, k: dict | None = None) -> bool:
    """Bu cihaz private ve kişisel kayıtları indeksleyip karta/aramaya koyabilir mi? `policy.json`daki açık
    karar önce gelir; yoksa misafir HAYIR, öteki cihazlar EVET (bugünkü davranış). Okunamayan politika:
    misafir hayır, öteki evet (bugünkü davranış bozulmasın; misafir yine kapalı)."""
    k = k or kimlik()
    karar = ayar(root)["ozel"].get(k["id"])
    if isinstance(karar, bool):
        return karar
    return not k["misafir"]


def durum(root: Path) -> dict:
    """Bu cihazın tam özeti: kimlik + rol + mod + özel izin + kasadaki kayıt."""
    k = kimlik()
    a = ayar(root)
    return {"kimlik": k, "rol": rol(root, k), "mod": a["mod"], "yonetici": a["yonetici"],
            "yonetici_secili": bool(a["yonetici"]), "ozel_izinli": ozel_izinli(root, k),
            "kayit": kayit_oku(root, k["id"]) if k["tanitildi"] else None,
            **({"hata": a["hata"]} if a.get("hata") else {})}


def son_gorulme(root: Path, kimlikler) -> str | None:
    """Verilen kimliklerden (yeni ve eski damgalar) birini taşıyan en yeni commit'in zamanı, bütün dallarda.
    Son görülmeyi kayıt dosyası değil commit söyler: her senkron fazladan commit üretmez."""
    from . import vcs
    ids = [i for i in kimlikler if isinstance(i, str) and i]
    if not ids or not vcs.is_repo(root):
        return None
    args = ["log", "--all", "-1", "--format=%cI", "-F"]
    for i in ids:
        args.append(f"--grep={vcs.DEVICE_TRAILER}: {i}")
    try:
        r = vcs._git(root, *args)
    except (OSError, RuntimeError):
        return None
    out = r.stdout.strip() if r.returncode == 0 else ""
    return out or None


def liste(root: Path) -> list[dict]:
    """Kayıtlar + rol + son görülme. Eski damgalar kayıttaki `eski` listesiyle yeni kimliğe eşlenir."""
    a = ayar(root)
    me = kimlik()
    out = []
    for r in kayitlar(root):
        if a["yonetici"]:
            rl = YONETICI if r["id"] == a["yonetici"] else UYDU
        else:
            rl = YONETICI
        out.append({"id": r["id"], "ad": r.get("ad"), "rol": rl, "durum": r.get("durum") or ETKIN,
                    "misafir": bool(r.get("misafir")), "motor": r.get("motor"), "os": r.get("os"),
                    "bu_cihaz": r["id"] == me["id"],
                    "son_gorulme": son_gorulme(root, [r["id"], *(r.get("eski") or [])])})
    return out
