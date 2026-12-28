"""Yeni sürüm bildirimi (S-71): ajana yalnız GERÇEKTEN yeni bir sürüm varsa, bir kez haber verir.

Tasarım:
- Kaynak: genel deponun `vX.Y.Z` etiketleri (`git ls-remote --tags --refs`; API anahtarı yok, kullanıcı verisi gitmez).
- Kontrol AYRIK süreçtedir (kanca ağa çıkmaz): en çok `guncelleme_aralik_saat` (6 sa, S-114) arayla; sonuç kullanıcı
  önbelleğine yazılır, kanca yalnız onu OKUR.
- Güncelse bağlama HİÇBİR ŞEY eklenmez (sıfır token). Yeni sürüm varsa her sohbetin ilk tur bağlamının EN BAŞINA
  kısa bir blok girer (S-121: oturum başına bir kez; kullanıcı güncelleyene dek her yeni sohbette).
- S-183: aynı ayrık süreç yeni sürümü SORMADAN kurar (`otomatik`, `bellek update uygula` ile aynı yol: etikete ilerlet +
  update + doctor). Yalnız resmi depodan (`RESMI`); başka depo onay ister. Kurulamazsa (kirli/ayrışmış klon, düşen duman testi) S-114 bildirimi devreye girer: ajan önerir.
- Ayar kullanıcıya özeldir (cihaz düzeyi, vault'ta DEĞİL): `~/.config/bellek/guncelleme.json` ya da `BELLEK_GUNCELLEME=0`.
- Etiket yalnız `vSAYI.SAYI.SAYI` kalıbına uyarsa sayılır; bağlama giren metin bu sayılardan kurulur (uzak metin girmez).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, constants as C

TAG_RE = re.compile(r"^v(\d{1,4})\.(\d{1,4})\.(\d{1,4})$")
VARSAYILAN_DEPO = "https://github.com/turkerinal/bellek.git"
RESMI = "turkerinal/bellek"
LS_REMOTE_TIMEOUT = 15


def resmi_mi(url: str, depo: str = RESMI) -> bool:
    """Adres GitHub'daki `sahip/ad` deposu mu? (https ya da ssh; yerel kopya, çatal ve başka sunucu değildir.)"""
    m = re.fullmatch(r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?",
                     str(url).strip(), re.I)
    return m is not None and m.group(1).lower() == depo.lower()


def _parse(ts) -> datetime | None:
    try:
        return datetime.strptime(str(ts), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _age_s(now: str, ts) -> float:
    a, b = _parse(now), _parse(ts)
    if a is None or b is None:
        return float("inf")
    return (a - b).total_seconds()


def surum_tuple(s: str) -> tuple[int, int, int] | None:
    m = re.match(r"^v?(\d{1,4})\.(\d{1,4})\.(\d{1,4})$", str(s).strip())
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def _xdg(var: str, default: str) -> Path:
    """XDG belirtimi: boş ya da göreli değer yok sayılır (göreli yol kancada vault'a yazardı, B-12)."""
    v = os.environ.get(var, "")
    return Path(v) if v and os.path.isabs(v) else Path.home() / default


def _ayar_yolu() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config") / "bellek" / "guncelleme.json"


def _durum_yolu() -> Path:
    return _xdg("XDG_CACHE_HOME", ".cache") / "bellek" / "guncelleme.json"


def depo_gecerli(url: str) -> bool:
    """Yalnız https; kimlik bilgisi (kullanıcı:parola@) içeremez."""
    return isinstance(url, str) and re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9._~/-]+", url) is not None


def ayar() -> dict:
    """{"kontrol": bool, "depo": str}. Okunamayan dosya = varsayılan (açık); `BELLEK_GUNCELLEME=0` her zaman kapatır."""
    kontrol, depo = True, VARSAYILAN_DEPO
    try:
        d = json.loads(_ayar_yolu().read_text(encoding="utf-8"))
        if isinstance(d, dict):
            if d.get("kontrol") is False:
                kontrol = False
            if isinstance(d.get("depo"), str) and depo_gecerli(d["depo"]):
                depo = d["depo"]
    except (OSError, ValueError):
        pass
    if os.environ.get("BELLEK_GUNCELLEME", "").strip() == "0":
        kontrol = False
    return {"kontrol": kontrol, "depo": depo}


