"""Kasa kutusu (S-198): cihazlar arası ajan işi, durum, ileti ve onay; SSH'siz, kasanın özel uzak deposu üzerinden.

Kasa senkronu dakikalar sürer ve her adımı geçmişe commit olarak yazar. Kutu aynı özel depoyu kullanır ama kasanın
dallarına, dosyalarına ve geçmişine dokunmaz: her cihazın TEK ref'i vardır (`refs/bellek-kutu/<cihaz>`), içinde tek
imzalı JSON durur ve her yayın öncekinin yerine geçer. Ref'i yalnız sahibi yazar: çakışma ve birikme olmaz.

Kutudaki alanlar (yazan cihazın gözünden):
  isler    verdiğim ajan işleri            durum   bana verilen işlerin durumu
  ileti    öteki cihaza geçici ileti       alindi  işlediğim iletilerin anahtarları
  onay     bu uyduda bekleyen onaylar      karar   ötekinin onayları için imzalı kararlar (bkz. uyduonay)
  onay_sonuc  kararın uydudaki sonucu      bildirildi  kullanıcıya söylenmiş iş durumları

Güven. Depoya yazabilmek yetmez: kutu, yazan cihazın ed25519 anahtarıyla imzalıdır ve yalnız bu cihazda insan
onayıyla eklenmiş (`bellek kutu es-ekle`) anahtar geçer. Sıra sayısı geriye giden (eski kutuyu yeniden koyan) yayın
alınmaz. Ne çalışacağına alan cihazın YEREL izni karar verir (`~/.config/bellek/kutu.json`): iş alınan cihazlar, ajanlar,
projeler. Varsayılan boştur. İş yalnız ajan adı, proje adı ve metin taşır; komut, yol ve test komutu taşıyamaz.

Bir kez çalışma. İşin hedefi tek cihazdır; durum `suruyor` diske yazılmadan ajan başlamaz ve başlamış iş hiçbir koşulda
yeniden başlatılmaz: süreç ölürse durum `kesildi` olur, karar kullanıcınındır. Durum dosyası yiter, bozulur ya da eski
bir yedekten dönerse kendi imzalı kutusundan tamamlanır; bu bitmeden iş alınmaz ve kutu yayınlanmaz (`_kendini_kur`).
Haberi kutuya gitmemiş başlangıcı `basladi/<iş>` izi gösterir. İz yoksa iş çalışır; bilinemiyorsa `kesildi` olur.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__, cihaz, isler, uyduonay, uzakonay, vcs
from . import soru
from ._io import O_BINARY

REF = "refs/bellek-kutu/"
AMAC = "bellek-kutu-v1"
SURUM = 1
IZIN_DOSYA = "kutu.json"
AJANLAR = ("claude", "codex", "opencode", "agy")
HIZLI_SN, YAVAS_SN = 8.0, 30.0   # uzağa bakma aralığı: iş, ileti ya da onay açıkken / boştayken
YAYIN_ARASI_SN = 3.0
NABIZ_SN = 300.0                 # değişiklik yokken "açığım" yayını (geçmişe commit eklemez)
KAPALI_SN = 2 * NABIZ_SN + 60
IMZA_BEKLE_SN = 180.0            # doğrulanmayan kutu bu kadar sürerse uyarılır: anahtar yenilemede iki taraf aynı anda geçemez
YETENEK_SN = 3600.0               # cihaz karşılaştırması özetinin yenilenme aralığı
MOTOR_BEKLE_SN = 10.0            # güncellenen motor bu kadar değişmeden durursa servis yeni sürüme geçer
ILETI_OMRU_SN = 3600
SAKLA_SN = 14 * 86400
KUTU_AZAMI = 4 * 1024 * 1024
OZET_AZAMI = 6000
AJAN_ZAMAN_ASIMI = 2 * 3600
PROJE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
IS_RE = re.compile(r"\d{4}-\d{2}-\d{2}-\d{4}-[a-z0-9][a-z0-9._-]{0,100}")
ANAHTAR_RE = re.compile(r"[A-Za-z0-9:._-]{1,80}")

ALINDI, SURUYOR, BITTI, HATA, REDDEDILDI, ZAMAN_ASIMI, CAKISMA, INCELEME, KESILDI, IPTAL = (
    "alindi", "suruyor", "bitti", "hata", "reddedildi", "zaman_asimi", "cakisma", "inceleme", "kesildi", "iptal")
SON_DURUMLAR = (BITTI, HATA, REDDEDILDI, ZAMAN_ASIMI, CAKISMA, INCELEME, KESILDI, IPTAL)
DURUMLAR = (ALINDI, SURUYOR, *SON_DURUMLAR)
BEKLIYOR, SURESI_DOLDU = isler.BEKLIYOR, isler.SURESI_DOLDU


class KutuError(RuntimeError):
    pass


# ---------------------------------------------------------------- yerel dosyalar


def _json_oku(p: Path) -> dict:
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def _json_yaz(p: Path, v: dict) -> None:
    """Atomik ve kalıcı (fsync): `suruyor` diske inmeden ajan başlamamalı."""
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | O_BINARY, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(json.dumps(v, ensure_ascii=False, sort_keys=True).encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def dizin(root: Path) -> Path:
    x = os.environ.get("XDG_STATE_HOME")
    kok = Path(x) if x and Path(x).is_absolute() else Path.home() / ".local" / "state"
    return kok / "bellek" / "kutu" / hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:12]


def izin_yolu() -> Path:
    return cihaz._config_dir() / IZIN_DOSYA


def izin_oku() -> dict:
    """{"esler": {cid: {"ad", "anahtar", "is_al"}}, "ajanlar": [...], "projeler": {ad: {...}}}. Bozuk kısım yok sayılır."""
    v = _json_oku(izin_yolu())
    esler = {k: {"ad": str(e.get("ad") or k), "anahtar": e["anahtar"], "is_al": e.get("is_al") is True,
                 **({"tam": True} if e.get("tam") is True else {})}
             for k, e in (v.get("esler") or {}).items()
             if isinstance(e, dict) and isinstance(e.get("anahtar"), str) and uyduonay.ACIK_RE.fullmatch(e["anahtar"])} \
        if isinstance(v.get("esler"), dict) else {}
    ajanlar = [a for a in v.get("ajanlar") or [] if a in AJANLAR] if isinstance(v.get("ajanlar"), list) else []
    projeler = {}
    for ad, p in (v.get("projeler") or {}).items() if isinstance(v.get("projeler"), dict) else ():
        with contextlib.suppress(KutuError):
            projeler[ad] = proje_dogrula(ad, p)
    return {"esler": esler, "ajanlar": ajanlar, "projeler": projeler}


def proje_dogrula(ad: str, p) -> dict:
    if not PROJE_RE.fullmatch(ad or "") or not isinstance(p, dict):
        raise KutuError(f"proje adı geçersiz: {ad!r}")
    if not isinstance(p.get("yol"), str) or not os.path.isabs(p["yol"]):
        raise KutuError(f"{ad}: yol tam yol olmalı")
    dal = p.get("dal") or "main"
    if not isinstance(dal, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,99}", dal) or ".." in dal:
        raise KutuError(f"{ad}: dal adı geçersiz: {dal!r}")
    test = p.get("test") or []
    if not isinstance(test, list) or not all(isinstance(x, str) and x for x in test):
        raise KutuError(f"{ad}: test komutu sözcük listesi olmalı")
    birlestir = p.get("birlestir") is True
    if birlestir and not test:
        raise KutuError(f"{ad}: test komutu olmadan birleştirme izni verilmez")
    uzak = p.get("uzak") or ""
    if not isinstance(uzak, str) or uzak.startswith("-"):
        raise KutuError(f"{ad}: uzak adres geçersiz")
    return {"yol": p["yol"], "dal": dal, "test": test, "gonder": birlestir or p.get("gonder") is True,
            "birlestir": birlestir, "uzak": uzak}


def izin_yaz(v: dict) -> None:
    _json_yaz(izin_yolu(), {**v, "surum": SURUM})


def anahtar_yolu() -> Path:
    return cihaz._config_dir() / "kutu-anahtar" / "id_ed25519"


def acik_anahtar(olustur: bool = False) -> str | None:
    y = anahtar_yolu()
    if olustur and y.exists():
        uyduonay.cifti_onar(y)
    elif olustur and not uyduonay.anahtar_uret(y, AMAC):
        raise KutuError("imza anahtarı üretilemedi (ssh-keygen gerekir)")
    try:
        a = " ".join(y.with_suffix(".pub").read_text(encoding="ascii").split()[:2])
    except (OSError, ValueError):
        return None
    return a if uyduonay.ACIK_RE.fullmatch(a) else None


# ---------------------------------------------------------------- durum dosyası

_BOLUMLER = ("isler", "durum", "ileti", "alindi", "onay", "karar", "onay_sonuc", "bildirildi")


@contextlib.contextmanager
def _kilit(root: Path):
    from .locking import WaitLock
    with WaitLock(dizin(root) / "durum.kilit", timeout=20):
        yield


def _basladi_yolu(root: Path, iid: str) -> Path:
    return dizin(root) / "basladi" / iid


def _durum_yolu(root: Path) -> Path:
    return dizin(root) / "durum.json"


def durum_oku(root: Path) -> dict:
    d = _json_oku(_durum_yolu(root))
    for b in (*_BOLUMLER, "verilen", "esler"):
        if not isinstance(d.get(b), dict):
            d[b] = {}
    return d


@contextlib.contextmanager
def degistir(root: Path):
    """Durumu kilit altında okur, değiştirir, yazar. Yayınlanan bölüm değiştiyse `kirli` işaretlenir."""
    with _kilit(root):
        d = durum_oku(root)
        once = json.dumps(d, sort_keys=True)
        yayin = json.dumps([d[b] for b in _BOLUMLER], sort_keys=True)
        yield d
        if json.dumps([d[b] for b in _BOLUMLER], sort_keys=True) != yayin:
            d["kirli"] = int(d.get("kirli") or 0) + 1
        if json.dumps(d, sort_keys=True) != once:
            _json_yaz(_durum_yolu(root), d)


def _zaman(ts) -> float:
    t = isler._parse(ts)
    return t.timestamp() if t else 0.0


def _iso(t: float) -> str:
    return isler._fmt(datetime.fromtimestamp(t, timezone.utc))


# ---------------------------------------------------------------- taşıma (git)


def _uzak(root: Path) -> str:
    from . import senkron
    ayar = senkron.otomatik_ayar(root)
    if not ayar["otomatik"]:
        raise KutuError("otomatik senkron kapalı; kutu kullanılmaz (`bellek sync otomatik --ac`)")
    url = senkron.remote_url(root, ayar["uzak"])
    if not url:
        raise KutuError("kasanın uzak deposu yok (`bellek github kur`)")
    return url


def _depo(root: Path) -> Path:
    d = dizin(root) / "depo.git"
    if not (d / "HEAD").exists():
        d.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        r = vcs._git(d.parent, "init", "-q", "--bare", str(d))
        if r.returncode:
            raise KutuError(f"kutu deposu açılamadı: {r.stderr.strip()[-200:]}")
    return d


def _kimlik_ayari(root: Path) -> list[str]:
    """Kasanın kendi git ayarındaki kimlik yardımcısı ve ssh komutu kutuda da geçerli olsun."""
    r = vcs._git(root, "config", "--local", "--null", "--get-regexp", r"^(credential\..*|core\.sshcommand)$")
    out = []
    for kayit in r.stdout.split("\0") if r.returncode == 0 else ():
        ad, _, deger = kayit.partition("\n")
        if ad:
            out += ["-c", f"{ad}={deger}"]
    return out


def _ag(root: Path, *args: str) -> subprocess.CompletedProcess:
    from . import senkron
    try:
        return senkron._git_net(_depo(root), *_kimlik_ayari(root), *args, timeout=60)
    except (subprocess.SubprocessError, OSError) as e:
        raise KutuError(f"git {args[0]}: {type(e).__name__}") from None


def _tamam(r: subprocess.CompletedProcess, ne: str) -> str:
    if r.returncode:
        hata = r.stderr if isinstance(r.stderr, str) else (r.stderr or b"").decode("utf-8", "replace")
        raise KutuError(f"{ne}: {' '.join(hata.split())[-300:]}")
    return r.stdout.strip() if isinstance(r.stdout, str) else r.stdout.decode("ascii").strip()


def _imzala(veri: bytes) -> str:
    r = uyduonay._keygen(["-Y", "sign", "-f", str(anahtar_yolu()), "-n", AMAC], veri)
    if r is None or r.returncode:
        raise KutuError("kutu imzalanamadı (`bellek kutu kur`)")
    return r.stdout.decode("ascii")


def yayinla(root: Path, kapaniyor: bool = False) -> bool:
    """Kendi ref'ini bu anki durumla değiştirir. Uzağın gizli olduğu doğrulanamazsa hiçbir şey göndermez."""
    from . import senkron
    if not _uzlasti(root):  # yiten durumun tek kopyası uzaktaki kutu olabilir: üzerine yazma
        return False
    k = cihaz.kimlik()
    url = _uzak(root)
    gz = senkron.gizlilik_karari(root, url, isler.utcnow())
    if not gz["ok"]:
        raise KutuError("gönderilmedi: uzak deponun gizli olduğu doğrulanamadı")
    with degistir(root) as d:
        kirli = d.get("kirli") or 0
        # Saat tabanlı sıra: durum dosyası silinse de öteki cihazların gördüğü sayının altına düşmez.
        d["sira"] = sira = max(int(d.get("sira") or 0) + 1, int(time.time() * 1000))
        govde = {"amac": AMAC, "surum": SURUM, "cihaz": k["id"], "ad": k.get("ad") or k["id"], "sira": sira,
                 "kapaniyor": kapaniyor, "motor": __version__, "yetenek": d.get("yetenek") or {},
                 **{b: d[b] for b in _BOLUMLER}}
    # Yalnız mevcut yayınlarda, kilidin dışında. Özet değişikliği kirli bayrağını kurmaz.
    from . import kutu_oturum
    try:
        rows = kutu_oturum.topla(root)
        govde.update(oturumlar=rows, oturum_t=int(time.time()))
    except (OSError, ValueError, RecursionError) as e:  # bozuk bir oturum kutu işlerini durdurmasın
        print(f"kutu: oturum özeti atlandı ({type(e).__name__})", file=sys.stderr)
    veri = json.dumps(govde, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if len(veri) > KUTU_AZAMI and "oturumlar" in govde:
        del govde["oturumlar"], govde["oturum_t"]
        veri = json.dumps(govde, ensure_ascii=False, sort_keys=True).encode("utf-8")
    if len(veri) > KUTU_AZAMI:
        raise KutuError("kutu çok büyük")
    acik = acik_anahtar()
    depo, blob = _depo(root), []
    for icerik in (veri, _imzala(veri).encode("ascii")):
        blob.append(_tamam(vcs._git_bytes(depo, "hash-object", "-w", "--stdin", data=icerik), "hash-object"))
    agac = _tamam(vcs._git_bytes(depo, "mktree", data=(f"100644 blob {blob[0]}\tkutu.json\n"
                                                     f"100644 blob {blob[1]}\tkutu.sig\n").encode()), "mktree")
    c = _tamam(vcs._git(depo, *vcs.FALLBACK_ID, "commit-tree", agac, "-m", "bellek kutusu"), "commit-tree")
    _tamam(_ag(root, "push", "--quiet", "--force", url, f"{c}:{REF}{k['id']}"), "kutu gönderilemedi")
    with degistir(root) as d:
        if (d.get("kirli") or 0) == kirli:  # gönderirken yeni değişiklik gelmediyse
            d["kirli"] = 0
        d["yayin_t"], d["yayin_anahtar"] = time.time(), acik
    return True


def _coz(root: Path, cid: str, acik: str) -> dict | None:
    """Yerel kopyadaki ref → imzası doğrulanmış kutu. İmzasız, başka cihazın ya da bozuk kutu None."""
    depo, ham = _depo(root), []
    for ad in ("kutu.json", "kutu.sig"):
        boy = vcs._git(depo, "cat-file", "-s", f"{REF}{cid}:{ad}")
        if boy.returncode or int(boy.stdout) > KUTU_AZAMI:
            return None
        ham.append(vcs._git_bytes(depo, "cat-file", "blob", f"{REF}{cid}:{ad}", data=b"").stdout)
    if not uyduonay.imza_dogru(acik, ham[0], ham[1].decode("ascii", "replace"), AMAC):
        return None
    try:
        v = json.loads(ham[0])
    except ValueError:
        return None
    if (not isinstance(v, dict) or v.get("amac") != AMAC or v.get("surum") != SURUM or v.get("cihaz") != cid
            or not isinstance(v.get("sira"), int) or not all(isinstance(v.get(b), dict) for b in _BOLUMLER)):
        return None
    return v


def _es_yolu(root: Path, cid: str) -> Path:
    return dizin(root) / "es" / f"{cid}.json"


def es_kutusu(root: Path, cid: str) -> dict:
    v = _json_oku(_es_yolu(root, cid))
    return v if v.get("cihaz") == cid else {}


def getir(root: Path) -> list[str]:
    """Bütün kutuları çeker; doğrulanan ve ileri giden kutular işlenir. Dönüş: reddedilen kutuların nedenleri."""
    k, izin, sorun = cihaz.kimlik(), izin_oku(), []
    # Tek ucuz soru hem kutuları hem kasanın dallarını gösterir; veri yalnız kutu değişmişse indirilir.
    uclar = {ref: c for c, _, ref in (s.partition("\t") for s in _tamam(
        _ag(root, "ls-remote", "--quiet", _uzak(root), f"{REF}*", "refs/heads/*"), "kutular alınamadı").splitlines())}
    r = vcs._git(_depo(root), "for-each-ref", "--format=%(objectname)%09%(refname)", REF)
    yerel = {ref: c for c, _, ref in (s.partition("\t") for s in r.stdout.splitlines())}
    if any(yerel.get(ref) != c for ref, c in uclar.items() if ref.startswith(REF)):
        _tamam(_ag(root, "fetch", "--quiet", "--no-tags", "--force", _uzak(root), f"{REF}*:{REF}*"), "kutular alınamadı")
    _kasa_tetikle(root, {ref[len("refs/heads/"):]: c for ref, c in uclar.items() if ref.startswith("refs/heads/")})
    _kendini_kur(root, k)
    for cid, es in izin["esler"].items():
        if vcs._git(_depo(root), "rev-parse", "-q", "--verify", f"{REF}{cid}").returncode:
            continue
        kay = cihaz.kayit_oku(root, cid)
        if kay is not None and kay.get("durum") == cihaz.CIKARILDI:
            sorun.append(f"{es['ad']}: cihaz çıkarılmış")
            continue
        v = _coz(root, cid, es["anahtar"])
        if v is None:
            # Kutu hiçbir durumda alınmaz; yalnız uyarı, kısa süren anahtar yenilemesinde söylenmesin diye bekler.
            with degistir(root) as d:
                ilk = d["esler"].setdefault(cid, {}).setdefault("imzasiz_t", time.time())
            if time.time() - ilk >= IMZA_BEKLE_SN:
                sorun.append(f"{es['ad']}: kutu imzası doğrulanamadı")
            continue
        with degistir(root) as d:
            e = d["esler"].setdefault(cid, {})
            e.pop("imzasiz_t", None)
            if v["sira"] < e.get("sira", 0):
                sorun.append(f"{es['ad']}: eski kutu yeniden konmuş; alınmadı")
                continue
            if v["sira"] == e.get("sira"):
                continue
            _json_yaz(_es_yolu(root, cid), v)
            _isle(root, d, k, izin, cid, v)
            e.update(sira=v["sira"], t=time.time(), kapaniyor=v.get("kapaniyor") is True)
    return sorun


_tetiklenen: dict[str, tuple[tuple, float]] = {}


def _kasa_tetikle(root: Path, uclar: dict[str, str]) -> None:
    """Başka cihaz kasaya yazmışsa ya da bu cihazda gönderilmemiş kayıt varsa otomatik senkronu hemen başlatır (en kısa aralığa senkron kendisi uyar). Aynı uçlar
    için yineleme 5 dakikada birdir: birleştirilemeyen bir dal servisi döngüye sokmaz."""
    from . import senkron
    iz, son = (uclar, senkron._head(root)), _tetiklenen.get(str(root))
    if son and son[0] == iz and time.monotonic() - son[1] < NABIZ_SN:
        return
    if (senkron.gelen_var(root, uclar) or senkron.giden_var(root, uclar)) \
            and senkron.spawn_auto(root, isler.utcnow()).get("tetiklendi"):
        _tetiklenen[str(root)] = (iz, time.monotonic())


_uzlasan: set[str] = set()
YARIM_IZ = "Bu iş bu cihazda daha önce başlamış, sonucu yerel kayıtla birlikte yitmiş. İki kez çalışmasın diye yeniden başlatılmadı."
BILINMIYOR = "Bu cihazın yerel iş kaydı yitti; işin başlayıp başlamadığı bilinmiyor. İki kez çalışmasın diye başlatılmadı, gerekirse yeniden verin."


def _uzlasti(root: Path) -> bool:
    return str(root) in _uzlasan and durum_oku(root).get("uzlasti") is True


def _kendini_kur(root: Path, k: dict) -> None:
    """Süreç başına bir kez (ve durum dosyası yitince): yerel durum kendi yayınladığı kutudan gerideyse ondan tamamlanır.
    Dosyanın varlığına bakılmaz: ağsız açılış ya da bir komut onu boş açmış olabilir."""
    if _uzlasti(root):
        return
    var = not vcs._git(_depo(root), "rev-parse", "-q", "--verify", f"{REF}{k['id']}").returncode
    acik = acik_anahtar()
    v = _coz(root, k["id"], acik) if var and acik else None
    izli = _basladi_yolu(root, "x").parent.is_dir()
    with degistir(root) as d:
        yerel = int(d.get("sira") or 0)
        geri = v is not None and v["sira"] > yerel
        if geri:
            for b in _BOLUMLER:
                d[b] = {**v[b], **d[b]}
            for iid, kay in v["durum"].items():
                if d["durum"][iid]["durum"] not in SON_DURUMLAR:
                    d["durum"][iid] = dict(kay)
                if d["durum"][iid]["durum"] != ALINDI:
                    d.get("alinan", {}).pop(iid, None)
                elif iid not in d.get("alinan", {}):
                    if izli:  # `basladi` izi karar verir: işi veren cihazın kutusundan yeniden alınır
                        del d["durum"][iid]
                    else:
                        d["durum"][iid].update(durum=KESILDI, zaman=_iso(time.time()), ozet=BILINMIYOR)
            for i, j in v["isler"].items():
                d["verilen"].setdefault(i, {"is": j})
            for e in d["esler"].values():
                if e.get("sira"):
                    e["sira"] -= 1  # görülmüş kutu bir kez daha işlensin
            d["sira"] = v["sira"]
        elif var and v is None and not yerel:  # kendi kutusu var ama okunamıyor (anahtar da değişmiş)
            d["belirsiz"] = _iso(time.time())
        d["uzlasti"] = True
    if geri:
        yarim_kalanlar(root)
    _basladi_yolu(root, "x").parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    _uzlasan.add(str(root))


# ---------------------------------------------------------------- gelen kutuyu işleme


def is_sorunu(j, cid: str, bana: str, izin: dict, simdi: float) -> str | None:
    """İş kaydının biçimi ve yerel izin. None: çalışabilir."""
    if not isinstance(j, dict) or not all(isinstance(j.get(a), str) for a in ("id", "baslik", "ajan", "proje", "metin",
                                                                             "kimden", "kime", "olusturma", "son", "devam")):
        return "iş kaydı bozuk"
    if j["kimden"] != cid or j["kime"] != bana or not IS_RE.fullmatch(j["id"]):
        return "iş kaydı bozuk"
    if not j["metin"].strip() or len(j["metin"]) > isler.METIN_AZAMI or len(j["baslik"]) > isler.BASLIK_AZAMI:
        return "iş metni geçersiz"
    if j["devam"] and not IS_RE.fullmatch(j["devam"]):
        return "iş kaydı bozuk"
    bas, son = _zaman(j["olusturma"]), _zaman(j["son"])
    if not 0 < son - bas <= isler.AZAMI_SURE_SAAT * 3600 or bas > simdi + isler.SAAT_KAYMASI.total_seconds():
        return "iş süresi geçersiz"
    if son < simdi:
        return "iş süresi dolmuş"
    if not (izin["esler"].get(cid) or {}).get("is_al"):
        return "bu cihaz o cihazdan iş almıyor (`bellek kutu izin`)"
    if j["ajan"] not in izin["ajanlar"]:
        return f"bu cihazda {j['ajan']} ajanına izin yok (izinli: {', '.join(izin['ajanlar']) or 'yok'})"
    if j["proje"] and j["proje"] not in izin["projeler"]:
        return f"bu cihazda '{j['proje'][:64]}' projesine izin yok (izinli: {', '.join(izin['projeler']) or 'yok'})"
    return None


def _isle(root: Path, d: dict, k: dict, izin: dict, cid: str, v: dict) -> None:
    simdi = time.time()
    # Bana verilen işler
    for iid, j in v["isler"].items():
        if not isinstance(j, dict) or j.get("kime") != k["id"] or not IS_RE.fullmatch(iid) or j.get("id") != iid:
            continue
        kay = d["durum"].get(iid)
        if kay is None:
            sorun = is_sorunu(j, cid, k["id"], izin, simdi)
            if not sorun and j.get("iptal") is True:
                sorun = "başlamadan iptal edildi"
            durum = ALINDI if not sorun else IPTAL if j.get("iptal") is True else REDDEDILDI
            if _basladi_yolu(root, iid).exists():
                durum, sorun = KESILDI, YARIM_IZ
            elif not sorun and _zaman(j["olusturma"]) <= _zaman(d.get("belirsiz")):
                durum, sorun = KESILDI, BILINMIYOR
            d["durum"][iid] = {"durum": durum, "kimden": cid, "zaman": _iso(simdi),
                               "baslik": str(j.get("baslik"))[:isler.BASLIK_AZAMI], "ozet": sorun or "",
                               "ajan": str(j.get("ajan"))[:20], "proje": str(j.get("proje"))[:64]}
            if not sorun:
                d.setdefault("alinan", {})[iid] = j
        elif kay.get("kimden") == cid and j.get("iptal") is True and kay["durum"] in (ALINDI, SURUYOR):
            if kay["durum"] == ALINDI:
                kay.update(durum=IPTAL, zaman=_iso(simdi), ozet="başlamadan iptal edildi")
                d.setdefault("alinan", {}).pop(iid, None)
            else:
                d.setdefault("iptal", {})[iid] = True
    # Kapanmış iş, veren sonucu alıp listesinden çıkarınca düşer. İş süresi dolmadan silinmez (yineleme koruması).
    for iid, kay in list(d["durum"].items()):
        if (kay.get("kimden") == cid and kay["durum"] in SON_DURUMLAR and iid not in v["isler"]
                and simdi - _zaman(kay["zaman"]) > SAKLA_SN):
            del d["durum"][iid]
            _basladi_yolu(root, iid).unlink(missing_ok=True)
    # Verdiğim işlerin durumu
    for iid, kay in v["durum"].items():
        w = d["verilen"].get(iid)
        if not w or w["is"]["kime"] != cid or not isinstance(kay, dict) or kay.get("durum") not in DURUMLAR:
            continue
        w["durum"] = {a: str(kay[a])[:OZET_AZAMI] for a in ("durum", "zaman", "ozet", "dal", "commit") if a in kay}
        if sorular := soru.dogrula(kay.get("sorular")):
            w["durum"]["sorular"] = sorular
        if kay["durum"] in SON_DURUMLAR:
            d["isler"].pop(iid, None)
    # İletiler
    for a, i in v["ileti"].items():
        if (isinstance(i, dict) and i.get("kime") == k["id"] and ANAHTAR_RE.fullmatch(a) and a not in d["alindi"]
                and isinstance(i.get("son"), (int, float)) and i["son"] > simdi):
            d.setdefault("gelen", {}).setdefault(f"{cid}/{a}", {"kimden": cid, "anahtar": a, "veri": i.get("veri"),
                                                                 "son": i["son"]})
    for a, i in list(d["ileti"].items()):
        if i["kime"] == cid and a in v["alindi"]:
            del d["ileti"][a]
    for a, i in list(d["alindi"].items()):
        if i.get("kimden") == cid and a not in v["ileti"]:
            del d["alindi"][a]
    # Onay kararı uyduda sonuçlandıysa kararı kutudan çıkar
    for iid in list(d["karar"]):
        if d["karar"][iid].get("kime") == cid and iid not in v["onay"]:
            del d["karar"][iid]


def _temizle(d: dict) -> None:
    simdi = time.time()
    for a, i in list(d["ileti"].items()):
        if i["son"] < simdi:
            del d["ileti"][a]
    for a, i in list(d.get("gelen", {}).items()):
        if i["son"] < simdi:
            del d["gelen"][a]
    for iid, j in list(d["isler"].items()):
        # Süresi dolan ama alınmamış iş: hedef zaten almaz; gecikmiş "alındı" haberi için bir gün daha dursun.
        if simdi > _zaman(j["son"]) + 86400 and not (d["verilen"].get(iid) or {}).get("durum"):
            del d["isler"][iid]
    for iid, w in list(d["verilen"].items()):
        if iid not in d["isler"] and simdi - _zaman((w.get("durum") or {}).get("zaman") or w["is"]["son"]) > SAKLA_SN:
            del d["verilen"][iid]
    for iid in list(d["bildirildi"]):
        if iid not in d["verilen"] and iid not in d["durum"]:
            del d["bildirildi"][iid]
    for iid, i in list(d["onay_sonuc"].items()):
        if simdi - i["t"] > 3600:
            del d["onay_sonuc"][iid]


# ---------------------------------------------------------------- iş verme ve sorgu


def _es_bul(root: Path, kime: str) -> tuple[str, dict]:
    h = isler.hedef_bul(root, kime)
    es = izin_oku()["esler"].get(h["id"])
    if es is None:
        raise KutuError(f"{kime} ile kutu eşleşmesi yok (`bellek kutu es-ekle`)")
    return h["id"], es


def ver(root: Path, kime: str, baslik: str, metin: str, ajan: str, proje: str = "", *, sure=None, devam: str = "",
        anahtar: str = "") -> dict:
    """İşi kutuya koyar. Aynı `anahtar` ikinci kez verilirse yeni iş açılmaz, ilki döner."""
    from . import secretscan, textnorm
    k = cihaz.kimlik()
    cid, es = _es_bul(root, kime)
    if cid == k["id"]:
        raise KutuError("iş kendine verilmez")
    metin = (metin or "").strip()
    baslik = textnorm.one_line_row({"text": baslik or metin[:80]})["text"].strip()[:isler.BASLIK_AZAMI]
    if not metin or len(metin) > isler.METIN_AZAMI:
        raise KutuError(f"iş metni 1-{isler.METIN_AZAMI} karakter olmalı")
    if secretscan.redact(metin + "\n" + baslik) != metin + "\n" + baslik:
        raise KutuError("iş metninde gizli bilgi görünüyor; kutuya yazılmadı")
    if ajan not in AJANLAR:
        raise KutuError(f"ajan: {', '.join(AJANLAR)}")
    if proje and not PROJE_RE.fullmatch(proje):
        raise KutuError(f"proje adı geçersiz: {proje!r}")
    if devam and not IS_RE.fullmatch(devam):
        raise KutuError(f"iş kimliği geçersiz: {devam!r}")
    simdi = time.time()
    with degistir(root) as d:
        if anahtar:
            var = next((w["is"] for w in d["verilen"].values() if w.get("anahtar") == anahtar), None)
            if var:
                return {**var, "yinelenen": True}
        hedef = re.sub(r"[^a-z0-9._-]", "-", es["ad"].lower())[:24].strip("-.") or "cihaz"
        iid = f"{datetime.fromtimestamp(simdi, timezone.utc):%Y-%m-%d-%H%M}-{hedef}-{isler._slug(baslik) or 'is'}-{secrets.token_hex(3)}"
        j = {"id": iid, "baslik": baslik, "ajan": ajan, "proje": proje, "metin": metin, "devam": devam, "kimden": k["id"],
             "kime": cid, "olusturma": _iso(simdi), "son": _iso(simdi + isler._sure_saat(sure) * 3600)}
        d["isler"][iid] = j
        d["verilen"][iid] = {"is": j, "anahtar": anahtar}
    return j


def iptal(root: Path, iid: str) -> None:
    with degistir(root) as d:
        if iid not in d["isler"]:
            raise KutuError("verilmiş ve açık böyle bir iş yok")
        d["isler"][iid]["iptal"] = True


def ilet(root: Path, kime: str, anahtar: str, veri) -> None:
    cid, _ = _es_bul(root, kime)
    if not ANAHTAR_RE.fullmatch(anahtar):
        raise KutuError("ileti anahtarı geçersiz")
    from . import secretscan
    ham = json.dumps(veri, ensure_ascii=False)
    if secretscan.redact(ham) != ham:
        raise KutuError("iletide gizli bilgi görünüyor; kutuya yazılmadı")
    with degistir(root) as d:
        d["ileti"].setdefault(anahtar, {"kime": cid, "veri": veri, "son": time.time() + ILETI_OMRU_SN})


def gelenler(root: Path) -> list[dict]:
    return sorted(durum_oku(root).get("gelen", {}).values(), key=lambda i: (len(i["anahtar"]), i["anahtar"]))


def gordu(root: Path, kimden: str, anahtar: str) -> None:
    with degistir(root) as d:
        if d.get("gelen", {}).pop(f"{kimden}/{anahtar}", None):
            d["alindi"][anahtar] = {"kimden": kimden}


def bildirildi(root: Path, iid: str, durum: str) -> None:
    with degistir(root) as d:
        d["bildirildi"][iid] = durum


def ozet(root: Path) -> dict:
    """Ağa çıkmadan: iki yöndeki işler, cihazların görülme zamanı, kullanıcıya söylenmiş durumlar."""
    d, izin, k, simdi = durum_oku(root), izin_oku(), cihaz.kimlik(), time.time()
    ben = k.get("ad") or k["id"]
    esler, rows, soylenen = [], [], {i: {s} for i, s in d["bildirildi"].items()}
    for cid, es in izin["esler"].items():
        e = d["esler"].get(cid) or {}
        yas = simdi - e["t"] if e.get("t") else None
        esler.append({"cihaz": cid, "ad": es["ad"], "gorulme_sn": yas,
                      "acik": yas is not None and yas < KAPALI_SN and not e.get("kapaniyor")})
        kutusu = es_kutusu(root, cid)
        from . import kutu_oturum
        if not e.get("imzasiz_t") and e.get("sira") == kutusu.get("sira"):
            esler[-1].update(kutu_oturum.oku(kutusu, simdi, esler[-1]["acik"], KAPALI_SN))
        esler[-1]["motor"] = str(kutusu.get("motor") or "")[:20]
        for i, s in (kutusu.get("bildirildi") or {}).items():
            soylenen.setdefault(i, set()).add(s)
    for iid, w in d["verilen"].items():
        s = w.get("durum") or {"durum": SURESI_DOLDU if _zaman(w["is"]["son"]) < simdi else BEKLIYOR, "zaman": w["is"]["olusturma"]}
        rows.append({**{a: w["is"][a] for a in ("id", "baslik", "ajan", "proje")}, "yon": "verilen", "yapan": w["is"]["kime"],
                     "yapan_ad": (izin["esler"].get(w["is"]["kime"]) or {}).get("ad") or w["is"]["kime"], **s})
    for iid, s in d["durum"].items():
        rows.append({"id": iid, "yon": "alinan", "yapan": k["id"], "yapan_ad": ben,
                     **{a: s.get(a, "") for a in ("baslik", "ajan", "proje", "durum", "zaman", "ozet", "dal", "commit")},
                     **({"sorular": s["sorular"]} if s.get("sorular") else {})})
    for r in rows:
        r["soylendi"] = r["durum"] in soylenen.get(r["id"], ())
    rows.sort(key=lambda r: r["id"])
    return {"bu": {"cihaz": k["id"], "ad": ben}, "esler": esler, "isler": rows, "hata": d.get("hata") or "",
            # Bunlar değişmedikçe özet de değişmez (süreler dışında): izleyen bot komutu boşuna çalıştırmaz.
            "izle": [str(_durum_yolu(root)), str(izin_yolu()), *(str(_es_yolu(root, c)) for c in izin["esler"])],
            "yayin_sn": simdi - d["yayin_t"] if d.get("yayin_t") else None}


# ---------------------------------------------------------------- iş yürütme


def yarim_kalanlar(root: Path) -> None:
    """Açılışta: başlamış görünen iş önceki süreçle ölmüştür. Yeniden başlatılmaz."""
    with degistir(root) as d:
        for iid, kay in d["durum"].items():
            if kay["durum"] == SURUYOR or (kay["durum"] == ALINDI and iid not in d.get("alinan", {})):
                kay.update(durum=KESILDI, zaman=_iso(time.time()),
                           ozet="Cihaz ya da kutu servisi iş sürerken kapandı. İki kez çalışmasın diye yeniden başlatılmadı; "
                                f"yarım değişiklikler o cihazda: {agac_yolu(root, iid)}")
        d.pop("iptal", None)


def agac_yolu(root: Path, iid: str) -> Path:
    return dizin(root) / "agac" / iid


def sonraki_is(root: Path) -> dict | None:
    """Sıradaki işi `suruyor` yapar (diske yazar), başlama izini bırakır ve döner."""
    izin, simdi, k = izin_oku(), time.time(), cihaz.kimlik()
    secilen = None
    with degistir(root) as d:
        for iid in sorted(d.get("alinan", {})):
            j, kay = d["alinan"].pop(iid), d["durum"].get(iid)
            if not kay or kay["durum"] != ALINDI:
                continue
            if _basladi_yolu(root, iid).exists():  # durum dosyası eski bir kopya
                kay.update(durum=KESILDI, zaman=_iso(simdi), ozet=YARIM_IZ)
                continue
            sorun = is_sorunu(j, kay["kimden"], k["id"], izin, simdi)  # izin sırada beklerken daralmış olabilir
            kay.update(durum=REDDEDILDI if sorun else SURUYOR, zaman=_iso(simdi), ozet=sorun or "")
            if not sorun:
                secilen = j
                break
    if secilen:
        _json_yaz(_basladi_yolu(root, secilen["id"]), {"t": simdi})
    return secilen


def isi_yap(root: Path, j: dict, dur: threading.Event) -> None:
    from . import kutu_is, secretscan
    iid = j["id"]

    def iptal_mi() -> bool:
        return dur.is_set() or bool(durum_oku(root).get("iptal", {}).get(iid))
    try:
        izin = izin_oku()
        kimden = j["kimden"]
        s = kutu_is.yap(root, j, izin["projeler"].get(j["proje"]), agac_yolu(root, iid), iptal_mi,
                        (izin["esler"].get(kimden) or {}).get("tam") is True)
    except Exception as e:  # noqa: BLE001 — iş hatası servisi düşürmesin, sonucu görünsün
        s = {"durum": HATA, "ozet": f"{type(e).__name__}: {e}"}
    if dur.is_set() and s["durum"] != BITTI:
        return  # kapanış: açılışta `kesildi` yazılır
    s["ozet"] = secretscan.redact(s.get("ozet") or "")[:OZET_AZAMI]
    ham = json.dumps(s.get("sorular") or [], ensure_ascii=False)
    if secretscan.redact(ham) != ham:  # sır taşıyan soru depoya yazılmaz
        s.pop("sorular")
    with degistir(root) as d:
        d["durum"].setdefault(iid, {a: j[a] for a in ("kimden", "baslik", "ajan", "proje")}).update({**s, "zaman": _iso(time.time())})
        d.get("iptal", {}).pop(iid, None)


# ---------------------------------------------------------------- uydu onayı köprüsü


def onaylari_esle(root: Path) -> None:
    """Uyduda: bekleyen onayları kutuya koyar, gelen imzalı kararı isteğin soketine verir (imzayı istek denetler)."""
    if uyduonay.ayar() is None:
        return
    from . import secretscan
    acik = {}
    for iid, m in uyduonay._bekleyen_istekler().items():
        ham = json.dumps(m["istek"], ensure_ascii=False)
        if secretscan.redact(ham) == ham:  # sır taşıyan istek depoya yazılmaz; yalnız kendi ekranından yanıtlanır
            acik[iid] = m
    simdi = time.time()
    with degistir(root) as d:
        for iid in set(d["onay"]) - set(acik):
            del d["onay"][iid]
        for iid in set(acik) - set(d["onay"]):
            d["onay"][iid] = {"istek": acik[iid]["istek"], "bitis": simdi + acik[iid]["kalan_sn"]}
        gorulen = d.setdefault("karar_gorulen", [])
        yeni = []
        for cid in d["esler"]:
            for iid, kr in (es_kutusu(root, cid).get("karar") or {}).items():
                im = f"{iid}:{kr.get('karar')}" if isinstance(kr, dict) else ""
                if im and iid in acik and im not in gorulen:
                    gorulen.append(im)
                    yeni.append((iid, kr))
        del gorulen[:-200]
    for iid, kr in yeni:
        y = uzakonay.yanit_gonder(uyduonay._soket(iid), {a: kr.get(a) for a in ("surum", "id", "karar", "imza")})
        if kr.get("karar") != "alindi":
            with degistir(root) as d:
                d["onay_sonuc"][iid] = {"karar": kr.get("karar"), "sonuc": y.get("sonuc"), "t": simdi}


def onay_koprusu(root: Path, cid: str, giris: int, yaz, aralik: float = 0.5) -> int:
    """Ana cihazda `uydu-dinle`nin SSH'siz karşılığı: aynı satır iletişimini kutudan okuyup kutuya yazar."""
    import select
    acik: set[str] = set()
    sonuclanan: set[str] = set()
    tampon, basladi = b"", False
    while True:
        v = es_kutusu(root, cid)
        if not basladi and v:
            yaz({"olay": "hazir", "surum": uyduonay.SURUM, "cihaz": cid})
            basladi = True
        simdi = time.time()
        onay = v.get("onay") or {}
        for iid, s in (v.get("onay_sonuc") or {}).items():
            if iid not in sonuclanan:
                sonuclanan.add(iid)
                yaz({"olay": "sonuc", "id": iid, "karar": s.get("karar"), "sonuc": s.get("sonuc")})
        for iid in sorted(acik - set(onay)):
            yaz({"olay": "kapandi", "id": iid})
        for iid in sorted(set(onay) - acik):
            # Süre mutlak bitişten: cihaz kapalıyken bekleyen eski istek taze sayılmasın.
            yaz({"olay": "istek", "istek": onay[iid].get("istek"), "kalan_sn": float(onay[iid].get("bitis") or 0) - simdi})
        acik = set(onay)
        if not select.select([giris], [], [], aralik)[0]:
            continue
        parca = os.read(giris, 65536)
        if not parca:
            return 0
        *satirlar, tampon = (tampon + parca).split(b"\n")
        for s in satirlar:
            try:
                m = json.loads(s)
            except ValueError:
                continue
            if isinstance(m, dict) and isinstance(m.get("id"), str) and re.fullmatch(r"[0-9a-f]{32}", m["id"]):
                with degistir(root) as d:
                    d["karar"][m["id"]] = {**{a: m.get(a) for a in ("surum", "id", "karar", "imza")}, "kime": cid}


# ---------------------------------------------------------------- servis


def _acele(d: dict) -> bool:
    return bool(d["isler"] or d["ileti"] or d["onay"] or d["karar"]
                or any(s["durum"] in (ALINDI, SURUYOR) for s in d["durum"].values()))


def _diskteki_surum() -> str:
    """Motor güncellenince çalışan süreç eski kalır: diskteki paketin sürümü."""
    try:
        m = re.search(r'^__version__ = "([^"]+)"', Path(__file__).with_name("__init__.py").read_text(encoding="utf-8"), re.M)
    except OSError:
        return ""
    return m[1] if m else ""


def _izin_izi() -> list:
    """İzin dosyalarının zamanı: `cihaz kur` izni verince karşılaştırma bir saat eskisini göstermesin."""
    iz = []
    for ad in (IZIN_DOSYA, "kutu-yetki.json", isler.IZIN_DOSYA):
        try:
            iz.append((cihaz._config_dir() / ad).stat().st_mtime_ns)
        except OSError:
            iz.append(0)
    return iz


class Servis:
    """Tek iş parçacığı uzağı yoklar ve yayınlar, biri sıradaki işi yapar. Aynı kasada tek servis çalışır."""

    def __init__(self, root: Path, dur: threading.Event | None = None):
        self.root, self.dur = Path(root), dur or threading.Event()
        self.bakis = self.yayin = float("-inf")
        self.isci: threading.Thread | None = None
        self.hatalar = 0
        self.yeni_surum: tuple[str, float] = (__version__, 0.0)
        self.yetenek, self.izin_izi = float("-inf"), None

    def tur(self) -> None:
        """Bir adım. Ağ hatası yutulur ve `hata` alanında görünür; yerel iş ağsız da sürer."""
        t = time.monotonic()
        onaylari_esle(self.root)
        iz = _izin_izi()
        if t - self.yetenek >= YETENEK_SN or iz != self.izin_izi:  # giriş sorguları saniyeler sürer: turu bekletmesin
            self.yetenek, self.izin_izi = t, iz
            threading.Thread(target=self._yetenek_olc, daemon=True).start()
        d = durum_oku(self.root)
        try:
            if t - self.bakis >= min((HIZLI_SN if _acele(d) else YAVAS_SN) * 2 ** min(self.hatalar, 4), 120):
                self.bakis = t
                sorun = getir(self.root)
                onaylari_esle(self.root)
                self._hata("; ".join(sorun))
            self._is_baslat()
            d = durum_oku(self.root)
            degisti = d.get("kirli") or d.get("yayin_anahtar") != acik_anahtar()
            if (degisti and t - self.yayin >= YAYIN_ARASI_SN) or t - self.yayin >= NABIZ_SN:
                self.yayin = t
                yayinla(self.root)
            self.hatalar = 0
        except (KutuError, vcs.Deferred) as e:
            self.hatalar += 1
            self._hata(str(e))
            self._is_baslat()
        with degistir(self.root) as d:
            _temizle(d)

    def _yetenek_olc(self) -> None:
        from . import yetenek
        try:
            v = yetenek.ozet(self.root)
            with degistir(self.root) as d:
                if d.get("yetenek") != v:
                    d["yetenek"], d["kirli"] = v, int(d.get("kirli") or 0) + 1
        except Exception as e:  # noqa: BLE001 — yalnız bilgi; servisi düşürmez
            print(f"bellek kutu: yetenek özeti çıkarılamadı ({type(e).__name__})", file=sys.stderr, flush=True)

    def _hata(self, m: str) -> None:
        with degistir(self.root) as d:
            if m and m != d.get("hata"):
                print(f"bellek kutu: {m}", file=sys.stderr, flush=True)
            d["hata"] = m

    def _is_baslat(self) -> None:
        if self.isci is not None and self.isci.is_alive():
            return
        j = sonraki_is(self.root)
        if j:
            self.isci = threading.Thread(target=isi_yap, args=(self.root, j, self.dur), name=j["id"])
            self.isci.start()

    def _surum_degisti(self) -> bool:
        """Yeni motor diskte yerleşti ve süren iş yok: süreç kendini yeni sürümle değiştirebilir."""
        s, t = _diskteki_surum(), time.monotonic()
        if s != self.yeni_surum[0]:
            self.yeni_surum = (s, t)
        return bool(s) and s != __version__ and t - self.yeni_surum[1] >= MOTOR_BEKLE_SN \
            and not (self.isci is not None and self.isci.is_alive())

    def calis(self) -> int:
        from .locking import LockTimeout, WaitLock
        try:
            with WaitLock(dizin(self.root) / "servis.kilit", timeout=0):
                if _durum_yolu(self.root).exists():
                    yarim_kalanlar(self.root)
                while not self.dur.is_set():
                    if self._surum_degisti():
                        # Aynı süreç kimliğiyle yeniden başlar (systemd ve cron fark etmez); kilit exec'te bırakılır.
                        print(f"bellek kutu: {__version__} -> {self.yeni_surum[0]}", file=sys.stderr, flush=True)
                        os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])
                    self.tur()
                    self.dur.wait(1)
                if self.isci is not None:
                    self.isci.join(20)
                with contextlib.suppress(KutuError):
                    yayinla(self.root, kapaniyor=True)
        except LockTimeout:
            print("bellek kutu: servis zaten çalışıyor", file=sys.stderr)
            return 1
        return 0