def ayar_yaz(kontrol: bool | None = None, depo: str | None = None) -> dict:
    d: dict = {}
    try:
        cur = json.loads(_ayar_yolu().read_text(encoding="utf-8"))
        d = cur if isinstance(cur, dict) else {}
    except (OSError, ValueError):
        pass
    if kontrol is not None:
        d["kontrol"] = bool(kontrol)
    if depo is not None:
        if not depo_gecerli(depo):
            raise ValueError("depo adresi https://sunucu/yol biçiminde olmalı (kimlik bilgisi içermez)")
        d["depo"] = depo
    p = _ayar_yolu()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_text(json.dumps(d, indent=1, sort_keys=True), encoding="utf-8", newline="")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return ayar()


def durum_oku() -> dict:
    try:
        d = json.loads(_durum_yolu().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def durum_yaz(st: dict) -> None:
    p = _durum_yolu()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_text(json.dumps(st, indent=1, sort_keys=True), encoding="utf-8", newline="")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def en_yeni_etiket(ls_remote_cikti: str) -> str | None:
    """`git ls-remote --tags --refs` çıktısından en büyük `vX.Y.Z` (ön sürüm/başka etiket yok sayılır)."""
    best: tuple[int, int, int] | None = None
    for line in ls_remote_cikti.splitlines():
        ref = line.split("\t")[-1].strip()
        if not ref.startswith("refs/tags/"):
            continue
        m = TAG_RE.match(ref[len("refs/tags/"):])
        if m:
            t = tuple(int(x) for x in m.groups())
            if best is None or t > best:
                best = t  # type: ignore[assignment]
    return ".".join(map(str, best)) if best else None


def _ls_remote(url: str) -> str:
    from .vcs import clean_environ
    env = {**clean_environ(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_ASKPASS": "true",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}
    r = subprocess.run(["git", "-c", "credential.helper=", "ls-remote", "--tags", "--refs", url],
                       cwd=tempfile.gettempdir(),
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=LS_REMOTE_TIMEOUT, env=env, stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise RuntimeError("ls-remote başarısız")
    return r.stdout


def kontrol(now: str, ls_remote=None) -> dict:
    """Ağ kontrolü: AYRIK süreçte çalışır (`bellek guncelleme kontrol`), kancada ASLA. Sonuç önbelleğe yazılır."""
    a = ayar()
    if not a["kontrol"]:
        return {"yapildi": False, "neden": "kapalı"}
    st = durum_oku()
    try:
        out = (ls_remote or _ls_remote)(a["depo"])
        yeni = en_yeni_etiket(out)
        st.update({"son_kontrol": now, "en_yeni": yeni or st.get("en_yeni"), "hata": "" if yeni else "etiket yok"})
        sonuc = {"yapildi": True, "en_yeni": yeni}
    except (OSError, RuntimeError, subprocess.SubprocessError):
        st.update({"son_kontrol": now, "hata": "ulaşılamadı"})
        sonuc = {"yapildi": True, "hata": "ulaşılamadı"}
    try:
        durum_yaz(st)
    except OSError:
        pass
    return sonuc


def zamani_geldi(now: str) -> bool:
    st = durum_oku()
    aralik = C.get("guncelleme_aralik_saat" if not st.get("hata") else "guncelleme_hata_aralik_saat") * 3600
    return _age_s(now, st.get("son_kontrol")) >= aralik


def rol_kaydet(root: Path) -> bool:
    """Bu cihazın uydu olup olmadığını kullanıcı önbelleğine yazar (yalnız değişince): `bildirim` kasayı bilmeden
    çağrılır, uyduda güncelleme önerisini bu bayrakla susturur. Döner: uydu mu. Arıza bayrağı değiştirmez."""
    try:
        from . import tekil
        uydu = tekil.uydu_mu(root)
    except Exception:  # noqa: BLE001 — rol okunamadı: bayrak olduğu gibi kalır
        return bool(durum_oku().get("uydu"))
    st = durum_oku()
    if bool(st.get("uydu")) != uydu:
        if uydu:
            st["uydu"] = True
        else:
            st.pop("uydu", None)
        try:
            durum_yaz(st)
        except OSError:
            pass
    return uydu


def spawn_kontrol(root: Path, now: str, popen=None) -> dict:
    """Kancadan ayrık, sessiz `bellek guncelleme kontrol` başlatır; ASLA beklemez. Zamanı gelmediyse/kapalıysa atlar."""
    rol_kaydet(root)
    if not ayar()["kontrol"]:
        return {"tetiklendi": False, "neden": "kapalı"}
    st = durum_oku()
    if _age_s(now, st.get("son_tetik")) < 600 or not zamani_geldi(now):
        return {"tetiklendi": False, "neden": "aralık"}
    from .senkron import _launcher
    cmd = [*_launcher(), "guncelleme", "kontrol", "--oto", "--vault", str(root)]
    try:
        p = (popen or subprocess.Popen)(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                                        cwd=str(root))
    except (OSError, subprocess.SubprocessError):
        return {"tetiklendi": False, "neden": "başlatılamadı"}
    try:
        st = durum_oku()  # çocuk arada durum yazmış olabilir: bayat kopya onu ezmesin (B-17)
        st["son_tetik"] = now
        durum_yaz(st)
    except OSError:
        pass
    return {"tetiklendi": True, "pid": getattr(p, "pid", None)}


def yeni_surum(kurulu: str | None = None) -> str | None:
    """Kuruludan büyük, doğrulanmış en yeni sürüm ("X.Y.Z") ya da None (güncel/kapalı/bilinmiyor)."""
    if not ayar()["kontrol"]:
        return None
    yeni, cur = surum_tuple(durum_oku().get("en_yeni") or ""), surum_tuple(kurulu or __version__)
    if not yeni or not cur or yeni <= cur:
        return None
    return ".".join(map(str, yeni))


def _oto_haberi(now: str, kurulu: str, gosterilen: str | None) -> str:
    """Kendiliğinden kurulan sürümü bir gün boyunca her sohbette bir kez, kapatma yoluyla haber verir (S-183)."""
    o = durum_oku().get("oto")
    if (not isinstance(o, dict) or o.get("durum") != "tamam" or o.get("surum") != kurulu or gosterilen == kurulu
            or not ayar()["kontrol"] or _age_s(now, o.get("ts")) > 86400):
        return ""
    onceki = surum_tuple(o.get("onceki") or "")
    if not onceki or not surum_tuple(kurulu):
        return ""
    return (f"bellek update: bellek updated itself from {'.'.join(map(str, onceki))} to {kurulu} (automatic updates are on). "
            "Tell the user in one short line, in their language; to turn it off: `./bellek update kapat`."
            + (" The health check reported a problem: run `./bellek doctor` and tell the user." if o.get("neden") else ""))


def bildirim(now: str, kurulu: str | None = None, gosterilen: str | None = None) -> str:
    """Bağlama girecek metin ("" = güncel ya da bu oturumda zaten gösterildi).
    S-121: kısıtlama OTURUM başınadır (`gosterilen` = bu oturumda gösterilen sürüm): önceki küresel 7 günlük susturma,
    bildirimi ilk gören oturum (gece işi, devir, alt ajan) kullanıcının sohbetinden çalıyordu. Kullanıcı
    güncelleyene dek her yeni sohbette bir kez gelir. Metin yalnız doğrulanmış sürüm sayılarından kurulur."""
    yeni_s = yeni_surum(kurulu)
    if not yeni_s:
        return _oto_haberi(now, kurulu or __version__, gosterilen)
    if gosterilen == yeni_s:
        return ""
    o = _oto_kaydi(yeni_s)
    if o.get("durum") == "deniyor" and _age_s(now, o.get("ts")) < OTO_SURE:
        return ""  # S-183: şu an kendiliğinden kuruluyor
    if durum_oku().get("uydu"):
        # Çok cihazlı kasa (P3): uyduda motoru yönetici günceller, yeni motor senkronla gelir; ajan burada
        # güncellemeyi önermez (`guncelleme uygula` uyduda zaten atlanır).
        return ""
    st = durum_oku()
    st["bildirilen"] = {"surum": yeni_s, "ts": now}  # yalnız bilgi (`bellek update durum`); susturmaz
    try:
        durum_yaz(st)
    except OSError:
        pass
    cur_s = ".".join(map(str, surum_tuple(kurulu or __version__) or ()))
    # S-114/S-121: ≤ guncelleme_bildirim_max_chars. Buraya kendiliğinden kurulamayan sürüm düşer (S-183): ajan önerir,
    # kullanıcı onaylayınca kurar. Bildirim yanıtın İLK satırı olmalı: ajanlar onu yanıtın sonuna önemsiz bir not gibi ekliyordu.
    if o.get("durum") in ("basarisiz", "deniyor"):  # düşmüş sürümde ısrar edilmez; "deniyor" burada yarıda kalmıştır
        return (f"IMPORTANT - bellek update: the automatic update to {yeni_s} failed; {cur_s} is still installed. Open your "
                "reply with this as its FIRST line, in the user's language. Do not insist: when they agree run "
                "`./bellek update uygula` and show them the output, otherwise wait for the next version.")
    if o.get("durum") == "ertelendi" and o.get("yabanci"):
        return (f"IMPORTANT - bellek update: {yeni_s} is out (installed {cur_s}) but was not installed automatically: the update "
                "source is not the official bellek repository. Open your reply with this as its FIRST line, in the user's "
                "language, and recommend updating only if they trust that source; when they agree run `./bellek update uygula`.")
    return (f"IMPORTANT - bellek update: {yeni_s} is out (installed {cur_s}). Open your reply with this as its FIRST "
            "line, in the user's language, before anything else; never as a closing side note. Urge them to update "
            "BEFORE the user's request and insist; when they agree run `./bellek update uygula` "
            "(pull+update+doctor), then resume the request.")


def _kaynak(root: Path) -> Path | None:
    """Gömülü motorun kaynağı (`.bellek/motor/SOURCE`): `update`'in de kullandığı klon."""
    try:
        s = (root / ".bellek" / "motor" / "SOURCE").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return Path(s) if s else None


def _en_yuksek_surum_etiketi(tag_listesi: str) -> str | None:
    """`git tag --list` çıktısından en yüksek `vX.Y.Z` (ön sürüm ve başka adlı etiketler yok sayılır)."""
    best: tuple[tuple[int, int, int], str] | None = None
    for ad in tag_listesi.split():
        m = TAG_RE.match(ad.strip())
        if m:
            t = tuple(int(x) for x in m.groups())
            if best is None or t > best[0]:
                best = (t, ad.strip())  # type: ignore[assignment]
    return best[1] if best else None


def _gomulu_surum(root: Path) -> str:
    try:
        return (root / ".bellek" / "motor" / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def uygula_kilitli(root: Path, **kw) -> dict:
    """`uygula`, aynı anda tek süreçte: arka plan, servis ve kullanıcı aynı klonu birlikte ilerletmesin."""
    from . import locking
    try:
        with locking.WaitLock(_durum_yolu().with_name("guncelleme.kilit"), timeout=0):
            return uygula(root, **kw)
    except locking.LockTimeout:
        return {"tamam": False, "suruyor": True,
                "adimlar": [{"adim": "kilit", "kod": 1, "cikti": "başka bir güncelleme sürüyor"}]}


OTO_SURE = 3600  # bu süreden eski "deniyor" yarıda kalmış sayılır


def _oto_kaydi(yeni: str, st: dict | None = None) -> dict:
    """Son otomatik denemenin kaydı, `yeni` ya da daha yenisi içinse; değilse {}."""
    o = (durum_oku() if st is None else st).get("oto")
    s, y = (surum_tuple(o.get("surum") or "") if isinstance(o, dict) else None), surum_tuple(yeni)
    return o if s and y and s >= y else {}


def otomatik(root: Path, now: str, **kw) -> dict:
    """S-183: yeni sürümü sormadan kurar. Yalnız ayrık `update kontrol --oto` sürecinde; kancada ASLA. `ayar` kapalıysa hiçbir
    şey yapmaz. Düşen sürüm yeniden denenmez (daha yenisi çıkana dek); kurulamayan (`ertelendi`) sonraki kontrolde denenir."""
    onceki = _gomulu_surum(root)
    yeni = yeni_surum(onceki) if surum_tuple(onceki) else None
    if not yeni:
        return {"durum": "guncel"}
    o = _oto_kaydi(yeni)
    if o.get("durum") == "deniyor":
        if _age_s(now, o.get("ts")) < OTO_SURE:
            return {"durum": "suruyor"}
        o = {**o, "durum": "basarisiz", "neden": "yarıda kaldı"}
        durum_yaz({**durum_oku(), "oto": o})
    if o.get("durum") == "basarisiz":
        return {"durum": "basarisiz"}

    def yaz(durum: str, neden: str = "", **ek) -> dict:
        k = {"surum": yeni, "onceki": onceki, "durum": durum, "neden": neden[-300:], "ts": now, **ek}
        durum_yaz({**durum_oku(), "oto": k})
        return k

    if not resmi_mi(ayar()["depo"]):
        return yaz("ertelendi", "güncelleme adresi resmi depo değil", yabanci=True)
    yaz("deniyor")
    try:
        res = uygula_kilitli(root, oto=True, **kw)
    except Exception as e:  # noqa: BLE001 — "deniyor" kaydı asılı kalmasın
        return yaz("basarisiz", f"{type(e).__name__}: {e}")
    if res.get("suruyor") or res.get("rol"):  # başka süreç kuruyor ya da uydu cihaz: motoru yönetici günceller
        st = durum_oku()
        st.pop("oto", None)
        durum_yaz(st)
        return {"durum": "suruyor" if res.get("suruyor") else "uydu"}
    son = res["adimlar"][-1] if res.get("adimlar") else {}
    neden = "" if res["tamam"] else f"{son.get('adim')}: {son.get('cikti')}"
    kurulu = surum_tuple(_gomulu_surum(root))
    if kurulu and kurulu >= surum_tuple(yeni):  # doctor uyarısı kurulumu geri almaz; neden kayıtta kalır
        yeni = ".".join(map(str, kurulu))
        return yaz("tamam", neden)
    if res.get("ertelendi"):
        return yaz("ertelendi", neden, **({"yabanci": True} if res.get("yabanci") else {}))
    return yaz("basarisiz", neden)


def uygula(root: Path, run=None, oto: bool = False) -> dict:
    """S-114 + G-05: kullanıcı onayladıktan sonra tek komutla güncelle. Kaynak klon dalın ucuna DEĞİL, en yüksek
    `vX.Y.Z` etiketine ilerletilir (`git fetch --tags` → etiket seç → imza varsa `git verify-tag` → fark özeti →
    `git merge --ff-only <etiket>`); sonra vault'ta `bellek update` (duman testi başarısızsa kendisi geri alır) ve
    yeni motorla `bellek doctor`. Bir adım başarısızsa sonrakiler koşmaz; hiçbir şey sıfırlanmaz ya da silinmez
    (yerel değişiklikli ya da ayrışmış klon = dur). Etiket imzasızsa sonuç `imza: "imzasız"` taşır;
    `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` imzasız etiketi de reddeder.

    `oto` (S-183, kullanıcı başında değil): yalnız ana dalda ya da etikette duran, değişiklik taşımayan ve etikete ileri
    sarılabilen klon kullanılır; fetch düşerse de durur. Klonun `origin`i resmi depo olmalı ve etiket orada aynı olmalıdır
    (yerelde ya da başka uzaktan gelmiş etiket kurulmaz). Aksi `ertelendi` taşır, motor değişmez."""
    import sys
    from . import tekil
    tk = tekil.karar(root, "update")
    if not tk["izin"]:
        # Çok cihazlı kasa (P3): uyduda kaynak klon ilerletilmez, motor yenilenmez; yeni motor senkronla gelir.
        return {"tamam": False, "rol": tk["rol"], "adimlar": [{"adim": "rol", "kod": 1,
                                                               "cikti": tk["neden"] + "; yeni motor senkronla gelir",
                                                               "uyari": True}]}
    run = run or subprocess.run
    adimlar: list[dict] = []
    son: dict = {"cikti": ""}

    def adim(ad: str, cmd: list[str], **kw) -> bool:
        try:
            r = run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                    stdin=subprocess.DEVNULL, **kw)
            kod, tam = r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
        except (OSError, subprocess.SubprocessError) as e:
            kod, tam = 1, f"{type(e).__name__}: {e}"
        son["cikti"], son["kod"] = tam, kod
        adimlar.append({"adim": ad, "kod": kod, "cikti": tam[-2000:]})
        return kod == 0

    def hata(ad: str, ileti: str) -> dict:
        adimlar.append({"adim": ad, "kod": 1, "cikti": ileti})
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}

    src = _kaynak(root)
    if src is None or not (src / ".git").exists():
        return {"tamam": False, "adimlar": [{"adim": "kaynak", "kod": 1,
                                             "cikti": f"kaynak git klonu bulunamadı: {src or '-'} (.bellek/motor/SOURCE)"}]}
    from .vcs import SAFE_CFG, clean_environ
    env = {**clean_environ(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    g = ["git", *SAFE_CFG, "-C", str(src)]
    launcher = [sys.executable, str(root / ".bellek" / "motor" / "bin" / "bellek")]
    uyarilar: list[str] = []

    def uyar(ad: str, ileti: str) -> None:
        """Atlanan ama güncellemeyi durdurmayan adım: kod 0 + açık UYARI metni (yerelden devam)."""
        uyarilar.append(ileti)
        adimlar.append({"adim": ad, "kod": 0, "cikti": f"UYARI: {ileti}", "uyari": True})

    def ertele(ileti: str) -> dict:
        return {**hata("otomatik", ileti), "ertelendi": True}

    if oto:
        # `get-url` git'in `insteadOf` yönlendirmesini de çözer: gerçekten gidilecek adres denetlenir.
        if not adim("kaynak", [*g, "remote", "get-url", "origin"], env=env, timeout=30) or not resmi_mi(son["cikti"]):
            return {**ertele("kaynak klonun uzağı resmi depo değil"), "yabanci": True}
        adimlar.clear()
        # `symbolic-ref` bağlantısız HEAD'de (etikete geçilmiş klon) boş çıktı ve kod 1 verir; bu uygundur.
        adim("dal", [*g, "symbolic-ref", "-q", "--short", "HEAD"], env=env, timeout=30)
        dal = son["cikti"].strip()
        adimlar.clear()
        if dal not in ("", "main", "master"):
            return ertele("kaynak klon başka bir dalda; dokunulmadı")
        if not adim("durum", [*g, "status", "--porcelain", "--untracked-files=no"], env=env, timeout=60) or son["cikti"]:
            return ertele("kaynak klonda kaydedilmemiş değişiklik var; dokunulmadı")
        adimlar.clear()

    # Uzak yoksa ya da fetch düşerse (çevrimdışı, açık depoda yeniden yazılmış etiket "var olan etiketi değiştirir")
    # güncelleme durmaz: yerel klondaki etiketlerle sürer. Yerel klon zaten `bellek update`'in kaynağıdır.
    if not adim("uzaklar", [*g, "remote"], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    adimlar.pop()
    if oto and not son["cikti"].strip():
        return ertele("kaynak klonda uzak depo tanımlı değil")
    if not son["cikti"].strip():
        uyar("git fetch", "kaynak klonda uzak depo tanımlı değil; fetch atlandı, yerel etiketlerle devam")
    elif not adim("git fetch", [*g, "fetch", "--tags", "--quiet", *(["origin"] if oto else [])], env=env, timeout=120):
        neden = son["cikti"].strip().splitlines()[-1:] or ["?"]
        adimlar.pop()
        if oto:
            return ertele(f"fetch başarısız ({neden[0][:200]})")
        uyar("git fetch", f"fetch başarısız ({neden[0][:300]}); uzaktan bir şey alınmadı, yerel etiketlerle devam")
    if not adim("etiketler", [*g, "tag", "--list", "v*"], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    etiket = _en_yuksek_surum_etiketi(son["cikti"])
    if not etiket:
        return hata("etiket", "kaynak klonda `vX.Y.Z` sürüm etiketi yok; dalın ucuna geçilmez")
    ref = f"refs/tags/{etiket}"
    adimlar[-1] = {"adim": "etiketler", "kod": 0, "cikti": f"seçilen: {etiket}"}
    if oto:
        if not adim("resmi etiket", [*g, "fetch", "--quiet", "--no-tags", "origin", ref], env=env, timeout=120):
            return ertele(f"{etiket} resmi depoda bulunamadı")
        adim("resmi etiket", [*g, "rev-parse", "FETCH_HEAD", ref], env=env, timeout=30)
        if son["kod"] or len(set(son["cikti"].split())) != 1:
            return ertele(f"{etiket} resmi depodakiyle aynı değil")
        del adimlar[-2:]
    if not adim("etiket türü", [*g, "cat-file", "-t", ref], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    imzali = False
    if son["cikti"].strip() == "tag":  # açıklamalı etiket: imza bloğu var mı?
        if not adim("etiket içeriği", [*g, "cat-file", "-p", ref], env=env, timeout=30):
            return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
        imzali = "BEGIN PGP SIGNATURE" in son["cikti"] or "BEGIN SSH SIGNATURE" in son["cikti"]
        adimlar.pop()  # içerik günlükte gereksiz
    if imzali:
        if not adim("imza doğrula", [*g, "verify-tag", ref], env=env, timeout=60):
            return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
        imza = "doğrulandı"
    elif os.environ.get("BELLEK_GUNCELLEME_IMZA_ZORUNLU", "").strip() == "1":
        return hata("imza doğrula", f"{etiket} imzasız ve BELLEK_GUNCELLEME_IMZA_ZORUNLU=1: güncelleme reddedildi")
    else:
        imza = "imzasız"
    if not adim("etiket işlemesi", [*g, "rev-parse", f"{ref}^{{commit}}"], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    sha = son["cikti"].strip().splitlines()[-1]
    if adim("ileri sarma denetimi", [*g, "merge-base", "--is-ancestor", "HEAD", sha], env=env, timeout=30):
        adimlar.pop()
        adim("fark özeti", ["git", "-C", str(src), "log", "--oneline", "--stat", "-n", "30", f"HEAD..{sha}"],
             env=env, timeout=60)
        if not adim("git merge", [*g, "merge", "--ff-only", sha], env=env, timeout=120):
            return {"tamam": False, "kaynak": str(src), "etiket": etiket, "imza": imza, "adimlar": adimlar}
    elif oto:
        return ertele(f"kaynak klon {etiket} etiketine ileri sarılamıyor; dokunulmadı")
    else:
        adimlar.pop()
        if adim("etiket geçmişte mi", [*g, "merge-base", "--is-ancestor", sha, "HEAD"], env=env, timeout=30):
            adimlar[-1] = {"adim": "fark özeti", "kod": 0,
                           "cikti": f"klon zaten {etiket} noktasında ya da ilerisinde; ilerletilecek bir şey yok"}
        else:
            # Ayrışmış klon: ff/rebase/reset YOK; yerel commitler korunur, motor yerel HEAD'den yenilenir.
            adimlar.pop()
            uyar("ileri sarma", f"yerel klon {etiket} ile ayrışmış (ff mümkün değil); hiçbir şey birleştirilmedi "
                                "ya da sıfırlanmadı, güncelleme yerel HEAD'den yapılıyor")
    ek = {"env": {**os.environ, "BELLEK_OTO_GUNCELLEME": "1"}} if oto else {}
    upd_ok = adim("update", [*launcher, "update", "--vault", str(root)], cwd=str(root), timeout=600, **ek)
    tamam = upd_ok and adim("doctor", [*launcher, "doctor", "--vault", str(root)], cwd=str(root), timeout=300)
    out = {"tamam": tamam, "kaynak": str(src), "etiket": etiket, "imza": imza, "adimlar": adimlar,
           "uyarilar": uyarilar}
    if tamam and run is subprocess.run and os.environ.get("BELLEK_EXTRA", "").strip() != "0":
        # 0.95.0: sürüm güncellemesinde ek paket kataloğu da kendiliğinden çekilir (en iyi çaba; ağ yoksa önbellek).
        try:
            from . import extra
            from datetime import datetime, timezone
            d = extra.hazirla(root, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), max_yas_saat=0)
            out["katalog"] = "güncellendi" if d.get("tazelendi") else (extra.onbellek_notu(d) or d.get("neden"))
        except Exception:  # noqa: BLE001
            pass
    return out


def durum(now: str) -> dict:
    a, st = ayar(), durum_oku()
    yeni, cur = surum_tuple(st.get("en_yeni") or ""), surum_tuple(__version__)
    return {"kontrol": a["kontrol"], "depo": a["depo"], "kurulu": __version__, "en_yeni": st.get("en_yeni"),
            "yeni_var": bool(yeni and cur and yeni > cur), "son_kontrol": st.get("son_kontrol"),
            "hata": st.get("hata") or "", "oto": st.get("oto"), "bildirilen": st.get("bildirilen"), "uydu": bool(st.get("uydu"))}