SERVIS_ADI = "bellek-kutu.service"


def servis_metni(root: Path) -> str:
    from .gece import _service_path, _systemd_unit_arg as q
    root = Path(root).resolve()
    yol = f"{_service_path(*AJANLAR)}:{Path.home() / '.local' / 'bin'}"
    # Ağ yokken servis kendi bekler; `mixed`: durdurmada ajanı önce servis kapatır.
    return ("[Unit]\nDescription=bellek kasa kutusu (cihazlar arasi is, durum ve onay)\nStartLimitIntervalSec=0\n\n"
            f"[Service]\nWorkingDirectory={q(str(root))}\nEnvironment={q(f'PATH={yol}')}\nExecStart={q(str(root / 'bellek'))} kutu calis\n"
            "Restart=on-failure\nRestartSec=30\nKillMode=mixed\nTimeoutStopSec=60\n\n[Install]\nWantedBy=default.target\n")


def servis_kur(root: Path) -> Path:
    from . import gece, zamanlayici
    ctl = gece.systemd_available()
    if not ctl:
        raise KutuError("systemd --user yok; `bellek kutu calis` komutunu oturum açılışında kendiniz başlatın")
    y = gece.systemd_user_dir() / SERVIS_ADI
    gece._write_private(y, servis_metni(root))
    if zamanlayici._run([ctl, "--user", "daemon-reload"]) or zamanlayici._run([ctl, "--user", "enable", SERVIS_ADI]) \
            or zamanlayici._run([ctl, "--user", "restart", SERVIS_ADI]):
        raise KutuError("kutu servisi başlatılamadı (`systemctl --user status bellek-kutu`)")
    return y


def servis_kaldir() -> bool:
    import shutil
    from . import gece, zamanlayici
    y = gece.systemd_user_dir() / SERVIS_ADI
    if not y.exists():
        return False
    ctl = shutil.which("systemctl")
    if ctl:
        zamanlayici._run([ctl, "--user", "disable", "--now", SERVIS_ADI])
    y.unlink()
    if ctl:
        zamanlayici._run([ctl, "--user", "daemon-reload"])
    return True


def servis_calistir(root: Path) -> int:
    k = cihaz.kimlik()
    if not k["tanitildi"] or k["misafir"] or acik_anahtar() is None:
        print("bellek kutu: önce `bellek cihaz tanit` ve `bellek kutu kur`", file=sys.stderr)
        return 2
    s = Servis(root)
    for x in (signal.SIGTERM, signal.SIGINT):
        signal.signal(x, lambda *_: s.dur.set())
    return s.calis()
